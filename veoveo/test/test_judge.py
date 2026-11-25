import json
import threading

import pytest

from veoveo.core.judge import Judge, tiene_negacion
from veoveo.core.judge_llm import (BloqueoSeguridad, JudgeLLM, LLMRespuesta, LLMRespuestaInvalida,
                                   MockJudgeLLM, parse_respuesta)
from veoveo.core.text import normalize, similarity



def resp(objeto, ambiguo=False, reaccion='¡Bien!'):
    crudo = json.dumps({'objeto': objeto, 'ambiguo': ambiguo, 'reaccion': reaccion})
    return LLMRespuesta(objeto, ambiguo, reaccion, crudo)


class SpyLLM(JudgeLLM):
    modelo = 'spy'
    version_prompt = 'juez-test'

    def __init__(self, answer=None, exc=None, bloquear=False):
        self.answer, self.exc, self.calls = answer, exc, []
        self.liberar = threading.Event()
        self.bloquear = bloquear

    def resolve(self, text, target_id, candidates):
        self.calls.append((text, target_id, candidates))
        if self.bloquear:
            self.liberar.wait(5)
        if self.exc:
            raise self.exc
        return self.answer


def judge_con(catalog, llm, **kw):
    return Judge(catalog, llm, umbral_similitud=kw.pop('umbral', 0.8),
                 llm_timeout_s=kw.pop('timeout', 1.0), **kw)


# --- Normalización -----------------------------------------------------------

@pytest.mark.parametrize('raw, expected', [
    ('¡Es el BALÓN!', 'balon'),
    ('creo que es la taza', 'taza'),
    ('Creo que... ¿una muñeca?', 'muneca'),
    ('  la   TAZA   roja ', 'taza roja'),
    ('Ya no sé', 'ya no se'),
    ('', ''),
])
def test_normalize(raw, expected):
    assert normalize(raw) == expected


def test_normalize_no_quita_muletillas_dentro_de_palabras():
    assert normalize('elefante unicornio') == 'elefante unicornio'


def test_similarity_bounds():
    assert similarity('taza', 'taza') == 1.0
    assert similarity('taza', 'tasa') == 0.75


# --- Comandos: deterministas y sin LLM ---------------------------------------

@pytest.mark.parametrize('text', ['Nos rendimos', '¡Me rindo!', 'ya no sé', 'Díganos'])
def test_rendicion_sin_llamar_al_llm(catalog, text):
    spy = SpyLLM(resp('taza'))
    j = judge_con(catalog, spy).judge(text, 'taza')
    assert (j.veredicto.resultado, j.veredicto.metodo) == ('rendicion', 'comando')
    assert j.juez_llm is None and j.reaccion_llm is None and spy.calls == []


# --- El LLM decide ------------------------------------------------------------

@pytest.mark.parametrize('respuesta, resultado, objeto', [
    (resp('taza'), 'acierto', 'taza'),
    (resp('pelota'), 'fallo', 'pelota'),
    (resp(None), 'fallo', None),
    (resp(None, ambiguo=True), 'ambiguo', None),
    (resp('taza', ambiguo=True), 'ambiguo', None),
])
def test_el_llm_decide(catalog, respuesta, resultado, objeto):
    j = judge_con(catalog, SpyLLM(respuesta)).judge('algo', 'taza')
    v = j.veredicto
    assert (v.resultado, v.metodo, v.objeto, v.degradado, v.revision) == (
        resultado, 'llm', objeto, False, False)
    assert j.reaccion_llm == '¡Bien!'


def test_el_llm_entiende_lo_que_la_comparacion_local_no_encuentra(catalog):
    j = judge_con(catalog, SpyLLM(resp('taza'))).judge('el recipiente del café', 'taza')
    assert (j.veredicto.resultado, j.veredicto.via) == ('acierto', 'llm')
    assert j.juez_llm['veredicto_determinista']['candidatos'] == []


