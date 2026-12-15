#!/usr/bin/env python3
"""Prueba de cierre de la fase 3 sin robot: el behavior_renderer real contra un NAOqi falso.

Corre dentro del contenedor aislado (`make cierre-fase3`). Lanza el nodo
`behavior_renderer` y, en este proceso, un NAOqi falso con los servicios y
tópicos de SinfonIA bajo `/nao` (say, go_to_posture, play_animation,
toggle_breathing, point_at, set_leds y joint_trajectory) que registra cuándo
llega cada llamada y cuándo "suena" cada frase. Publica de una vez los planes de
una ronda armados con `PlanBuilder` (postura, coro, pista, turno, escuchando,
pensando, revelar con acierto, revelar sin acierto y Sit) y verifica:

- Un `plan_done` por plan, en orden y con `ok: true`.
- Sin frases pisadas: ninguna llamada al robot (ni la frase siguiente, ni un
  giro de cabeza o un gesto) mientras suena una frase, y ningún `plan_done`
  antes de que termine la última frase de su plan. Los LEDs no cuentan: los ojos
  giran a propósito mientras el robot habla.
- `habla_inicio` en cada plan con frases, junto a su primera frase.
- La pausa del coro entre "Veo, veo" y "Una cosita".
- `look_at` con HeadYaw y HeadPitch a las poses de la calibración, `point_at`
  con el brazo del lado del objeto, respiración solo en Stand, gestos con la ruta
  de renderer.yaml y ojos girando por segmentos.

Escenarios, porque no se sabe si `say` bloquea o solo encola (checklist, punto 1):

1. `fin_de_habla: bloqueante` con un `say` que bloquea: debe pasar.
2. `fin_de_habla: duracion` con un `say` que solo encola: debe pasar.
3. Control: `bloqueante` con un `say` que solo encola: la prueba debe detectar
   frases pisadas. Si no las detecta, la verificación no sirve y el cierre falla.

Y uno de salud (`salud_naoqi`): el NAOqi falso deja de responder como tras un corte
de red (sus servicios siguen en el grafo, pero `get_volume` devuelve 0 y luego se
cuelga) y vuelve; `/veoveo/robot` debe marcar `NAOqi` en `faltan` y recuperarse. Después
el driver queda mudo (NAOqi responde, pero `/nao/joint_states` deja de llegar, como medido
en Orion) y vuelve: `/veoveo/robot` marca `/nao/joint_states` y se recupera.
"""

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import rclpy
import yaml
from ament_index_python.packages import get_package_share_directory
from naoqi_utilities_msgs.msg import LedParameters
from naoqi_utilities_msgs.srv import (GetVolume, GoToPosture, PlayAnimation, PointAt, Say,
                                      SetBreathing)
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from sensor_msgs.msg import JointState
from std_msgs.msg import String
from trajectory_msgs.msg import JointTrajectory

from veoveo.core.catalog import load_catalog
from veoveo.core.fsm import Plan
from veoveo.core.plans import PlanBuilder
from veoveo.core.renderer import cargar_config

MARCAS_TTS = re.compile(r'\\[a-z]+=\d+\\')


def sin_marcas(texto: str) -> str:
    """El texto de un say sin las marcas de NAOqi (\\rspd=85\\, \\vct=110\\...)."""
    return MARCAS_TTS.sub('', texto)


PALABRAS_POR_S = 3.0      # velocidad del TTS falso (más rápida que la estimación del renderer)
EPS = 0.05                # s de tolerancia entre procesos
PLAZO_S = 90.0


