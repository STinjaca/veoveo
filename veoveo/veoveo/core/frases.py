"""Banco de frases del robot (config/frases.yaml).

Varias frases por momento, elegidas al azar con una semilla que se registra,
para que una sesión sea reproducible (docs/diseno.md § Expresividad del robot).
"""

import random
from typing import Optional

import yaml

MOMENTOS = ('coro', 'anuncio', 'escuchando', 'fallo', 'acierto', 'ambiguo', 'timeout')


class BancoError(ValueError):
    pass


class BancoFrases:

    def __init__(self, frases: dict, semilla: Optional[int] = None):
        faltan = [m for m in MOMENTOS if not frases.get(m)]
        if faltan:
            raise BancoError(f'config/frases.yaml: faltan frases para {faltan}')
        self.frases = {m: list(frases[m]) for m in MOMENTOS}
        self.semilla = semilla if semilla is not None else random.SystemRandom().randrange(2**31)
        self._rng = random.Random(self.semilla)

    def elegir(self, momento: str, **fmt) -> tuple:
        """Devuelve (texto, indice). `fmt` rellena marcadores como {seat}."""
        opciones = self.frases[momento]
        i = self._rng.randrange(len(opciones))
        return opciones[i].format(**fmt), i


def load_banco(path, semilla: Optional[int] = None) -> BancoFrases:
    with open(path, encoding='utf-8') as f:
        return BancoFrases(yaml.safe_load(f) or {}, semilla)


# Banco mínimo por si no se pasa uno (tests y herramientas). En sesión se usa config/frases.yaml.
_POR_DEFECTO = {
    'coro': ['¡Atentos!'], 'anuncio': ['Puesto {seat}, ¿qué es?'], 'escuchando': ['A ver...'],
    'fallo': ['No es eso.'], 'acierto': ['¡Muy bien!'], 'ambiguo': ['Dime solo una cosa.'],
    'timeout': ['Sigamos.'],
}


def banco_por_defecto(semilla: int = 0) -> BancoFrases:
    return BancoFrases(_POR_DEFECTO, semilla)