def test_el_llm_recibe_texto_objetivo_y_todo_el_catalogo(catalog):
    spy = SpyLLM(resp('taza'))
    judge_con(catalog, spy).judge('el recipiente del café', 'taza')
    text, target, candidates = spy.calls[0]
    assert (text, target) == ('el recipiente del café', 'taza')
    assert set(candidates) == {'taza', 'pelota', 'carro', 'muneca'}


def test_evento_juez_llm_completo(catalog):
    j = judge_con(catalog, SpyLLM(resp('taza', ambiguo=True))).judge('la taza o la pelota', 'taza')
    info = j.juez_llm
    assert info['modelo'] == 'spy' and info['version_prompt'] == 'juez-test'
    assert json.loads(info['respuesta_cruda'])['objeto'] == 'taza'
    assert info['ms'] >= 0 and info['ambiguo'] is True and info['acuerdo'] is False
    assert info['veredicto_determinista'] == {
        'objeto': 'pelota', 'metodo': 'exacto', 'score': None,
        'mencionados': ['taza', 'pelota'], 'candidatos': ['taza', 'pelota']}
    assert info['degradado'] is False and info['error'] is None


# --- Juez híbrido: un solo candidato decide la comparación local -----------------

@pytest.mark.parametrize('text, objeto, metodo, resultado', [
    ('es la taza', 'taza', 'exacto', 'acierto'),
    ('Pocillo', 'taza', 'exacto', 'acierto'),
    ('el carro de juguete', 'carro', 'exacto', 'fallo'),
    ('pelotta', 'pelota', 'similitud', 'fallo'),
])
def test_un_solo_candidato_decide_local_sin_llamar_al_llm(catalog, text, objeto, metodo,
                                                          resultado):
    spy = SpyLLM(resp('muneca'))
    j = judge_con(catalog, spy).judge(text, 'taza')
    v = j.veredicto
    assert (v.resultado, v.metodo, v.objeto, v.via) == (resultado, metodo, objeto, 'local')
    assert not v.degradado and not v.revision
    assert spy.calls == [] and j.juez_llm is None and j.reaccion_llm is None


# --- Negaciones: van al LLM aunque haya un solo candidato -----------------------

@pytest.mark.parametrize('text', ['no es la taza', 'ni la taza', 'tampoco el pocillo',
                                  'No, la taza no'])
def test_negacion_con_un_solo_candidato_va_al_llm(catalog, text):
    spy = SpyLLM(resp(None))
    j = judge_con(catalog, spy).judge(text, 'taza')
    v = j.veredicto
    assert len(spy.calls) == 1
    assert (v.resultado, v.metodo, v.via) == ('fallo', 'llm', 'llm')
    assert j.juez_llm['veredicto_determinista']['candidatos'] == ['taza']


@pytest.mark.parametrize('text', ['nota la taza', 'el nido', 'notable taza'])
def test_negacion_es_palabra_completa(catalog, text):
    """"nota" o "nido" no son negaciones: el intento sigue siendo local."""
    assert not tiene_negacion(text)


@pytest.mark.parametrize('falla', [ConnectionError('sin red'), 'timeout'])
def test_negacion_con_llm_caido_es_fallo_para_revision(catalog, falla):
    if falla == 'timeout':
        spy, kw = SpyLLM(resp('taza'), bloquear=True), {'timeout': 0.05}
    else:
        spy, kw = SpyLLM(exc=falla), {}
    v = judge_con(catalog, spy, **kw).judge('no es la taza', 'taza').veredicto
    spy.liberar.set()
    assert (v.resultado, v.objeto, v.via) == ('fallo', None, 'local')
    assert v.revision and v.degradado and v.error


def test_negacion_con_bloqueo_es_fallo_para_revision_sin_degradar(catalog):
    j = judge_con(catalog, SpyLLM(exc=BloqueoSeguridad('SAFETY'))).judge('no es la taza', 'taza')
    v = j.veredicto
    assert (v.resultado, v.via, v.revision, v.degradado, j.tono) == (
        'fallo', 'local', True, False, True)


