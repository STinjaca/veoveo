"""Catálogo de objetos y comandos (config/catalog.yaml)."""

from dataclasses import dataclass, field

import yaml

from veoveo.core.text import normalize


@dataclass
class CatalogObject:
    id: str
    nombre: str
    sinonimos: list = field(default_factory=list)
    color: str = ''
    forma_material: str = ''
    letra: str = ''
    descripcion_vision: str = ''
    practica: bool = False
    reserva: bool = False

    @property
    def terms(self) -> list:
        return [self.nombre, *self.sinonimos]


class CatalogError(ValueError):
    pass


@dataclass
class Catalog:
    objects: list
    rendirse: list = field(default_factory=list)

    # [lp:validacion]
    def __post_init__(self):
        self._by_id = {}
        owner = {}
        for obj in self.objects:
            if obj.id in self._by_id:
                raise CatalogError(f'id repetido: {obj.id}')
            self._by_id[obj.id] = obj
            for term in obj.terms:
                key = normalize(term)
                if not key:
                    raise CatalogError(f'{obj.id}: término vacío tras normalizar: {term!r}')
                if owner.get(key, obj.id) != obj.id:
                    raise CatalogError(
                        f'término {term!r} aparece en {owner[key]} y en {obj.id}')
                owner[key] = obj.id
    # [/lp]

    def get(self, obj_id: str) -> CatalogObject:
        return self._by_id[obj_id]

    def __contains__(self, obj_id) -> bool:
        return obj_id in self._by_id

    @property
    def ids(self) -> list:
        return [o.id for o in self.objects]

    def terms(self) -> dict:
        """{id: [nombre, *sinonimos]} de todos los objetos."""
        return {o.id: list(o.terms) for o in self.objects}


def catalog_from_dict(data: dict) -> Catalog:
    objects = [CatalogObject(**o) for o in data.get('objects', [])]
    rendirse = (data.get('comandos') or {}).get('rendirse', [])
    return Catalog(objects=objects, rendirse=list(rendirse))


def load_catalog(path) -> Catalog:
    with open(path, encoding='utf-8') as f:
        return catalog_from_dict(yaml.safe_load(f) or {})
