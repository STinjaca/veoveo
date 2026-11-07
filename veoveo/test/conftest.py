import os
import sys

import pytest

# Permite correr `pytest` desde cualquier carpeta sin instalar el paquete.
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from veoveo.core.catalog import catalog_from_dict, load_catalog  # noqa: E402

CATALOG_YAML = os.path.join(os.path.dirname(__file__), '..', 'config', 'catalog.yaml')

# Catálogo de prueba, pequeño y estable: los tests del juez dependen de sus
# términos (mug, vaso, carro de juguete...). El kit real está en config/catalog.yaml
# y se usa con la fixture `catalogo_real`.
CATALOG_DATA = {
    'objects': [
        {'id': 'taza', 'nombre': 'taza', 'sinonimos': ['pocillo', 'mug', 'vaso'],
         'color': 'roja', 'forma_material': 'de cerámica', 'letra': 'T',
         'descripcion_vision': 'taza roja de cerámica con asa'},
        {'id': 'pelota', 'nombre': 'pelota', 'sinonimos': ['balón', 'bola'],
         'color': 'amarilla', 'forma_material': 'redonda', 'letra': 'P',
         'descripcion_vision': 'pelota amarilla pequeña'},
        {'id': 'carro', 'nombre': 'carro de juguete', 'sinonimos': ['carrito'],
         'color': 'azul', 'forma_material': 'de plástico', 'letra': 'C',
         'descripcion_vision': 'carro azul de plástico'},
        {'id': 'muneca', 'nombre': 'muñeca', 'sinonimos': [],
         'color': 'rosada', 'forma_material': 'de trapo', 'letra': 'M',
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
