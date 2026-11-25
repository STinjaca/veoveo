import copy
import os

import pytest
import yaml

from veoveo.core.catalog import CatalogError, catalog_from_dict, load_catalog
from veoveo.core.text import lema, normalize

CATALOG_YAML = os.path.join(os.path.dirname(__file__), '..', 'config', 'catalog.yaml')

MINI_YAML = """
objects:
  - id: taza
    nombre: taza
    sinonimos: [pocillo, mug, vaso]
    color: roja
    material: de cerámica
    letra: T
    descripcion_vision: "taza roja de cerámica con asa"
  - id: pelota
    nombre: pelota
    sinonimos: [balón, bola]
    color: amarilla
    forma: redonda
    letra: P
    descripcion_vision: "pelota amarilla pequeña"
    rol: reserva
  - id: carro
    nombre: carro
    sinonimos: [carrito]
    color: rojo
    material: de plástico
    letra: C
    descripcion_vision: "carro rojo de plástico"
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
    assert cat.ids == ['taza', 'pelota', 'carro']
    assert cat.get('pelota').rol == 'reserva'
    assert cat.get('taza').rol == 'juego'      # rol por defecto
    assert cat.reserva.id == 'pelota' and cat.practica is None
    assert [o.id for o in cat.juego] == ['taza', 'carro']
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


def test_regla4_color_de_un_solo_objeto_de_juego_falla(mini):
    mini['objects'][2]['color'] = 'verde'          # taza queda sola con el rojo
    with pytest.raises(CatalogError, match="'rojo'.*1 objetos"):
        catalog_from_dict(mini)


def test_regla4_se_apaga_en_catalogos_de_prueba(mini):
    mini['objects'][2]['color'] = 'verde'          # taza queda sola con el rojo
    mini['reglas'] = {'colores_compartidos': False}
    assert not catalog_from_dict(mini).colores_compartidos


def test_regla4_mas_de_tres_con_el_mismo_color_falla(mini):
    for i, nombre in enumerate(('casco', 'disco', 'flauta')):
        mini['objects'].append({'id': nombre, 'nombre': nombre, 'color': 'Rojá',
                                'uso': 'para jugar', 'letra': 'XYZ'[i]})
    with pytest.raises(CatalogError, match='5 objetos'):
        catalog_from_dict(mini)


def test_regla4_compara_sin_genero_y_no_cuenta_reserva_ni_practica(mini):
    cat = catalog_from_dict(mini)                  # taza roja + carro rojo; pelota es reserva
    assert [o.color for o in cat.juego] == ['roja', 'rojo']
    mini['objects'][1]['rol'] = 'practica'
    catalog_from_dict(mini)


def test_lema():
    assert lema('Roja') == lema('rojo') == 'rojo'
    assert lema('redonda') == lema('redondo') and lema('de espuma') == lema('de espuma')
    assert lema('café') == 'cafe'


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
    # 4. Cada color lo comparten 2 o 3 objetos de juego.
    por_color = {}
    for o in cat.juego:
        por_color.setdefault(lema(o.color), []).append(o.id)
    assert sorted(len(v) for v in por_color.values()) == [2, 2, 3, 3]


def test_catalogo_real_campos_completos(catalogo_real):
    for o in catalogo_real.objects:
        assert o.color and o.uso and o.descripcion_vision, o.id
        assert len(o.letra) == 1 and o.letra.isupper(), o.id
        assert normalize(o.nombre)[0].upper() == o.letra, o.id


def test_catalogo_real_falla_si_se_rompe_una_regla():
    with open(CATALOG_YAML, encoding='utf-8') as f:
        data = yaml.safe_load(f)
    roto = copy.deepcopy(data)
    roto['objects'][0]['color'] = 'café'   # banano: cuatro objetos café, esponja sola en amarillo
    with pytest.raises(CatalogError):
        catalog_from_dict(roto)
