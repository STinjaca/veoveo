"""mic_client: el proceso del Mac que escucha el micrófono y publica los intentos.

    python -m mic_client --ws ws://localhost:9090 --modo ceros --backend auto

Tres hilos:
- roslibpy (rosbridge): recibe /veoveo/turn y, en modo manual, /veoveo/mic_manual.
- audio: lee bloques de la fuente, detecta unmute y mute y guarda lo grabado.
- Whisper: transcribe un intento a la vez y publica /veoveo/asr.

El estado de los turnos vive en `GestorTurnos`, protegido por un lock. El audio nunca
se escribe a disco y el texto transcrito no se imprime salvo con --verbose.
"""

import argparse
import json
import logging
import queue
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

from mic_client.detector import DetectorCeros, DetectorManual
from mic_client.stt import a_float, cargar_catalogo, crear, desde_config, prompt_catalogo
from mic_client.turnos import GestorTurnos, Publicar, Transcribir

log = logging.getLogger('mic_client')
RAIZ = Path(__file__).resolve().parents[3]
CATALOGO = RAIZ / 'veoveo' / 'config' / 'catalog.yaml'
SESION = RAIZ / 'veoveo' / 'config' / 'session.yaml'


class Rosbridge:
    """Transporte por rosbridge con roslibpy: tópicos std_msgs/String con JSON."""

    def __init__(self, url: str, timeout: float = 30.0):
        import roslibpy
        self.roslibpy = roslibpy
        u = urlparse(url)
        self.ros = roslibpy.Ros(host=u.hostname or 'localhost', port=u.port or 9090)
        self.ros.run(timeout=timeout)
        self._temas = {}

    def _tema(self, nombre):
        if nombre not in self._temas:
            self._temas[nombre] = self.roslibpy.Topic(self.ros, nombre, 'std_msgs/msg/String')
        return self._temas[nombre]

    def publicar(self, topic: str, datos: dict):
        t = self._tema(topic)
        if not t.is_advertised:
            t.advertise()
        t.publish(self.roslibpy.Message({'data': json.dumps(datos, ensure_ascii=False)}))

    def suscribir(self, topic: str, cb):
        def recibir(msg):
            try:
                d = json.loads(msg['data'])
            except (KeyError, TypeError, ValueError):
                return
            if isinstance(d, dict):
                cb(d)
        self._tema(topic).subscribe(recibir)

    def cerrar(self):
        self.ros.terminate()


class MicClient:

    def __init__(self, transporte, fuente, detector, transcriptor, prompt: str = '',
                 max_s: float = 15.0, verbose: bool = False):
        self.transporte = transporte
        self.fuente = fuente
        self.detector = detector
        self.transcriptor = transcriptor
        self.prompt = prompt
        self.verbose = verbose
        self.gestor = GestorTurnos(max_s=max_s)
        self.lock = threading.Lock()
        self.trabajos = queue.Queue()
        self.publicados = []          # (topic, datos), para pruebas y diagnóstico
        transporte.suscribir('/veoveo/turn', self._on_turn)
        if isinstance(detector, DetectorManual):
            transporte.suscribir('/veoveo/mic_manual', self._on_manual)
        self._hilos = [threading.Thread(target=self._bucle_audio, daemon=True, name='audio'),
                       threading.Thread(target=self._bucle_whisper, daemon=True, name='whisper')]

    # ------------------------------------------------------------ entrada

    def _on_turn(self, d: dict):
        with self.lock:
            self._aplicar(self.gestor.mensaje_turno(d))
        log.info('turno %s %s', d.get('turn_id'), 'cerrado' if d.get('cerrar') else 'abierto')

    def _on_manual(self, d: dict):
        if d.get('accion') in ('inicio', 'fin'):
            with self.lock:
                turno = self.gestor.turno
                if turno and d.get('turn_id') in (None, turno.turn_id):
                    self.detector.pulsar(d['accion'])

    # [lp:bucle-audio]
    def _bucle_audio(self):
        for audio, t in self.fuente.bloques():
            with self.lock:
                cambio = self.detector.bloque(audio)
                if cambio == 'unmute':
                    efectos = self.gestor.unmute(t)
                    efectos += self.gestor.bloque(audio, t)
                elif cambio == 'mute':
                    efectos = self.gestor.mute(t)
                else:
                    efectos = self.gestor.bloque(audio, t)
                self._aplicar(efectos)
    # [/lp]

    # [lp:bucle-whisper]
    def _bucle_whisper(self):
        while True:
            trabajo = self.trabajos.get()
            if trabajo is None:
                return
            with self.lock:
                if trabajo.turn_id in self.gestor.cerrados:
                    continue                 # se cerró antes de empezar a transcribir
            t0 = time.monotonic()
            try:
                texto = self.transcriptor.transcribir(a_float(trabajo.bloques), self.prompt)
            except Exception as e:           # noqa: BLE001  el turno debe seguir
                log.error('Whisper falló en %s: %s', trabajo.turn_id, e)
                texto = ''
            stt_ms = round((time.monotonic() - t0) * 1000)
            with self.lock:
                self._aplicar(self.gestor.transcripcion_lista(trabajo, texto, stt_ms))
            log.info('asr %s: %d caracteres en %d ms%s', trabajo.turn_id, len(texto), stt_ms,
                     f' ({texto!r})' if self.verbose else '')
    # [/lp]

    # ------------------------------------------------------------ salida

    def _aplicar(self, efectos):
        for e in efectos:
            if isinstance(e, Publicar):
                self.transporte.publicar(e.topic, e.datos)
                self.publicados.append((e.topic, e.datos))
                if e.topic == '/veoveo/mic_event':
                    log.info('%s %s', e.datos['evento'], e.datos['turn_id'])
            elif isinstance(e, Transcribir):
                self.trabajos.put(e)

    def iniciar(self):
        for h in self._hilos:
            h.start()

    def detener(self):
        self.fuente.detener()
        self.trabajos.put(None)


