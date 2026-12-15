"""Proveedor `genai`: Gemini con el SDK oficial google-genai, detrás de las mismas
interfaces que los mocks (VisionProvider, JudgeLLM y ClueLLM).

El backend sale del entorno, sin cambiar código ni configuración del juego:

- AI Studio (desarrollo): `GOOGLE_API_KEY` (el SDK también acepta `GEMINI_API_KEY`).
- Vertex AI (sesión): `GOOGLE_GENAI_USE_ENTERPRISE=true` (o el nombre anterior,
  `GOOGLE_GENAI_USE_VERTEXAI`), `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION` y
  credenciales por ADC (`GOOGLE_APPLICATION_CREDENTIALS` o `gcloud auth
  application-default login`).

Son los nombres que lee `genai.Client()` en google-genai 2.34.0 (`_api_client.py`).
Todas las llamadas piden JSON con esquema, temperatura del prompt (0) y el tiempo
límite `juez.llm_timeout_s`. Ningún mensaje de error lleva la key: `sanear` la
reemplaza antes de que llegue a un evento, un log o una excepción.

El SDK se importa solo al crear el cliente real, para que los tests y el proveedor
mock no lo necesiten.
"""

import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from typing import Any, Optional

from veoveo.core.catalog import Catalog
from veoveo.core.clue_llm import ClueLLM, PistaRespuesta, parse_pista
from veoveo.core.judge_llm import BloqueoSeguridad, JudgeLLM, LLMRespuesta, parse_respuesta
from veoveo.core.prompts import Prompt, objetos_para_deteccion, objetos_para_prompt
from veoveo.core.vision import Detection, VisionProvider

VARS_KEY = ('GOOGLE_API_KEY', 'GEMINI_API_KEY')
VARS_VERTEX = ('GOOGLE_GENAI_USE_ENTERPRISE', 'GOOGLE_GENAI_USE_VERTEXAI')
AISTUDIO = 'aistudio'
VERTEX = 'vertex'
MAX_ERROR = 300
MIN_SERVIDOR_MS = 10_000  # plazo mínimo que acepta la API en X-Server-Timeout


class GenaiError(RuntimeError):
    """Falla de configuración o de una llamada a Gemini. El mensaje ya va saneado."""


class GenaiBloqueo(GenaiError, BloqueoSeguridad):
    """El filtro de seguridad de Gemini bloqueó la pregunta o la respuesta."""


# Filtros de seguridad del proveedor (filtro de tono): el umbral más estricto, porque
# el público son estudiantes de colegio. Nombres de google.genai.types.HarmCategory.
CATEGORIAS_SEGURIDAD = ('HARM_CATEGORY_HARASSMENT', 'HARM_CATEGORY_HATE_SPEECH',
                        'HARM_CATEGORY_SEXUALLY_EXPLICIT', 'HARM_CATEGORY_DANGEROUS_CONTENT')
UMBRAL_SEGURIDAD = 'BLOCK_LOW_AND_ABOVE'
# finish_reason que indican un bloqueo por contenido, no una falla.
MOTIVOS_BLOQUEO = {'SAFETY', 'BLOCKLIST', 'PROHIBITED_CONTENT', 'SPII'}


def _verdadero(valor: Optional[str]) -> bool:
    return (valor or '').strip().lower() in ('true', '1')


def sanear(texto: str, env=None) -> str:
    """Quita cualquier valor de API key del texto y lo recorta para el registro."""
    env = os.environ if env is None else env
    texto = str(texto)
    for var in VARS_KEY:
        valor = (env.get(var) or '').strip()
        if len(valor) >= 8:
            texto = texto.replace(valor, '***')
    return texto if len(texto) <= MAX_ERROR else texto[:MAX_ERROR] + '…'


def variables_vertex_ajenas(env=None) -> list:
    """Variables `VERTEX_*` con valor. El SDK no las lee: suelen venir de un `.env`
    viejo o de otro proyecto. Solo los nombres, nunca los valores."""
    env = os.environ if env is None else env
    return sorted(k for k, v in env.items() if k.startswith('VERTEX_') and (v or '').strip())


