#!/usr/bin/env python3
"""Prueba de cierre de la fase 4: una sesión completa sin robot, sin intervención.

Corre dentro del contenedor aislado (`make cierre-fase4`), con el paquete ya
compilado. Lanza `juego_sin_robot.launch.py` (game_manager + vision_node mock +
fake_renderer inmediato) con la config instalada (session.yaml real: 30 s sin
unmute, 3,5 min por ronda), juega la práctica y las 8 rondas mandando intentos
a /veoveo/asr y avisos de unmute a /veoveo/mic_event, guarda /veoveo/events en
JSONL y verifica los eventos esperados.

Guion (ronda: condición → caso):
    0: P → acierto en la pista 1 (práctica)
    1: V → acierto en la pista 1
    2: F → acierto en la pista 3 (6 fallos antes)
    3: F → 9 fallos
    4: V → rendición
    5: F → 30 s sin unmute (timeout) y luego acierto
    6: V → saltar ronda
    7: V → veto de la pista 1, fallo y corrección de veredicto a acierto
    8: F → pausa y reanudación, corrección de transcripción que no cambia el
          veredicto, 3 fallos y acierto en la pista 2

Sale con código 0 si todas las verificaciones pasan.
"""

import argparse
import datetime
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path

import rclpy
from ament_index_python.packages import get_package_share_directory
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import String

from veoveo.core.catalog import load_catalog

QOS_STATE = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                       durability=DurabilityPolicy.TRANSIENT_LOCAL)
FALLO = 'no sé qué es'          # el juez no lo reconoce y el LLM mock devuelve null
COMUNES = ('ts', 'sesion', 'ronda', 'condicion', 'estado', 'tipo')


class Harness(Node):

    def __init__(self, out: Path, catalog):
        super().__init__('cierre_fase4')
        self.catalog = catalog
        self.events = []
        self.state = {}
        self.turns = []
        out.parent.mkdir(parents=True, exist_ok=True)
        self.out = open(out, 'w', encoding='utf-8')
        self.create_subscription(String, '/veoveo/events', self._on_event, 100)
        self.create_subscription(String, '/veoveo/state', self._on_state, QOS_STATE)
        self.create_subscription(String, '/veoveo/turn', self._on_turn, 10)
        self.pub_asr = self.create_publisher(String, '/veoveo/asr', 10)
        self.pub_mic = self.create_publisher(String, '/veoveo/mic_event', 10)
        self.pub_ctrl = self.create_publisher(String, '/veoveo/control', 10)
        self._turnos_usados = 0
        self.al_retirar = None      # gancho opcional: se llama con la ronda tras cada retiro

    # --- suscripciones
    def _on_event(self, msg):
        self.out.write(msg.data + '\n')
        self.out.flush()
        self.events.append(json.loads(msg.data))

    def _on_state(self, msg):
        self.state = json.loads(msg.data)

    def _on_turn(self, msg):
        d = json.loads(msg.data)
        if not d.get('cerrar'):
            self.turns.append(d)

    # --- espera
    def spin_until(self, pred, timeout: float, que: str):
        fin = time.monotonic() + timeout
        while time.monotonic() < fin:
            rclpy.spin_once(self, timeout_sec=0.05)
            if pred():
                return
        raise AssertionError(f'timeout ({timeout} s) esperando {que}; estado={self.state}')

    def spin_for(self, s: float):
        fin = time.monotonic() + s
        while time.monotonic() < fin:
            rclpy.spin_once(self, timeout_sec=0.05)

    def turno(self, timeout: float = 15.0) -> dict:
        n = self._turnos_usados
        self.spin_until(lambda: len(self.turns) > n, timeout, f'el turno #{n + 1}')
        self._turnos_usados = len(self.turns)
        return self.turns[-1]

    def estado(self, estado: str, timeout: float = 15.0):
        self.spin_until(lambda: self.state.get('estado') == estado, timeout, f'estado {estado}')

    def evento(self, pred, timeout: float, que: str) -> dict:
        found = []

        def ok():
            found[:] = [e for e in self.events if pred(e)]
            return bool(found)
        self.spin_until(ok, timeout, que)
        return found[-1]

    # --- acciones
    def _pub(self, pub, data):
        pub.publish(String(data=json.dumps(data, ensure_ascii=False)))

    def intentar(self, turno: dict, texto: str):
        t = time.time()
        self._pub(self.pub_mic, {'turn_id': turno['turn_id'], 'evento': 'unmute'})
        self.spin_for(0.05)
        self._pub(self.pub_asr, {'turn_id': turno['turn_id'], 'seat': turno['seat'], 'text': texto,
                                 't_unmute': t, 't_mute': t + 1.0, 'stt_ms': 120})

    def control(self, cmd: str, **args):
        self._pub(self.pub_ctrl, {'cmd': cmd, 'args': {'quien': 'cierre_fase4', **args}})

    def respuesta(self) -> str:
        return f'creo que es {self.catalog.get(self.state["objeto"]).nombre}'

    def fallar_y_seguir(self, n: int):
        for _ in range(n):
            self.intentar(self.turno(), FALLO)

    def retirar(self):
        self.estado('retiro')
        ronda = self.state.get('ronda')
        self.control('retirado')
        if self.al_retirar:
            self.al_retirar(ronda)


