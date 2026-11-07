import copy
import os

import pytest
import yaml

from veoveo.core.catalog import CatalogError, catalog_from_dict, load_catalog
from veoveo.core.text import normalize

CATALOG_YAML = os.path.join(os.path.dirname(__file__), '..', 'config', 'catalog.yaml')

MINI_YAML = """
objects:
  - id: taza
    nombre: taza
    sinonimos: [pocillo, mug, vaso]
    color: roja
    forma_material: de cerámica
    letra: T
    descripcion_vision: "taza roja de cerámica con asa"
  - id: pelota
    nombre: pelota
    sinonimos: [balón, bola]
    color: amarilla
    forma_material: redonda
    letra: P
    descripcion_vision: "pelota amarilla pequeña"
    rol: reserva
comandos:
  rendirse: [nos rendimos, me rindo, ya no sé, díganos]
"""


@pytest.fixture
def mini():
    return yaml.safe_load(MINI_YAML)


# --- Carga -------------------------------------------------------------------

def test_load_catalog(tmp_path):
    path = tmp_path / 'catalog.yaml'
    path.write_text(MINI_YAML, encoding='utf-8')
    cat = load_catalog(path)
    assert cat.ids == ['taza', 'pelota']
    assert cat.get('pelota').rol == 'reserva'
    assert cat.get('taza').rol == 'juego'      # rol por defecto
    assert cat.reserva.id == 'pelota' and cat.practica is None
    assert [o.id for o in cat.juego] == ['taza']
    assert cat.terms()['pelota'] == ['pelota', 'balón', 'bola']
    assert 'nos rendimos' in cat.rendirse
    assert 'taza' in cat and 'jirafa' not in cat


# --- Reglas (casos que deben fallar) ----------------------------------------

def test_id_repetido_falla(mini):
    mini['objects'][1]['id'] = 'taza'
    with pytest.raises(CatalogError, match='id repetido'):
        catalog_from_dict(mini)


def test_rol_invalido_falla(mini):
    mini['objects'][1]['rol'] = 'extra'
    with pytest.raises(CatalogError, match='rol'):
        catalog_from_dict(mini)


def test_regla1_inicial_repetida_falla(mini):
    mini['objects'][1]['letra'] = 't'   # se compara sin importar mayúsculas
    with pytest.raises(CatalogError, match='inicial'):
        catalog_from_dict(mini)


def test_regla2_termino_repetido_entre_objetos_falla(mini):
    mini['objects'][1]['sinonimos'].append('Vasó')  # "vaso" ya es sinónimo de taza
    with pytest.raises(CatalogError, match='(?i)vas'):
        catalog_from_dict(mini)


def test_regla3_color_igual_a_un_termino_falla(mini):
    mini['objects'][0]['color'] = 'Bola'   # sinónimo de pelota
    with pytest.raises(CatalogError, match='color'):
        catalog_from_dict(mini)


def test_regla4_color_repetido_entre_objetos_de_juego_falla(mini):
    mini['objects'][1]['rol'] = 'juego'
    mini['objects'][1]['color'] = 'Rojá'
    with pytest.raises(CatalogError, match='color'):
        catalog_from_dict(mini)


def test_regla4_no_aplica_a_reserva_ni_practica(mini):
    mini['objects'][1]['color'] = 'roja'   # pelota es reserva
    catalog_from_dict(mini)


# --- Catálogo real (config/catalog.yaml) --------------------------------------

def test_catalogo_real_carga_y_cumple_las_reglas(catalogo_real):
    cat = catalogo_real
    assert len(cat.juego) == 10
    assert cat.reserva.id == 'jarra'
    assert cat.practica.id == 'olla'
    # 1. Iniciales únicas entre los 12.
    letras = [o.letra for o in cat.objects]
    assert len(letras) == 12 and len(set(letras)) == 12
    # 2. Términos únicos entre objetos.
    owner = {}
    for o in cat.objects:
        for t in o.terms:
            assert owner.setdefault(normalize(t), o.id) == o.id, t
    # 3. Ningún color es nombre o sinónimo.
    assert not {normalize(o.color) for o in cat.objects} & set(owner)
    # 4. Colores únicos entre los de juego.
    colores = [normalize(o.color) for o in cat.juego]
    assert len(set(colores)) == 10


def test_catalogo_real_campos_completos(catalogo_real):
    for o in catalogo_real.objects:
        assert o.color and o.forma_material and o.descripcion_vision, o.id
        assert len(o.letra) == 1 and o.letra.isupper(), o.id
        assert normalize(o.nombre)[0].upper() == o.letra, o.id


def test_catalogo_real_falla_si_se_rompe_una_regla():
    with open(CATALOG_YAML, encoding='utf-8') as f:
        data = yaml.safe_load(f)
    roto = copy.deepcopy(data)
    roto['objects'][1]['color'] = roto['objects'][0]['color']   # dos juego del mismo color
    with pytest.raises(CatalogError):
        catalog_from_dict(roto)