def _pista_vertex(env) -> str:
    ajenas = variables_vertex_ajenas(env)
    if not ajenas:
        return ''
    return (f' Hay {", ".join(ajenas)} en el entorno, pero google-genai no las lee: usa '
            'GOOGLE_GENAI_USE_ENTERPRISE=true, GOOGLE_CLOUD_PROJECT y GOOGLE_CLOUD_LOCATION '
            '(ver .env.example y docs/gcp.md).')


# [lp:backend]
def backend_desde_entorno(env=None) -> str:
    """'vertex' o 'aistudio', con la misma regla del SDK. Falla con el nombre de la
    variable que falta (nunca con su valor) y avisa si hay `VERTEX_*`, que el SDK no lee."""
    env = os.environ if env is None else env
    vertex = next((env[v] for v in VARS_VERTEX if env.get(v) is not None), None)
    if _verdadero(vertex):
        faltan = [v for v in ('GOOGLE_CLOUD_PROJECT', 'GOOGLE_CLOUD_LOCATION')
                  if not (env.get(v) or '').strip()]
        if faltan:
            raise GenaiError(f'Vertex AI: faltan {", ".join(faltan)} en el entorno (.env).'
                             + _pista_vertex(env))
        return VERTEX
    if not any((env.get(v) or '').strip() for v in VARS_KEY):
        raise GenaiError('AI Studio: falta GOOGLE_API_KEY en el entorno (.env). Para Vertex '
                         'AI usa GOOGLE_GENAI_USE_ENTERPRISE=true (ver docs/gcp.md).'
                         + _pista_vertex(env))
    return AISTUDIO
# [/lp]


class Imagen:
    """Imagen en memoria (nunca se escribe a disco): bytes y su tipo MIME."""

    def __init__(self, datos: bytes, mime: str = 'image/jpeg'):
        self.datos = datos
        self.mime = mime


def _nombre(valor) -> str:
    return str(getattr(valor, 'name', valor) or '')


def motivo_bloqueo(respuesta) -> Optional[str]:
    """Texto del bloqueo de seguridad de una respuesta del SDK, o None."""
    feedback = getattr(respuesta, 'prompt_feedback', None)
    razon = _nombre(getattr(feedback, 'block_reason', None))
    if razon and razon != 'BLOCKED_REASON_UNSPECIFIED':
        return f'pregunta bloqueada ({razon})'
    for c in getattr(respuesta, 'candidates', None) or []:
        fin = _nombre(getattr(c, 'finish_reason', None))
        if fin in MOTIVOS_BLOQUEO:
            return f'respuesta bloqueada ({fin})'
    return None


# [lp:transporte]
class TransporteGenai:
    """La única clase que toca el SDK. `generar` devuelve el texto de la respuesta.

    Los reintentos del SDK quedan apagados (`attempts=1`): los hace ClienteGemini,
    que conoce el plazo total de la llamada. El SDK manda el timeout HTTP como
    cabecera X-Server-Timeout, y la API rechaza con 400 un plazo menor a 10 s; por
    eso la petición lleva al menos 10 s y el plazo corto lo impone ClienteGemini.
    """

    def __init__(self):
        from google import genai
        from google.genai import types
        self._types = types
        self._cliente = genai.Client(
            http_options=types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=1)))

    def generar(self, modelo: str, partes: list, esquema: dict, temperatura: float,
                razonamiento: Optional[str], timeout_ms: int) -> str:
        t = self._types
        contenidos = [t.Part.from_bytes(data=p.datos, mime_type=p.mime)
                      if isinstance(p, Imagen) else t.Part.from_text(text=p) for p in partes]
        config = t.GenerateContentConfig(
            temperature=temperatura,
            response_mime_type='application/json',
            response_json_schema=esquema,
            thinking_config=t.ThinkingConfig(thinking_level=razonamiento) if razonamiento
            else None,
            safety_settings=[t.SafetySetting(category=c, threshold=UMBRAL_SEGURIDAD)
                             for c in CATEGORIAS_SEGURIDAD],
            http_options=t.HttpOptions(timeout=max(MIN_SERVIDOR_MS, timeout_ms),
                                       retry_options=t.HttpRetryOptions(attempts=1)))
        r = self._cliente.models.generate_content(model=modelo, contents=contenidos,
                                                  config=config)
        bloqueo = motivo_bloqueo(r)
        if bloqueo:
            raise GenaiBloqueo(bloqueo)
        if not r.text:
            motivo = getattr((r.candidates or [None])[0], 'finish_reason', None)
            raise GenaiError(f'respuesta vacía (finish_reason={motivo})')
        return r.text
