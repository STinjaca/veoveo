"""mic_client: el proceso del Mac que recibe los intentos, los transcribe y los publica.

    python -m mic_client --ws ws://localhost:9090 --modo web       (app en el celular)
    python -m mic_client --ws ws://localhost:9090 --modo ceros     (respaldo: micrófono físico)

Modos:
- web: la app del micrófono (host/console/mic.html) corre en un celular que rota entre
  los estudiantes. El mic_client la sirve por HTTPS y recibe de ella el unmute (al
  presionar), el mute y el audio (al soltar). Ver web.py.
- ceros y manual: respaldo con un micrófono físico conectado al Mac. ceros detecta el
  mute por ceros digitales; en manual el operador marca inicio y fin en la consola.

Hilos:
- roslibpy (rosbridge): recibe /veoveo/turn, /veoveo/state (modo web) y, en modo
  manual, /veoveo/mic_manual.
- audio (ceros y manual): lee bloques de la fuente, detecta unmute y mute y guarda lo grabado.
- HTTPS (web): la página y su API, un hilo por conexión.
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

import numpy as np

from mic_client.detector import DetectorCeros, DetectorManual
from mic_client.stt import a_float, cargar_catalogo, crear, desde_config, prompt_catalogo
from mic_client.turnos import ASR, GestorTurnos, Publicar, Transcribir

log = logging.getLogger('mic_client')
RAIZ = Path(__file__).resolve().parents[3]
CATALOGO = RAIZ / 'veoveo' / 'config' / 'catalog.yaml'
SESION = RAIZ / 'veoveo' / 'config' / 'session.yaml'
CONSOLA = RAIZ / 'host' / 'console'
ESPERANDO_JUICIO = ('espera_intento', 'juicio')     # estados del juego tras soltar el botón
CERTS = Path(__file__).resolve().parents[1] / '.certs'


class Rosbridge:
    """Transporte por rosbridge con roslibpy: tópicos std_msgs/String con JSON."""

    def __init__(self, url: str, timeout: float = 30.0):
        import roslibpy
        self.roslibpy = roslibpy
        u = urlparse(url)
        self.ros = roslibpy.Ros(host=u.hostname or 'localhost', port=u.port or 9090)
        self.ros.run(timeout=timeout)
        self._temas = {}

    @property
    def conectado(self) -> bool:
        return bool(self.ros.is_connected)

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
                 max_s: float = 15.0, verbose: bool = False, web: bool = False):
        """`fuente` y `detector` son None en modo web: el audio llega de la página."""
        self.transporte = transporte
        self.fuente = fuente
        self.detector = detector
        self.transcriptor = transcriptor
        self.prompt = prompt
        self.verbose = verbose
        self.gestor = GestorTurnos(max_s=max_s)
        self.lock = threading.Lock()
        self.cambio = threading.Condition(self.lock)   # avisa a la página (SSE)
        self._version = 0
        self.juego = {}                                # último /veoveo/state (modo web)
        self.ultima = None             # {seat, texto} del último intento transcrito
        self._sin_registro = set()     # turnos cuyo texto no se muestra en la página
        # Modo nombres: turn_id -> nombre de quien tiene el turno, para pasarle el celular.
        # Solo en memoria: nunca va al log del mic_client.
        self._nombres = {}
        self.trabajos = queue.Queue()
        self.publicados = []          # (topic, datos), para pruebas y diagnóstico
        transporte.suscribir('/veoveo/turn', self._on_turn)
        if isinstance(detector, DetectorManual):
            transporte.suscribir('/veoveo/mic_manual', self._on_manual)
        if web:
            transporte.suscribir('/veoveo/state', self._on_state)
        self._hilos = [threading.Thread(target=self._bucle_whisper, daemon=True, name='whisper')]
        if fuente is not None:
            self._hilos.append(threading.Thread(target=self._bucle_audio, daemon=True,
                                                name='audio'))

    # ------------------------------------------------------------ entrada

    def _on_turn(self, d: dict):
        with self.lock:
            if d.get('sin_registro') and d.get('turn_id'):
                self._sin_registro.add(d['turn_id'])
            if d.get('nombre') and d.get('turn_id') and not d.get('cerrar'):
                self._nombres[d['turn_id']] = str(d['nombre'])
                while len(self._nombres) > 3:     # el vigente y los que aún se transcriben
                    self._nombres.pop(next(iter(self._nombres)))
            self._aplicar(self.gestor.mensaje_turno(d))
            self._marcar()
        log.info('turno %s %s', d.get('turn_id'), 'cerrado' if d.get('cerrar') else 'abierto')

    def _on_state(self, d: dict):
        with self.lock:
            cambio = (bool(d.get('pausado')) != bool(self.juego.get('pausado'))
                      or any(d.get(k) != self.juego.get(k) for k in ('estado', 'seat', 'nombre')))
            self.juego = d
            if cambio:
                self._marcar()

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
                motivo = self.gestor.descarte(trabajo)
            if motivo:                       # se cerró antes de empezar a transcribir
                log.warning('asr %s descartado antes de transcribir: %s', trabajo.turn_id, motivo)
                continue
            t0 = time.monotonic()
            try:
                audio = a_float(trabajo.bloques)
                # Sin audio (la página no mandó nada): texto vacío, para no colgar el turno.
                texto = self.transcriptor.transcribir(audio, self.prompt) if len(audio) else ''
            except Exception as e:           # noqa: BLE001  el turno debe seguir
                log.error('Whisper falló en %s: %s', trabajo.turn_id, e or type(e).__name__)
                texto = ''
            stt_ms = round((time.monotonic() - t0) * 1000)
            with self.lock:
                motivo = self.gestor.descarte(trabajo)
                self._aplicar(self.gestor.transcripcion_lista(trabajo, texto, stt_ms))
            if motivo:
                log.warning('asr %s descartado tras transcribir (%d ms): %s', trabajo.turn_id,
                            stt_ms, motivo)
                continue
            log.info('asr %s: %d caracteres en %d ms%s', trabajo.turn_id, len(texto), stt_ms,
                     f' ({texto!r})' if self.verbose else '')
    # [/lp]

    # ------------------------------------------------------- modo web (página)

    def _marcar(self):
        """El estado de la página cambió (con el lock tomado)."""
        self._version += 1
        self.cambio.notify_all()

    # [lp:mic-web-estado]
    def estado_web(self) -> dict:
        """Lo que la página necesita mostrar (con el lock tomado o sin carreras)."""
        tu = self.gestor.turno
        return {'conectado': bool(getattr(self.transporte, 'conectado', True)),
                'pausado': bool(self.juego.get('pausado')),
                # Estado del juego (de /veoveo/state), para que la página sepa si habla el
                # robot; y la última frase transcrita (nunca la de un puesto sin registro).
                'juego': self.juego.get('estado'),
                'ultima': self.ultima,
                'turno': self._turno_web(tu),
                # Modo nombres: quién sigue, apenas el juego lo elige (antes de abrir el turno).
                'siguiente': self._siguiente_web(),
                'grabando': bool(tu and tu.grabando),
                # Pensando: ya habló y el juego todavía espera o juzga su intento.
                'pensando': bool(tu and tu.usado and not tu.grabando
                                 and self.juego.get('estado', 'juicio') in ESPERANDO_JUICIO)}

    def _turno_web(self, tu):
        if not tu:
            return None
        d = {'turn_id': tu.turn_id, 'seat': tu.seat, 'usado': tu.usado}
        if self._nombres.get(tu.turn_id):
            d['nombre'] = self._nombres[tu.turn_id]
        return d

    def _siguiente_web(self):
        j = self.juego
        if j.get('turnos') != 'nombres' or j.get('estado') != 'espera_intento' or not j.get('nombre'):
            return None
        return {'seat': j.get('seat'), 'nombre': j.get('nombre')}
    # [/lp]

    def esperar_cambio(self, version, timeout: float) -> tuple:
        """(versión, estado) apenas cambie desde `version`; (versión, None) si no cambió."""
        with self.cambio:
            if version == self._version:
                self.cambio.wait(timeout)
            if version == self._version:
                return version, None
            return self._version, self.estado_web()

    # [lp:mic-web-presionar]
    def presionar(self, turn_id=None) -> dict:
        """El estudiante presionó el botón: unmute del turno abierto."""
        with self.lock:
            tu = self.gestor.turno
            if not tu or (turn_id and tu.turn_id != turn_id):
                return {'ok': False, 'motivo': 'No hay un turno abierto para este celular.'}
            efectos = self.gestor.unmute(time.time())
            if not efectos:
                return {'ok': False, 'motivo': 'Este turno ya tiene su intento.'}
            self._aplicar(efectos)
            self._marcar()
            return {'ok': True, 'turn_id': tu.turn_id}

    def soltar(self, turn_id, leer_audio) -> dict:
        """El estudiante soltó el botón. El mute se publica de inmediato; después se lee
        el audio (int16 a 16 kHz) y va a Whisper. Si el turno se cerró mientras
        grababa, no se publica nada (ni mute ni asr)."""
        t = time.time()
        with self.lock:
            tu = self.gestor.turno
            if not tu or tu.turn_id != turn_id or not tu.grabando:
                trabajo = None
            else:
                efectos = self.gestor.mute(t)
                self._aplicar([e for e in efectos if isinstance(e, Publicar)])
                trabajo = next(e for e in efectos if isinstance(e, Transcribir))
                self._marcar()
        try:
            datos = leer_audio()
        except Exception as e:  # noqa: BLE001  sin audio, el turno igual se cierra con asr vacío
            log.warning('audio de %s ilegible: %s', turn_id, e)
            datos = b''
        if trabajo is None:
            return {'ok': False, 'motivo': 'El turno se cerró.'}
        audio = np.frombuffer(datos[:len(datos) // 2 * 2], dtype='<i2').astype(np.int16)
        trabajo.bloques = [audio[:self.gestor.max_muestras]] if len(audio) else []
        self.trabajos.put(trabajo)
        return {'ok': True, 'muestras': int(len(audio))}
    # [/lp]

    # ------------------------------------------------------------ salida

    def _aplicar(self, efectos):
        for e in efectos:
            if isinstance(e, Publicar):
                self.transporte.publicar(e.topic, e.datos)
                self.publicados.append((e.topic, e.datos))
                if e.topic == ASR:
                    sin_reg = e.datos.get('turn_id') in self._sin_registro
                    self.ultima = {'seat': e.datos.get('seat'),
                                   'texto': None if sin_reg else e.datos.get('text')}
                    if self._nombres.get(e.datos.get('turn_id')):
                        self.ultima['nombre'] = self._nombres[e.datos['turn_id']]
                    self._marcar()
                if e.topic == '/veoveo/mic_event':
                    log.info('%s %s', e.datos['evento'], e.datos['turn_id'])
            elif isinstance(e, Transcribir):
                self.trabajos.put(e)

    def iniciar(self):
        for h in self._hilos:
            h.start()

    def detener(self):
        if self.fuente is not None:
            self.fuente.detener()
        self.trabajos.put(None)


def main(argv=None):
    p = argparse.ArgumentParser(prog='mic_client', description=__doc__.split('\n\n')[0])
    p.add_argument('--ws', default='ws://localhost:9090', help='URL de rosbridge')
    p.add_argument('--modo', choices=('web', 'ceros', 'manual'), default='web',
                   help='web: la app del micrófono en un celular (HTTPS); respaldo con un '
                        'micrófono físico: ceros (el micrófono silenciado entrega ceros '
                        'digitales) o manual (el operador marca inicio y fin en la consola)')
    p.add_argument('--puerto', type=int, default=8443, help='modo web: puerto HTTPS')
    p.add_argument('--cert', type=Path, default=CERTS / 'mic.crt',
                   help='modo web: certificado (make mic-cert)')
    p.add_argument('--clave', type=Path, default=CERTS / 'mic.key', help='modo web: clave')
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

    web = a.modo == 'web'
    fuente = detector = None
    if web:
        if not (a.cert.is_file() and a.clave.is_file()):
            log.error('falta el certificado %s: créalo con `make mic-cert`', a.cert)
            return 2
    else:
        from mic_client.fuentes import FuenteMicrofono
        dispositivo = (int(a.dispositivo) if a.dispositivo and a.dispositivo.isdigit()
                       else a.dispositivo)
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
    cliente = MicClient(transporte, fuente, detector, transcriptor, prompt, a.max_s, a.verbose,
                        web=web)
    cliente.iniciar()
    servidor = None
    if web:
        from mic_client.certificado import ip_local
        from mic_client.web import ServidorMic
        servidor = ServidorMic(cliente, CONSOLA, a.cert, a.clave, puerto=a.puerto)
        servidor.iniciar()
        log.info('app del micrófono: https://%s:%d/mic.html', ip_local(), servidor.puerto)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        if servidor is not None:
            servidor.detener()
        cliente.detener()
        transporte.cerrar()
    return 0


if __name__ == '__main__':
    sys.exit(main())
