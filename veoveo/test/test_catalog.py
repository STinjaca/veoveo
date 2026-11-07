import pytest
import yaml

from veoveo.core.catalog import CatalogError, catalog_from_dict, load_catalog

DISENO_YAML = """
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
    reserva: true
comandos:
  rendirse: [nos rendimos, me rindo, ya no sé, díganos]
"""


def test_load_catalog_formato_del_diseno(tmp_path):
    path = tmp_path / 'catalog.yaml'
    path.write_text(DISENO_YAML, encoding='utf-8')
    cat = load_catalog(path)
    assert cat.ids == ['taza', 'pelota']
    assert cat.get('pelota').reserva is True
    assert cat.get('taza').practica is False
    assert cat.terms()['pelota'] == ['pelota', 'balón', 'bola']
    assert 'nos rendimos' in cat.rendirse
    assert 'taza' in cat and 'jirafa' not in cat


def test_termino_repetido_entre_objetos_falla():
    data = yaml.safe_load(DISENO_YAML)
    data['objects'][1]['sinonimos'].append('Vaso')  # ya es sinónimo de taza
    with pytest.raises(CatalogError, match='(?i)vaso'):
        catalog_from_dict(data)


def test_id_repetido_falla():
    data = yaml.safe_load(DISENO_YAML)
    data['objects'][1]['id'] = 'taza'
    with pytest.raises(CatalogError, match='id repetido'):
        catalog_from_dict(data)