# [/lp]


SATURACION = (503, 504)   # el servicio está saturado o venció su plazo: se reintenta
CUOTA = 429               # cuota agotada (por modelo): se pasa al modelo de respaldo
MIN_INTENTO_S = 0.3       # no vale la pena un intento con menos tiempo que esto
ESPERA_S = 0.1            # pausa antes de reintentar


# Fallas que dicen que no hay conexión útil con el servicio: cuentan para el disyuntor.
# Un error sin código (conexión rechazada, DNS, socket) también. Los demás 4xx son de
# configuración (modelo, credencial, petición): no dicen nada de la red.
DE_CONEXION = SATURACION + (CUOTA, 'timeout')


class _FallaConexion(Exception):
    """Interna de ClienteGemini: una GenaiError que además cuenta para el disyuntor."""

    def __init__(self, mensaje: str, detalle):
        super().__init__(mensaje)
        self.mensaje = mensaje
        self.detalle = str(detalle)


def codigo_error(e: Exception):
    """503/504 de la API, 'timeout' si venció el plazo del cliente, o None."""
    codigo = getattr(e, 'code', None)
    if isinstance(codigo, int):
        return codigo
    if 'timeout' in type(e).__name__.lower():
        return 'timeout'
    return None


class ClienteGemini:
    """Envuelve el transporte: plazo total, reintentos, ms y errores saneados.

    `transporte` se inyecta en los tests; si es None, se crea el del SDK.
    """

    def __init__(self, timeout_s: float = 2.0, transporte=None, env=None,
                 reloj=time.monotonic, dormir=time.sleep, backend: Optional[str] = None,
                 respaldos: Optional[dict] = None):
        self.env = os.environ if env is None else env
        # modelos.respaldo: {modelo: modelo de respaldo}. Ante un 429 (cuota agotada, que
        # en AI Studio es por modelo) se prueba el respaldo dentro del mismo plazo.
        self.respaldos = dict(respaldos or {})
        self._local = threading.local()     # modelo que respondió, por hilo
        # Con un transporte que no es el del SDK de Google (p. ej. openai_compat), el
        # backend se pasa explícito y no se exigen credenciales de Google.
        self.backend = backend or backend_desde_entorno(self.env)
        self.timeout_s = timeout_s
        self._transporte = transporte
        self.reloj = reloj
        self.dormir = dormir
        # Un intento que venció sigue en su hilo hasta que la API responda (máximo
        # MIN_SERVIDOR_MS); el llamador ya siguió con el respaldo.
        self._pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix='gemini')
        # core/disyuntor.py: sin conexión, las llamadas fallan sin esperar el plazo.
        # Lo pone la fábrica de proveedores (modelos.disyuntor); None = sin disyuntor.
        self.disyuntor = None

    @property
    def transporte(self):
        if self._transporte is None:
            try:
                self._transporte = TransporteGenai()
            except ImportError:
                raise GenaiError('falta el SDK google-genai: corre `make genai-deps`') from None
            except Exception as e:  # noqa: BLE001
                raise GenaiError(sanear(f'{type(e).__name__}: {e}', self.env)) from None
        return self._transporte

    # [lp:reintentos]
    def json(self, modelo: str, partes: list, esquema: dict, temperatura: float = 0.0,
             razonamiento: Optional[str] = None, registro: Optional[list] = None,
             timeout_s: Optional[float] = None, sonda: bool = False) -> tuple:
        """(texto crudo, ms). Lanza GenaiError con el mensaje saneado.

        Un 503 o 504 se reintenta, pero todos los intentos caben en `timeout_s`
        (juez.llm_timeout_s): cada intento corre en un hilo y se espera solo el tiempo
        que queda. Si no alcanza, la llamada falla y el llamador usa el respaldo
        (degradado: true).
        `registro`, si se pasa, recibe un {codigo, ms, modelo} por intento. `timeout_s`
        reemplaza el plazo del cliente en esta llamada (la visión usa `vision.timeout_s`).
        Un 429 pasa al modelo de respaldo (`respaldos`), sin espera y en cadena, sin
        repetir modelos; `modelo_usado()` dice cuál respondió.
        Con el disyuntor abierto falla de inmediato, salvo la sonda (`sonda=True`).
        """
        d = self.disyuntor
        if d is not None and not sonda and not d.permitir():
            raise GenaiError('sin conexión con el LLM: disyuntor abierto, '
                             'se prueba solo en segundo plano')
        try:
            crudo_ms = self._json(modelo, partes, esquema, temperatura, razonamiento,
                                  registro, timeout_s)
        except _FallaConexion as e:
            if d is not None:
                d.falla(e.detalle)
            raise GenaiError(e.mensaje) from None
        except GenaiError:
            if d is not None:
                d.exito()          # respondió (bloqueada o vacía): hay conexión
            raise
        if d is not None:
            d.exito()
        return crudo_ms

    def _json(self, modelo, partes, esquema, temperatura, razonamiento, registro,
              timeout_s) -> tuple:
        plazo = self.timeout_s if timeout_s is None else float(timeout_s)
        t0 = self.reloj()
        fin = t0 + plazo
        intentos = 0
        usados = {modelo}
        while True:
            restante = fin - self.reloj()
            intentos += 1
            ti = self.reloj()
            fut = self._pool.submit(self.transporte.generar, modelo, partes, esquema,
                                    temperatura, razonamiento, max(1, int(restante * 1000)))
            try:
                crudo = fut.result(timeout=max(0.0, restante))
                if registro is not None:
                    registro.append({'codigo': None, 'ms': round((self.reloj() - ti) * 1000, 1),
                                 'modelo': modelo})
                self._local.modelo = modelo
                return crudo, round((self.reloj() - t0) * 1000, 1)
            except GenaiError:
                raise
            except FutureTimeout:
                if registro is not None:
                    registro.append({'codigo': 'timeout',
                                     'ms': round((self.reloj() - ti) * 1000, 1), 'modelo': modelo})
                raise _FallaConexion(f'sin respuesta en {plazo} s ({intentos} intento'
                                     f'{"s" if intentos > 1 else ""})', 'timeout') from None
            except Exception as e:  # noqa: BLE001 — el llamador decide el respaldo (RNF3)
                codigo = codigo_error(e)
                if registro is not None:
                    registro.append({'codigo': codigo,
                                     'ms': round((self.reloj() - ti) * 1000, 1), 'modelo': modelo})
                respaldo = self.respaldos.get(modelo)
                if (codigo == CUOTA and respaldo and respaldo not in usados
                        and fin - self.reloj() >= MIN_INTENTO_S):
                    usados.add(respaldo)
                    modelo = respaldo          # otra cuota: sin espera
                    continue
                quedan = fin - self.reloj() - ESPERA_S
                if codigo in SATURACION and quedan >= MIN_INTENTO_S:
                    self.dormir(ESPERA_S)
                    continue
                ms = round((self.reloj() - t0) * 1000)
                # `from None`: la causa original podría traer cabeceras de la petición.
                mensaje = sanear(f'{type(e).__name__}: {e} ({intentos} intento'
                                 f'{"s" if intentos > 1 else ""} en {ms} ms)', self.env)
                if codigo in DE_CONEXION or codigo is None:
                    raise _FallaConexion(mensaje, codigo or type(e).__name__) from None
                raise GenaiError(mensaje) from None
    # [/lp]

    def modelo_usado(self) -> Optional[str]:
        """El modelo que respondió la última llamada exitosa de este hilo."""
        return getattr(self._local, 'modelo', None)

    def preflight(self, modelo: str, razonamiento: Optional[str] = None,
                  sonda: bool = False) -> tuple:
        """Llamada real mínima con el modelo de un servicio: (ok, detalle). Con `sonda`,
        es la prueba del disyuntor: sale aunque esté abierto."""
        esquema = {'type': 'object', 'properties': {'ok': {'type': 'boolean'}},
                   'required': ['ok']}
        try:
            crudo, ms = self.json(modelo, ['Responde solo JSON {"ok": true}.'], esquema,
                                  0.0, razonamiento, sonda=sonda)
            ok = json.loads(crudo).get('ok') is True
            return ok, f'{modelo} ({self.backend}) en {ms:.0f} ms' if ok else \
                f'{modelo}: respuesta inesperada {sanear(crudo, self.env)!r}'
        except Exception as e:  # noqa: BLE001
            return False, f'{modelo} ({self.backend}): {sanear(e, self.env)}'


