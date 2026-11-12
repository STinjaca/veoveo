"""Fábrica de proveedores según `modelos.provider` de config/session.yaml.

- `mock`: MockVisionProvider (lee mock_vision.yaml del mismo directorio de
  config) y MockJudgeLLM (siempre null). Funciona sin red ni credenciales (RNF3).
- `genai`: Gemini con el SDK google-genai (AI Studio o Vertex AI). Todavía no
  está implementado (fase 2): falla de forma explícita en lugar de caer en el
  mock, para que una sesión nunca use pistas falsas sin darse cuenta.
"""

from dataclasses import dataclass
from pathlib import Path

import yaml

from veoveo.core.catalog import Catalog, load_catalog
from veoveo.core.clue_llm import ClueLLM, MockClueLLM
from veoveo.core.frases import BancoFrases, load_banco
from veoveo.core.judge_llm import JudgeLLM, MockJudgeLLM
from veoveo.core.prompts import load_prompts
from veoveo.core.vision import MockVisionProvider, VisionProvider

PROVIDERS = ('mock', 'genai')
DEFAULT_PROVIDER = 'mock'


class ProviderError(ValueError):
    pass


@dataclass
class Providers:
    nombre: str
    vision: VisionProvider
    judge_llm: JudgeLLM
    clue_llm: ClueLLM


def load_session(path) -> dict:
    with open(path, encoding='utf-8') as f:
        return yaml.safe_load(f) or {}


def provider_name(session: dict) -> str:
    nombre = ((session.get('modelos') or {}).get('provider') or DEFAULT_PROVIDER)
    nombre = str(nombre).strip().lower()
    if nombre not in PROVIDERS:
        raise ProviderError(f'modelos.provider={nombre!r} no es uno de {PROVIDERS}')
    return nombre


# [lp:make-providers]
def make_providers(session: dict, config_dir, catalog: Catalog = None,
                   banco: BancoFrases = None) -> Providers:
    """`catalog` y `banco` se cargan de `config_dir` si no se pasan. El banco del mock
    usa su propia semilla, distinta de la del banco de reacciones del juego."""
    nombre = provider_name(session)
    config_dir = Path(config_dir)
    if nombre == 'mock':
        mock_path = config_dir / 'mock_vision.yaml'
        if not mock_path.is_file():
            raise ProviderError(f'provider mock: no existe {mock_path}')
        catalog = catalog or load_catalog(config_dir / 'catalog.yaml')
        banco = banco or load_banco(config_dir / 'frases.yaml', semilla=0)
        juez = session.get('juez') or {}
        prompts = load_prompts(config_dir)
        llm = MockJudgeLLM(catalog, banco, version_prompt=prompts['juez'].version,
                           umbral_similitud=float(juez.get('similitud_umbral', 0.8)))
        vision = MockVisionProvider(mock_path, version_prompt=prompts['pista1'].version)
        clue = MockClueLLM(version_prompt=prompts['pista2'].version)
        return Providers(nombre, vision, llm, clue)
    raise NotImplementedError(
        'modelos.provider=genai todavía no está implementado (fase 2: vision_node con '
        'Gemini). Usa modelos.provider: mock.')
# [/lp]
