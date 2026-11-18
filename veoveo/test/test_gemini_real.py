"""Pruebas reales contra Gemini: una llamada por interfaz con los modelos de
session.yaml. Solo corren con `make test-gemini` (marca `gemini`); `make test` y
colcon las saltan. Prueban que la integración funciona, no la latencia: el plazo es
largo a propósito (la latencia la mide `make probar-gemini`)."""

import os
from pathlib import Path

import pytest

from veoveo.core.genai_provider import Imagen
from veoveo.core.providers import load_session, make_providers

pytestmark = pytest.mark.gemini

CONFIG = Path(__file__).resolve().parents[1] / 'config'
IMAGEN = Path(__file__).resolve().parents[2] / 'scripts' / 'datos' / 'objetos_prueba.png'


@pytest.fixture(scope='module')
def prov():
    sesion = load_session(CONFIG / 'session.yaml')
    sesion['modelos']['provider'] = 'genai'
    sesion['juez']['llm_timeout_s'] = float(os.environ.get('VEOVEO_GEMINI_TIMEOUT_S', 30))
    return make_providers(sesion, CONFIG)


@pytest.fixture(scope='module')
def imagen():
    return Imagen(IMAGEN.read_bytes(), 'image/png')


def test_juez(prov, catalogo_real):
    r = prov.judge_llm.resolve('creo que es el pocillo', 'taza', catalogo_real.terms())
    assert r.objeto == 'taza' and not r.ambiguo and r.reaccion


def test_pista2(prov):
    r = prov.clue_llm.generar('taza', ['roja', 'con asa'], 'Es de color rojo.', ['la manzana'])
    assert r.pista and len(r.pista.split()) <= 15


def test_deteccion(prov, imagen, catalogo_real):
    vistos = {d.id for d in prov.vision.detect('centro', imagen, catalogo_real) if d.visible}
    assert {'manzana', 'dado', 'taza'} <= vistos


def test_pista1(prov, imagen, catalogo_real):
    c = prov.vision.clues('taza', 'centro', imagen, None, catalogo_real)
    assert c['pista'] and c['rasgos'] and c['modelo'] == prov.vision.modelo


def test_preflight(prov):
    for servicio in (prov.judge_llm, prov.clue_llm, prov.vision):
        ok, detalle = servicio.preflight()
        assert ok, detalle