def test_negacion_en_puesto_sin_registro_es_fallo_para_revision(catalog):
    spy = SpyLLM(resp('taza'))
    v = judge_con(catalog, spy).judge('no es la taza', 'taza', solo_local=True).veredicto
    assert (v.resultado, v.objeto, v.via, v.revision, v.degradado) == (
        'fallo', None, 'local', True, False)
    assert spy.calls == []


@pytest.mark.parametrize('text', ['la taza o la pelota', 'la taza, no, la pelota',
                                  'el recipiente del café', 'algo raro'])
def test_varios_candidatos_o_ninguno_van_al_llm(catalog, text):
    spy = SpyLLM(resp(None, ambiguo=True))
    j = judge_con(catalog, spy).judge(text, 'taza')
    assert len(spy.calls) == 1
    assert (j.veredicto.resultado, j.veredicto.metodo, j.veredicto.via) == ('ambiguo', 'llm', 'llm')


def test_varios_candidatos_por_similitud_van_al_llm(catalog):
    # Ninguno exacto, pero dos pasan el umbral: "munecca" (0,86) y "tasa" (0,75).
    spy = SpyLLM(resp('pelota'))
    j = judge_con(catalog, spy, umbral=0.7).judge('tasa o munecca', 'taza')
    assert j.juez_llm['veredicto_determinista']['candidatos'] == ['muneca', 'taza']
    assert j.veredicto.via == 'llm' and len(spy.calls) == 1


def test_determinista_lista_los_mencionados_en_orden(catalog):
    j = judge_con(catalog, SpyLLM(resp(None, ambiguo=True))).judge('la taza o la pelota', 'taza')
    assert j.juez_llm['veredicto_determinista']['mencionados'] == ['taza', 'pelota']


# --- Puestos sin registro: nunca van al LLM ----------------------------------

@pytest.mark.parametrize('text, resultado, objeto', [
    ('es la taza', 'acierto', 'taza'),
    ('la pelota', 'fallo', 'pelota'),
])
def test_sin_registro_decide_local(catalog, text, resultado, objeto):
    spy = SpyLLM(resp('muneca'))
    v = judge_con(catalog, spy).judge(text, 'taza', solo_local=True).veredicto
    assert (v.resultado, v.objeto, v.via, v.revision) == (resultado, objeto, 'local', False)
    assert spy.calls == []


@pytest.mark.parametrize('text', ['la taza o la pelota', 'el recipiente del café'])
def test_sin_registro_sin_decision_local_es_fallo_para_revision(catalog, text):
    spy = SpyLLM(resp('taza'))
    j = judge_con(catalog, spy).judge(text, 'taza', solo_local=True)
    v = j.veredicto
    assert (v.resultado, v.objeto, v.via, v.revision, v.degradado) == (
        'fallo', None, 'local', True, False)
    assert spy.calls == [] and j.juez_llm is None and j.reaccion_llm is None


def test_sin_registro_sin_red_decide_igual(catalog):
    spy = SpyLLM(exc=ConnectionError('sin red'))
    v = judge_con(catalog, spy).judge('es la taza', 'taza', solo_local=True).veredicto
    assert (v.resultado, v.via, v.degradado) == ('acierto', 'local', False) and spy.calls == []


# --- Respaldo: el LLM falla o no responde ------------------------------------

def test_llm_caido_decide_la_comparacion_local_degradado_y_para_revision(catalog):
    j = judge_con(catalog, SpyLLM(exc=ConnectionError('sin red'))).judge(
        'la taza o la pelota', 'taza')
    v = j.veredicto
    assert (v.resultado, v.metodo, v.objeto, v.via) == ('fallo', 'exacto', 'pelota', 'local')
    assert v.degradado and v.revision and 'ConnectionError' in v.error
    assert j.reaccion_llm is None
    assert j.juez_llm['degradado'] and j.juez_llm['respuesta_cruda'] is None
    assert j.juez_llm['acuerdo'] is None


def test_llm_caido_sin_coincidencia_es_fallo_determinista(catalog):
    v = judge_con(catalog, SpyLLM(exc=TimeoutError())).judge('algo raro', 'taza').veredicto
    assert (v.resultado, v.metodo, v.objeto, v.degradado) == ('fallo', 'determinista', None, True)


