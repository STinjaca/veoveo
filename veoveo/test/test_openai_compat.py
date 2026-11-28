"""Adaptador OpenAI-compatible del puerto de transporte (issue #3), sin red."""

import io
import json
import urllib.error
from pathlib import Path

import pytest

from veoveo.core.genai_provider import ClienteGemini, GenaiError, Imagen
from veoveo.core.openai_compat import (ErrorHttp, TransporteOpenAI, base_url_de, cuerpo,
                                       texto_de)
from veoveo.core.providers import make_providers

CONFIG = Path(__file__).resolve().parents[1] / 'config'


class Respuesta(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def abrir_con(respuesta=None, error=None, vistos=None):
    def abrir(req, timeout):
        if vistos is not None:
            vistos.append((req, timeout))
        if error:
            raise error
        return Respuesta(json.dumps(respuesta).encode())
    return abrir


OK = {'choices': [{'message': {'content': '{"objeto": "taza"}'}, 'finish_reason': 'stop'}]}


def test_cuerpo_con_texto_imagen_y_esquema():
    c = cuerpo('gemma3:4b', ['hola', Imagen(b'\xff\xd8', 'image/jpeg')], {'type': 'object'}, 0.0)
    contenido = c['messages'][0]['content']
    assert contenido[0] == {'type': 'text', 'text': 'hola'}
    assert contenido[1]['image_url']['url'].startswith('data:image/jpeg;base64,')
    assert c['response_format']['json_schema']['schema'] == {'type': 'object'}
    assert c['temperature'] == 0.0 and c['model'] == 'gemma3:4b'


def test_generar_devuelve_el_texto_y_llama_al_endpoint():
    vistos = []
    t = TransporteOpenAI('http://llm:11434/v1/', abrir=abrir_con(OK, vistos=vistos))
    assert t.generar('m', ['hola'], {}, 0.0, 'low', 3000) == '{"objeto": "taza"}'
    req, timeout = vistos[0]
    assert req.full_url == 'http://llm:11434/v1/chat/completions' and timeout == 3.0
    assert 'Authorization' not in req.headers


def test_un_503_lleva_su_codigo_para_que_el_cliente_reintente():
    err = urllib.error.HTTPError('u', 503, 'ocupado', {}, io.BytesIO(b'sobrecarga'))
    t = TransporteOpenAI('http://llm/v1', abrir=abrir_con(error=err))
    with pytest.raises(ErrorHttp) as e:
        t.generar('m', ['x'], {}, 0.0, None, 1000)
    assert e.value.code == 503


def test_respuesta_vacia_o_rara_falla_claro():
    with pytest.raises(GenaiError, match='vacía'):
        texto_de({'choices': [{'message': {'content': ''}, 'finish_reason': 'length'}]})
    with pytest.raises(GenaiError, match='choices'):
        texto_de({})


def test_base_url_del_entorno_manda_sobre_la_sesion():
    s = {'modelos': {'base_url': 'http://a/v1'}}
    assert base_url_de(s, env={}) == 'http://a/v1'
    assert base_url_de(s, env={'VEOVEO_LLM_BASE_URL': 'http://b/v1/'}) == 'http://b/v1'
    with pytest.raises(GenaiError, match='base_url'):
        base_url_de({}, env={})


def test_fabrica_openai_sin_credenciales_de_google(monkeypatch):
    for v in ('GOOGLE_API_KEY', 'GEMINI_API_KEY', 'GOOGLE_GENAI_USE_ENTERPRISE'):
        monkeypatch.delenv(v, raising=False)
    sesion = {'modelos': {'provider': 'openai', 'base_url': 'http://llm/v1', 'vision': 'g',
                          'pista1': 'g', 'pista2': 'g', 'juez': 'g'},
              'juez': {'llm_timeout_s': 2}}
    t = TransporteOpenAI('http://llm/v1', abrir=abrir_con(OK))
    p = make_providers(sesion, CONFIG, transporte=t)
    assert p.nombre == 'openai' and p.judge_llm.cliente.backend == 'openai'


def test_el_cliente_reintenta_un_503_del_backend_local():
    llamadas = []

    class Transporte:
        def generar(self, *a):
            llamadas.append(a)
            if len(llamadas) == 1:
                raise ErrorHttp(503, 'ocupado')
            return '{"ok": true}'

    c = ClienteGemini(5.0, transporte=Transporte(), backend='openai')
    assert c.json('m', ['x'], {})[0] == '{"ok": true}' and len(llamadas) == 2
