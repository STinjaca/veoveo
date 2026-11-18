"""Interfaz ClueLLM (pista 2 generada en modo llm) y su implementación mock.

Solo texto, sin imagen: recibe los rasgos del objeto que describió la visión en
Elección, la pista 1 ya dicha y los intentos fallidos de la clase, y devuelve una
segunda pista que ayude a descartar lo que dijeron (docs/diseno.md § Prompts › Pista 2).
"""

import json
import time
from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from typing import Optional

from veoveo.core.judge_llm import BloqueoSeguridad
from veoveo.core.text import normalize


@dataclass
class PistaRespuesta:
    pista: str
    crudo: str                 # respuesta cruda del modelo, para el registro


class PistaInvalida(ValueError):
    pass


def parse_pista(crudo: str) -> PistaRespuesta:
    try:
        d = json.loads(crudo)
    except ValueError as e:
        raise PistaInvalida(f'no es JSON: {e}') from None
    if not isinstance(d, dict) or not isinstance(d.get('pista'), str) or not d['pista'].strip():
        raise PistaInvalida('falta "pista"')
    return PistaRespuesta(d['pista'].strip(), crudo)


# [lp:clue-llm]
class ClueLLM(ABC):
    modelo: str = ''
    version_prompt: str = ''

    @abstractmethod
    def generar(self, objeto_id: str, rasgos: list, pista1: str,
                intentos_fallidos: list) -> PistaRespuesta:
        """Segunda pista. Lanza una excepción si el proveedor falla."""

    def preflight(self) -> tuple:
        return True, 'sin verificación'
# [/lp]


class MockClueLLM(ClueLLM):
    """Simula la pista 2 sin red: menciona un rasgo que la pista 1 no usó.

    `falla` inyecta fallas para pruebas: '' (ninguna), 'error', 'lento' o
    'pista_con_letra' (responde con la letra inicial, que el filtro debe rechazar).
    """

    modelo = 'mock'

    def __init__(self, version_prompt: str = 'mock', falla: str = '', lento_s: float = 5.0):
        self.version_prompt = version_prompt
        self.falla = falla
        self.lento_s = lento_s

    def generar(self, objeto_id, rasgos, pista1, intentos_fallidos):
        if self.falla == 'error':
            raise ConnectionError('falla simulada de la pista 2')
        if self.falla == 'lento':
            time.sleep(self.lento_s)
        if self.falla == 'pista_con_letra':
            pista = f'Empieza con la letra {objeto_id[0].upper()}.'
            return parse_pista(json.dumps({'pista': pista}, ensure_ascii=False))
        usados = set(normalize(pista1).split())
        nuevo = next((r for r in rasgos if not set(normalize(r).split()) <= usados), None)
        pista = f'Fíjense en esto: es {nuevo}.' if nuevo else 'Piensen en algo que no han dicho.'
        return parse_pista(json.dumps({'pista': pista}, ensure_ascii=False))

    def preflight(self):
        return True, 'omitido: proveedor mock'


@dataclass
class ResultadoPista:
    texto: Optional[str]       # None si el proveedor falló o venció
    info: dict                 # modelo, version_prompt, respuesta_cruda, ms, error


# [lp:generador-pista2]
class GeneradorPista2:
    """Llama a ClueLLM con un tiempo límite. Nunca lanza: si falla, `texto` es None."""

    def __init__(self, clue_llm: ClueLLM, timeout_s: float = 2.0, clock=time.perf_counter):
        self.llm = clue_llm
        self.timeout = timeout_s
        self.clock = clock
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='pista2')

    def generar(self, objeto_id, rasgos, pista1, intentos_fallidos) -> ResultadoPista:
        t0 = self.clock()
        futuro = self._pool.submit(self.llm.generar, objeto_id, list(rasgos), pista1,
                                   list(intentos_fallidos))
        texto = crudo = error = None
        bloqueada = False
        try:
            r = futuro.result(timeout=self.timeout)
            texto, crudo = r.pista, r.crudo
        except FutureTimeout:
            error = f'sin respuesta en {self.timeout} s'
        except BloqueoSeguridad as e:
            error, bloqueada = f'bloqueada por el filtro de seguridad: {e}', True
        except Exception as e:  # noqa: BLE001 — la ronda sigue con la ficha (RNF3)
            error = f'{type(e).__name__}: {e}'
        info = {'modelo': self.llm.modelo, 'version_prompt': self.llm.version_prompt,
                'respuesta_cruda': crudo, 'ms': round((self.clock() - t0) * 1000, 1),
                'error': error}
        if bloqueada:
            info['bloqueada'] = True
        return ResultadoPista(texto, info)
# [/lp]