def test_llm_lento_vence_el_timeout(catalog):
    spy = SpyLLM(resp('pelota'), bloquear=True)
    j = judge_con(catalog, spy, timeout=0.05).judge('la pelota o la taza', 'taza')
    spy.liberar.set()
    assert j.veredicto.degradado and 'sin respuesta en 0.05 s' in j.veredicto.error
    assert j.veredicto.resultado == 'acierto'          # decidió la comparación local


def test_llm_con_id_fuera_del_catalogo_usa_el_respaldo(catalog):
    v = judge_con(catalog, SpyLLM(resp('jirafa'))).judge('la pelota o la taza', 'taza').veredicto
    assert v.degradado and 'jirafa' in v.error and v.resultado == 'acierto'


@pytest.mark.parametrize('crudo', ['no es json', '[1]', '{"ambiguo": true}', '{"objeto": 3}'])
def test_respuesta_invalida(crudo):
    with pytest.raises(LLMRespuestaInvalida):
        parse_respuesta(crudo)


def test_respuesta_valida_con_campos_faltantes():
    r = parse_respuesta('{"objeto": null}')
    assert (r.objeto, r.ambiguo, r.reaccion) == (None, False, '')


def test_ms_juez_con_reloj_inyectado(catalog):
    ticks = iter([10.0, 10.25])
    j = Judge(catalog, SpyLLM(resp('taza')), clock=lambda: next(ticks))
    assert j.judge('es la taza', 'taza').veredicto.ms_juez == pytest.approx(250.0)


# --- Mock del LLM: simula sin red ----------------------------------------------

def test_mock_simula_acierto_fallo_y_ambiguo(catalog, banco):
    llm = MockJudgeLLM(catalog, banco)
    j = judge_con(catalog, llm)
    a = j.judge('el recipiente del café', 'taza')        # ninguno local: va al mock
    assert (a.veredicto.resultado, a.veredicto.metodo, a.reaccion_llm) == (
        'fallo', 'llm', 'frase de fallo')
    amb = j.judge('la taza o la pelota', 'taza')
    assert (amb.veredicto.resultado, amb.reaccion_llm) == ('ambiguo', 'frase de ambiguo')
    assert amb.juez_llm['modelo'] == 'mock'


def test_mock_falla_error_y_lento(catalog, banco):
    caido = judge_con(catalog, MockJudgeLLM(catalog, banco, falla='error'))
    assert caido.judge('la taza o la pelota', 'taza').veredicto.degradado
    lento = judge_con(catalog, MockJudgeLLM(catalog, banco, falla='lento', lento_s=0.5),
                      timeout=0.05)
    v = lento.judge('la taza o la pelota', 'taza').veredicto
    assert v.degradado and 'sin respuesta' in v.error


def test_mock_preflight_omitido(catalog, banco):
    ok, detalle = MockJudgeLLM(catalog, banco).preflight()
    assert ok and 'omitido' in detalle


# --- Con el catálogo real y el mock ------------------------------------------

@pytest.mark.parametrize('text, target, resultado, objeto', [
    ('creo que es la cuchara', 'cuchara_de_palo', 'acierto', 'cuchara_de_palo'),
    ('un reloj', 'reloj_despertador', 'acierto', 'reloj_despertador'),
    ('el plátano', 'banano', 'acierto', 'banano'),
    ('la cachucha', 'taza', 'fallo', 'gorra'),
    ('zapatila', 'zapato', 'acierto', 'zapato'),
    ('el banano o la manzana', 'banano', 'ambiguo', None),
    ('nos rendimos', 'dado', 'rendicion', None),
])
def test_juez_con_catalogo_real(catalogo_real, banco, text, target, resultado, objeto):
    v = judge_con(catalogo_real, MockJudgeLLM(catalogo_real, banco)).judge(text, target).veredicto
    assert (v.resultado, v.objeto) == (resultado, objeto)


