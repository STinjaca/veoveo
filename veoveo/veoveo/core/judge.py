"""Juez de intentos híbrido (docs/diseno.md § game_manager › Juez de intentos).

1. Normaliza el intento.
2. Comandos ("nos rendimos" y variantes) → rendición, sin llamar al LLM.
3. Comparación local (exacto + similitud contra nombres y sinónimos). Si hay un
   solo candidato y el intento no tiene negaciones ("no", "ni", "tampoco"),
   decide ella (`via: local`) y la reacción sale del banco.
4. Si no hay candidato, hay varios o hay una negación, decide el JudgeLLM
   (`via: llm`) con su reacción. Si falla o no responde dentro de
   `juez.llm_timeout_s`, decide la comparación local: el veredicto queda degradado
   y para revisión. Un intento con negación nunca cuenta como acierto en el
   respaldo: queda como fallo para que el operador lo corrija.
5. Si el LLM marca el intento como ambiguo, el resultado es `ambiguo`.

Los puestos sin registro (`solo_local`) nunca llegan al LLM: si la comparación
local no decide (o hay una negación), el intento cuenta como fallido y para revisión.
"""

import re
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from typing import Optional

from veoveo.core.catalog import Catalog
from veoveo.core.determinista import JuezDeterminista
from veoveo.core.judge_llm import BloqueoSeguridad, JudgeLLM, LLMRespuestaInvalida
from veoveo.core.text import DEFAULT_MULETILLAS, strip_accents

ACIERTO = 'acierto'
FALLO = 'fallo'
RENDICION = 'rendicion'
AMBIGUO = 'ambiguo'

COMANDO = 'comando'
LLM = 'llm'
DETERMINISTA = 'determinista'   # respaldo sin coincidencia exacta ni por similitud

VIA_LOCAL = 'local'
VIA_LLM = 'llm'

# Palabras completas del intento normalizado que lo sacan de la decisión local: la
# comparación local no las entiende ("no es la taza" nombra un solo objeto).
NEGACIONES = frozenset({'no', 'ni', 'tampoco'})


def tiene_negacion(norm: str) -> bool:
    return not NEGACIONES.isdisjoint(norm.split())


# [lp:tramo-afirmado]
# Dónde empieza lo que el estudiante afirma después de descartar algo: "…sino Y",
# "no, Y" / "X no, Y" y "…, es Y". Se busca en el texto crudo (sin tildes, en
# minúsculas) porque la normalización quita las comas y el "es".
_SEPARADOR_AFIRMACION = re.compile(r'\bsino\b|\bno\s*,|,\s*(?:es|era)\b')


def tramo_afirmado(texto: str) -> Optional[str]:
    """Lo que viene después del último separador de afirmación, o None si no hay. Solo
    lo usa el respaldo local (LLM caído o bloqueado, o puesto sin registro): las
    negaciones las decide el LLM."""
    t = strip_accents((texto or '').lower())
    seps = list(_SEPARADOR_AFIRMACION.finditer(t))
    if not seps:
        return None
    tramo = t[seps[-1].end():].strip(' ,.;:…¿?¡!')
    return tramo or None
# [/lp]


# [lp:verdict]
@dataclass
class Verdict:
    resultado: str               # acierto | fallo | rendicion | ambiguo
    metodo: str                  # comando | llm | exacto | similitud | determinista
    objeto: Optional[str]        # id nombrado (None si no se identificó)
    texto_norm: str
    ms_juez: float
    score: Optional[float] = None
    error: Optional[str] = None
    degradado: bool = False      # decidió el respaldo determinista (RNF3)
    revision: bool = False       # el operador debe revisarlo
    via: Optional[str] = None    # local | llm (None para comandos)


@dataclass
class Juicio:
    veredicto: Verdict
    reaccion_llm: Optional[str]  # frase propuesta por el LLM (sin filtrar), o None
    juez_llm: Optional[dict]     # campos del evento juez_llm; None si no se llamó al LLM
    tono: bool = False           # el filtro de seguridad del proveedor bloqueó la respuesta
# [/lp]