# ------------------------------------------------------------------ esquemas

# [lp:esquemas]
def esquema_juez(ids: list) -> dict:
    return {'type': 'object',
            'properties': {'objeto': {'type': ['string', 'null'], 'enum': list(ids) + [None]},
                           'ambiguo': {'type': 'boolean'},
                           'reaccion': {'type': 'string'}},
            'required': ['objeto', 'ambiguo', 'reaccion']}


ESQUEMA_PISTA2 = {'type': 'object', 'properties': {'pista': {'type': 'string'}},
                  'required': ['pista']}

ESQUEMA_PISTA1 = {'type': 'object',
                  'properties': {'rasgos': {'type': 'array', 'items': {'type': 'string'},
                                            'maxItems': 5},
                                 'pista': {'type': 'string'}},
                  'required': ['rasgos', 'pista']}


def esquema_deteccion(ids: list) -> dict:
    caja = {'type': 'array', 'items': {'type': 'integer', 'minimum': 0, 'maximum': 1000},
            'minItems': 4, 'maxItems': 4}
    return {'type': 'array',
            'items': {'type': 'object',
                      'properties': {'id': {'type': 'string', 'enum': list(ids)},
                                     'visible': {'type': 'boolean'},
                                     'box_2d': caja},
                      'required': ['id', 'visible']}}
