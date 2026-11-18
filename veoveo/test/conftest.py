import os
import sys

import pytest

# Permite correr `pytest` desde cualquier carpeta sin instalar el paquete.
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from veoveo.core.catalog import catalog_from_dict, load_catalog  # noqa: E402


# Las pruebas reales contra Gemini (marca `gemini`) solo corren con --gemini
# (make test-gemini): necesitan red, credenciales en el entorno y el SDK.
def pytest_addoption(parser):
    parser.addoption('--gemini', action='store_true', help='corre las pruebas reales con Gemini')


def pytest_configure(config):
    config.addinivalue_line('markers', 'gemini: llamada real a Gemini (make test-gemini)')


def pytest_collection_modifyitems(config, items):
    if config.getoption('--gemini'):
        return
    saltar = pytest.mark.skip(reason='prueba real con Gemini: corre con make test-gemini')
    for item in items:
        if 'gemini' in item.keywords:
            item.add_marker(saltar)
from veoveo.core.frases import MOMENTOS, BancoFrases, Guion  # noqa: E402

CATALOG_YAML = os.path.join(os.path.dirname(__file__), '..', 'config', 'catalog.yaml')

# Catálogo de prueba, pequeño y estable: los tests del juez dependen de sus
# términos (mug, vaso, carro de juguete...). El kit real está en config/catalog.yaml
# y se usa con la fixture `catalogo_real`.
CATALOG_DATA = {
    'objects': [
        {'id': 'taza', 'nombre': 'taza', 'sinonimos': ['pocillo', 'mug', 'vaso'],
         'color': 'roja', 'material': 'de cerámica', 'uso': 'para tomar', 'letra': 'T',
         'descripcion_vision': 'taza roja de cerámica con asa'},
        {'id': 'pelota', 'nombre': 'pelota', 'sinonimos': ['balón', 'bola'],
         'color': 'roja', 'forma': 'redonda', 'uso': 'para jugar', 'letra': 'P',
         'descripcion_vision': 'pelota roja pequeña'},
        {'id': 'carro', 'nombre': 'carro de juguete', 'sinonimos': ['carrito'],
         'color': 'azul', 'material': 'de plástico', 'uso': 'para jugar', 'letra': 'C',
         'descripcion_vision': 'carro azul de plástico'},
        {'id': 'muneca', 'nombre': 'muñeca', 'sinonimos': [],
         'color': 'azul', 'material': 'de trapo', 'uso': 'para jugar', 'letra': 'M',
         'descripcion_vision': 'muñeca de trapo'},
    ],
    'comandos': {'rendirse': ['nos rendimos', 'me rindo', 'ya no sé', 'díganos']},
}


@pytest.fixture
def catalog():
    return catalog_from_dict(CATALOG_DATA)


@pytest.fixture
def catalogo_real():
    return load_catalog(CATALOG_YAML)


# Banco de frases de prueba: una frase por momento, para que los textos sean predecibles.
FRASES_TEST = {m: [f'frase de {m}' + (' {seat}' if m == 'anuncio' else '')] for m in MOMENTOS}


def banco_test(semilla=1):
    return BancoFrases(FRASES_TEST, semilla)


GUION_TEST = {m: f'guion de {m}' + (' {seat}' if m == 'anuncio' else '') for m in MOMENTOS}


def guion_test():
    return Guion(GUION_TEST)


@pytest.fixture
def banco():
    return banco_test()
