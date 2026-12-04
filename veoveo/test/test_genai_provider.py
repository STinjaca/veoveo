"""Proveedor genai sin red: un transporte falso reemplaza al SDK y un reloj falso
mide el plazo. Las llamadas reales a Gemini están en test_gemini_real.py (marcadas)."""

import json
import os

import pytest

from veoveo.core.clue_llm import GeneradorPista2
from veoveo.core.genai_provider import (AISTUDIO, VERTEX, ClienteGemini, GenaiClueLLM,
                                        GenaiError, GenaiJudgeLLM, GenaiVisionProvider, Imagen,
                                        backend_desde_entorno, esquema_juez, sanear)
from veoveo.core.judge import Judge
from veoveo.core.prompts import load_prompts
from veoveo.core.providers import ProviderError, make_providers, modelos_por_interfaz

CONFIG = os.path.join(os.path.dirname(__file__), '..', 'config')
KEY = 'clave-falsa-0123456789abcdef'
ENV = {'GOOGLE_API_KEY': KEY}


class ErrorApi(Exception):
    def __init__(self, code, msg='error'):
        super().__init__(f'{code} {msg}')
        self.code = code


class ReadTimeout(Exception):
    pass


class Reloj:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t

    def dormir(self, s):
        self.t += s


class Transporte:
    """Responde en orden lo que hay en `respuestas`: un str (JSON) o una excepción.
    Cada llamada cuesta `costo_s` en el reloj falso (o lo que quede de su plazo)."""

    def __init__(self, respuestas, reloj=None, costo_s=0.2):
        self.respuestas = list(respuestas)
        self.llamadas = []
        self.reloj = reloj
        self.costo_s = costo_s

    def generar(self, modelo, partes, esquema, temperatura, razonamiento, timeout_ms):
        self.llamadas.append({'modelo': modelo, 'partes': partes, 'esquema': esquema,
                              'temperatura': temperatura, 'razonamiento': razonamiento,
                              'timeout_ms': timeout_ms})
        r = self.respuestas.pop(0) if len(self.respuestas) > 1 else self.respuestas[0]
        if self.reloj is not None:
            self.reloj.t += min(self.costo_s, timeout_ms / 1000)
        if isinstance(r, Exception):
            raise r
        return r


def cliente(respuestas, timeout_s=2.0, costo_s=0.2, env=ENV):
    reloj = Reloj()
    t = Transporte(respuestas, reloj, costo_s)
    return ClienteGemini(timeout_s, transporte=t, env=env, reloj=reloj, dormir=reloj.dormir), t


# ------------------------------------------------------------- backend y key

def test_backend_ai_studio_con_key():
    assert backend_desde_entorno({'GOOGLE_API_KEY': KEY}) == AISTUDIO
    assert backend_desde_entorno({'GEMINI_API_KEY': KEY}) == AISTUDIO


def test_backend_vertex_con_proyecto_y_region():
    env = {'GOOGLE_GENAI_USE_ENTERPRISE': 'true', 'GOOGLE_CLOUD_PROJECT': 'p',
           'GOOGLE_CLOUD_LOCATION': 'global'}
    assert backend_desde_entorno(env) == VERTEX
    legado = dict(env, GOOGLE_GENAI_USE_VERTEXAI='1')
    del legado['GOOGLE_GENAI_USE_ENTERPRISE']
    assert backend_desde_entorno(legado) == VERTEX


def test_sin_credenciales_falla_nombrando_la_variable():
    with pytest.raises(GenaiError, match='GOOGLE_API_KEY'):
        backend_desde_entorno({})
    with pytest.raises(GenaiError, match='GOOGLE_CLOUD_PROJECT, GOOGLE_CLOUD_LOCATION'):
        backend_desde_entorno({'GOOGLE_GENAI_USE_ENTERPRISE': 'true', 'GOOGLE_API_KEY': KEY})


