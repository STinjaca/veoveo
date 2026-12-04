"""Filtro de tono (Cambios aprobados, punto 4): palabras prohibidas de
config/filtros.yaml y filtros de seguridad del proveedor. Si alguno se activa,
la reacción sale del banco con motivo_filtro: tono."""

import os
from types import SimpleNamespace

import pytest

from veoveo.core.clue_llm import GeneradorPista2, MockClueLLM
from veoveo.core.genai_provider import ClienteGemini, GenaiBloqueo, motivo_bloqueo
from veoveo.core.judge import Judge
from veoveo.core.judge_llm import BloqueoSeguridad, MockJudgeLLM
from veoveo.core.prompts import load_prompts
from veoveo.core.reacciones import MOTIVO_TONO, FiltroReacciones, Reacciones, load_prohibidas

CONFIG = os.path.join(os.path.dirname(__file__), '..', 'config')


@pytest.fixture
def prohibidas():
    return load_prohibidas(os.path.join(CONFIG, 'filtros.yaml'))


@pytest.fixture
def filtro(catalogo_real, prohibidas):
    return FiltroReacciones(catalogo_real, prohibidas=prohibidas)


def test_filtros_yaml_trae_la_lista(prohibidas):
    assert 'tonto' in prohibidas and 'ni lo intentes' in prohibidas


@pytest.mark.parametrize('texto', ['¡Qué TONTO, no era eso!', 'Eso fue estúpido.',
                                   'Ay, qué mal, sigan.', 'Ni lo intentes otra vez.'])
def test_palabra_prohibida_se_filtra_por_tono(filtro, texto):
    assert filtro.revisar(texto) == (False, MOTIVO_TONO)


@pytest.mark.parametrize('texto', ['¡Casi! Sigan intentando.', 'Qué tontería tan divertida.'])
def test_frases_amables_pasan(filtro, texto):
    """Palabra completa: "tontería" no es "tonto"."""
    assert filtro.revisar(texto) == (True, None)


def test_el_tono_gana_sobre_los_otros_motivos(filtro):
    assert filtro.revisar('Qué tonto, era la taza roja.')[1] == MOTIVO_TONO


def test_todas_las_frases_del_banco_pasan_el_filtro_de_tono(filtro):
    from veoveo.core.frases import load_frases
    guion, banco = load_frases(os.path.join(CONFIG, 'frases.yaml'), 0)
    for momento, frases in banco.frases.items():
        for f in frases:
            assert filtro.revisar(f.format(seat=1, nombre='Zoraida'))[1] != MOTIVO_TONO, f


def test_reaccion_con_palabra_prohibida_sale_del_banco(filtro, banco):
    r = Reacciones(filtro, banco).para('fallo', '¡Qué torpe! Sigue.')
    assert (r['fuente'], r['filtrada'], r['motivo_filtro']) == ('banco', True, 'tono')


def test_bloqueo_del_proveedor_sale_del_banco_con_motivo_tono(filtro, banco):
    r = Reacciones(filtro, banco).para('fallo', None, tono=True)
    assert (r['fuente'], r['filtrada'], r['motivo_filtro']) == ('banco', True, 'tono')


def test_el_prompt_del_juez_prohibe_burlarse():
    juez = load_prompts(CONFIG)['juez']
    assert juez.version == 'juez-v5'
    assert 'Nunca te burles ni comentes al estudiante.' in juez.plantilla


# --- Bloqueo de seguridad en el juez, la pista 2 y la máquina de estados -------------

def test_juez_bloqueado_decide_local_sin_degradar(catalogo_real, banco):
    j = Judge(catalogo_real, MockJudgeLLM(catalogo_real, banco, falla='bloqueo'))
    juicio = j.judge('el banano o la manzana', 'banano')
    v = juicio.veredicto
    assert juicio.tono and juicio.reaccion_llm is None
    assert (v.via, v.revision, v.degradado) == ('local', True, False)
    assert 'filtro de seguridad' in v.error and not juicio.juez_llm['degradado']


def test_fsm_reaccion_por_bloqueo_sale_del_banco_con_tono(catalogo_real):
    from test_fsm import events, hasta_escucha, make_degradable
    m, _ = make_degradable(catalogo_real, falla='bloqueo', modo='llm')
    hasta_escucha(m)
    eff = m.asr(m.turn_id, 'la pelota o el dado')
    reac = [e for e in events(eff, 'reaccion') if e['momento'] == 'fallo']
    assert reac and (reac[0]['fuente'], reac[0]['motivo_filtro']) == ('banco', 'tono')
    assert 'llm' not in m.ronda.alertas            # no es una caída de la red


def test_pista2_bloqueada_va_a_la_regla_como_filtrada(catalogo_real):
    from test_fsm import events, hasta_escucha, make, siguiente_turno, of
    import veoveo.core.fsm as F

    class Bloqueada(MockClueLLM):
        def generar(self, *a):
            raise BloqueoSeguridad('bloqueo simulado')

    r = GeneradorPista2(Bloqueada()).generar('taza', ['roja'], 'Es roja.', [])
    assert r.texto is None and r.info['bloqueada']
    m, _ = make(catalogo_real, modo='llm')
    hasta_escucha(m, clues={'rasgos': ['roja'], 'pista': 'Brilla mucho.'})
    eff = []
    for _ in range(3):
        if m._escuchando:
            eff = m.asr(m.turn_id, 'no sé qué es')
        if not of(eff, F.GenerarPista2):
            eff = siguiente_turno(m, eff) if not m._escuchando else eff
    pide, = of(eff, F.GenerarPista2)
    eff = m.pista2_lista(pide.token, None, r.info)
    p2, = events(eff, 'pista_generada')
    assert (p2['fuente'], p2['filtrada'], p2['degradado'], p2['motivo_filtro']) == (
        'regla', True, False, 'tono')
    assert 'bloqueada' not in p2


# --- Gemini: el bloqueo se reconoce y pasa como BloqueoSeguridad ---------------------

def _resp(block=None, fin=None):
    return SimpleNamespace(prompt_feedback=SimpleNamespace(block_reason=block) if block else None,
                           candidates=[SimpleNamespace(finish_reason=fin)] if fin else [])


@pytest.mark.parametrize('resp, esperado', [
    (_resp(block='SAFETY'), 'pregunta bloqueada (SAFETY)'),
    (_resp(fin='PROHIBITED_CONTENT'), 'respuesta bloqueada (PROHIBITED_CONTENT)'),
    (_resp(fin='STOP'), None),
    (_resp(block='BLOCKED_REASON_UNSPECIFIED', fin='STOP'), None),
])
def test_motivo_bloqueo(resp, esperado):
    assert motivo_bloqueo(resp) == esperado


def test_cliente_deja_pasar_el_bloqueo_sin_reintentar():
    class Transporte:
        llamadas = 0

        def generar(self, *a):
            Transporte.llamadas += 1
            raise GenaiBloqueo('respuesta bloqueada (SAFETY)')

    c = ClienteGemini(2.0, transporte=Transporte(), env={'GOOGLE_API_KEY': 'k' * 20})
    with pytest.raises(BloqueoSeguridad):
        c.json('m', ['hola'], {})
    assert Transporte.llamadas == 1
