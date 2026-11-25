"""Catálogo de objetos y comandos (config/catalog.yaml)."""

from dataclasses import dataclass, field

import yaml

from veoveo.core.text import lema, normalize

ROL_JUEGO = 'juego'
ROL_RESERVA = 'reserva'
ROL_PRACTICA = 'practica'
ROLES = (ROL_JUEGO, ROL_RESERVA, ROL_PRACTICA)
ATRIBUTOS = ('color', 'forma', 'material', 'uso')


@dataclass
class CatalogObject:
    id: str
    nombre: str
    sinonimos: list = field(default_factory=list)
    color: str = ''
    forma: str = ''      # concordada con el nombre ("redonda"); vacía si no aplica
    material: str = ''   # "de metal"; vacío si no aplica (las frutas)
    uso: str = ''        # "se come", "para jugar"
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

    def atributos(self) -> dict:
        """{atributo: valor} de la ficha, sin los vacíos (color, forma, material, uso)."""
        return {a: getattr(self, a) for a in ATRIBUTOS if getattr(self, a)}


class CatalogError(ValueError):
    pass


@dataclass
class Catalog:
    objects: list
    rendirse: list = field(default_factory=list)
    colores_compartidos: bool = True   # False solo en catálogos de prueba (regla 4 apagada)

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
            # La pista 2 del guion necesita al menos un atributo además del color.
            if not (obj.forma or obj.material or obj.uso):
                raise CatalogError(f'{obj.id}: sin forma, material ni uso')
            # 2. Ningún nombre o sinónimo, normalizado, repetido entre objetos.
            for term in obj.terms:
                key = normalize(term)
                if not key:
                    raise CatalogError(f'{obj.id}: término vacío tras normalizar: {term!r}')
                if owner.get(key, obj.id) != obj.id:
                    raise CatalogError(
                        f'término {term!r} aparece en {owner[key]} y en {obj.id}')
                owner[key] = obj.id
        colores = {}   # lema del color -> ids de juego
        for obj in self.objects:
            color = normalize(obj.color)
            # 3. Ningún color coincide con un nombre o sinónimo de cualquier objeto.
            if color in owner:
                raise CatalogError(
                    f'{obj.id}: el color {obj.color!r} es nombre o sinónimo de {owner[color]}')
            if obj.es_juego:
                colores.setdefault(lema(obj.color), []).append(obj.id)
        # 4. Cada color lo comparten 2 o 3 objetos de juego: el color solo no basta para
        #    adivinar (la reserva y la práctica no cuentan).
        for color, ids in colores.items():
            if self.colores_compartidos and not 2 <= len(ids) <= 3:
                raise CatalogError(
                    f'el color {color!r} lo tienen {len(ids)} objetos de juego ({", ".join(ids)});'
                    ' cada color debe repetirse en 2 o 3')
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
    reglas = data.get('reglas') or {}
    return Catalog(objects=objects, rendirse=list(rendirse),
                   colores_compartidos=bool(reglas.get('colores_compartidos', True)))


def load_catalog(path) -> Catalog:
    with open(path, encoding='utf-8') as f:
        return catalog_from_dict(yaml.safe_load(f) or {})