def test_vertex_con_nombres_viejos_falla_diciendo_cuales_poner():
    secreto = 'proyecto-secreto-123'
    env = {'GOOGLE_GENAI_USE_ENTERPRISE': 'true', 'VERTEX_PROJECT': secreto,
           'VERTEX_LOCATION': 'us-central1'}
    with pytest.raises(GenaiError) as e:
        backend_desde_entorno(env)
    msg = str(e.value)
    assert 'VERTEX_LOCATION, VERTEX_PROJECT' in msg and 'GOOGLE_CLOUD_PROJECT' in msg
    assert secreto not in msg and 'us-central1' not in msg     # nunca los valores


def test_solo_nombres_viejos_sin_enterprise_tambien_avisa():
    with pytest.raises(GenaiError, match='VERTEX_PROJECT.*GOOGLE_GENAI_USE_ENTERPRISE=true'):
        backend_desde_entorno({'VERTEX_PROJECT': 'x'})


def test_vertex_viejas_vacias_o_con_google_bien_puestas_no_molestan():
    env = {'GOOGLE_GENAI_USE_ENTERPRISE': 'true', 'GOOGLE_CLOUD_PROJECT': 'p',
           'GOOGLE_CLOUD_LOCATION': 'global', 'VERTEX_PROJECT': 'p'}
    assert backend_desde_entorno(env) == VERTEX
    with pytest.raises(GenaiError) as e:
        backend_desde_entorno({'VERTEX_PROJECT': ''})
    assert 'VERTEX_' not in str(e.value)


def test_env_example_usa_los_nombres_del_sdk():
    from pathlib import Path
    ejemplo = (Path(__file__).resolve().parents[2] / '.env.example').read_text()
    claves = {ln.split('=')[0] for ln in ejemplo.splitlines()
              if '=' in ln and not ln.startswith('#')}
    assert {'GOOGLE_API_KEY', 'GOOGLE_GENAI_USE_ENTERPRISE', 'GOOGLE_CLOUD_PROJECT',
            'GOOGLE_CLOUD_LOCATION', 'GOOGLE_APPLICATION_CREDENTIALS'} <= claves
    assert not [c for c in claves if c.startswith('VERTEX_')]


def test_sanear_quita_la_key_y_recorta():
    assert KEY not in sanear(f'url?key={KEY} falló', ENV)
    assert '***' in sanear(f'key={KEY}', ENV)
    assert len(sanear('x' * 1000, ENV)) <= 301


def test_un_error_con_la_key_no_la_deja_salir():
    c, _ = cliente([ErrorApi(400, f'API key {KEY} no válida')])
    with pytest.raises(GenaiError) as e:
        c.json('m', ['hola'], {})
    assert KEY not in str(e.value) and e.value.__cause__ is None


# ---------------------------------------------------------------- reintentos

def test_503_se_reintenta_y_cada_intento_recibe_el_tiempo_que_queda():
    c, t = cliente([ErrorApi(503), ErrorApi(504), '{"ok": true}'])
    registro = []
    crudo, ms = c.json('m', ['hola'], {}, registro=registro)
    assert crudo == '{"ok": true}'
    assert [r['codigo'] for r in registro] == [503, 504, None]
    limites = [ll['timeout_ms'] for ll in t.llamadas]
    assert limites[0] == 2000 and limites[0] > limites[1] > limites[2]
    assert ms <= 2000


def test_los_reintentos_nunca_pasan_del_plazo():
    c, t = cliente([ErrorApi(503)], timeout_s=2.0, costo_s=0.5)
    registro = []
    with pytest.raises(GenaiError, match=r'503.*intentos en \d+ ms'):
        c.json('m', ['hola'], {}, registro=registro)
    assert c.reloj.t - 100.0 <= 2.0
    assert len(registro) == len(t.llamadas) >= 2


