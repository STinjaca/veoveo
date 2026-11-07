"""Interfaz JudgeLLM (juez principal) y su implementación mock.

El LLM recibe el intento, el objeto escondido y los objetos posibles, y responde
`{"objeto": id|null, "ambiguo": bool, "reaccion": frase}` en una sola llamada
(docs/diseno.md § game_manager › Juez de intentos y § Prompts › Juez).
"""

import json
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional

import yaml

from veoveo.core.catalog import Catalog
from veoveo.core.determinista import JuezDeterminista
from veoveo.core.frases import BancoFrases


@dataclass
class LLMRespuesta:
    objeto: Optional[str]
    ambiguo: bool
    reaccion: str
    crudo: str                 # respuesta cruda del modelo, para el registro


class LLMRespuestaInvalida(ValueError):
    pass


def parse_respuesta(crudo: str) -> LLMRespuesta:
    """Valida el JSON del LLM. Lanza LLMRespuestaInvalida si no tiene la forma pedida."""
    try:
        d = json.loads(crudo)
    except ValueError as e:
        raise LLMRespuestaInvalida(f'no es JSON: {e}') from None
    if not isinstance(d, dict) or 'objeto' not in d:
        raise LLMRespuestaInvalida('falta "objeto"')
    objeto = d.get('objeto')
    if objeto is not None and not isinstance(objeto, str):
        raise LLMRespuestaInvalida('"objeto" no es texto ni null')
    return LLMRespuesta(objeto, bool(d.get('ambiguo', False)), str(d.get('reaccion') or ''), crudo)


@dataclass
class PromptJuez:
    version: str
    plantilla: str
    temperatura: float = 0.0

    def render(self, texto: str, id_elegido: str, candidatos: dict) -> str:
        objetos = '; '.join(f'{i}: {", ".join(t)}' for i, t in candidatos.items())
        return self.plantilla.format(texto=texto, id_elegido=id_elegido, objetos=objetos)


def load_prompt(path) -> PromptJuez:
    with open(path, encoding='utf-8') as f:
        d = yaml.safe_load(f) or {}
    return PromptJuez(str(d['version']), str(d['plantilla']), float(d.get('temperatura', 0)))


# [lp:judge-llm]
class JudgeLLM(ABC):
    modelo: str = ''
    version_prompt: str = ''

    @abstractmethod
    def resolve(self, text: str, target_id: str, candidates: dict) -> LLMRespuesta:
        """Juzga un intento. `candidates` es {id: [nombre, *sinonimos]} de todo el catálogo.

        Lanza una excepción si el proveedor falla (red, cuota, respuesta inválida).
        """

    def preflight(self) -> tuple:
        """(ok, detalle): verificación de conexión antes de iniciar la sesión."""
        return True, 'sin verificación'
# [/lp]


class MockJudgeLLM(JudgeLLM):
    """Simula al LLM sin red: decide con el juez determinista y reacciona con el banco.

    - `ambiguo` es true si el intento nombra exactamente más de un objeto.
    - `falla` inyecta fallas para pruebas: '' (ninguna), 'error' (lanza ConnectionError)
      o 'lento' (tarda `lento_s` segundos, para probar `juez.llm_timeout_s`).
    """

    modelo = 'mock'

    def __init__(self, catalog: Catalog, banco: BancoFrases, version_prompt: str = 'mock',
                 umbral_similitud: float = 0.8, falla: str = '', lento_s: float = 5.0):
        self.det = JuezDeterminista(catalog, umbral_similitud)
        self.banco = banco
        self.version_prompt = version_prompt
        self.falla = falla
        self.lento_s = lento_s

    # [lp:mock-resolve]
    def resolve(self, text, target_id, candidates):
        if self.falla == 'error':
            raise ConnectionError('falla simulada del LLM')
        if self.falla == 'lento':
            time.sleep(self.lento_s)
        d = self.det.decidir(self.det.norm(text))
        ambiguo = len(d.mencionados) > 1
        objeto = None if ambiguo else d.objeto
        momento = 'ambiguo' if ambiguo else ('acierto' if objeto == target_id else 'fallo')
        reaccion, _ = self.banco.elegir(momento)
        crudo = json.dumps({'objeto': objeto, 'ambiguo': ambiguo, 'reaccion': reaccion},
                           ensure_ascii=False)
        return parse_respuesta(crudo)
    # [/lp]

    def preflight(self):
        return True, 'omitido: proveedor mock'