# [lp:naoqi-falso]
class NaoqiFalso(Node):
    """Servicios y tópicos de SinfonIA bajo /nao que registran la línea de tiempo.

    `say_bloquea`: el servicio vuelve al terminar la frase. Si no, solo la encola
    (vuelve de inmediato y la frase suena cuando terminen las anteriores).
    """

    def __init__(self, say_bloquea: bool):
        super().__init__('naoqi_falso')
        self.say_bloquea = say_bloquea
        self.t0 = time.monotonic()
        self.lock = threading.Lock()
        self.llamadas = []        # (t, tipo, datos)
        self.frases = []          # (inicio, fin, texto)
        self.dones = []           # (t, {plan_id, ok, ms})
        self.progresos = []       # (t, {plan_id, evento})
        self.postura = None
        # 'vivo' | 'cero' (sesión con NAOqi rota: naoqi_speech devuelve 0) | 'colgado'
        self.naoqi = 'vivo'
        self.robot = []           # (t, /veoveo/robot)
        cg = ReentrantCallbackGroup()
        for tipo, nombre, cb in ((Say, 'say', self._say),
                                 (GoToPosture, 'go_to_posture', self._postura),
                                 (PlayAnimation, 'play_animation', self._animacion),
                                 (SetBreathing, 'toggle_breathing', self._respiracion),
                                 (PointAt, 'point_at', self._point_at)):
            self.create_service(tipo, f'/nao/{nombre}', cb, callback_group=cg)
        # La sonda de salud: no se registra como llamada (es una lectura, no una acción).
        self.create_service(GetVolume, '/nao/get_volume', self._volumen, callback_group=cg)
        qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                         durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.create_subscription(String, '/veoveo/robot', self._robot, qos, callback_group=cg)
        self.create_subscription(LedParameters, '/nao/set_leds', self._leds, 100, callback_group=cg)
        self.create_subscription(JointTrajectory, '/nao/joint_trajectory', self._cabeza, 10,
                                 callback_group=cg)
        self.create_subscription(String, '/veoveo/plan_done', self._done, 10, callback_group=cg)
        self.create_subscription(String, '/veoveo/plan_progress', self._progreso, 10,
                                 callback_group=cg)
        self.pub_plan = self.create_publisher(String, '/veoveo/plan', 10)
        # El driver: publica joint_states mientras no quede mudo (tras un corte, naoqi_driver
        # sigue vivo pero deja de publicar).
        self.driver_mudo = False
        self.pub_js = self.create_publisher(JointState, '/nao/joint_states', 10)
        self.create_timer(0.1, self._joint_states, callback_group=cg)

    def ahora(self):
        return time.monotonic() - self.t0

    def _reg(self, tipo, **datos):
        with self.lock:
            self.llamadas.append((self.ahora(), tipo, datos))

    def _say(self, req, resp):
        t = self.ahora()
        self._reg('say', texto=req.text, asincrono=req.asynchronous, idioma=req.language)
        with self.lock:
            inicio = max([t] + [f for _, f, _ in self.frases])
            fin = inicio + len(req.text.split()) / PALABRAS_POR_S
            self.frases.append((inicio, fin, req.text))
        if self.say_bloquea:
            time.sleep(max(0.0, fin - self.ahora()))
        resp.success, resp.message = True, ''
        return resp

    def _joint_states(self):
        if not self.driver_mudo:
            self.pub_js.publish(JointState(name=['HeadYaw', 'HeadPitch'], position=[0.0, 0.0]))

    def _volumen(self, req, resp):
        if self.naoqi == 'colgado':
            time.sleep(3.0)
        resp.volume = 60 if self.naoqi == 'vivo' else 0
        return resp

    def _robot(self, msg):
        with self.lock:
            self.robot.append((self.ahora(), json.loads(msg.data)))

    def _postura(self, req, resp):
        self._reg('postura', nombre=req.posture_name)
        time.sleep(0.1)
        self.postura = req.posture_name.lower()
        resp.success = True
        return resp

    def _animacion(self, req, resp):
        self._reg('animacion', nombre=req.animation_name, postura=self.postura)
        resp.success = True
        return resp

    def _respiracion(self, req, resp):
        self._reg('respiracion', grupo=req.joint_group, activa=req.enabled, postura=self.postura)
        resp.success = not req.enabled or self.postura == 'stand'
        return resp

    def _point_at(self, req, resp):
        self._reg('point_at', effector=req.effector_name, frame=req.frame,
                  punto=(req.point.x, req.point.y, req.point.z))
        time.sleep(0.2)
        return resp

    def _leds(self, msg):
        self._reg('leds', nombre=msg.name, rgb=(msg.red, msg.green, msg.blue))

    def _cabeza(self, msg):
        self._reg('cabeza', joints=list(msg.joint_names), pos=list(msg.points[0].positions))

    def _done(self, msg):
        with self.lock:
            self.dones.append((self.ahora(), json.loads(msg.data)))

    def _progreso(self, msg):
        with self.lock:
            self.progresos.append((self.ahora(), json.loads(msg.data)))
# [/lp]