def test_el_plazo_de_una_llamada_reemplaza_al_del_cliente():
    c, t = cliente([ErrorApi(504)], timeout_s=2.0, costo_s=5.0)
    with pytest.raises(GenaiError, match=r'intentos en 6000 ms'):
        c.json('m', ['hola'], {}, timeout_s=6.0)


def test_un_intento_que_agota_el_plazo_no_se_reintenta():
    c, t = cliente([ErrorApi(504)], timeout_s=2.0, costo_s=5.0)
    with pytest.raises(GenaiError, match=r'\(1 intento en 2000 ms\)'):
        c.json('m', ['hola'], {})
    assert len(t.llamadas) == 1


@pytest.mark.parametrize('error', [ErrorApi(400), ErrorApi(429), ReadTimeout('lento')])
def test_otros_errores_no_se_reintentan(error):
    c, t = cliente([error, '{"ok": true}'])
    registro = []
    with pytest.raises(GenaiError):
        c.json('m', ['hola'], {}, registro=registro)
    assert len(t.llamadas) == 1
    assert registro[0]['codigo'] == ('timeout' if isinstance(error, ReadTimeout) else error.code)


# ---------------------------------------------------------------------- juez

@pytest.fixture
def prompts():
    return load_prompts(CONFIG)


def test_juez_pide_json_con_esquema_temperatura_cero_y_razonamiento(catalog, prompts):
    c, t = cliente(['{"objeto": "taza", "ambiguo": false, "reaccion": "¡Muy bien!"}'])
    juez = GenaiJudgeLLM(c, 'gemini-lite', prompts['juez'], razonamiento='minimal')
    r = juez.resolve('el pocillo', 'taza', catalog.terms())
    assert (r.objeto, r.ambiguo, r.reaccion) == ('taza', False, '¡Muy bien!')
    ll = t.llamadas[0]
    assert ll['modelo'] == 'gemini-lite' and ll['temperatura'] == 0
    assert ll['razonamiento'] == 'minimal'
    assert ll['esquema'] == esquema_juez(catalog.ids)
    assert ll['esquema']['properties']['objeto']['enum'][-1] is None
    assert '"el pocillo"' in ll['partes'][0] and 'taza: taza, pocillo' in ll['partes'][0]
    assert juez.modelo == 'gemini-lite' and juez.version_prompt == 'juez-v5'


def test_juez_registra_modelo_version_ms_y_error(catalog, prompts):
    c, _ = cliente([ErrorApi(503)], costo_s=0.6)
    judge = Judge(catalog, GenaiJudgeLLM(c, 'gemini-lite', prompts['juez']), llm_timeout_s=5)
    j = judge.judge('la pelota o la taza', 'taza')
    judge.close()
    assert j.veredicto.degradado and j.veredicto.revision and j.veredicto.metodo == 'exacto'
    info = j.juez_llm
    assert info['modelo'] == 'gemini-lite' and info['version_prompt'] == 'juez-v5'
    assert '503' in info['error'] and info['ms'] is not None


def test_juez_con_id_fuera_del_catalogo_cae_al_respaldo(catalog, prompts):
    c, _ = cliente(['{"objeto": "jirafa", "ambiguo": false, "reaccion": "x"}'])
    judge = Judge(catalog, GenaiJudgeLLM(c, 'm', prompts['juez']))
    j = judge.judge('la pelota o la muñeca', 'taza')
    judge.close()
    assert j.veredicto.degradado and 'fuera del catálogo' in j.juez_llm['error']


# ------------------------------------------------------------------- pista 2

def test_pista2_sin_imagen_con_intentos(prompts):
    c, t = cliente(['{"pista": "Sirve para el desayuno."}'])
    clue = GenaiClueLLM(c, 'gemini-lite', prompts['pista2'])
    r = GeneradorPista2(clue).generar('taza', ['roja', 'con asa'], 'Es roja.',
                                      ['la pelota', 'el dado'])
    assert r.texto == 'Sirve para el desayuno.'
    assert r.info['modelo'] == 'gemini-lite' and r.info['version_prompt'] == 'pista2-v1'
    assert r.info['error'] is None and r.info['respuesta_cruda']
    partes = t.llamadas[0]['partes']
    assert len(partes) == 1 and 'sin acertar: la pelota; el dado' in partes[0]
    assert 'rasgos: roja, con asa' in partes[0]