# --- Tramo afirmado: "no es X, es Y" en el respaldo local -------------------------

from pathlib import Path  # noqa: E402

import yaml  # noqa: E402

from veoveo.core.judge import tramo_afirmado  # noqa: E402

CASOS_NEGACION = yaml.safe_load((Path(__file__).resolve().parents[2] / 'scripts' / 'datos'
                                 / 'juez_negaciones.yaml').read_text(encoding='utf-8'))


@pytest.mark.parametrize('texto, tramo', [
    ('no es la taza, es el balón', 'el balon'),
    ('no es la manzana sino la taza', 'la taza'),
    ('la pelota no, la taza', 'la taza'),
    ('no, no, es el reloj', 'es el reloj'),
    ('no es la taza, es la pelota… no, la taza', 'la taza'),
    ('no es la taza', None),
    ('ni la taza ni la olla', None),
    ('no sé si es la taza o la jarra', None),
    ('no, ', None),
])
def test_tramo_afirmado(texto, tramo):
    assert tramo_afirmado(texto) == tramo


def test_el_conjunto_de_negaciones_tiene_31_casos_con_esperado_y_local():
    casos = CASOS_NEGACION['casos']
    assert CASOS_NEGACION['objetivo'] == 'taza' and len(casos) == 31
    assert all({'texto', 'esperado', 'local'} <= set(c) for c in casos)


@pytest.mark.parametrize('caso', CASOS_NEGACION['casos'], ids=lambda c: c['texto'])
def test_con_el_llm_caido_decide_el_tramo_afirmado_para_revision(catalogo_real, caso):
    """Sin LLM, cada caso del conjunto da lo que dice su campo `local`. Los que tienen un
    solo candidato y ninguna negación los decide la comparación local sin llamar al LLM;
    los demás caen al respaldo, degradado y para revisión."""
    spy = SpyLLM(exc=ConnectionError('sin red'))
    j = Judge(catalogo_real, spy, umbral_similitud=0.8, llm_timeout_s=1.0)
    v = j.judge(caso['texto'], CASOS_NEGACION['objetivo']).veredicto
    al_llm = bool(spy.calls)
    assert (v.objeto, v.via, v.revision, v.degradado) == (caso['local'], 'local', al_llm, al_llm)
    esperado = 'fallo' if caso['local'] != CASOS_NEGACION['objetivo'] else 'acierto'
    assert v.resultado == esperado


def test_las_negaciones_siguen_yendo_al_llm_aunque_haya_tramo(catalogo_real):
    spy = SpyLLM(resp('pelota'))
    j = Judge(catalogo_real, spy, umbral_similitud=0.8, llm_timeout_s=1.0)
    v = j.judge('no es la taza, es el balón', 'taza').veredicto
    assert len(spy.calls) == 1 and (v.via, v.objeto, v.resultado) == ('llm', 'pelota', 'fallo')


def test_puesto_sin_registro_con_tramo_afirmado_decide_local_para_revision(catalogo_real):
    spy = SpyLLM(resp('taza'))
    j = Judge(catalogo_real, spy, umbral_similitud=0.8, llm_timeout_s=1.0)
    v = j.judge('no es la pelota, es la taza', 'taza', solo_local=True).veredicto
    assert (v.resultado, v.objeto, v.via, v.revision) == ('acierto', 'taza', 'local', True)
    assert spy.calls == []


def test_el_prompt_del_juez_v4_trae_la_regla_de_descartar_y_afirmar():
    p = yaml.safe_load((Path(__file__).resolve().parents[1] / 'config' / 'prompts'
                        / 'juez.yaml').read_text(encoding='utf-8'))
    assert p['version'] == 'juez-v5'
    texto = p['plantilla']
    for frase in ('no es X, es Y', 'sino Y', 'cuenta solo el que afirma',
                  'Un objeto negado no cuenta como nombrado', 'ni siquiera del que dijo',
                  'Si después de descartar duda entre dos o más', 'no elijas ninguno'):
        assert frase in texto, frase
