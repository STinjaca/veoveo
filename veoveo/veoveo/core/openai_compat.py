"""Transporte OpenAI-compatible para `modelos.provider: openai` (issue #3).

El juego habla con el LLM a través de un puerto: `transporte.generar(modelo, partes,
esquema, temperatura, razonamiento, timeout_ms) -> texto`. `ClienteGemini` pone encima
el plazo total, los reintentos (503 y 504) y los errores saneados, sin saber qué hay
debajo. `TransporteGenai` es el adaptador del SDK de Google; este es el adaptador de
`POST {base_url}/chat/completions` con `response_format: json_schema`, el contrato que
exponen Ollama, Docker Model Runner, LM Studio, vLLM y otros. Cambiar de backend es
cambiar `base_url`.

Solo para desarrollo y pruebas locales: el estudio usa el proveedor del diseño.
Sin dependencias nuevas (urllib de la biblioteca estándar). Las imágenes van como
data URI en memoria; nunca se escriben a disco.
"""

import base64
import json
import os
import urllib.error
import urllib.request
from typing import Optional

from veoveo.core.genai_provider import GenaiError, Imagen

ENV_BASE_URL = 'VEOVEO_LLM_BASE_URL'     # si está, manda sobre modelos.base_url
ENV_API_KEY = 'VEOVEO_LLM_API_KEY'       # opcional: los backends locales no la piden


class ErrorHttp(Exception):
    """Error HTTP del backend; `code` permite que ClienteGemini reintente 503 y 504."""

    def __init__(self, code: int, mensaje: str):
        super().__init__(f'HTTP {code}: {mensaje}')
        self.code = code


def base_url_de(session: dict, env=None) -> str:
    """Endpoint del backend: VEOVEO_LLM_BASE_URL o `modelos.base_url`. Falla si no hay."""
    env = os.environ if env is None else env
    url = (env.get(ENV_BASE_URL) or (session.get('modelos') or {}).get('base_url') or '').strip()
    if not url:
        raise GenaiError(f'provider openai: falta modelos.base_url en session.yaml o '
                         f'{ENV_BASE_URL} en el entorno')
    return url.rstrip('/')


def _contenido(partes: list) -> list:
    out = []
    for p in partes:
        if isinstance(p, Imagen):
            b64 = base64.b64encode(p.datos).decode('ascii')
            out.append({'type': 'image_url', 'image_url': {'url': f'data:{p.mime};base64,{b64}'}})
        else:
            out.append({'type': 'text', 'text': str(p)})
    return out


def cuerpo(modelo: str, partes: list, esquema: dict, temperatura: float) -> dict:
    """La petición chat/completions. `razonamiento` (thinking de Gemini) no tiene
    equivalente común y se ignora."""
    return {
        'model': modelo,
        'messages': [{'role': 'user', 'content': _contenido(partes)}],
        'temperature': temperatura,
        'response_format': {'type': 'json_schema',
                            'json_schema': {'name': 'respuesta', 'schema': esquema}},
        'stream': False,
    }


def texto_de(respuesta: dict) -> str:
    """El texto de la primera opción, o GenaiError si no hay."""
    try:
        eleccion = respuesta['choices'][0]
        texto = eleccion['message']['content']
    except (KeyError, IndexError, TypeError):
        raise GenaiError('respuesta sin choices[0].message.content') from None
    if not texto:
        raise GenaiError(f'respuesta vacía (finish_reason={eleccion.get("finish_reason")})')
    return texto


# [lp:transporte-openai]
class TransporteOpenAI:
    """Adaptador OpenAI-compatible del puerto de transporte (ver TransporteGenai)."""

    def __init__(self, base_url: str, api_key: Optional[str] = None, abrir=None):
        self.base_url = base_url.rstrip('/')
        self.api_key = api_key
        self._abrir = abrir or urllib.request.urlopen     # inyectable en los tests

    def generar(self, modelo: str, partes: list, esquema: dict, temperatura: float,
                razonamiento: Optional[str], timeout_ms: int) -> str:
        datos = json.dumps(cuerpo(modelo, partes, esquema, temperatura)).encode('utf-8')
        cabeceras = {'Content-Type': 'application/json'}
        if self.api_key:
            cabeceras['Authorization'] = f'Bearer {self.api_key}'
        req = urllib.request.Request(f'{self.base_url}/chat/completions', data=datos,
                                     headers=cabeceras, method='POST')
        try:
            with self._abrir(req, timeout=max(1.0, timeout_ms / 1000)) as r:
                respuesta = json.loads(r.read().decode('utf-8'))
        except urllib.error.HTTPError as e:
            detalle = e.read().decode('utf-8', 'replace')[:200] if e.fp else ''
            raise ErrorHttp(e.code, detalle or str(e.reason)) from None
        return texto_de(respuesta)
# [/lp]