def test_pista2_que_falla_deja_el_error_para_la_regla(prompts):
    c, _ = cliente([ErrorApi(500)])
    r = GeneradorPista2(GenaiClueLLM(c, 'm', prompts['pista2'])).generar('taza', [], 'x', [])
    assert r.texto is None and '500' in r.info['error']


# ------------------------------------------------------------------- visión

def vision(respuestas, prompts):
    c, t = cliente(respuestas)
    v = GenaiVisionProvider(c, 'gemini-flash', prompts['deteccion'], 'gemini-flash-2',
                            prompts['pista1'], razonamiento_deteccion='low')
    return v, t


def test_deteccion_manda_imagen_y_filtra_lo_que_no_es_del_catalogo(catalog, prompts):
    crudo = json.dumps([{'id': 'taza', 'visible': True, 'box_2d': [10, 20, 300, 400]},
                        {'id': 'pelota', 'visible': True, 'box_2d': [1, 2]},
                        {'id': 'carro', 'visible': False},
                        {'id': 'jirafa', 'visible': True, 'box_2d': [1, 2, 3, 4]}])
    v, t = vision([crudo], prompts)
    dets = {d.id: d for d in v.detect('centro', Imagen(b'jpeg'), catalog)}
    assert set(dets) == set(catalog.ids)
    assert dets['taza'].visible and dets['taza'].box_2d == [10, 20, 300, 400]
    assert dets['pelota'].visible and dets['pelota'].box_2d is None
    assert not dets['carro'].visible and not dets['muneca'].visible
    ll = t.llamadas[0]
    assert isinstance(ll['partes'][0], Imagen) and ll['modelo'] == 'gemini-flash'
    assert ll['razonamiento'] == 'low' and 'taza: taza roja de cerámica' in ll['partes'][1]
    assert ll['esquema']['items']['properties']['id']['enum'] == catalog.ids
    assert v.modelo_deteccion == 'gemini-flash' and v.version_deteccion == 'deteccion-v1'


def test_sin_frame_no_llama_a_la_red(catalog, prompts):
    v, t = vision(['[]'], prompts)
    with pytest.raises(GenaiError, match='frame'):
        v.detect('centro', None, catalog)
    assert t.llamadas == []


def test_pista1_con_la_caja_y_su_modelo(catalog, prompts):
    v, t = vision(['{"rasgos": ["roja", "con asa", "brillante", "a", "b", "c"], '
                   '"pista": " Es roja y tiene asa. "}'], prompts)
    clues = v.clues('taza', 'centro', Imagen(b'jpeg'), [10, 20, 300, 400], catalog)
    assert clues == {'rasgos': ['roja', 'con asa', 'brillante', 'a', 'b'],
                     'pista': 'Es roja y tiene asa.', 'modelo': 'gemini-flash-2',
                     'version_prompt': 'pista1-v1'}
    assert 'caja [10, 20, 300, 400]' in t.llamadas[0]['partes'][1]
    assert t.llamadas[0]['modelo'] == 'gemini-flash-2'


def test_deteccion_que_no_es_lista_falla(catalog, prompts):
    v, _ = vision(['{"id": "taza"}'], prompts)
    with pytest.raises(GenaiError, match='lista'):
        v.detect('centro', Imagen(b'jpeg'), catalog)


# ---------------------------------------------------------------- preflight

def test_preflight_llama_con_el_modelo_de_cada_servicio(prompts):
    v, t = vision(['{"ok": true}'], prompts)
    ok, detalle = v.preflight()
    assert ok and 'gemini-flash' in detalle and 'gemini-flash-2' in detalle
    assert [ll['modelo'] for ll in t.llamadas] == ['gemini-flash', 'gemini-flash-2']