# [/lp]


def _caja_valida(box) -> Optional[list]:
    if (isinstance(box, list) and len(box) == 4
            and all(isinstance(v, (int, float)) and 0 <= v <= 1000 for v in box)):
        return [int(v) for v in box]
    return None


# --------------------------------------------------------------- interfaces

class GenaiJudgeLLM(JudgeLLM):

    def __init__(self, cliente: ClienteGemini, modelo: str, prompt: Prompt,
                 razonamiento: Optional[str] = None):
        self.cliente = cliente
        self.modelo = modelo
        self.prompt = prompt
        self.version_prompt = prompt.version
        self.razonamiento = razonamiento

    def resolve(self, text, target_id, candidates) -> LLMRespuesta:
        texto = self.prompt.render(texto=text, id_elegido=target_id,
                                   objetos=objetos_para_prompt(candidates))
        self.ultimo_modelo = None
        crudo, _ = self.cliente.json(self.modelo, [texto], esquema_juez(list(candidates)),
                                     self.prompt.temperatura, self.razonamiento)
        self.ultimo_modelo = self.cliente.modelo_usado()
        return parse_respuesta(crudo)

    def preflight(self):
        return self.cliente.preflight(self.modelo, self.razonamiento)


class GenaiClueLLM(ClueLLM):

    def __init__(self, cliente: ClienteGemini, modelo: str, prompt: Prompt,
                 razonamiento: Optional[str] = None):
        self.cliente = cliente
        self.modelo = modelo
        self.prompt = prompt
        self.version_prompt = prompt.version
        self.razonamiento = razonamiento

    def generar(self, objeto_id, rasgos, pista1, intentos_fallidos) -> PistaRespuesta:
        texto = self.prompt.render(
            id_elegido=objeto_id, rasgos=', '.join(rasgos) or 'sin rasgos',
            pista1=pista1, intentos_fallidos='; '.join(intentos_fallidos) or 'nada todavía')
        crudo, _ = self.cliente.json(self.modelo, [texto], ESQUEMA_PISTA2,
                                     self.prompt.temperatura, self.razonamiento)
        return parse_pista(crudo)

    def preflight(self):
        return self.cliente.preflight(self.modelo, self.razonamiento)