# [lp:guion]
def jugar(h: Harness):
    # 0 · práctica: acierto en la pista 1
    t = h.turno(timeout=30)
    h.intentar(t, h.respuesta()); h.retirar()
    # 1 · acierto en la pista 1
    t = h.turno()
    h.intentar(t, h.respuesta()); h.retirar()
    # 2 · acierto en la pista 3
    h.fallar_y_seguir(6)
    t = h.turno()
    h.intentar(t, h.respuesta()); h.retirar()
    # 3 · 9 fallos
    h.fallar_y_seguir(9)
    h.retirar()
    # 4 · rendición
    t = h.turno()
    h.intentar(t, '¡Nos rendimos!'); h.retirar()
    # 5 · 30 s sin unmute y luego acierto
    h.turno()
    print('   ronda 5: esperando el timeout de 30 s sin unmute...', flush=True)
    t = h.turno(timeout=40)
    h.intentar(t, h.respuesta()); h.retirar()
    # 6 · saltar ronda
    h.turno()
    h.control('skip'); h.retirar()
    # 7 · veto de pista, fallo y corrección de veredicto
    t = h.turno()
    h.control('veto_clue', k=1)
    h.intentar(t, 'la tapa')
    h.evento(lambda e: e['tipo'] == 'veredicto' and e['ronda'] == 7 and e['metodo'] != 'operador',
             10, 'el veredicto de la ronda 7')
    h.control('fix_verdict', resultado='acierto')
    h.retirar()
    # 8 · pausa, 3 fallos y acierto en la pista 2
    t = h.turno()
    h.control('pause')
    h.spin_for(1.0)
    h.control('resume')
    h.intentar(t, FALLO)
    h.evento(lambda e: e['tipo'] == 'veredicto' and e['ronda'] == 8, 10, 'el veredicto de la ronda 8')
    h.control('fix_transcript', texto='no sé, ¿un trapo?')    # sigue siendo fallo
    h.fallar_y_seguir(2)
    t = h.turno()
    h.intentar(t, h.respuesta()); h.retirar()
    h.evento(lambda e: e['tipo'] == 'fin_sesion', 15, 'fin_sesion')
# [/lp]


