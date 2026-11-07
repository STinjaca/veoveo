import pytest

from veoveo.core.judge import Judge
from veoveo.core.judge_llm import JudgeLLM, MockJudgeLLM
from veoveo.core.text import normalize, similarity


class SpyLLM(JudgeLLM):
    def __init__(self, answer=None, exc=None):
        self.answer, self.exc, self.calls = answer, exc, []

    def resolve(self, text, candidates):
        self.calls.append((text, candidates))
        if self.exc:
            raise self.exc
        return self.answer


@pytest.fixture
def spy():
    return SpyLLM()


@pytest.fixture
def judge(catalog, spy):
    return Judge(catalog, spy, umbral_similitud=0.8)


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
    assert similarity('', '') == 1.0


# --- Rendición ---------------------------------------------------------------

@pytest.mark.parametrize('text', ['Nos rendimos', '¡Me rindo!', 'ya no sé', 'Díganos', 'bueno, nos rendimos ya'])
def test_rendicion(judge, spy, text):
    v = judge.judge(text, 'taza')
    assert (v.resultado, v.metodo, v.objeto) == ('rendicion', 'comando', None)
    assert spy.calls == []


# --- Exacto ------------------------------------------------------------------

@pytest.mark.parametrize('text', ['es la taza', 'Pocillo', 'la taza roja', 'CREO QUE ES UN MUG'])
def test_exacto_acierto(judge, spy, text):
    v = judge.judge(text, 'taza')
    assert (v.resultado, v.metodo, v.objeto) == ('acierto', 'exacto', 'taza')
    assert spy.calls == []


def test_exacto_multi_token(judge):
    v = judge.judge('el carro de juguete', 'carro')
    assert (v.resultado, v.metodo) == ('acierto', 'exacto')


def test_exacto_otro_objeto_es_fallo_sin_llm(judge, spy):
    v = judge.judge('la pelota', 'taza')
    assert (v.resultado, v.metodo, v.objeto) == ('fallo', 'exacto', 'pelota')
    assert spy.calls == []


def test_exacto_sinonimo_de_otro_objeto(judge, spy):
    v = judge.judge('un balón', 'taza')
    assert (v.resultado, v.metodo, v.objeto) == ('fallo', 'exacto', 'pelota')
    assert spy.calls == []


def test_exacto_gana_el_ultimo_mencionado(judge):
    assert judge.judge('la taza, no, la pelota', 'pelota').resultado == 'acierto'
    assert judge.judge('la taza, no, la pelota', 'taza').resultado == 'fallo'


# --- Similitud ---------------------------------------------------------------

def test_similitud_acierto(catalog, spy):
    j = Judge(catalog, spy, umbral_similitud=0.75)
    v = j.judge('la tasa', 'taza')
    assert (v.resultado, v.metodo, v.objeto) == ('acierto', 'similitud', 'taza')
    assert v.score == pytest.approx(0.75)
    assert spy.calls == []


def test_similitud_otro_objeto_es_fallo(judge, spy):
    v = judge.judge('pelotta', 'taza')
    assert (v.resultado, v.metodo, v.objeto) == ('fallo', 'similitud', 'pelota')
    assert v.score >= 0.8
    assert spy.calls == []


def test_similitud_bajo_umbral_pasa_al_llm(judge, spy):
    v = judge.judge('la tasa', 'taza')  # 0.75 < 0.8
    assert v.metodo == 'llm'
    assert len(spy.calls) == 1


# --- Fallback a JudgeLLM -----------------------------------------------------

def test_llm_mock_devuelve_null_y_es_fallo(catalog):
    v = Judge(catalog, MockJudgeLLM()).judge('el recipiente del café', 'taza')
    assert (v.resultado, v.metodo, v.objeto, v.error) == ('fallo', 'llm', None, None)


def test_llm_recibe_texto_original_y_todo_el_catalogo(judge, spy):
    judge.judge('el recipiente del café', 'taza')
    text, candidates = spy.calls[0]
    assert text == 'el recipiente del café'
    assert set(candidates) == {'taza', 'pelota', 'carro', 'muneca'}
    assert candidates['taza'] == ['taza', 'pocillo', 'mug', 'vaso']


def test_llm_acierto(catalog):
    v = Judge(catalog, SpyLLM('taza')).judge('el recipiente del café', 'taza')
    assert (v.resultado, v.metodo, v.objeto) == ('acierto', 'llm', 'taza')


def test_llm_otro_objeto_es_fallo(catalog):
    v = Judge(catalog, SpyLLM('pelota')).judge('lo que rebota', 'taza')
    assert (v.resultado, v.metodo, v.objeto) == ('fallo', 'llm', 'pelota')


def test_llm_id_fuera_del_catalogo_es_fallo(catalog):
    v = Judge(catalog, SpyLLM('jirafa')).judge('algo raro', 'taza')
    assert (v.resultado, v.metodo, v.objeto) == ('fallo', 'llm', None)
    assert 'jirafa' in v.error


def test_llm_excepcion_es_fallo_sin_caerse(catalog):
    v = Judge(catalog, SpyLLM(exc=TimeoutError('sin red'))).judge('algo raro', 'taza')
    assert (v.resultado, v.metodo, v.objeto) == ('fallo', 'llm', None)
    assert 'TimeoutError' in v.error


def test_texto_vacio_va_al_llm(judge, spy):
    v = judge.judge('', 'taza')
    assert (v.resultado, v.metodo) == ('fallo', 'llm')


# --- Veredicto ---------------------------------------------------------------

def test_ms_juez_con_reloj_inyectado(catalog):
    ticks = iter([10.0, 10.25])
    v = Judge(catalog, MockJudgeLLM(), clock=lambda: next(ticks)).judge('taza', 'taza')
    assert v.ms_juez == pytest.approx(250.0)
    assert v.texto_norm == 'taza'


# --- Con el catálogo real ----------------------------------------------------

@pytest.mark.parametrize('text, target, resultado, metodo, objeto', [
    ('creo que es la cuchara', 'cuchara_de_palo', 'acierto', 'exacto', 'cuchara_de_palo'),
    ('un reloj', 'reloj_despertador', 'acierto', 'exacto', 'reloj_despertador'),
    ('el plátano', 'banano', 'acierto', 'exacto', 'banano'),
    ('la cachucha', 'taza', 'fallo', 'exacto', 'gorra'),
    ('la olla', 'taza', 'fallo', 'exacto', 'olla'),
    ('zapatila', 'zapato', 'acierto', 'similitud', 'zapato'),
    ('nos rendimos', 'dado', 'rendicion', 'comando', None),
])
def test_juez_con_catalogo_real(catalogo_real, text, target, resultado, metodo, objeto):
    v = Judge(catalogo_real, MockJudgeLLM(), umbral_similitud=0.8).judge(text, target)
    assert (v.resultado, v.metodo, v.objeto) == (resultado, metodo, objeto)
