import os

import pytest
import yaml

from veoveo.core.frases import MOMENTOS, BancoError, BancoFrases, load_banco
from veoveo.core.reacciones import FiltroReacciones, Reacciones

CONFIG = os.path.join(os.path.dirname(__file__), '..', 'config')


@pytest.fixture
def filtro(catalogo_real):
    return FiltroReacciones(catalogo_real)


# --- Filtro -------------------------------------------------------------------

@pytest.mark.parametrize('texto', [
    '¡Muy bien!', '¡Casi! Sigan intentando.', '¿Quién se anima?', 'O tal vez otra cosa.',
    'Esa no es, pero vamos bien.',
])
def test_frases_limpias_pasan(filtro, texto):
    assert filtro.revisar(texto) == (True, None)


@pytest.mark.parametrize('texto, motivo', [
    ('Casi, era el plátano', 'platano'),          # sinónimo
    ('¡No es la cuchara de palo!', 'cuchara'),    # nombre de varias palabras
    ('Es roja como un tomate', 'roja'),           # color
    ('Son rojos', 'rojos'),                       # color en otro género y número
    ('Pista: es de metal', 'metal'),              # material
    ('Algo redondo, ¿no?', 'redondo'),            # forma
    ('Empieza con la T', 'letra T'),              # letra
    ('Piensen en la letra b', 'letra B'),
    ('uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece', '12 palabras'),
])
def test_frases_que_dan_pistas_se_descartan(filtro, texto, motivo):
    ok, por = filtro.revisar(texto)
    assert not ok and motivo in por


def test_todas_las_frases_del_banco_pasan_el_filtro(filtro):
    with open(os.path.join(CONFIG, 'frases.yaml'), encoding='utf-8') as f:
        frases = yaml.safe_load(f)
    for momento, lista in frases.items():
        for frase in lista:
            assert filtro.revisar(frase.format(seat=7)) == (True, None), (momento, frase)


# --- Banco --------------------------------------------------------------------

def test_banco_real_tiene_todos_los_momentos_y_varias_frases():
    b = load_banco(os.path.join(CONFIG, 'frases.yaml'), semilla=3)
    for m in MOMENTOS:
        assert len(b.frases[m]) >= 2, m
    texto, _ = b.elegir('anuncio', seat=12)
    assert '12' in texto


def test_banco_con_semilla_es_reproducible():
    frases = {m: [f'{m} {i}' for i in range(5)] for m in MOMENTOS}
    a, b = BancoFrases(frases, 42), BancoFrases(frases, 42)
    assert [a.elegir('fallo') for _ in range(10)] == [b.elegir('fallo') for _ in range(10)]
    assert a.semilla == 42


def test_banco_sin_semilla_elige_una_y_la_expone():
    b = BancoFrases({m: ['x'] for m in MOMENTOS})
    assert isinstance(b.semilla, int)


def test_banco_incompleto_falla():
    with pytest.raises(BancoError, match='timeout'):
        BancoFrases({m: ['x'] for m in MOMENTOS if m != 'timeout'})


# --- Reacciones ---------------------------------------------------------------

def test_reaccion_del_llm_limpia(filtro, banco):
    r = Reacciones(filtro, banco).para('fallo', '¡Casi! Sigan.')
    assert r == {'texto': '¡Casi! Sigan.', 'fuente': 'llm', 'filtrada': False, 'momento': 'fallo'}


def test_reaccion_del_llm_filtrada_cae_al_banco(filtro, banco):
    r = Reacciones(filtro, banco).para('fallo', 'Casi, no es la taza')
    assert (r['fuente'], r['filtrada'], r['texto']) == ('banco', True, 'frase de fallo')
    assert 'taza' in r['motivo_filtro'] and r['semilla'] == banco.semilla and r['indice'] == 0


def test_sin_llm_sale_del_banco(filtro, banco):
    r = Reacciones(filtro, banco).para('anuncio', seat=4)
    assert (r['fuente'], r['filtrada'], r['texto']) == ('banco', False, 'frase de anuncio 4')
