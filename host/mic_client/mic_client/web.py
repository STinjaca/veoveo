"""Servidor HTTPS de la app del micrófono (modo web del mic_client).

Sirve los archivos de `host/console/` (la página es `mic.html`, junto a la consola) y
una API pequeña para la página:

- `GET  /api/estado`                → estado para la página (JSON).
- `GET  /api/eventos`               → el mismo estado cada vez que cambia (Server-Sent Events).
- `POST /api/presionar`             → {turn_id}: empieza el intento (publica unmute).
- `POST /api/soltar?turn_id=…`      → cuerpo: audio PCM int16 little-endian a 16 kHz. Publica
                                      el mute apenas llega la petición y después transcribe.

La página y la API van por el mismo origen HTTPS: el celular no necesita hablar con
rosbridge. Solo se usa la librería estándar. El audio nunca se escribe a disco.
"""

import json
import logging
import mimetypes
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

log = logging.getLogger('mic_client.web')

MAX_AUDIO = 4 * 1024 * 1024        # bytes: ~2 min de PCM a 16 kHz, de sobra
LATIDO_S = 15.0                    # SSE: un comentario cada tanto para mantener la conexión
TIPOS = {'.js': 'text/javascript; charset=utf-8', '.html': 'text/html; charset=utf-8',
         '.css': 'text/css; charset=utf-8', '.json': 'application/json'}


class _Manejador(BaseHTTPRequestHandler):
    server_version = 'veoveo-mic'
    protocol_version = 'HTTP/1.1'

    # El servidor le pone `control` (el MicClient) y `raiz` (host/console).

    def setup(self):
        # El handshake TLS se hace aquí, en el hilo de la conexión: un cliente lento o que
        # no habla TLS no bloquea al hilo que acepta conexiones.
        self.request.settimeout(10)
        self.request.do_handshake()
        self.request.settimeout(None)
        super().setup()

    def handle(self):
        try:
            super().handle()
        except (ssl.SSLError, ConnectionResetError, BrokenPipeError, TimeoutError):
            return

    def log_message(self, fmt, *args):          # sin el log por petición de http.server
        log.debug(fmt, *args)

    def _json(self, codigo: int, datos: dict):
        cuerpo = json.dumps(datos, ensure_ascii=False).encode()
        self.send_response(codigo)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(cuerpo)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(cuerpo)

    def _leer(self, maximo: int) -> bytes:
        n = int(self.headers.get('Content-Length') or 0)
        if n < 0 or n > maximo:
            raise ValueError(f'cuerpo de {n} bytes')
        return self.rfile.read(n)

    # ------------------------------------------------------------------ GET

    def do_GET(self):
        ruta = urlparse(self.path).path
        if ruta == '/':
            self.send_response(302)
            self.send_header('Location', '/mic.html')
            self.send_header('Content-Length', '0')
            self.end_headers()
        elif ruta == '/api/estado':
            self._json(200, self.server.control.estado_web())
        elif ruta == '/api/eventos':
            self._eventos()
        else:
            self._archivo(ruta)

    def _archivo(self, ruta: str):
        raiz = self.server.raiz
        destino = (raiz / ruta.lstrip('/')).resolve()
        if raiz not in destino.parents or not destino.is_file():
            self._json(404, {'error': 'no existe'})
            return
        cuerpo = destino.read_bytes()
        tipo = TIPOS.get(destino.suffix) or mimetypes.guess_type(destino.name)[0]
        self.send_response(200)
        self.send_header('Content-Type', tipo or 'application/octet-stream')
        self.send_header('Content-Length', str(len(cuerpo)))
        self.send_header('Cache-Control', 'no-cache')
        self.end_headers()
        self.wfile.write(cuerpo)

    # [lp:mic-web-sse]
    def _eventos(self):
        """Server-Sent Events: el estado completo cada vez que cambia."""
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Connection', 'keep-alive')
        self.end_headers()
        control, version = self.server.control, None
        try:
            while not self.server.cerrando.is_set():
                version, estado = control.esperar_cambio(version, LATIDO_S)
                if estado is None:
                    self.wfile.write(b': latido\n\n')
                else:
                    self.wfile.write(b'data: ' + json.dumps(estado, ensure_ascii=False).encode()
                                     + b'\n\n')
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ssl.SSLError, OSError):
            return
    # [/lp]

    # ----------------------------------------------------------------- POST

    # [lp:mic-web-api]
    def do_POST(self):
        url = urlparse(self.path)
        control = self.server.control
        try:
            if url.path == '/api/presionar':
                datos = json.loads(self._leer(4096) or b'{}')
                self._json(200, control.presionar(datos.get('turn_id')))
            elif url.path == '/api/soltar':
                turn_id = (parse_qs(url.query).get('turn_id') or [None])[0]
                # El mute se publica al llegar la petición, antes de leer el audio.
                self._json(200, control.soltar(turn_id, lambda: self._leer(MAX_AUDIO)))
            else:
                self._json(404, {'error': 'no existe'})
        except ValueError as e:
            self._json(400, {'ok': False, 'motivo': str(e)})
    # [/lp]


class _ServidorTLS(ThreadingHTTPServer):
    daemon_threads = True

    def get_request(self):
        sock, addr = self.socket.accept()
        return self.ctx.wrap_socket(sock, server_side=True, do_handshake_on_connect=False), addr

    def handle_error(self, request, client_address):
        log.debug('conexión de %s cerrada con error', client_address)


class ServidorMic:
    """HTTPS en `puerto`, en un hilo. `control` es el MicClient en modo web."""

    def __init__(self, control, raiz: Path, cert: Path, clave: Path,
                 host: str = '0.0.0.0', puerto: int = 8443):
        self.httpd = _ServidorTLS((host, puerto), _Manejador)
        self.httpd.control = control
        self.httpd.raiz = Path(raiz).resolve()
        self.httpd.cerrando = threading.Event()
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(str(cert), str(clave))
        self.httpd.ctx = ctx
        self.puerto = self.httpd.server_address[1]
        self._hilo = threading.Thread(target=self.httpd.serve_forever, daemon=True,
                                      name='https')

    def iniciar(self):
        self._hilo.start()

    def detener(self):
        self.httpd.cerrando.set()
        self.httpd.shutdown()
        self.httpd.server_close()
