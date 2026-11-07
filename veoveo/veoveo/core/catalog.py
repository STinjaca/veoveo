"""Catálogo de objetos y comandos (config/catalog.yaml)."""

from dataclasses import dataclass, field

import yaml

from veoveo.core.text import normalize

ROL_JUEGO = 'juego'
ROL_RESERVA = 'reserva'
ROL_PRACTICA = 'practica'
ROLES = (ROL_JUEGO, ROL_RESERVA, ROL_PRACTICA)


@dataclass
class CatalogObject:
    id: str
    nombre: str
    sinonimos: list = field(default_factory=list)
    color: str = ''
    forma_material: str = ''
    letra: str = ''
    descripcion_vision: str = ''
    rol: str = 'juego'   # juego | reserva | practica
    articulo: str = ''   # opcional: 'el' o 'la' para las frases; si falta, se deduce del nombre

    @property
    def terms(self) -> list:
        return [self.nombre, *self.sinonimos]

    @property
    def es_juego(self) -> bool:
        return self.rol == ROL_JUEGO


class CatalogError(ValueError):
    pass


@dataclass
class Catalog:
    objects: list
    rendirse: list = field(default_factory=list)

    # [lp:validacion]
    def __post_init__(self):
        self._by_id = {}
        owner = {}     # término normalizado -> id
        letras = {}    # inicial -> id
        for obj in self.objects:
            if obj.id in self._by_id:
                raise CatalogError(f'id repetido: {obj.id}')
            if obj.rol not in ROLES:
                raise CatalogError(f'{obj.id}: rol {obj.rol!r} no es uno de {ROLES}')
            self._by_id[obj.id] = obj
            # 1. Iniciales únicas entre todos (juego, reserva y práctica).
            letra = obj.letra.strip().upper()
            if letra in letras:
                raise CatalogError(f'inicial {letra!r} repetida en {letras[letra]} y en {obj.id}')
            letras[letra] = obj.id
            # 2. Ningún nombre o sinónimo, normalizado, repetido entre objetos.
            for term in obj.terms:
                key = normalize(term)
                if not key:
                    raise CatalogError(f'{obj.id}: término vacío tras normalizar: {term!r}')
                if owner.get(key, obj.id) != obj.id:
                    raise CatalogError(
                        f'término {term!r} aparece en {owner[key]} y en {obj.id}')
                owner[key] = obj.id
        colores = {}   # color normalizado -> id, solo objetos de juego
        for obj in self.objects:
            color = normalize(obj.color)
            # 3. Ningún color coincide con un nombre o sinónimo de cualquier objeto.
            if color in owner:
                raise CatalogError(
                    f'{obj.id}: el color {obj.color!r} es nombre o sinónimo de {owner[color]}')
            # 4. Ningún color repetido entre los objetos de juego.
            if obj.es_juego:
                if color in colores:
                    raise CatalogError(
                        f'color {obj.color!r} repetido en {colores[color]} y en {obj.id}')
                colores[color] = obj.id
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

    def by_rol(self, rol: str) -> list:
        return [o for o in self.objects if o.rol == rol]

    @property
    def juego(self) -> list:
        return self.by_rol(ROL_JUEGO)

    @property
    def reserva(self):
        """Objeto de reserva, o None."""
        objs = self.by_rol(ROL_RESERVA)
        return objs[0] if objs else None

    @property
    def practica(self):
        """Objeto de la ronda de práctica, o None."""
        objs = self.by_rol(ROL_PRACTICA)
        return objs[0] if objs else None


def catalog_from_dict(data: dict) -> Catalog:
    objects = [CatalogObject(**o) for o in data.get('objects', [])]
    rendirse = (data.get('comandos') or {}).get('rendirse', [])
    return Catalog(objects=objects, rendirse=list(rendirse))


def load_catalog(path) -> Catalog:
    with open(path, encoding='utf-8') as f:
        return catalog_from_dict(yaml.safe_load(f) or {})
