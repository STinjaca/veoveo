"""Reacciones del robot: filtro de las frases del LLM y respaldo del banco.

docs/diseno.md § Expresividad del robot: una reacción del LLM se descarta si
menciona un nombre, sinónimo, color, forma, material o letra de cualquier objeto
del catálogo, o si pasa de 12 palabras. En ese caso, y cuando el LLM no responde,
la frase sale del banco (config/frases.yaml). Cada reacción se registra con su fuente.
"""

import re
from typing import Optional

from veoveo.core.catalog import Catalog
from veoveo.core.frases import BancoFrases
from veoveo.core.text import normalize, strip_accents

MAX_PALABRAS = 12
# Palabras de forma_material que no describen nada por sí solas.
VACIAS = {'de', 'del', 'con', 'y', 'o', 'a', 'en', 'la', 'el', 'las', 'los', 'un', 'una', 'sin'}

FUENTE_LLM = 'llm'
FUENTE_BANCO = 'banco'


def _sin_muletillas(texto: str) -> str:
    # El filtro no quita muletillas: "es roja" debe seguir conteniendo "roja".
    return normalize(texto, muletillas=())


def _variantes(palabra: str) -> set:
    """Género y número de una palabra: roja → rojo, rojas, rojos."""
    v = {palabra, palabra + 's', palabra + 'es'}
    if palabra[-1:] in ('o', 'a'):
        raiz = palabra[:-1]
        v |= {raiz + 'o', raiz + 'a', raiz + 'os', raiz + 'as'}
    return v


class FiltroReacciones:

    def __init__(self, catalog: Catalog, max_palabras: int = MAX_PALABRAS):
        self.max_palabras = max_palabras
        frases = set()        # nombres, sinónimos y colores (pueden tener varias palabras)
        palabras = set()      # palabras de forma y material
        for o in catalog.objects:
            for t in [*o.terms, o.color]:
                t = _sin_muletillas(t or '')
                if not t:
                    continue
                frases.add(t)
                if ' ' not in t:          # una palabra: también su género y número
                    palabras |= _variantes(t)
            for w in _sin_muletillas(o.forma_material).split():
                if w not in VACIAS and len(w) > 2:
                    palabras |= _variantes(w)
        self.frases = sorted(f for f in frases if f)
        self.palabras = palabras
        self.letras = {strip_accents(o.letra).lower() for o in catalog.objects if o.letra}

    # [lp:filtro-reacciones]
    def revisar(self, texto: str) -> tuple:
        """(ok, motivo). `motivo` explica por qué se descartó."""
        if len(texto.split()) > self.max_palabras:
            return False, f'más de {self.max_palabras} palabras'
        norm = f' {_sin_muletillas(texto)} '
        for f in self.frases:
            if f' {f} ' in norm:
                return False, f'menciona "{f}"'
        for w in norm.split():
            if w in self.palabras:
                return False, f'menciona "{w}"'
        # Letras: "la letra T", "empieza con la T", o una letra suelta en mayúscula.
        sin_tildes = strip_accents(texto)
        m = re.search(r'\b(?:letra|con la|con)\s+([A-Za-z])\b', sin_tildes, re.IGNORECASE)
        if m and m.group(1).lower() in self.letras:
            return False, f'menciona la letra {m.group(1).upper()}'
        for suelta in re.findall(r'(?<![\w¿¡])([A-Z])(?![\w])', sin_tildes):
            if suelta.lower() in self.letras and suelta not in ('Y', 'O', 'A', 'E'):
                return False, f'menciona la letra {suelta}'
        return True, None
    # [/lp]


class Reacciones:
    """Elige la frase que dice el robot y arma el evento `reaccion`."""

    def __init__(self, filtro: FiltroReacciones, banco: BancoFrases):
        self.filtro = filtro
        self.banco = banco

    # [lp:reacciones-para]
    def para(self, momento: str, texto_llm: Optional[str] = None, **fmt) -> dict:
        """Devuelve los campos del evento reaccion: texto, fuente, filtrada, momento,
        y para el banco, semilla e índice de la frase."""
        filtrada, motivo = False, None
        if texto_llm:
            ok, motivo = self.filtro.revisar(texto_llm)
            if ok:
                return {'texto': texto_llm.strip(), 'fuente': FUENTE_LLM, 'filtrada': False,
                        'momento': momento}
            filtrada = True
        texto, indice = self.banco.elegir(momento, **fmt)
        return {'texto': texto, 'fuente': FUENTE_BANCO, 'filtrada': filtrada,
                'momento': momento, 'motivo_filtro': motivo,
                'semilla': self.banco.semilla, 'indice': indice}
    # [/lp]
