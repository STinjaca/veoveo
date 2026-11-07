import os
import sys

import pytest

# Permite correr `pytest` desde cualquier carpeta sin instalar el paquete.
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from veoveo.core.catalog import catalog_from_dict  # noqa: E402

# Catálogo de ejemplo de docs/diseno.md § catalog.yaml, más un objeto con
# nombre de dos palabras para probar términos multi-token.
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
