#!/usr/bin/env python3
"""Prueba de cierre de la fase 5 (5b), sin robot: la app del micrófono contra el juego.

    make cierre-fase5

1. Lanza en el contenedor el juego sin robot con rosbridge (bridge:=true), con una
   sesión de prueba en modo llm (con el proveedor mock): práctica y una ronda.
2. Corre en el Mac el mic_client de verdad en modo web: Whisper (faster-whisper),
   rosbridge y el servidor HTTPS con un certificado local creado para la prueba.
3. Abre la app del micrófono (mic.html) en Chrome sin ventana, por HTTPS, con
   scripts/navegador_mic.mjs: la página real, con un micrófono falso que reproduce
   frases inventadas sintetizadas con `say`. Un estudiante mantiene presionado el
   botón mientras habla y lo suelta.
4. Hace de operador por /veoveo/control.

Guion:
  0  práctica: el puesto ve "Puesto N: ¡tu turno!", presiona, dice "creo que es la
     <objeto>" y suelta → acierto, transcrito por Whisper
  1  un fallo con otro objeto; luego un estudiante presiona y habla y el operador salta
     la ronda mientras el botón sigue abajo: al soltar, el mic_client no debe publicar
     ni el mute ni el asr de ese turno

Verifica en el JSONL del event_logger los intentos (texto, t_unmute < t_mute,
stt_ms), los veredictos, una latencia por intento y que el turno cerrado no dejó
intento; y en la página, que es un contexto seguro (HTTPS) y lo que muestra en cada
paso. La prueba con un celular real en la red del router queda para el salón.
"""

import argparse
import base64
import io
import json
import shlex
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / 'host' / 'mic_client'))

from mic_client.certificado import crear as crear_certificado  # noqa: E402
from mic_client.cliente import CONSOLA, MicClient, Rosbridge  # noqa: E402
from mic_client.fuentes import TASA, sintetizar  # noqa: E402
from mic_client.stt import cargar_catalogo, crear, prompt_catalogo  # noqa: E402
from mic_client.web import ServidorMic  # noqa: E402
from logs_cierre import vaciar  # noqa: E402

CONTENEDOR = 'veoveo-cierre-fase5'
SESION = 'cierre-fase5'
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


