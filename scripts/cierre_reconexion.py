#!/usr/bin/env python3
"""Prueba de cierre de la resiliencia, sin robot ni red: `make cierre-reconexion`.

Lanza el juego completo (`juego_sin_robot.launch.py`: game_manager, vision_node,
fake_renderer y event_logger) y verifica dos cosas:

1. Robot que se cae y vuelve. Con un turno abierto, publica en `/veoveo/robot` lo que
   publicaría el behavior_renderer si NAOqi dejara de responder. El juego se pausa
   solo (sin que nadie toque la consola) y, cuando NAOqi vuelve y se mantiene
   `robot.reanudar_tras_s`, se reanuda solo: el robot dice la frase de regreso y
   repite la última. El registro lleva la pausa y la reanudación con `quien: sistema`.
2. LLM sin red. Con `provider: openai` apuntando a un puerto cerrado, el disyuntor se
   abre en el preflight y, desde ahí, el juez decide con el respaldo sin esperar
   `juez.llm_timeout_s`: el veredicto llega en mucho menos que el plazo.
"""

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import rclpy
import yaml
from ament_index_python.packages import get_package_share_directory
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import String

QOS = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                 durability=DurabilityPolicy.TRANSIENT_LOCAL)
CAIDO = {'ok': False, 'faltan': ['NAOqi'], 'detalle': 'NAOqi no responde (prueba)'}
BIEN = {'ok': True, 'faltan': [], 'detalle': ''}


class Juego(Node):
    def __init__(self):
        super().__init__('cierre_reconexion')
        self.st, self.turnos, self.events = {}, [], []
        self.create_subscription(String, '/veoveo/state',
                                 lambda m: self.st.update(json.loads(m.data)), QOS)
        self.create_subscription(String, '/veoveo/turn',
                                 lambda m: self.turnos.append(json.loads(m.data)), 10)
        self.create_subscription(String, '/veoveo/events',
                                 lambda m: self.events.append(json.loads(m.data)), 100)
        self.pub_ctl = self.create_publisher(String, '/veoveo/control', 10)
        self.pub_robot = self.create_publisher(String, '/veoveo/robot', QOS)
        self.pub_mic = self.create_publisher(String, '/veoveo/mic_event', 10)
        self.pub_asr = self.create_publisher(String, '/veoveo/asr', 10)

    def pub(self, pub, d):
        pub.publish(String(data=json.dumps(d, ensure_ascii=False)))

    def esperar(self, cond, s, que):
        fin = time.monotonic() + s
        while time.monotonic() < fin:
            rclpy.spin_once(self, timeout_sec=0.05)
            if cond():
                return
        raise AssertionError(f'no pasó en {s} s: {que} (estado {self.st.get("estado")}, '
                             f'pausado {self.st.get("pausado")})')

    def turno_abierto(self, s=60):
        n = len(self.turnos)
        self.esperar(lambda: len(self.turnos) > n, s, 'un turno abierto')
        return self.turnos[-1]

    def intentar(self, turno, texto):
        t = time.time()
        self.pub(self.pub_mic, {'turn_id': turno['turn_id'], 'evento': 'unmute'})
        self.esperar(lambda: True, 0.1, '')
        self.pub(self.pub_mic, {'turn_id': turno['turn_id'], 'evento': 'mute'})
        self.pub(self.pub_asr, {'turn_id': turno['turn_id'], 'seat': turno['seat'],
                                'text': texto, 't_unmute': t, 't_mute': t + 1.0,
                                'stt_ms': 100})


def lanzar(logs: Path, config_dir: str = ''):
    args = ['ros2', 'launch', 'veoveo', 'juego_sin_robot.launch.py', 'speed:=0.0', 'seed:=3',
            f'logs_dir:={logs}']
    if config_dir:
        args.append(f'config_dir:={config_dir}')
    return subprocess.Popen(args, stdout=None if os.environ.get('VERBOSE') else subprocess.DEVNULL,
                            stderr=subprocess.STDOUT, start_new_session=True)


def parar(proc):
    os.killpg(proc.pid, signal.SIGINT)
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)


def controles(events):
    return [(e['cmd'], e.get('quien'), e.get('motivo')) for e in events
            if e['tipo'] == 'control']