def test_preflight_reporta_el_fallo_sin_la_key(prompts):
    c, _ = cliente([ErrorApi(403, f'key {KEY} bloqueada')])
    ok, detalle = GenaiJudgeLLM(c, 'm', prompts['juez']).preflight()
    assert not ok and '403' in detalle and KEY not in detalle


# ------------------------------------------------------------------ fábrica

SESION = {'modelos': {'provider': 'genai', 'vision': 'v', 'pista1': 'p1', 'pista2': 'p2',
                      'juez': 'j', 'razonamiento': {'juez': 'Minimal', 'vision': 'low'}},
          'juez': {'llm_timeout_s': 1.5}}


def test_fabrica_genai_con_un_modelo_por_interfaz(monkeypatch):
    monkeypatch.setenv('GOOGLE_API_KEY', KEY)
    p = make_providers(SESION, CONFIG, transporte=Transporte(['{}']))
    assert p.nombre == 'genai'
    assert (p.vision.modelo_deteccion, p.vision.modelo) == ('v', 'p1')
    assert (p.clue_llm.modelo, p.judge_llm.modelo) == ('p2', 'j')
    assert p.judge_llm.razonamiento == 'minimal' and p.clue_llm.razonamiento is None
    assert p.vision.razonamiento_deteccion == 'low'
    assert p.vision.timeout_s == 1.5             # sin vision.timeout_s, el del juez


def test_la_vision_tiene_su_propio_plazo(monkeypatch):
    monkeypatch.setenv('GOOGLE_API_KEY', KEY)
    p = make_providers({**SESION, 'vision': {'timeout_s': 6}}, CONFIG,
                       transporte=Transporte(['{}']))
    assert p.vision.timeout_s == 6.0 and p.judge_llm.cliente.timeout_s == 1.5
    assert p.judge_llm.cliente.timeout_s == 1.5


def test_fabrica_genai_sin_key_falla_explicito(monkeypatch):
    for v in ('GOOGLE_API_KEY', 'GEMINI_API_KEY', 'GOOGLE_GENAI_USE_ENTERPRISE',
              'GOOGLE_GENAI_USE_VERTEXAI'):
        monkeypatch.delenv(v, raising=False)
    with pytest.raises(ProviderError, match='GOOGLE_API_KEY'):
        make_providers(SESION, CONFIG)


def test_falta_un_modelo():
    s = {'modelos': {'provider': 'genai', 'vision': 'v', 'juez': 'j'}}
    with pytest.raises(ProviderError, match='modelos.pista1, modelos.pista2'):
        modelos_por_interfaz(s)


@pytest.mark.parametrize('razon, msg', [({'juez': 'nada'}, 'no es uno de'),
                                        ({'stt': 'low'}, 'desconocidas'),
                                        ('low', 'debe ser')])
def test_razonamiento_invalido(razon, msg):
    s = {'modelos': dict(SESION['modelos'], razonamiento=razon)}
    with pytest.raises(ProviderError, match=msg):
        modelos_por_interfaz(s)


def test_session_yaml_tiene_un_modelo_por_interfaz():
    from veoveo.core.providers import load_session
    m = modelos_por_interfaz(load_session(os.path.join(CONFIG, 'session.yaml')))
    assert set(m) == {'vision', 'pista1', 'pista2', 'juez'}


def test_el_plazo_lo_impone_el_cliente_aunque_la_peticion_siga():
    """La API exige X-Server-Timeout >= 10 s: el plazo corto se corta en el cliente."""
    import threading
    import time
    soltar = threading.Event()

    class Lento:
        def generar(self, *a):
            soltar.wait(5)
            return '{"ok": true}'

    c = ClienteGemini(0.2, transporte=Lento(), env=ENV)
    registro = []
    t0 = time.monotonic()
    with pytest.raises(GenaiError, match=r'sin respuesta en 0.2 s \(1 intento\)'):
        c.json('m', ['hola'], {}, registro=registro)
    assert time.monotonic() - t0 < 1.0
    assert registro[0]['codigo'] == 'timeout'
    soltar.set()


