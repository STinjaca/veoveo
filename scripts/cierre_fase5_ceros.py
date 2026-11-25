#!/usr/bin/env python3
"""Prueba del respaldo con micrófono físico (modo ceros): el mic_client real contra el juego.

    make cierre-fase5-ceros

La prueba de cierre de la fase 5 usa la app del micrófono (scripts/cierre_fase5.py);
esta cubre el modo ceros, que queda como respaldo con un micrófono físico.

1. Lanza en el contenedor el juego sin robot con rosbridge (bridge:=true), con una
   sesión de prueba en modo llm (con el proveedor mock): práctica y una ronda.
2. Corre en el Mac el mic_client de verdad: detector de ceros, Whisper (faster-whisper)
   y rosbridge. Solo la fuente de audio es simulada: un micrófono que, silenciado,
   entrega ceros, y que "habla" frases inventadas sintetizadas con `say`.
3. Hace de operador por /veoveo/control y de estudiante: cuando se abre un turno,
   activa el micrófono y dice una frase.

Guion:
  0  práctica: "creo que es la <objeto>" → acierto, transcrito por Whisper
  1  un fallo con otro objeto; luego un estudiante habla y el operador salta la ronda
     mientras graba: el mic_client no debe publicar ni el mute ni el asr de ese turno

Verifica en el JSONL del event_logger los intentos (texto, t_unmute < t_mute,
stt_ms), los veredictos, una latencia por intento y que el turno cerrado no dejó
intento. La latencia de mute a voz con el robot y el micrófono reales queda para el
salón (RNF1).
"""

import argparse
import json
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / 'host' / 'mic_client'))

from mic_client.cliente import MicClient, Rosbridge  # noqa: E402
from mic_client.detector import DetectorCeros  # noqa: E402
from mic_client.fuentes import FuenteSimulada, sintetizar  # noqa: E402
from mic_client.stt import cargar_catalogo, crear, prompt_catalogo  # noqa: E402
from logs_cierre import vaciar  # noqa: E402

CONTENEDOR = 'veoveo-cierre-fase5-ceros'
SESION = 'cierre-fase5-ceros'
DIR_LOGS = RAIZ / 'logs' / SESION
DIR_LOGS_CONT = f'/workspace/veoveo_ws/src/veoveo/logs/{SESION}'
FALLIDOS = ['es el dado', 'la gorra', 'el zapato', 'la esponja']
LARGA = 'eh, espérate, déjame pensar un momento, creo que podría ser el banano o algo así'


def hasta(pred, s, que):
    fin = time.monotonic() + s
    while time.monotonic() < fin:
        v = pred()
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError(f'timeout ({s} s) esperando {que}')


def session_de_prueba() -> str:
    import re
    s = (RAIZ / 'veoveo' / 'config' / 'session.yaml').read_text(encoding='utf-8')
    for clave, valor in [('sesion', SESION), ('n_puestos', '4'), ('rondas', '1'),
                         ('sin_registro', '[]'), ('modo', 'llm'), ('curso', 'CF5')]:
        s, n = re.subn(rf'^{clave}: .*$', f'{clave}: {valor}', s, flags=re.M)
        if n != 1:
            raise AssertionError(f'session.yaml sin {clave}')
    return s


class Arnes:
    """Operador y observador: estado, eventos y lo que publica el mic_client."""

    def __init__(self, transporte: Rosbridge):
        self.t = transporte
        self.state, self.eventos, self.mic, self.asr = {}, [], [], []
        self.ultimo_turno = None
        transporte.suscribir('/veoveo/state', lambda d: setattr(self, 'state', d))
        transporte.suscribir('/veoveo/events', self.eventos.append)
        transporte.suscribir('/veoveo/mic_event', self.mic.append)
        transporte.suscribir('/veoveo/asr', self.asr.append)

    def control(self, cmd, **args):
        self.t.publicar('/veoveo/control', {'cmd': cmd, 'args': {'quien': 'cierre_fase5', **args}})

    def turno(self, s=30):
        hasta(lambda: self.state.get('estado') == 'espera_intento' and self.state.get('turn_id')
              and self.state['turn_id'] != self.ultimo_turno, s, 'un turno nuevo')
        self.ultimo_turno = self.state['turn_id']
        return self.ultimo_turno

    def estado(self, estado, s=30):
        hasta(lambda: self.state.get('estado') == estado, s, f'estado {estado}')

    def evento(self, pred, s, que):
        return hasta(lambda: next((e for e in self.eventos if pred(e)), None), s, que)