class Judge:

    def __init__(self, catalog: Catalog, llm: JudgeLLM, umbral_similitud: float = 0.8,
                 llm_timeout_s: float = 2.0, muletillas=DEFAULT_MULETILLAS,
                 clock=time.perf_counter):
        self.catalog = catalog
        self.llm = llm
        self.det = JuezDeterminista(catalog, umbral_similitud, muletillas)
        self.timeout = llm_timeout_s
        self.clock = clock
        # Un hilo basta: los intentos llegan de a uno. Una llamada que venció sigue
        # en su hilo hasta terminar, por eso hay dos.
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='juez-llm')

    def _por_objeto(self, objeto, target_id):
        return ACIERTO if objeto == target_id else FALLO

    def judge(self, text: str, target_id: str, solo_local: bool = False) -> Juicio:
        """`solo_local`: puesto sin registro, nunca se llama al LLM."""
        t0 = self.clock()
        norm = self.det.norm(text)

        def ms():
            return (self.clock() - t0) * 1000.0

        if self.det.es_comando(norm):
            return Juicio(Verdict(RENDICION, COMANDO, None, norm, ms()), None, None)

        # [lp:local]
        det = self.det.decidir(norm)
        negacion = tiene_negacion(norm)
        if len(det.candidatos) == 1 and not negacion:
            # Un solo candidato sin negación: decide la comparación local, sin red.
            v = Verdict(self._por_objeto(det.objeto, target_id), det.metodo, det.objeto,
                        norm, ms(), det.score, via=VIA_LOCAL)
            return Juicio(v, None, None)
        if solo_local:
            # Puesto sin registro: su texto nunca sale a la nube. Con una negación decide
            # el tramo afirmado ("no es X, es Y"), siempre para revisión; si no lo hay,
            # la comparación local no decide y el intento es fallo.
            afirmado = self._decidir_afirmado(text) if negacion else None
            objeto = afirmado.objeto if afirmado else None
            resultado = self._por_objeto(objeto, target_id) if objeto else FALLO
            metodo = (afirmado.metodo if afirmado else det.metodo) or DETERMINISTA
            v = Verdict(resultado, metodo, objeto, norm, ms(), det.score,
                        revision=True, via=VIA_LOCAL)
            return Juicio(v, None, None)
        # [/lp]

        # [lp:llm-paralelo]
        futuro = self._pool.submit(self.llm.resolve, text, target_id, self.catalog.terms())
        error = resp = None
        bloqueo = False
        try:
            resp = futuro.result(timeout=self.timeout)
            if resp.objeto is not None and resp.objeto not in self.catalog:
                raise LLMRespuestaInvalida(f'id fuera del catálogo: {resp.objeto!r}')
        except FutureTimeout:
            error = f'sin respuesta en {self.timeout} s'
        except BloqueoSeguridad as e:
            error, bloqueo = f'bloqueada por el filtro de seguridad: {e}', True
        except Exception as e:  # noqa: BLE001 — la ronda no se detiene por la red (RNF3)
            error = f'{type(e).__name__}: {e}'
        # [/lp]

        modelo = getattr(self.llm, 'ultimo_modelo', None) or self.llm.modelo   # el que respondió
        info = {'modelo': modelo, 'version_prompt': self.llm.version_prompt,
                'respuesta_cruda': None if error else resp.crudo, 'ms': round(ms(), 1),
                'ambiguo': None if error else resp.ambiguo,
                'veredicto_determinista': det.como_dict(), 'acuerdo': None,
                'degradado': error is not None and not bloqueo, 'error': error}

        # [lp:respaldo]
        if error is not None:
            # Respaldo: decide la comparación local y el veredicto queda para revisión.
            # Un bloqueo de seguridad no es una falla de red: no queda degradado, y la
            # reacción sale del banco con motivo tono. Con una negación, decide solo el
            # tramo afirmado ("no es X, es Y" → Y); sin él, fallo, nunca acierto.
            afirmado = self._decidir_afirmado(text) if negacion else None
            objeto = (afirmado.objeto if afirmado else None) if negacion else det.objeto
            metodo = afirmado.metodo if afirmado else det.metodo
            resultado = self._por_objeto(objeto, target_id) if objeto else FALLO
            v = Verdict(resultado, metodo or DETERMINISTA, objeto, norm, ms(),
                        det.score, error, degradado=not bloqueo, revision=True, via=VIA_LOCAL)
            return Juicio(v, None, info, tono=bloqueo)
        # [/lp]

        info['acuerdo'] = (not resp.ambiguo) and resp.objeto == det.objeto
        resultado = AMBIGUO if resp.ambiguo else self._por_objeto(resp.objeto, target_id)
        objeto = None if resp.ambiguo else resp.objeto
        return Juicio(Verdict(resultado, LLM, objeto, norm, ms(), via=VIA_LLM), resp.reaccion,
                      info)

    def _decidir_afirmado(self, text: str):
        """Comparación local del tramo afirmado: decide solo con un candidato y sin otra
        negación dentro del tramo. None si no hay tramo o no decide."""
        tramo = tramo_afirmado(text)
        if not tramo:
            return None
        norm = self.det.norm(tramo)
        d = self.det.decidir(norm)
        return d if len(d.candidatos) == 1 and not tiene_negacion(norm) else None

    def close(self):
        self._pool.shutdown(wait=False, cancel_futures=True)