def verificar(events: list, session_condiciones: list, sin_registro: list) -> list:
    """Devuelve la lista de fallos (vacía si todo está bien)."""
    fallos = []

    def check(cond, msg):
        if not cond:
            fallos.append(msg)

    por_ronda = defaultdict(list)
    for e in events:
        por_ronda[e.get('ronda')].append(e)
        faltan = [c for c in COMUNES if c not in e]
        check(not faltan, f'evento sin campos comunes {faltan}: {e}')
        try:
            ts = datetime.datetime.fromisoformat(e['ts'])
            check(e['ts'].endswith('-05:00') and ts.utcoffset() == datetime.timedelta(hours=-5),
                  f'ts sin hora de Bogotá (-05:00): {e["ts"]}')
        except (KeyError, ValueError):
            fallos.append(f'ts no ISO: {e.get("ts")}')

    def de(r, tipo, **campos):
        return [e for e in por_ronda[r] if e['tipo'] == tipo
                and all(e.get(k) == v for k, v in campos.items())]

    # Condiciones: práctica + el orden de session.yaml.
    esperadas = ['P'] + list(session_condiciones)
    for r, cond in enumerate(esperadas):
        evs = por_ronda[r]
        check(evs and all(e['condicion'] == cond for e in evs), f'ronda {r}: condición != {cond}')
        check(len(de(r, 'barrido_zona')) == 3, f'ronda {r}: barrido_zona != 3')
        check(len(de(r, 'eleccion')) == 1, f'ronda {r}: eleccion != 1')

    # Revelar: (motivo, acierto, pistas, intentos)
    esperado = {0: ('acierto', True, 1, 1), 1: ('acierto', True, 1, 1),
                2: ('acierto', True, 3, 7), 3: ('9_fallos', False, 3, 9),
                4: ('rendicion', False, 1, 1), 5: ('acierto', True, 1, 2),
                7: ('acierto', True, 1, 1), 8: ('acierto', True, 2, 4)}
    for r, exp in esperado.items():
        rev = de(r, 'revelar')
        got = (rev[0]['motivo'], rev[0]['acierto'], rev[0]['pistas'], rev[0]['intentos']) if len(rev) == 1 else rev
        check(got == exp, f'ronda {r}: revelar {got} != {exp}')

    check([e['k'] for e in de(2, 'pista_dicha')] == [1, 2, 3], 'ronda 2: pistas dichas != 1,2,3')
    check(len(de(3, 'veredicto', resultado='fallo')) == 9, 'ronda 3: no hay 9 fallos')
    check(len(de(4, 'veredicto', resultado='rendicion', metodo='comando')) == 1, 'ronda 4: sin rendición por comando')
    check(len(de(5, 'veredicto', resultado='fallo', metodo='timeout')) == 1, 'ronda 5: sin veredicto timeout')
    check(len(de(5, 'intento', sin_unmute=True)) == 1, 'ronda 5: sin intento sin_unmute')
    check(len(de(6, 'ronda_saltada')) == 1 and not de(6, 'revelar'), 'ronda 6: no quedó como saltada')
    check(len(de(6, 'control', cmd='skip')) == 1, 'ronda 6: falta control skip')
    check(len(de(7, 'pista_vetada', k=1)) == 1, 'ronda 7: falta pista_vetada')
    check(len(de(7, 'veredicto', resultado='acierto', metodo='operador')) == 1, 'ronda 7: falta corrección del operador')
    corr = de(8, 'transcripcion_corregida')
    check(len(corr) == 1 and corr[0]['despues'] == 'no sé, ¿un trapo?',
          'ronda 8: falta transcripcion_corregida')
    check(len(de(8, 'veredicto', resultado='acierto')) == 1, 'ronda 8: la corrección cambió el veredicto')
    check(len(de(8, 'control', cmd='pause')) == 1 and len(de(8, 'control', cmd='resume')) == 1,
          'ronda 8: faltan pause/resume')
    for r in range(9):
        retiro = de(r, 'control', cmd='retirado')
        check(len(retiro) == 1, f'ronda {r}: control retirado != 1')

    objetos = [de(r, 'eleccion')[0]['objeto'] for r in range(1, 9) if de(r, 'eleccion')]
    check(len(set(objetos)) == 8, f'objetos repetidos entre rondas: {objetos}')
    alertas = [e for e in events if e['tipo'] == 'alerta']
    check(not [a for a in alertas if 'reserva' in a['mensaje']], 'se usó la reserva')
    # calibration.yaml de ejemplo tiene calibrado: false → una alerta al iniciar.
    cal = [a for a in alertas if 'calibrado' in a['mensaje']]
    check(len(cal) == 1 and cal[0]['ronda'] == 0, f'alerta de calibración != 1 al iniciar: {cal}')
    check(len([e for e in events if e['tipo'] == 'fin_sesion']) == 1, 'fin_sesion != 1')

    # Puestos sin registro: el intento no guarda texto.
    for e in events:
        if e['tipo'] == 'intento' and e.get('seat') in sin_registro:
            check(e.get('texto') is None and e.get('sin_registro'), f'puesto {e["seat"]} guardó texto')
    check(any(e['tipo'] == 'intento' and e.get('seat') in sin_registro for e in events),
          'ningún intento de un puesto sin registro (no se probó)')
    return fallos


