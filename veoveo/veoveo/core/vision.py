"""Interfaz VisionProvider y su implementación mock.

El frame es opaco para esta interfaz: el nodo lo pasa en memoria y ningún
proveedor lo escribe a disco (RNF4).
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Optional

import yaml

from veoveo.core.catalog import Catalog


# [lp:vision-provider]
@dataclass
class Detection:
    id: str
    visible: bool
    box_2d: Optional[list] = None  # [ymin, xmin, ymax, xmax], 0-1000


class VisionProvider(ABC):

    @abstractmethod
    def detect(self, zone: str, frame: Any, catalog: Catalog) -> list:
        """Detección en conjunto cerrado: una Detection por objeto del catálogo."""

    modelo: str = ''                # modelo de la pista 1 (modelos.pista1)
    version_prompt: str = ''        # versión del prompt de la pista 1
    modelo_deteccion: str = ''      # modelo de la detección (modelos.vision)
    version_deteccion: str = ''

    @abstractmethod
    def clues(self, target_id: str, zone: str, frame: Any,
              box_2d: Optional[list], catalog: Catalog) -> dict:
        """Descripción y pista 1 del objeto (modo llm):
        {"rasgos": [...], "pista": "..."}."""

    def preflight(self) -> tuple:
        """(ok, detalle): llamada real mínima antes de iniciar la sesión."""
        return True, 'sin verificación'
# [/lp]


class MockVisionProvider(VisionProvider):
    """Lee detecciones y descripciones de config/mock_vision.yaml. Ignora el frame.

    `falla` inyecta fallas para pruebas: '' (ninguna), 'error' (lanza ConnectionError)
    o 'pista_con_nombre' (la pista 1 nombra un objeto, para probar el filtro).
    """

    modelo = 'mock'
    modelo_deteccion = 'mock'

    def __init__(self, path=None, data: Optional[dict] = None, version_prompt: str = 'mock',
                 falla: str = '', version_deteccion: str = 'mock'):
        if data is None:
            with open(path, encoding='utf-8') as f:
                data = yaml.safe_load(f) or {}
        self._zonas = data.get('zonas') or {}
        self._pistas = data.get('pistas') or {}
        self.version_prompt = version_prompt
        self.version_deteccion = version_deteccion
        self.falla = falla

    def detect(self, zone, frame, catalog):
        if self.falla == 'error':
            raise ConnectionError('falla simulada de la visión')
        seen = {d['id']: d.get('box_2d') for d in self._zonas.get(zone) or []}
        return [
            Detection(id=obj_id, visible=obj_id in seen, box_2d=seen.get(obj_id))
            for obj_id in catalog.ids
        ]

    def preflight(self):
        return True, 'omitido: proveedor mock'

    def clues(self, target_id, zone, frame, box_2d, catalog):
        if self.falla == 'error':
            raise ConnectionError('falla simulada de la visión')
        obj = catalog.get(target_id)
        p = self._pistas.get(target_id) or {}
        rasgos = list(p.get('rasgos') or [v for a, v in obj.atributos().items() if a != 'uso'])
        pista = p.get('pista') or f'Tiene algo {rasgos[0]}.'
        if self.falla == 'pista_con_nombre':
            otro = next(o for o in catalog.objects if o.id != target_id)
            pista = f'Se parece a {otro.nombre}.'
        return {'rasgos': rasgos[:5], 'pista': pista,
                'modelo': self.modelo, 'version_prompt': self.version_prompt}
