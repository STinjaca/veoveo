import os

import pytest
import yaml

from veoveo.core.frases import (MOMENTOS, OPCIONALES, BancoError, BancoFrases, Guion, load_banco,
                                load_frases)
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


def test_todas_las_frases_del_guion_y_del_banco_pasan_el_filtro(filtro):
    with open(os.path.join(CONFIG, 'frases.yaml'), encoding='utf-8') as f:
        frases = yaml.safe_load(f)
    assert set(frases) == {'guion', 'banco', 'muletillas'}
    revisadas = 0
    for frase in frases['muletillas']:
        assert filtro.revisar(frase) == (True, None), ('muletillas', frase)
    for momento, frase in frases['guion'].items():
        assert filtro.revisar(frase.format(seat=7, nombre='Zoraida')) == (True, None), ('guion', momento, frase)
        revisadas += 1
    for momento, lista in frases['banco'].items():
        for frase in lista:
            assert filtro.revisar(frase.format(seat=7, nombre='Zoraida')) == (True, None), ('banco', momento, frase)
            revisadas += 1
    assert revisadas >= 2 * len(MOMENTOS)


# --- Banco --------------------------------------------------------------------

def test_frases_reales_guion_fijo_y_banco_con_varias():
    guion, b = load_frases(os.path.join(CONFIG, 'frases.yaml'), semilla=3)
    assert set(guion.frases) == set(MOMENTOS) | set(OPCIONALES)
    assert all(isinstance(t, str) for t in guion.frases.values())
    assert load_banco(os.path.join(CONFIG, 'frases.yaml'), 3).frases == b.frases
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


def test_guion_incompleto_o_con_listas_falla():
    with pytest.raises(BancoError, match='pensando'):
        Guion({m: 'x' for m in MOMENTOS if m != 'pensando'})
    with pytest.raises(BancoError):
        Guion({m: ['x'] for m in MOMENTOS})


def test_en_guion_la_frase_es_fija_y_se_ignora_el_llm(filtro, banco):
    g = Guion({m: f'fija {m}' + (' {seat}' if m == 'anuncio' else '') for m in MOMENTOS})
    r = Reacciones(filtro, banco, g)
    assert r.para('fallo', '¡Casi! Sigan.', modo='guion') == {
        'texto': 'fija fallo', 'fuente': 'guion', 'filtrada': False, 'momento': 'fallo'}
    assert r.para('anuncio', modo='guion', seat=9)['texto'] == 'fija anuncio 9'
    assert [r.para('acierto', modo='guion')['texto'] for _ in range(5)] == ['fija acierto'] * 5


def test_anuncio_nombre_es_opcional_y_siempre_lleva_el_marcador():
    """Sin `anuncio_nombre` en el yaml se usa la frase por defecto; con él, cada frase
    debe tener {nombre}, que plans.py reemplaza en memoria."""
    base = {m: [f'{m} x'] for m in MOMENTOS}
    assert BancoFrases(base, 1).frases['anuncio_nombre'] == OPCIONALES['anuncio_nombre']
    assert Guion({m: f'{m} x' for m in MOMENTOS}).texto(
        'anuncio_nombre', nombre='{nombre}') == '{nombre}, ¿qué es?'
    with pytest.raises(BancoError, match='nombre'):
        BancoFrases({**base, 'anuncio_nombre': ['Te toca, puesto {seat}.']}, 1)
    _, b = load_frases(os.path.join(CONFIG, 'frases.yaml'), semilla=3)
    assert len(b.frases['anuncio_nombre']) >= 2
    texto, _ = b.elegir('anuncio_nombre', nombre='{nombre}')
    assert '{nombre}' in texto


def test_regreso_es_opcional_y_no_lleva_marcador():
    base = {m: [f'{m} x'] for m in MOMENTOS}
    assert BancoFrases(base, 1).frases['regreso'] == OPCIONALES['regreso']
    assert BancoFrases({**base, 'regreso': ['De vuelta.']}, 1).frases['regreso'] == ['De vuelta.']
    with pytest.raises(BancoError, match='regreso'):
        BancoFrases({**base, 'regreso': ['']}, 1)
    guion, banco = load_frases(os.path.join(CONFIG, 'frases.yaml'), semilla=3)
    assert guion.texto('regreso') and len(banco.frases['regreso']) >= 2
