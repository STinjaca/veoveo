"""Juez de intentos (docs/diseno.md § game_manager › Juez de intentos).

1. Normaliza el intento.
2. Comandos ("nos rendimos" y variantes) → rendición.
3. Coincidencia exacta contra todo el catálogo (nombres y sinónimos).
4. Similitud de cadenas (Levenshtein normalizado) con umbral configurable.
5. JudgeLLM restringido a los ids del catálogo.
"""

import time
from dataclasses import dataclass
from typing import Optional

from veoveo.core.catalog import Catalog
from veoveo.core.judge_llm import JudgeLLM
from veoveo.core.text import DEFAULT_MULETILLAS, normalize, similarity

ACIERTO = 'acierto'
FALLO = 'fallo'
RENDICION = 'rendicion'

COMANDO = 'comando'
EXACTO = 'exacto'
SIMILITUD = 'similitud'
LLM = 'llm'


# [lp:verdict]
@dataclass
class Verdict:
    resultado: str               # acierto | fallo | rendicion
    metodo: str                  # comando | exacto | similitud | llm
    objeto: Optional[str]        # id nombrado (None si no se identificó)
    texto_norm: str
    ms_juez: float
    score: Optional[float] = None
    error: Optional[str] = None
# [/lp]


def _find(tokens: list, phrase: list) -> int:
    """Índice de la última aparición de `phrase` en `tokens`, o -1."""
    n = len(phrase)
    for i in range(len(tokens) - n, -1, -1):
        if tokens[i:i + n] == phrase:
            return i
    return -1


class Judge:

    def __init__(self, catalog: Catalog, llm: JudgeLLM,
                 umbral_similitud: float = 0.8,
                 muletillas=DEFAULT_MULETILLAS,
                 clock=time.perf_counter):
        self.catalog = catalog
        self.llm = llm
        self.umbral = umbral_similitud
        self.muletillas = muletillas
        self.clock = clock
        self._comandos = [c for c in (self._norm(r).split() for r in catalog.rendirse) if c]
        self._terms = [  # (id, tokens normalizados)
            (obj.id, self._norm(t).split())
            for obj in catalog.objects for t in obj.terms
        ]

    def _norm(self, text: str) -> str:
        return normalize(text, self.muletillas)

    def judge(self, text: str, target_id: str) -> Verdict:
        t0 = self.clock()
        norm = self._norm(text)
        tokens = norm.split()

        def verdict(resultado, metodo, objeto=None, score=None, error=None):
            return Verdict(resultado, metodo, objeto, norm,
                           (self.clock() - t0) * 1000.0, score, error)

        def by_object(obj_id, metodo, score=None):
            return verdict(ACIERTO if obj_id == target_id else FALLO, metodo, obj_id, score)

        # [lp:comandos]
        # 2. Comandos.
        if any(_find(tokens, c) >= 0 for c in self._comandos):
            return verdict(RENDICION, COMANDO)
        # [/lp]

        # [lp:exacto]
        # 3. Exacto: gana el objeto mencionado más tarde ("la taza, no, la pelota").
        best_pos, best_id = -1, None
        for obj_id, term in self._terms:
            pos = _find(tokens, term)
            if pos >= 0 and pos + len(term) > best_pos:
                best_pos, best_id = pos + len(term), obj_id
        if best_id is not None:
            return by_object(best_id, EXACTO)
        # [/lp]

        # [lp:similitud]
        # 4. Similitud: ventanas del intento con el mismo nº de tokens que el término.
        best_score, best_id = 0.0, None
        for obj_id, term in self._terms:
            n = len(term)
            target = ' '.join(term)
            for i in range(len(tokens) - n + 1):
                s = similarity(' '.join(tokens[i:i + n]), target)
                if s > best_score:
                    best_score, best_id = s, obj_id
        if best_id is not None and best_score >= self.umbral:
            return by_object(best_id, SIMILITUD, best_score)
        # [/lp]

        # [lp:llm]
        # 5. LLM. Cualquier fallo del proveedor cuenta como intento fallido.
        try:
            obj_id = self.llm.resolve(text, self.catalog.terms())
        except Exception as e:  # noqa: BLE001 — el juego no se cae por la red (RNF3)
            return verdict(FALLO, LLM, error=f'{type(e).__name__}: {e}')
        if obj_id is None:
            return verdict(FALLO, LLM)
        if obj_id not in self.catalog:
            return verdict(FALLO, LLM, error=f'id fuera del catálogo: {obj_id!r}')
        return by_object(obj_id, LLM)
        # [/lp]
