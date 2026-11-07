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

    @abstractmethod
    def clues(self, target_id: str, zone: str, frame: Any,
              box_2d: Optional[list], catalog: Catalog) -> dict:
        """Pistas de visión del objeto: {"color": ..., "forma_material": ...}."""
# [/lp]


class MockVisionProvider(VisionProvider):
    """Lee detecciones y pistas de config/mock_vision.yaml. Ignora el frame."""

    def __init__(self, path=None, data: Optional[dict] = None):
        if data is None:
            with open(path, encoding='utf-8') as f:
                data = yaml.safe_load(f) or {}
        self._zonas = data.get('zonas') or {}
        self._pistas = data.get('pistas') or {}

    def detect(self, zone, frame, catalog):
        seen = {d['id']: d.get('box_2d') for d in self._zonas.get(zone) or []}
        return [
            Detection(id=obj_id, visible=obj_id in seen, box_2d=seen.get(obj_id))
            for obj_id in catalog.ids
        ]

    def clues(self, target_id, zone, frame, box_2d, catalog):
        if target_id in self._pistas:
            p = self._pistas[target_id]
            return {'color': p['color'], 'forma_material': p['forma_material']}
        obj = catalog.get(target_id)
        return {'color': obj.color, 'forma_material': obj.forma_material}