# ------------------------------------------------------- respaldo ante un 429

def _con_respaldo(respuestas, respaldos, timeout_s=2.0, costo_s=0.1):
    reloj = Reloj()
    t = Transporte(respuestas, reloj, costo_s)
    c = ClienteGemini(timeout_s, transporte=t, env=ENV, reloj=reloj, dormir=reloj.dormir,
                      respaldos=respaldos)
    return c, t


def test_un_429_pasa_al_modelo_de_respaldo_sin_esperar():
    c, t = _con_respaldo([ErrorApi(429), '{"ok": true}'], {'lite-3.5': 'lite-3.1'})
    registro = []
    assert c.json('lite-3.5', ['x'], {}, registro=registro)[0] == '{"ok": true}'
    assert [l['modelo'] for l in t.llamadas] == ['lite-3.5', 'lite-3.1']
    assert [r['codigo'] for r in registro] == [429, None]
    assert [r['modelo'] for r in registro] == ['lite-3.5', 'lite-3.1']
    assert c.modelo_usado() == 'lite-3.1'


def test_la_cadena_de_respaldo_sigue_y_no_repite_modelos():
    c, t = _con_respaldo([ErrorApi(429)],
                         {'flash': 'lite-3.5', 'lite-3.5': 'lite-3.1', 'lite-3.1': 'flash'})
    with pytest.raises(GenaiError, match='429'):
        c.json('flash', ['x'], {})
    assert [l['modelo'] for l in t.llamadas] == ['flash', 'lite-3.5', 'lite-3.1']


def test_sin_respaldo_un_429_falla_sin_reintentar():
    c, t = _con_respaldo([ErrorApi(429)], {})
    with pytest.raises(GenaiError, match='429'):
        c.json('lite-3.5', ['x'], {})
    assert len(t.llamadas) == 1


def test_el_respaldo_respeta_el_plazo():
    c, t = _con_respaldo([ErrorApi(429)], {'a': 'b'}, timeout_s=0.5, costo_s=0.4)
    with pytest.raises(GenaiError):
        c.json('a', ['x'], {})
    assert len(t.llamadas) == 1     # tras 0,4 s no quedan los 0,3 s mínimos para otro intento


def test_un_503_no_cambia_de_modelo():
    c, t = _con_respaldo([ErrorApi(503), '{"ok": true}'], {'a': 'b'})
    c.json('a', ['x'], {})
    assert [l['modelo'] for l in t.llamadas] == ['a', 'a']


def test_respaldos_de_la_sesion_se_validan():
    from veoveo.core.providers import respaldos_de
    assert respaldos_de({'modelos': {'respaldo': {'a ': ' b'}}}) == {'a': 'b'}
    assert respaldos_de({}) == {}
    with pytest.raises(ProviderError, match='sí mismo'):
        respaldos_de({'modelos': {'respaldo': {'a': 'a'}}})
    with pytest.raises(ProviderError, match='respaldo'):
        respaldos_de({'modelos': {'respaldo': ['a', 'b']}})


def test_el_juez_registra_el_modelo_que_respondio(monkeypatch):
    monkeypatch.setenv('GOOGLE_API_KEY', KEY)
    sesion = {**SESION, 'modelos': {**SESION['modelos'], 'respaldo': {'j': 'j2'}}}
    resp = json.dumps({'objeto': None, 'ambiguo': False, 'reaccion': 'Sigue intentando.'})
    p = make_providers(sesion, CONFIG, transporte=Transporte([ErrorApi(429), resp]))
    p.judge_llm.resolve('algo', 'taza', {'taza': ['taza'], 'pelota': ['pelota']})
    assert p.judge_llm.ultimo_modelo == 'j2'
