"""Juez de intentos LLM-first (docs/diseno.md § game_manager › Juez de intentos).

1. Normaliza el intento.
2. Comandos ("nos rendimos" y variantes) → rendición, sin llamar al LLM.
3. El JudgeLLM decide: {objeto, ambiguo, reaccion}.
4. En paralelo, el juez determinista (exacto + similitud). No decide: se registra
   para medir el acuerdo y es el respaldo si el LLM falla o no responde dentro de
   `juez.llm_timeout_s`. En ese caso el veredicto queda degradado y para revisión.
5. Si el LLM marca el intento como ambiguo, el resultado es `ambiguo`.
"""

import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from typing import Optional

from veoveo.core.catalog import Catalog
from veoveo.core.determinista import JuezDeterminista
from veoveo.core.judge_llm import JudgeLLM, LLMRespuestaInvalida
from veoveo.core.text import DEFAULT_MULETILLAS

ACIERTO = 'acierto'
FALLO = 'fallo'
RENDICION = 'rendicion'
AMBIGUO = 'ambiguo'

COMANDO = 'comando'
LLM = 'llm'
DETERMINISTA = 'determinista'   # respaldo sin coincidencia exacta ni por similitud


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


@dataclass
class Juicio:
    veredicto: Verdict
    reaccion_llm: Optional[str]  # frase propuesta por el LLM (sin filtrar), o None
    juez_llm: Optional[dict]     # campos del evento juez_llm; None para comandos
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

    def judge(self, text: str, target_id: str) -> Juicio:
        t0 = self.clock()
        norm = self.det.norm(text)

        def ms():
            return (self.clock() - t0) * 1000.0

        if self.det.es_comando(norm):
            return Juicio(Verdict(RENDICION, COMANDO, None, norm, ms()), None, None)

        # [lp:llm-paralelo]
        # El LLM corre en otro hilo mientras se calcula el determinista.
        futuro = self._pool.submit(self.llm.resolve, text, target_id, self.catalog.terms())
        det = self.det.decidir(norm)
        error = resp = None
        try:
            resp = futuro.result(timeout=self.timeout)
            if resp.objeto is not None and resp.objeto not in self.catalog:
                raise LLMRespuestaInvalida(f'id fuera del catálogo: {resp.objeto!r}')
        except FutureTimeout:
            error = f'sin respuesta en {self.timeout} s'
        except Exception as e:  # noqa: BLE001 — la ronda no se detiene por la red (RNF3)
            error = f'{type(e).__name__}: {e}'
        # [/lp]

        info = {'modelo': self.llm.modelo, 'version_prompt': self.llm.version_prompt,
                'respuesta_cruda': None if error else resp.crudo, 'ms': round(ms(), 1),
                'ambiguo': None if error else resp.ambiguo,
                'veredicto_determinista': det.como_dict(), 'acuerdo': None,
                'degradado': error is not None, 'error': error}

        # [lp:respaldo]
        if error is not None:
            # Respaldo: decide el determinista; queda degradado y para revisión.
            resultado = self._por_objeto(det.objeto, target_id) if det.objeto else FALLO
            v = Verdict(resultado, det.metodo or DETERMINISTA, det.objeto, norm, ms(),
                        det.score, error, degradado=True, revision=True)
            return Juicio(v, None, info)
        # [/lp]

        info['acuerdo'] = (not resp.ambiguo) and resp.objeto == det.objeto
        resultado = AMBIGUO if resp.ambiguo else self._por_objeto(resp.objeto, target_id)
        objeto = None if resp.ambiguo else resp.objeto
        return Juicio(Verdict(resultado, LLM, objeto, norm, ms()), resp.reaccion, info)

    def close(self):
        self._pool.shutdown(wait=False, cancel_futures=True)