def correr_sesion(out: Path, seed: int, logs_dir: str, al_retirar=None):
    """Lanza el juego sin robot, juega el guion y devuelve (eventos, fallos, segundos, session).

    `logs_dir` es el directorio del event_logger: debe ser uno nuevo por corrida,
    para no mezclar pruebas con los logs de sesiones reales."""
    cfg = Path(get_package_share_directory('veoveo')) / 'config'
    catalog = load_catalog(cfg / 'catalog.yaml')
    import yaml
    with open(cfg / 'session.yaml', encoding='utf-8') as f:
        session = yaml.safe_load(f)

    if not rclpy.ok():
        rclpy.init()
    h = Harness(out, catalog)
    h.al_retirar = al_retirar
    launch_log = open(out.with_suffix('.launch.log'), 'w')
    proc = subprocess.Popen(
        ['ros2', 'launch', 'veoveo', 'juego_sin_robot.launch.py', 'speed:=0.0',
         f'seed:={seed}', 'autostart:=true', 'autostart_delay_s:=3.0', f'logs_dir:={logs_dir}'],
        stdout=launch_log, stderr=subprocess.STDOUT, start_new_session=True)
    t0 = time.monotonic()
    fallos = []
    try:
        jugar(h)
    except AssertionError as e:
        fallos.append(f'el guion se detuvo: {e}')
    finally:
        h.spin_for(0.5)
        os.killpg(proc.pid, signal.SIGINT)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
        h.out.close()
        h.destroy_node()

    with open(out, encoding='utf-8') as f:     # se verifica lo que quedó en el JSONL
        events = [json.loads(line) for line in f if line.strip()]
    fallos += verificar(events, session.get('condiciones', []), session.get('sin_registro', []))
    return events, fallos, time.monotonic() - t0, session


def resumen(events: list, out) -> str:
    por_ronda = defaultdict(lambda: '-')
    for e in events:
        if e['tipo'] in ('revelar', 'ronda_saltada'):
            por_ronda[e['ronda']] = (f"{e.get('motivo', 'saltada')} pistas={e['pistas']} "
                                     f"intentos={e['intentos']}")
    return '\n'.join([f'Eventos: {len(events)} en {out}'] +
                     [f'  ronda {r}: {por_ronda[r]}' for r in range(9)])


def main() -> int:
    ap = argparse.ArgumentParser(description='Prueba de cierre de la fase 4')
    ap.add_argument('--out', default='logs/cierre-fase4.jsonl')
    ap.add_argument('--seed', type=int, default=4)
    args = ap.parse_args()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    logs_dir = tempfile.mkdtemp(prefix='veoveo-cierre4-')

    events, fallos, dur, _ = correr_sesion(out, args.seed, logs_dir)
    print(f'\n{resumen(events, out)}\n({dur:.1f} s)')
    if fallos:
        print('\nFALLÓ:')
        for f_ in fallos:
            print(f'  - {f_}')
        return 1
    print('\nOK: prueba de cierre de la fase 4 superada.')
    rclpy.shutdown()
    return 0


if __name__ == '__main__':
    sys.exit(main())