# [lp:cierre-reconexion]
def robot_se_cae_y_vuelve(cfg) -> list:
    logs = Path(tempfile.mkdtemp(prefix='cierre-reconexion-'))
    proc = lanzar(logs)
    j = Juego()
    fallos = []
    try:
        j.esperar(lambda: j.st.get('estado') == 'inicio', 40, 'el juego en Inicio')
        j.pub(j.pub_robot, BIEN)
        j.pub(j.pub_ctl, {'cmd': 'start', 'args': {'quien': 'operador'}})
        j.turno_abierto()
        print('   turno abierto; NAOqi deja de responder', flush=True)
        j.pub(j.pub_robot, CAIDO)
        j.esperar(lambda: j.st.get('pausado') and j.st.get('pausa_sistema') == 'robot', 10,
                  'la pausa sola')
        j.esperar(lambda: True, 3, '')                # unos segundos sin robot
        if not j.st.get('pausado'):
            fallos.append('se reanudó con el robot caído')
        t0 = time.monotonic()
        j.pub(j.pub_robot, BIEN)
        j.esperar(lambda: not j.st.get('pausado'), 15, 'la reanudación sola')
        dt = time.monotonic() - t0
        print(f'   NAOqi volvió; el juego siguió solo a los {dt:.1f} s', flush=True)
        if dt < cfg['reanudar_tras_s'] - 0.2:
            fallos.append(f'reanudó a los {dt:.1f} s, antes de {cfg["reanudar_tras_s"]} s estable')
        j.esperar(lambda: any(e['tipo'] == 'reaccion' and e.get('momento') == 'regreso'
                              for e in j.events), 5, 'la frase de regreso')
        j.turno_abierto(30)                           # el juego sigue: vuelve a dar turno
        ctl = controles(j.events)
        for esperado in (('pause', 'sistema', 'robot'), ('resume', 'sistema', 'robot_volvio')):
            if esperado not in ctl:
                fallos.append(f'falta el evento control {esperado}')
        if any(q == 'operador' for c, q, _ in ctl if c in ('pause', 'resume')):
            fallos.append('el operador no debía intervenir')
    except AssertionError as e:
        fallos.append(str(e))
    finally:
        parar(proc)
        j.destroy_node()
        shutil.rmtree(logs, ignore_errors=True)
    return fallos


def llm_sin_red(share: Path) -> list:
    tmp = Path(tempfile.mkdtemp(prefix='cierre-disyuntor-'))
    shutil.copytree(share, tmp / 'config')
    ses_path = tmp / 'config' / 'session.yaml'
    ses = yaml.safe_load(ses_path.read_text())
    plazo = float(ses['juez']['llm_timeout_s'])
    ses['modelos'].update(provider='openai', base_url='http://127.0.0.1:9/v1',
                          vision='m', pista1='m', pista2='m', juez='m',
                          disyuntor={'fallas': 3, 'reintentar_s': 30})
    ses['modelos'].pop('respaldo', None)
    ses_path.write_text(yaml.safe_dump(ses, allow_unicode=True))
    logs = tmp / 'logs'
    logs.mkdir()
    proc = lanzar(logs, str(tmp / 'config'))
    j = Juego()
    fallos = []
    try:
        j.esperar(lambda: j.st.get('estado') == 'inicio', 40, 'el juego en Inicio')
        j.pub(j.pub_robot, BIEN)
        j.pub(j.pub_ctl, {'cmd': 'start', 'args': {'quien': 'operador'}})
        j.esperar(lambda: (j.st.get('llm') or {}).get('abierto'), 30, 'el disyuntor abierto')
        print('   preflight sin red: disyuntor abierto', flush=True)
        turno = j.turno_abierto(90)
        n = len(j.events)
        j.intentar(turno, 'una cosa que no conozco')   # sin candidato local: iría al LLM
        j.esperar(lambda: any(e['tipo'] == 'veredicto' for e in j.events[n:]), 15,
                  'el veredicto')
        v = next(e for e in j.events[n:] if e['tipo'] == 'veredicto')
        ms = round(v.get('ms_juez') or 0)
        print(f"   veredicto {v['resultado']} por {v.get('metodo')} en {ms} ms "
              f'(plazo del LLM: {plazo:g} s)', flush=True)
        if v.get('ms_juez') is None or v['ms_juez'] > plazo * 1000 / 4:
            fallos.append(f'el juez esperó {v.get("ms_juez")} ms con el disyuntor abierto')
        if not any(e['tipo'] == 'alerta' and 'El LLM no responde' in e.get('mensaje', '')
                   for e in j.events):
            fallos.append('falta la alerta de disyuntor abierto')
    except AssertionError as e:
        fallos.append(str(e))
    finally:
        parar(proc)
        j.destroy_node()
        shutil.rmtree(tmp, ignore_errors=True)
    return fallos
# [/lp]


def main() -> int:
    share = Path(get_package_share_directory('veoveo')) / 'config'
    robot = (yaml.safe_load((share / 'session.yaml').read_text()).get('robot') or {})
    cfg = {'reanudar_tras_s': float(robot.get('reanudar_tras_s', 3))}
    rclpy.init()
    resultado = 0
    try:
        for nombre, f in (('robot se cae y vuelve', lambda: robot_se_cae_y_vuelve(cfg)),
                          ('LLM sin red: disyuntor', lambda: llm_sin_red(share))):
            print(f'== {nombre}', flush=True)
            fallos = f()
            for x in fallos:
                print(f'   FALLA: {x}')
            print('   OK' if not fallos else '', end='\n' if not fallos else '')
            resultado |= bool(fallos)
    finally:
        rclpy.shutdown()
    print('CIERRE RECONEXIÓN: ' + ('OK' if resultado == 0 else 'FALLA'))
    return resultado


if __name__ == '__main__':
    sys.exit(main())