# [lp:cierre5-ceros-verificar]
def verificar(eventos, marcas) -> list:
    fallos = []

    def check(ok, msg):
        if not ok:
            fallos.append(msg)

    de = lambda tipo, f=lambda e: True: [e for e in eventos if e['tipo'] == tipo and f(e)]  # noqa: E731
    intentos = de('intento')
    check(len(intentos) == 2, f'se esperaban 2 intentos, hay {len(intentos)}')
    for it in intentos:
        check(it.get('texto'), f'intento sin texto: {it}')
        check(it.get('t_unmute') and it.get('t_mute') and it['t_unmute'] < it['t_mute'],
              f'intento sin t_unmute < t_mute: {it}')
        check(isinstance(it.get('stt_ms'), int) and it['stt_ms'] > 0, f'intento sin stt_ms: {it}')
        lat = de('latencia', lambda e: e.get('turn_id') == it['turn_id'])
        check(len(lat) == 1 and lat[0].get('ms_mute_a_respuesta') is not None,
              f'latencia del turno {it["turn_id"]}: {lat}')
    ver0 = de('veredicto', lambda e: e['ronda'] == 0)
    check(ver0 and ver0[0]['resultado'] == 'acierto',
          f'la práctica no se acertó por voz: {ver0} (intentos: {[i.get("texto") for i in intentos]})')
    ver1 = de('veredicto', lambda e: e['ronda'] == 1)
    check(ver1 and ver1[0]['resultado'] == 'fallo', f'el fallo de la ronda 1 no quedó: {ver1}')
    check(not de('intento', lambda e: e['turn_id'] == marcas['cerrado']),
          'el turno cerrado dejó un intento')
    check(len(de('ronda_saltada', lambda e: e['ronda'] == 1)) == 1, 'falta ronda_saltada')
    check(len(de('fin_sesion')) == 1, 'falta fin_sesion')
    return fallos
