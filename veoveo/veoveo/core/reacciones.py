"""Reacciones del robot: filtro de las frases del LLM y respaldo del banco.

docs/diseno.md § Expresividad del robot: una reacción del LLM se descarta si
menciona un nombre, sinónimo, color, forma, material o letra de cualquier objeto
del catálogo, o si pasa de 12 palabras. Además pasa por el filtro de tono: una lista
de palabras prohibidas (config/filtros.yaml) y los filtros de seguridad del proveedor.
En esos casos, y cuando el LLM no responde, la frase sale del banco
(config/frases.yaml). Cada reacción se registra con su fuente; las descartadas por
tono llevan motivo_filtro: tono.
"""

import re
from pathlib import Path
from typing import Optional

import yaml

from veoveo.core.catalog import Catalog
from veoveo.core.frases import BancoFrases, Guion, guion_por_defecto
from veoveo.core.text import normalize, strip_accents

MAX_PALABRAS = 12
# Palabras de forma, material y uso que no describen nada por sí solas.
VACIAS = {'de', 'del', 'con', 'y', 'o', 'a', 'en', 'la', 'el', 'las', 'los', 'un', 'una', 'sin'}

FUENTE_LLM = 'llm'
FUENTE_BANCO = 'banco'
FUENTE_GUION = 'guion'
MOTIVO_TONO = 'tono'


def load_prohibidas(path) -> list:
    """`palabras_prohibidas` de config/filtros.yaml."""
    with open(Path(path), encoding='utf-8') as f:
        d = yaml.safe_load(f) or {}
    palabras = d.get('palabras_prohibidas')
    if not isinstance(palabras, list) or not all(isinstance(p, str) for p in palabras):
        raise ValueError(f'{path}: palabras_prohibidas debe ser una lista de textos')
    return palabras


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


def menciona_letra(texto: str, letras: set) -> Optional[str]:
    """La letra del catálogo que el texto menciona ("la letra T", "con la T" o una
    mayúscula suelta, menos Y, O, A y E, que son palabras), o None."""
    sin_tildes = strip_accents(texto)
    m = re.search(r'\b(?:letra|con la|con)\s+([A-Za-z])\b', sin_tildes, re.IGNORECASE)
    if m and m.group(1).lower() in letras:
        return m.group(1).upper()
    for suelta in re.findall(r'(?<![\w¿¡])([A-Z])(?![\w])', sin_tildes):
        if suelta.lower() in letras and suelta not in ('Y', 'O', 'A', 'E'):
            return suelta
    return None


# [lp:filtro-pistas]
class FiltroPistas:
    """Pistas generadas por el LLM: se descartan si contienen un nombre, un
    sinónimo o la letra inicial de cualquier objeto del catálogo."""

    def __init__(self, catalog: Catalog):
        terminos = {_sin_muletillas(t) for o in catalog.objects for t in o.terms}
        self.terminos = sorted(terminos - {''})
        self.letras = {strip_accents(o.letra).lower() for o in catalog.objects if o.letra}

    def revisar(self, texto: str) -> tuple:
        norm = f' {_sin_muletillas(texto)} '
        for t in self.terminos:
            if f' {t} ' in norm:
                return False, f'menciona "{t}"'
        letra = menciona_letra(texto, self.letras)
        if letra:
            return False, f'menciona la letra {letra}'
        return True, None
# [/lp]


class FiltroReacciones:

    def __init__(self, catalog: Catalog, max_palabras: int = MAX_PALABRAS,
                 prohibidas: Optional[list] = None):
        self.max_palabras = max_palabras
        # Filtro de tono: frases normalizadas, en palabra completa.
        self.prohibidas = sorted({_sin_muletillas(p) for p in prohibidas or []} - {''})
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
            for w in _sin_muletillas(f'{o.forma} {o.material}').split():
                if w not in VACIAS and len(w) > 2:
                    palabras |= _variantes(w)
        self.frases = sorted(f for f in frases if f)
        self.palabras = palabras
        self.letras = {strip_accents(o.letra).lower() for o in catalog.objects if o.letra}

    # [lp:filtro-reacciones]
    def revisar(self, texto: str) -> tuple:
        """(ok, motivo). `motivo` explica por qué se descartó; `tono` si tiene una
        palabra prohibida (se revisa primero: es lo más grave)."""
        norm = f' {_sin_muletillas(texto)} '
        if any(f' {p} ' in norm for p in self.prohibidas):
            return False, MOTIVO_TONO
        if len(texto.split()) > self.max_palabras:
            return False, f'más de {self.max_palabras} palabras'
        for f in self.frases:
            if f' {f} ' in norm:
                return False, f'menciona "{f}"'
        for w in norm.split():
            if w in self.palabras:
                return False, f'menciona "{w}"'
        letra = menciona_letra(texto, self.letras)
        if letra:
            return False, f'menciona la letra {letra}'
        return True, None
    # [/lp]


class Reacciones:
    """Elige la frase que dice el robot y arma el evento `reaccion`."""

    def __init__(self, filtro: FiltroReacciones, banco: BancoFrases, guion: Guion = None):
        self.filtro = filtro
        self.banco = banco
        self.guion = guion or guion_por_defecto()

    # [lp:reacciones-para]
    def para(self, momento: str, texto_llm: Optional[str] = None, modo: str = 'llm',
             tono: bool = False, **fmt) -> dict:
        """Campos del evento reaccion: texto, fuente (guion | llm | banco), filtrada,
        momento y, para el banco, semilla e índice. En modo guion la frase es siempre la fija
        y la del LLM se ignora; en modo llm, la del LLM filtrada, con respaldo del banco.
        `tono`: el filtro de seguridad del proveedor bloqueó la respuesta del LLM."""
        if modo == 'guion':
            return {'texto': self.guion.texto(momento, **fmt), 'fuente': FUENTE_GUION,
                    'filtrada': False, 'momento': momento}
        filtrada, motivo = (True, MOTIVO_TONO) if tono else (False, None)
        if texto_llm and not tono:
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