def main(argv=None):
    p = argparse.ArgumentParser(prog='mic_client', description=__doc__.split('\n\n')[0])
    p.add_argument('--ws', default='ws://localhost:9090', help='URL de rosbridge')
    p.add_argument('--modo', choices=('ceros', 'manual'), default='ceros',
                   help='ceros: el micrófono silenciado entrega ceros digitales; '
                        'manual: el operador marca inicio y fin desde la consola')
    p.add_argument('--backend', choices=('auto', 'faster', 'mlx', 'openai'), default=None,
                   help='por defecto, modelos.stt de --sesion; auto: mlx en Apple Silicon, '
                        'faster en lo demás')
    p.add_argument('--modelo', default=None,
                   help='tiny, base, small, medium… (por defecto: small en mlx, base en faster)')
    p.add_argument('--sesion', type=Path, default=SESION,
                   help='session.yaml de donde se lee modelos.stt si no se da --backend')
    p.add_argument('--dispositivo', default=None, help='nombre o índice del micrófono (sounddevice)')
    p.add_argument('--umbral-ceros', type=int, default=0,
                   help='amplitud máxima que cuenta como cero digital')
    p.add_argument('--max-s', type=float, default=15.0, help='duración máxima de un intento')
    p.add_argument('--catalogo', type=Path, default=CATALOGO)
    p.add_argument('--listar', action='store_true', help='lista los micrófonos y sale')
    p.add_argument('--verbose', action='store_true', help='imprime el texto transcrito')
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(name)s: %(message)s',
                        datefmt='%H:%M:%S')
    if a.listar:
        import sounddevice as sd
        print(sd.query_devices())
        return 0

    from mic_client.fuentes import FuenteMicrofono
    dispositivo = int(a.dispositivo) if a.dispositivo and a.dispositivo.isdigit() else a.dispositivo
    fuente = FuenteMicrofono(dispositivo)
    log.info('micrófono: %s (%d Hz)', fuente.nombre, fuente.tasa_disp)
    detector = DetectorCeros(umbral=a.umbral_ceros) if a.modo == 'ceros' else DetectorManual()
    backend, modelo = a.backend, a.modelo
    if backend is None:
        import platform
        import yaml
        sesion = yaml.safe_load(a.sesion.read_text(encoding='utf-8')) or {}
        stt = (sesion.get('modelos') or {}).get('stt')
        backend, modelo_cfg = desde_config(stt, platform.system(), platform.machine())
        modelo = modelo or modelo_cfg
    log.info('cargando Whisper (%s)…', backend)
    transcriptor = crear(backend, modelo)
    log.info('Whisper listo: %s', transcriptor.nombre)
    prompt = prompt_catalogo(cargar_catalogo(a.catalogo))
    transporte = Rosbridge(a.ws)
    log.info('conectado a %s; modo %s', a.ws, a.modo)
    cliente = MicClient(transporte, fuente, detector, transcriptor, prompt, a.max_s, a.verbose)
    cliente.iniciar()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        cliente.detener()
        transporte.cerrar()
    return 0


if __name__ == '__main__':
    sys.exit(main())