class GenaiVisionProvider(VisionProvider):
    """Detección (modelo `vision`) y descripción con pista 1 (modelo `pista1`).

    El frame llega como `Imagen` (JPEG en memoria, lo codifica el vision_node).
    """

    def __init__(self, cliente: ClienteGemini, modelo_deteccion: str, prompt_deteccion: Prompt,
                 modelo_pista1: str, prompt_pista1: Prompt,
                 razonamiento_deteccion: Optional[str] = None,
                 razonamiento_pista1: Optional[str] = None,
                 timeout_s: Optional[float] = None):
        self.cliente = cliente
        self.timeout_s = timeout_s      # None = el plazo del cliente (juez.llm_timeout_s)
        self.modelo_deteccion = modelo_deteccion
        self.prompt_deteccion = prompt_deteccion
        self.version_deteccion = prompt_deteccion.version
        self.modelo = modelo_pista1
        self.prompt_pista1 = prompt_pista1
        self.version_prompt = prompt_pista1.version
        self.razonamiento_deteccion = razonamiento_deteccion
        self.razonamiento_pista1 = razonamiento_pista1

    @staticmethod
    def _imagen(frame: Any) -> Imagen:
        if frame is None:
            raise GenaiError('no hay frame de la cámara para esa zona')
        return frame if isinstance(frame, Imagen) else Imagen(bytes(frame))

    def detect(self, zone, frame, catalog: Catalog) -> list:
        imagen = self._imagen(frame)
        texto = self.prompt_deteccion.render(objetos=objetos_para_deteccion(catalog))
        crudo, _ = self.cliente.json(
            self.modelo_deteccion, [imagen, texto], esquema_deteccion(catalog.ids),
            self.prompt_deteccion.temperatura, self.razonamiento_deteccion,
            timeout_s=self.timeout_s)
        try:
            items = json.loads(crudo)
        except ValueError as e:
            raise GenaiError(f'detección: no es JSON ({e})') from None
        if not isinstance(items, list):
            raise GenaiError('detección: se esperaba una lista')
        vistos = {}
        for d in items:
            if isinstance(d, dict) and d.get('id') in catalog and d.get('visible') is True:
                vistos.setdefault(d['id'], _caja_valida(d.get('box_2d')))
        return [Detection(id=i, visible=i in vistos, box_2d=vistos.get(i)) for i in catalog.ids]

    def clues(self, target_id, zone, frame, box_2d, catalog) -> dict:
        imagen = self._imagen(frame)
        texto = self.prompt_pista1.render(box_2d=str(box_2d or [0, 0, 1000, 1000]))
        crudo, _ = self.cliente.json(
            self.modelo, [imagen, texto], ESQUEMA_PISTA1, self.prompt_pista1.temperatura,
            self.razonamiento_pista1, timeout_s=self.timeout_s)
        try:
            d = json.loads(crudo)
        except ValueError as e:
            raise GenaiError(f'pista 1: no es JSON ({e})') from None
        if not isinstance(d, dict) or not isinstance(d.get('pista'), str):
            raise GenaiError('pista 1: falta "pista"')
        rasgos = [str(r) for r in (d.get('rasgos') or []) if str(r).strip()][:5]
        return {'rasgos': rasgos, 'pista': d['pista'].strip(), 'modelo': self.modelo,
                'version_prompt': self.version_prompt}

    def preflight(self) -> tuple:
        ok, det = self.cliente.preflight(self.modelo_deteccion, self.razonamiento_deteccion)
        if not ok or self.modelo == self.modelo_deteccion:
            return ok, det
        ok2, det2 = self.cliente.preflight(self.modelo, self.razonamiento_pista1)
        return ok2, f'{det}; {det2}'