def planes_de_una_ronda(cfg_dir: Path) -> list:
    catalog = load_catalog(cfg_dir / 'catalog.yaml')
    with open(cfg_dir / 'calibration.yaml', encoding='utf-8') as f:
        cal = yaml.safe_load(f)
    pb = PlanBuilder(catalog, cal)
    taza = catalog.get('taza')
    planes = [
        Plan('c3-p1', 'postura', {'nombre': 'Stand'}),
        Plan('c3-p2', 'coro', {'pausa_s': 2.0}),
        Plan('c3-p3', 'pista', {'k': 1, 'tipo': 'color', 'texto': taza.color, 'fuente': 'ficha'}),
        Plan('c3-p4', 'turno', {'seat': 3}),
        Plan('c3-p5', 'escuchando', {}),
        Plan('c3-p6', 'pensando', {'frase': 'A ver, déjame pensar.'}),
        Plan('c3-p7', 'revelar', {'objeto': 'taza', 'acierto': True, 'motivo': 'acierto',
                                  'reaccion': '¡Muy bien!'}),
        Plan('c3-p8', 'revelar', {'objeto': 'pelota', 'acierto': False, 'motivo': '9_fallos'}),
        Plan('c3-p9', 'postura', {'nombre': 'Sit'}),
    ]
    return [pb.build(p) for p in planes], cal


def verificar(nq: NaoqiFalso, planes: list, cal: dict, rcfg) -> list:
    fallos = []
    ids = [p['meta']['plan_id'] for p in planes]
    dones = [d for _, d in nq.dones]
    if [d['plan_id'] for d in dones] != ids:
        fallos.append(f'plan_done fuera de orden o faltantes: {[d["plan_id"] for d in dones]}')
    fallos += [f'plan_done ok=false: {d}' for d in dones if not d.get('ok')]

    # [lp:sin-pisadas]
    # Sin frases pisadas: ninguna llamada al robot mientras suena una frase (los LEDs
    # sí: los ojos giran mientras habla) y ningún plan_done antes de que calle.
    frases = list(nq.frases)
    for t, tipo, datos in nq.llamadas:
        if tipo == 'leds':
            continue
        for ini, fin, texto in frases:
            if ini + EPS < t < fin - EPS:
                fallos.append(f'pisada: {tipo} {datos.get("texto", "")!r} a los {t:.2f} s, '
                              f'mientras sonaba {texto!r} ({ini:.2f}–{fin:.2f})')
    # Los planes corren en orden, así que las frases se reparten entre ellos por cuenta.
    fin_de_plan, i = {}, 0
    for p in planes:
        n = sum(1 for a in p['actions'] if a['type'] == 'say')
        propias = frases[i:i + n]
        i += n
        if propias:
            fin_de_plan[p['meta']['plan_id']] = max(f for _, f, _ in propias)
    for t, d in nq.dones:
        fin = fin_de_plan.get(d['plan_id'])
        if fin is not None and t < fin - EPS:
            fallos.append(f'pisada: plan_done {d["plan_id"]} a los {t:.2f} s, '
                          f'antes de que terminara su última frase ({fin:.2f} s)')
    # [/lp]

    con_frase = [p['meta']['plan_id'] for p in planes
                 if any(a['type'] == 'say' for a in p['actions'])]
    prog = [d['plan_id'] for _, d in nq.progresos if d.get('evento') == 'habla_inicio']
    if prog != con_frase:
        fallos.append(f'habla_inicio {prog}, esperado {con_frase}')
    says = [t for t, tipo, _ in nq.llamadas if tipo == 'say']
    for (tp, d) in nq.progresos:
        if not any(abs(tp - ts) < 0.5 for ts in says):
            fallos.append(f'habla_inicio de {d["plan_id"]} lejos de cualquier frase ({tp:.2f} s)')
    if any(d['asincrono'] for _, tipo, d in nq.llamadas if tipo == 'say'):
        fallos.append('say con asynchronous: true')

    # Las frases llegan con las marcas del TTS delante (p. ej. \rspd=85\).
    veo = next((f for f in frases if sin_marcas(f[2]).startswith('Veo veo')), None)
    cosita = next((f for f in frases if sin_marcas(f[2]).startswith('Una cosita')), None)
    if not veo or not cosita or cosita[0] - veo[1] < 2.0 - EPS:
        fallos.append(f'pausa del coro menor a 2 s: {veo} → {cosita}')

    cabeza = [d for _, tipo, d in nq.llamadas if tipo == 'cabeza']
    if any(d['joints'] != ['HeadYaw', 'HeadPitch'] for d in cabeza):
        fallos.append('look_at sin HeadYaw y HeadPitch')
    poses = {tuple(round(x, 3) for x in d['pos']) for d in cabeza}
    for nombre, pose in (('clase', cal['clase']), ('taza', cal['objetos']['taza']['mirar']),
                         ('pelota', cal['objetos']['pelota']['mirar'])):
        if (round(pose['yaw'], 3), round(pose['pitch'], 3)) not in poses:
            fallos.append(f'look_at no miró la pose de {nombre}: {poses}')

    brazos = [d['effector'] for _, tipo, d in nq.llamadas if tipo == 'point_at']
    if brazos != ['LArm', 'RArm']:
        fallos.append(f'point_at con {brazos}; esperado LArm (taza, y > 0) y RArm (pelota)')

    for _, tipo, d in nq.llamadas:
        fuera_de_stand = tipo == 'respiracion' and d['activa'] and d['postura'] != 'stand'
        if tipo == 'respiracion' and (d['grupo'] != 'Body' or fuera_de_stand):
            fallos.append(f'respiración fuera de Stand o con otro grupo: {d}')
    if not any(d['activa'] for _, tipo, d in nq.llamadas if tipo == 'respiracion'):
        fallos.append('nunca se encendió la respiración')

    gestos = {d['nombre'] for _, tipo, d in nq.llamadas if tipo == 'animacion'}
    esperados = {rcfg.animaciones[n].behavior for n in ('coro', 'anuncio', 'acierto')}
    if gestos != esperados:
        fallos.append(f'gestos {gestos}, esperado {esperados}')

    segmentos = [d for _, tipo, d in nq.llamadas
                 if tipo == 'leds' and d['nombre'] in rcfg.ojos.segmentos]
    if len({d['nombre'] for d in segmentos}) < 2:
        fallos.append('los ojos no giraron (eyes_spin sin segmentos)')
    leds = [d for _, tipo, d in nq.llamadas if tipo == 'leds' and d['nombre'] == 'FaceLeds']
    if (0, 255, 0) not in [d['rgb'] for d in leds]:
        fallos.append('sin LEDs verdes en el acierto')
    return fallos