# [/lp]


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument('--port', type=int, default=9098)
    p.add_argument('--compose', default='docker compose -f docker/compose.yaml -p veoveo')
    p.add_argument('--backend', default='faster')
    p.add_argument('--modelo', default='base')
    p.add_argument('--seed', type=int, default=5)
    a = p.parse_args(argv)

    vaciar(DIR_LOGS)          # sin borrar archivos: ver scripts/logs_cierre.py
    (DIR_LOGS / 'session.yaml').write_text(session_de_prueba(), encoding='utf-8')
    subprocess.run(['docker', 'rm', '-f', CONTENEDOR], capture_output=True)
    lanzar = ('source /opt/ros/jazzy/setup.bash && source install/setup.bash && '
              'ros2 launch veoveo juego_sin_robot.launch.py bridge:=true speed:=0.0 '
              f'seed:={a.seed} logs_dir:={DIR_LOGS_CONT} session_file:={DIR_LOGS_CONT}/session.yaml')
    log = open(DIR_LOGS / 'launch.log', 'w')
    juego = subprocess.Popen(
        f'{a.compose} run --rm --name {CONTENEDOR} -p {a.port}:9090 ros bash -lc {shlex.quote(lanzar)}',
        shell=True, cwd=RAIZ, stdout=log, stderr=subprocess.STDOUT)

    t0 = time.monotonic()
    fallos, marcas = [], {}
    cliente = None
    try:
        print(f'Cargando Whisper ({a.backend}, {a.modelo}) y sintetizando frases…', flush=True)
        transcriptor = crear(a.backend, a.modelo)
        prompt = prompt_catalogo(cargar_catalogo(RAIZ / 'veoveo' / 'config' / 'catalog.yaml'))
        larga = sintetizar(LARGA)

        url = f'ws://localhost:{a.port}'
        transporte = Rosbridge(url, timeout=120)      # roslibpy reintenta hasta conectar
        arnes = Arnes(transporte)
        fuente = FuenteSimulada()
        cliente = MicClient(transporte, fuente, DetectorCeros(), transcriptor, prompt)
        cliente.iniciar()
        arnes.estado('inicio', 60)
        time.sleep(1.0)                       # el logger ya está suscrito
        arnes.control('start')

        # 0: práctica, acierto por voz.
        arnes.turno(60)
        nombre = arnes.state['objeto'].replace('_', ' ')
        fuente.decir(sintetizar(f'creo que es la {nombre}'))
        arnes.estado('retiro', 30)
        arnes.control('retirado')

        # 1: un fallo y un turno cerrado mientras graba.
        arnes.turno()
        objeto = arnes.state['objeto'].replace('_', ' ')
        fuente.decir(sintetizar(next(f for f in FALLIDOS if objeto not in f)))
        turno = arnes.turno()
        marcas['cerrado'] = turno
        fuente.decir(larga)
        hasta(lambda: any(m == {'turn_id': turno, 'evento': 'unmute'} for m in arnes.mic), 10,
              'el unmute del turno que se va a cerrar')
        time.sleep(0.8)                       # está hablando
        arnes.control('skip')
        arnes.estado('retiro', 15)
        hasta(lambda: not fuente.hablando.is_set(), 15, 'que termine la frase larga')
        time.sleep(2.0)                       # tiempo de sobra para un mute o un asr indebidos
        if any(m.get('turn_id') == turno and m.get('evento') == 'mute' for m in arnes.mic):
            fallos.append('el mic_client publicó el mute de un turno cerrado')
        if any(x.get('turn_id') == turno for x in arnes.asr):
            fallos.append('el mic_client publicó el asr de un turno cerrado')
        arnes.control('retirado')
        arnes.estado('fin_sesion', 15)

        archivo = DIR_LOGS / f'{SESION}.jsonl'
        hasta(lambda: archivo.exists() and '"fin_sesion"' in archivo.read_text(encoding='utf-8'),
              10, 'fin_sesion en el JSONL')
        eventos = [json.loads(x) for x in archivo.read_text(encoding='utf-8').splitlines() if x]
        fallos += verificar(eventos, marcas)
        for it in (e for e in eventos if e['tipo'] == 'intento'):
            lat = next((e for e in eventos if e['tipo'] == 'latencia' and e.get('turn_id') == it['turn_id']), {})
            print(f'  {it["turn_id"]}: "{it["texto"]}" · stt {it["stt_ms"]} ms · '
                  f'mute → respuesta {lat.get("ms_mute_a_respuesta")} ms', flush=True)
    except Exception as e:  # noqa: BLE001
        fallos.append(f'{type(e).__name__}: {e}')
    finally:
        if cliente:
            cliente.detener()
        subprocess.run(['docker', 'stop', '-t', '5', CONTENEDOR], capture_output=True)
        juego.wait(timeout=60)
    s = round(time.monotonic() - t0)
    if fallos:
        print(f'FALLA: prueba del modo ceros ({s} s; log en logs/{SESION}/launch.log)')
        for f in fallos:
            print(f'  - {f}')
        return 1
    print(f'OK: prueba del modo ceros superada ({s} s).')
    return 0


if __name__ == '__main__':
    import os
    código = main()
    sys.stdout.flush()
    os._exit(código)          # roslibpy deja el reactor de twisted vivo
