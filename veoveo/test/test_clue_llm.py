import threading

import pytest

from veoveo.core.clue_llm import (ClueLLM, GeneradorPista2, MockClueLLM, PistaInvalida,
                                  PistaRespuesta, parse_pista)
from veoveo.core.reacciones import FiltroPistas


def test_mock_usa_un_rasgo_que_la_pista1_no_dijo():
    r = MockClueLLM().generar('taza', ['morada', 'con oreja'], 'Es morada y brillante.', ['la pelota'])
    assert r.pista == 'Fíjense en esto: es con oreja.'
    assert MockClueLLM().generar('taza', [], 'x', []).pista == 'Piensen en algo que no han dicho.'


def test_mock_fallas():
    with pytest.raises(ConnectionError):
        MockClueLLM(falla='error').generar('taza', [], 'x', [])


@pytest.mark.parametrize('crudo', ['nada', '{}', '{"pista": ""}', '{"pista": 3}'])
def test_pista_invalida(crudo):
    with pytest.raises(PistaInvalida):
        parse_pista(crudo)


def test_generador_ok_registra_modelo_y_ms():
    r = GeneradorPista2(MockClueLLM(version_prompt='pista2-v1')).generar(
        'taza', ['con oreja'], 'Es morada.', ['la pelota'])
    assert r.texto and r.info['modelo'] == 'mock' and r.info['version_prompt'] == 'pista2-v1'
    assert r.info['error'] is None and r.info['ms'] >= 0 and r.info['respuesta_cruda']


def test_generador_con_falla_o_timeout_devuelve_none():
    assert GeneradorPista2(MockClueLLM(falla='error')).generar('t', [], 'x', []).texto is None

    class Lento(ClueLLM):
        def __init__(self):
            self.ev = threading.Event()

        def generar(self, *a):
            self.ev.wait(5)
            return PistaRespuesta('tarde', '{}')
    lento = Lento()
    r = GeneradorPista2(lento, timeout_s=0.05).generar('t', [], 'x', [])
    lento.ev.set()
    assert r.texto is None and 'sin respuesta' in r.info['error']


# --- Filtro de pistas ---------------------------------------------------------

@pytest.fixture
def filtro(catalogo_real):
    return FiltroPistas(catalogo_real)


@pytest.mark.parametrize('pista', ['Es de un color oscuro.', 'Brilla con la luz.', 'Es roja y redonda.'])
def test_pistas_limpias_pasan(filtro, pista):
    assert filtro.revisar(pista) == (True, None)     # colores y formas sí están permitidos


@pytest.mark.parametrize('pista, motivo', [
    ('Parecida a una pelota.', 'pelota'),
    ('Como un pocillo.', 'pocillo'),
    ('Empieza con la letra T.', 'letra T'),
    ('Su nombre lleva la B.', 'letra B'),
])
def test_pistas_que_dan_la_respuesta_se_filtran(filtro, pista, motivo):
    ok, por = filtro.revisar(pista)
    assert not ok and motivo in por


def test_mock_falla_pista_con_letra_la_rechaza_el_filtro(catalogo_real):
    r = MockClueLLM(falla='pista_con_letra').generar('taza', ['roja'], 'Es roja.', [])
    assert r.pista == 'Empieza con la letra T.'
    assert FiltroPistas(catalogo_real).revisar(r.pista)[0] is False
