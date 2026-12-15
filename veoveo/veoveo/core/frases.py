"""Frases del robot (config/frases.yaml): guion fijo y banco con semilla.

- `guion`: una frase fija por momento. Es lo que dice el robot en modo guion (solo
  desarrollo sin red), siempre igual, salvo la reacción a un fallo que comparte algo con el objeto
  (plantilla del guion inteligente, core/guion.py).
- `banco`: varias frases por momento, elegidas al azar con una semilla que se
  registra. Es el respaldo del modo llm cuando su frase se filtra o no llega,
  y la fuente de los momentos que el LLM no genera (coro, anuncio, pensando, timeout).

docs/diseno.md § Expresividad del robot y § Configuración.
"""

import random
from typing import Optional

import yaml

MOMENTOS = ('coro', 'anuncio', 'pensando', 'fallo', 'acierto', 'ambiguo', 'timeout')
# Momentos opcionales en frases.yaml, con su frase por defecto. `anuncio_nombre` es el
# anuncio del modo nombres: lleva el marcador {nombre}, que el FSM deja tal cual (así se
# registra) y que plans.py reemplaza en memoria por el nombre al armar el plan.
# `regreso`: lo que dice el robot cuando vuelve la conexión y el juego se reanuda solo.
MARCA_NOMBRE = '{nombre}'
OPCIONALES = {'anuncio_nombre': ['{nombre}, ¿qué es?'],
              'regreso': ['¡Ya volví! Sigamos.']}
MARCAS = {'anuncio_nombre': MARCA_NOMBRE}       # marcador obligatorio por momento


def _opcionales(frases: dict, como_lista: bool) -> dict:
    out = {}
    for m, defecto in OPCIONALES.items():
        valor = frases.get(m) or (defecto if como_lista else defecto[0])
        lista = valor if como_lista else [valor]
        marca = MARCAS.get(m, '')
        if not isinstance(lista, list) or not all(isinstance(t, str) and t and marca in t
                                                  for t in lista):
            raise BancoError(f'frases: cada frase de {m} debe ser texto'
                             + (f' con {marca}' if marca else ''))
        out[m] = list(lista) if como_lista else valor
    return out


class BancoError(ValueError):
    pass


class BancoFrases:

    def __init__(self, frases: dict, semilla: Optional[int] = None):
        faltan = [m for m in MOMENTOS if not frases.get(m)]
        if faltan:
            raise BancoError(f'banco de frases: faltan frases para {faltan}')
        self.frases = {m: list(frases[m]) for m in MOMENTOS}
        self.frases.update(_opcionales(frases, como_lista=True))
        self.semilla = semilla if semilla is not None else random.SystemRandom().randrange(2**31)
        self._rng = random.Random(self.semilla)

    def elegir(self, momento: str, **fmt) -> tuple:
        """Devuelve (texto, indice). `fmt` rellena marcadores como {seat}."""
        opciones = self.frases[momento]
        i = self._rng.randrange(len(opciones))
        return opciones[i].format(**fmt), i


class Guion:
    """Una frase fija por momento."""

    def __init__(self, frases: dict):
        faltan = [m for m in MOMENTOS if not isinstance(frases.get(m), str) or not frases[m]]
        if faltan:
            raise BancoError(f'guion de frases: falta una frase fija para {faltan}')
        self.frases = {m: frases[m] for m in MOMENTOS}
        self.frases.update(_opcionales(frases, como_lista=False))

    def texto(self, momento: str, **fmt) -> str:
        return self.frases[momento].format(**fmt)


def _leer(path) -> dict:
    with open(path, encoding='utf-8') as f:
        return yaml.safe_load(f) or {}


def load_frases(path, semilla: Optional[int] = None) -> tuple:
    """(Guion, BancoFrases) de config/frases.yaml."""
    d = _leer(path)
    return Guion(d.get('guion') or {}), BancoFrases(d.get('banco') or {}, semilla)


class Muletillas:
    """Frases cortas para cubrir la espera del juez (sección `muletillas`).
    Usa la semilla del banco, con su propio generador: elegir una muletilla no
    cambia las frases que siguen en el banco."""

    def __init__(self, frases: list, semilla: int = 0):
        if not frases or not all(isinstance(f, str) and f.strip() for f in frases):
            raise BancoError('muletillas: hace falta una lista de frases')
        self.frases = list(frases)
        self.semilla = semilla
        self._rng = random.Random(f'muletillas-{semilla}')

    def elegir(self) -> tuple:
        """(texto, índice)."""
        i = self._rng.randrange(len(self.frases))
        return self.frases[i], i


def load_muletillas(path, semilla: int = 0) -> Muletillas:
    return Muletillas(_leer(path).get('muletillas') or [], semilla)


def load_banco(path, semilla: Optional[int] = None) -> BancoFrases:
    return BancoFrases(_leer(path).get('banco') or {}, semilla)


# Frases mínimas por si no se pasan (tests y herramientas). En sesión se usa config/frases.yaml.
_POR_DEFECTO = {
    'coro': '¡Atentos!', 'anuncio': 'Puesto {seat}, ¿qué es?', 'pensando': 'A ver...',
    'fallo': 'No es eso.', 'acierto': '¡Muy bien!', 'ambiguo': 'Dime solo una cosa.',
    'timeout': 'Sigamos.',
}


def banco_por_defecto(semilla: int = 0) -> BancoFrases:
    return BancoFrases({m: [t] for m, t in _POR_DEFECTO.items()}, semilla)


def guion_por_defecto() -> Guion:
    return Guion(_POR_DEFECTO)