def correr(escenario: str, fin_de_habla: str, say_bloquea: bool, cfg_dir: Path, rcfg) -> list:
    planes, cal = planes_de_una_ronda(cfg_dir)
    nq = NaoqiFalso(say_bloquea)
    ex = MultiThreadedExecutor(num_threads=6)
    ex.add_node(nq)
    hilo = threading.Thread(target=ex.spin, daemon=True)
    hilo.start()
    proc = subprocess.Popen(['ros2', 'run', 'veoveo', 'behavior_renderer', '--ros-args',
                             '-p', f'fin_de_habla:={fin_de_habla}', '-p', f'config_dir:={cfg_dir}'],
                            stdout=subprocess.DEVNULL if not os.environ.get('VERBOSE') else None,
                            stderr=subprocess.STDOUT, start_new_session=True)
    try:
        fin = time.monotonic() + 20
        while nq.pub_plan.get_subscription_count() == 0:
            if time.monotonic() > fin or proc.poll() is not None:
                return ['el behavior_renderer no se suscribió a /veoveo/plan '
                        f'(código {proc.poll()})']
            time.sleep(0.1)
        time.sleep(0.5)                       # que el renderer también descubra /nao
        nq.t0 = time.monotonic()
        for p in planes:                      # todos de una vez: la cola los ordena
            nq.pub_plan.publish(String(data=json.dumps(p, ensure_ascii=False)))
        fin = time.monotonic() + PLAZO_S
        while len(nq.dones) < len(planes) and time.monotonic() < fin:
            time.sleep(0.1)
        time.sleep(0.3)
        dur = nq.ahora()
        fallos = verificar(nq, planes, cal, rcfg)
        print(f'   {len(nq.dones)}/{len(planes)} planes, {len(nq.frases)} frases, {dur:.1f} s')
        return fallos
    finally:
        os.killpg(proc.pid, signal.SIGINT)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
        ex.shutdown()
        nq.destroy_node()


def lanzar_renderer(cfg_dir: Path, fin_de_habla: str = 'bloqueante'):
    return subprocess.Popen(['ros2', 'run', 'veoveo', 'behavior_renderer', '--ros-args',
                             '-p', f'fin_de_habla:={fin_de_habla}', '-p', f'config_dir:={cfg_dir}'],
                            stdout=subprocess.DEVNULL if not os.environ.get('VERBOSE') else None,
                            stderr=subprocess.STDOUT, start_new_session=True)


def parar(proc):
    os.killpg(proc.pid, signal.SIGINT)
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)


