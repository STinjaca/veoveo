"""Juez determinista: comandos, coincidencia exacta y similitud de cadenas.

Desde la fase 4b no decide los intentos (decide el LLM): corre en paralelo para
medir el acuerdo y es el respaldo si el LLM no responde a tiempo
(docs/diseno.md § game_manager › Juez de intentos, pasos 2 y 4).
"""

from dataclasses import dataclass, field
from typing import Optional

from veoveo.core.catalog import Catalog
from veoveo.core.text import DEFAULT_MULETILLAS, normalize, similarity

EXACTO = 'exacto'
SIMILITUD = 'similitud'


@dataclass
class Determinista:
    objeto: Optional[str]          # id decidido, o None
    metodo: Optional[str]          # exacto | similitud | None
    score: Optional[float] = None
    mencionados: list = field(default_factory=list)   # ids nombrados exactamente, en orden

    def como_dict(self) -> dict:
        return {'objeto': self.objeto, 'metodo': self.metodo, 'score': self.score,
                'mencionados': list(self.mencionados)}


def _find(tokens: list, phrase: list) -> int:
    """Índice de la última aparición de `phrase` en `tokens`, o -1."""
    n = len(phrase)
    for i in range(len(tokens) - n, -1, -1):
        if tokens[i:i + n] == phrase:
            return i
    return -1


class JuezDeterminista:

    def __init__(self, catalog: Catalog, umbral_similitud: float = 0.8,
                 muletillas=DEFAULT_MULETILLAS):
        self.catalog = catalog
        self.umbral = umbral_similitud
        self.muletillas = muletillas
        self._comandos = [c for c in (self.norm(r).split() for r in catalog.rendirse) if c]
        self._terms = [(obj.id, self.norm(t).split())
                       for obj in catalog.objects for t in obj.terms]

    def norm(self, text: str) -> str:
        return normalize(text, self.muletillas)

    # [lp:comandos]
    def es_comando(self, norm: str) -> bool:
        """"nos rendimos" y variantes del catálogo de comandos."""
        tokens = norm.split()
        return any(_find(tokens, c) >= 0 for c in self._comandos)
    # [/lp]

    def decidir(self, norm: str) -> Determinista:
        tokens = norm.split()
        # [lp:exacto]
        # Exacto contra todo el catálogo; si hay varios, gana el último mencionado.
        fin_por_obj = {}
        for obj_id, term in self._terms:
            pos = _find(tokens, term)
            if pos >= 0:
                fin_por_obj[obj_id] = max(fin_por_obj.get(obj_id, -1), pos + len(term))
        if fin_por_obj:
            mencionados = sorted(fin_por_obj, key=fin_por_obj.get)
            return Determinista(mencionados[-1], EXACTO, None, mencionados)
        # [/lp]
        # [lp:similitud]
        # Similitud: ventanas del intento con el mismo nº de palabras que el término.
        best_score, best_id = 0.0, None
        for obj_id, term in self._terms:
            n = len(term)
            objetivo = ' '.join(term)
            for i in range(len(tokens) - n + 1):
                s = similarity(' '.join(tokens[i:i + n]), objetivo)
                if s > best_score:
                    best_score, best_id = s, obj_id
        if best_id is not None and best_score >= self.umbral:
            return Determinista(best_id, SIMILITUD, best_score)
        # [/lp]
        return Determinista(None, None, best_score if best_id else None)
