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

from veoveo.core.judge_llm import JudgeLLM, MockJudgeLLM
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
def make_providers(session: dict, config_dir) -> Providers:
    nombre = provider_name(session)
    config_dir = Path(config_dir)
    if nombre == 'mock':
        mock_path = config_dir / 'mock_vision.yaml'
        if not mock_path.is_file():
            raise ProviderError(f'provider mock: no existe {mock_path}')
        return Providers(nombre, MockVisionProvider(mock_path), MockJudgeLLM())
    raise NotImplementedError(
        'modelos.provider=genai todavía no está implementado (fase 2: vision_node con '
        'Gemini). Usa modelos.provider: mock.')
# [/lp]