# [lp:cierre-salud-naoqi]
def salud_naoqi(cfg_dir: Path) -> list:
    """NAOqi responde → devuelve 0 → se cuelga → vuelve → el driver queda mudo → vuelve.
    Con la salud revisada cada 0,5 s (una copia de la configuración), /veoveo/robot debe
    seguir cada cambio."""
    tmp = Path(tempfile.mkdtemp(prefix='cierre3-salud-'))
    shutil.copytree(cfg_dir, tmp, dirs_exist_ok=True)
    rpath = tmp / 'renderer.yaml'
    r = yaml.safe_load(rpath.read_text())
    r['salud'].update(periodo_s=0.5, confirmar=2, sonda_naoqi=True, sonda_timeout_s=1.5,
                      joint_states_max_s=1.5)
    rpath.write_text(yaml.safe_dump(r, allow_unicode=True))
    nq = NaoqiFalso(say_bloquea=True)
    ex = MultiThreadedExecutor(num_threads=6)
    ex.add_node(nq)
    threading.Thread(target=ex.spin, daemon=True).start()
    proc = lanzar_renderer(tmp)

    def esperar(ok, falta, plazo=15.0):
        fin = time.monotonic() + plazo
        while time.monotonic() < fin:
            with nq.lock:
                ultimo = nq.robot[-1][1] if nq.robot else None
            if ultimo and ultimo['ok'] is ok and ultimo['faltan'] == falta:
                return ultimo
            time.sleep(0.1)
        return None

    fallos = []
    try:
        js = ['/nao/joint_states']
        pasos = [('vivo', False, True, [], 'arranque con NAOqi vivo'),
                 ('cero', False, False, ['NAOqi'], 'NAOqi caído (get_volume devuelve 0)'),
                 ('vivo', False, True, [], 'NAOqi vuelve'),
                 ('colgado', False, False, ['NAOqi'], 'NAOqi colgado (get_volume sin respuesta)'),
                 ('vivo', False, True, [], 'NAOqi vuelve después de colgarse'),
                 ('vivo', True, False, js, 'driver mudo (joint_states no llega)'),
                 ('vivo', False, True, [], 'driver relanzado: joint_states vuelve')]
        for estado, mudo, ok, falta, nombre in pasos:
            nq.naoqi, nq.driver_mudo = estado, mudo
            # Colgado: cada llamada tarda 3 s en soltar (más que el plazo de la sonda).
            res = esperar(ok, falta, plazo=25.0)
            if res is None:
                with nq.lock:
                    ultimo = nq.robot[-1][1] if nq.robot else None
                fallos.append(f'{nombre}: /veoveo/robot no llegó a ok={ok} '
                              f'(último: {ultimo})')
                break
            print(f'   {nombre}: ok={res["ok"]} faltan={res["faltan"]}')
        return fallos
    finally:
        parar(proc)
        ex.shutdown()
        nq.destroy_node()
        shutil.rmtree(tmp, ignore_errors=True)
# [/lp]


def main() -> int:
    cfg_dir = Path(get_package_share_directory('veoveo')) / 'config'
    rcfg = cargar_config(cfg_dir / 'renderer.yaml')
    rclpy.init()
    escenarios = [
        ('bloqueante, say bloquea', 'bloqueante', True, False),
        ('duracion, say encola', 'duracion', False, False),
        ('control: bloqueante, say encola', 'bloqueante', False, True),
    ]
    resultado = 0
    try:
        print('== salud_naoqi', flush=True)
        fallos = salud_naoqi(cfg_dir)
        for f in fallos:
            print(f'   FALLA: {f}')
        if fallos:
            resultado = 1
        else:
            print('   OK')
        for nombre, fin, bloquea, espera_pisadas in escenarios:
            print(f'== {nombre}', flush=True)
            fallos = correr(nombre, fin, bloquea, cfg_dir, rcfg)
            pisadas = [f for f in fallos if f.startswith('pisada')]
            if espera_pisadas:
                # Las demás fallas del control (pausa del coro corta, etc.) son
                # consecuencia de las mismas pisadas: solo se informan.
                if not pisadas:
                    print('   FALLA: el control no detectó frases pisadas')
                    resultado = 1
                else:
                    print(f'   OK: el control detecta {len(pisadas)} pisadas '
                          f'(y {len(fallos) - len(pisadas)} fallas más), por ejemplo:\n'
                          f'      {pisadas[0]}')
            elif fallos:
                for f in fallos:
                    print(f'   FALLA: {f}')
                resultado = 1
            else:
                print('   OK')
    finally:
        rclpy.shutdown()
    print('CIERRE FASE 3: ' + ('OK' if resultado == 0 else 'FALLA'))
    return resultado


if __name__ == '__main__':
    sys.exit(main())
