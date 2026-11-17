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


class BancoError(ValueError):
    pass


class BancoFrases:

    def __init__(self, frases: dict, semilla: Optional[int] = None):
        faltan = [m for m in MOMENTOS if not frases.get(m)]
        if faltan:
            raise BancoError(f'banco de frases: faltan frases para {faltan}')
        self.frases = {m: list(frases[m]) for m in MOMENTOS}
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

    def texto(self, momento: str, **fmt) -> str:
        return self.frases[momento].format(**fmt)


def _leer(path) -> dict:
    with open(path, encoding='utf-8') as f:
        return yaml.safe_load(f) or {}


def load_frases(path, semilla: Optional[int] = None) -> tuple:
    """(Guion, BancoFrases) de config/frases.yaml."""
    d = _leer(path)
    return Guion(d.get('guion') or {}), BancoFrases(d.get('banco') or {}, semilla)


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