def wav_b64(audio) -> str:
    """int16 a 16 kHz → WAV en base64, para el micrófono falso de la página."""
    b = io.BytesIO()
    with wave.open(b, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(TASA)
        w.writeframes(audio.astype('<i2').tobytes())
    return base64.b64encode(b.getvalue()).decode()


class Estudiante:
    """Chrome sin ventana con la app del micrófono (scripts/navegador_mic.mjs)."""

    def __init__(self, url: str, log):
        self.p = subprocess.Popen(['node', str(RAIZ / 'scripts' / 'navegador_mic.mjs'),
                                   '--url', url], cwd=RAIZ, text=True, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=log)
        self.titulos = []
        self.recibir()                       # {"listo": true}

    def enviar(self, **orden):
        self.p.stdin.write(json.dumps(orden) + '\n')
        self.p.stdin.flush()

    def recibir(self) -> dict:
        linea = self.p.stdout.readline()
        if not linea:
            raise AssertionError('el navegador se cerró')
        r = json.loads(linea)
        if r.get('ok') is False:
            raise AssertionError(f'navegador: {r.get("error")}')
        if r.get('titulo'):
            self.titulos.append(r['titulo'])
        return r

    def ordenar(self, **orden) -> dict:
        self.enviar(**orden)
        return self.recibir()

    def esperar(self, titulo: str, ms: int = 15000) -> dict:
        return self.ordenar(cmd='esperar', titulo=titulo, ms=ms)

    def cerrar(self):
        try:
            self.enviar(cmd='salir')
            self.p.wait(timeout=10)
        except Exception:  # noqa: BLE001
            self.p.kill()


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


# [lp:cierre5-verificar]
def verificar(eventos, marcas) -> list:
    fallos = []

    def check(ok, msg):
        if not ok:
            fallos.append(msg)

    de = lambda tipo, f=lambda e: True: [e for e in eventos if e['tipo'] == tipo and f(e)]  # noqa: E731
    intentos = de('intento')
    esperados = marcas.get('intentos_practica', 1) + 1
    check(len(intentos) == esperados, f'se esperaban {esperados} intentos, hay {len(intentos)}')
    for it in intentos:
        check(it.get('texto'), f'intento sin texto: {it}')
        check(it.get('t_unmute') and it.get('t_mute') and it['t_unmute'] < it['t_mute'],
              f'intento sin t_unmute < t_mute: {it}')
        check(isinstance(it.get('stt_ms'), int) and it['stt_ms'] > 0, f'intento sin stt_ms: {it}')
        lat = de('latencia', lambda e: e.get('turn_id') == it['turn_id'])
        check(len(lat) == 1 and lat[0].get('ms_mute_a_respuesta') is not None,
              f'latencia del turno {it["turn_id"]}: {lat}')
    ver0 = de('veredicto', lambda e: e['ronda'] == 0)
    check(ver0 and ver0[-1]['resultado'] == 'acierto',
          f'la práctica no se acertó por voz: {ver0} (intentos: {[i.get("texto") for i in intentos]})')
    ver1 = de('veredicto', lambda e: e['ronda'] == 1)
    check(ver1 and ver1[0]['resultado'] == 'fallo', f'el fallo de la ronda 1 no quedó: {ver1}')
    check(not de('intento', lambda e: e['turn_id'] == marcas['cerrado']),
          'el turno cerrado dejó un intento')
    check(len(de('ronda_saltada', lambda e: e['ronda'] == 1)) == 1, 'falta ronda_saltada')
    check(len(de('fin_sesion')) == 1, 'falta fin_sesion')
    # La página: contexto seguro y lo que vio el estudiante en cada paso.
    check(marcas.get('seguro') is True, 'la página no es un contexto seguro (HTTPS)')
    check(any(f'Puesto {marcas.get("seat0")}: tu turno' in t for t in marcas.get('titulos', [])),
          f'la página no mostró el puesto de la práctica: {marcas.get("titulos")}')
    check(any(t.startswith('Te escucho') for t in marcas.get('titulos', [])),
          f'la página no mostró "Te escucho": {marcas.get("titulos")}')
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
    cliente = servidor = estudiante = None
    try:
        print(f'Cargando Whisper ({a.backend}, {a.modelo}) y sintetizando frases…', flush=True)
        transcriptor = crear(a.backend, a.modelo)
        prompt = prompt_catalogo(cargar_catalogo(RAIZ / 'veoveo' / 'config' / 'catalog.yaml'))
        larga = wav_b64(sintetizar(LARGA))
        cert, clave = crear_certificado(DIR_LOGS / 'certs', ['127.0.0.1'], forzar=True,
                                        usar_mkcert=False)

        url = f'ws://localhost:{a.port}'
        transporte = Rosbridge(url, timeout=120)      # roslibpy reintenta hasta conectar
        arnes = Arnes(transporte)
        cliente = MicClient(transporte, None, None, transcriptor, prompt, web=True)
        cliente.iniciar()
        servidor = ServidorMic(cliente, CONSOLA, cert, clave, host='127.0.0.1', puerto=0)
        servidor.iniciar()
        estudiante = Estudiante(f'https://localhost:{servidor.puerto}/mic.html',
                                open(DIR_LOGS / 'navegador.log', 'w'))
        marcas['seguro'] = estudiante.ordenar(cmd='activar')['seguro']
        arnes.estado('inicio', 60)
        estudiante.esperar('Espera tu turno')
        time.sleep(1.0)                       # el logger ya está suscrito
        arnes.control('start')

        # [lp:cierre5-estudiante]
        # 0: práctica, acierto por voz desde la app. Whisper puede entender mal una palabra
        # corta dicha por una voz sintética ("oca" por "olla"): el puesto siguiente repite,
        # hasta 3 veces.
        arnes.turno(60)
        marcas['seat0'] = arnes.state['seat']
        nombre = arnes.state['objeto'].replace('_', ' ')
        marcas['intentos_practica'] = 0
        while marcas['intentos_practica'] < 3:
            estudiante.esperar(f'Puesto {arnes.state["seat"]}')
            estudiante.ordenar(cmd='presionar')
            estudiante.esperar('Te escucho')
            estudiante.ordenar(cmd='decir', wav=wav_b64(sintetizar(f'creo que es la {nombre}')))
            estudiante.ordenar(cmd='soltar')
            marcas['intentos_practica'] += 1
            hasta(lambda: arnes.state.get('estado') in ('revelar', 'retiro')
                  or arnes.state.get('turn_id') != arnes.ultimo_turno, 30, 'el juicio de la práctica')
            if arnes.state.get('estado') in ('revelar', 'retiro'):
                break
            arnes.turno()
        arnes.estado('retiro', 30)
        arnes.control('retirado')
        # [/lp]

        # 1: un fallo y un turno cerrado mientras el botón sigue presionado.
        arnes.turno()
        estudiante.esperar(f'Puesto {arnes.state["seat"]}')
        objeto = arnes.state['objeto'].replace('_', ' ')
        estudiante.ordenar(cmd='presionar')
        estudiante.ordenar(cmd='decir', wav=wav_b64(sintetizar(next(f for f in FALLIDOS
                                                                     if objeto not in f))))
        estudiante.ordenar(cmd='soltar')
        turno = arnes.turno()
        marcas['cerrado'] = turno
        estudiante.esperar(f'Puesto {arnes.state["seat"]}')
        estudiante.ordenar(cmd='presionar')
        estudiante.enviar(cmd='decir', wav=larga)       # no espera: el operador salta mientras habla
        hasta(lambda: any(m == {'turn_id': turno, 'evento': 'unmute'} for m in arnes.mic), 10,
              'el unmute del turno que se va a cerrar')
        time.sleep(0.8)                       # está hablando, con el botón abajo
        arnes.control('skip')
        arnes.estado('retiro', 15)
        estudiante.recibir()                  # terminó la frase larga
        estudiante.ordenar(cmd='soltar')
        time.sleep(2.0)                       # tiempo de sobra para un mute o un asr indebidos
        if any(m.get('turn_id') == turno and m.get('evento') == 'mute' for m in arnes.mic):
            fallos.append('el mic_client publicó el mute de un turno cerrado')
        if any(x.get('turn_id') == turno for x in arnes.asr):
            fallos.append('el mic_client publicó el asr de un turno cerrado')
        arnes.control('retirado')
        arnes.estado('fin_sesion', 15)
        marcas['titulos'] = list(estudiante.titulos)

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
        if estudiante:
            estudiante.cerrar()
        if servidor:
            servidor.detener()
        if cliente:
            cliente.detener()
        subprocess.run(['docker', 'stop', '-t', '5', CONTENEDOR], capture_output=True)
        juego.wait(timeout=60)
    s = round(time.monotonic() - t0)
    if fallos:
        print(f'FALLA: prueba de cierre de la fase 5 ({s} s; log en logs/{SESION}/launch.log)')
        for f in fallos:
            print(f'  - {f}')
        return 1
    print(f'OK: prueba de cierre de la fase 5 superada ({s} s).')
    return 0


if __name__ == '__main__':
    import os
    código = main()
    sys.stdout.flush()
    os._exit(código)          # roslibpy deja el reactor de twisted vivo
