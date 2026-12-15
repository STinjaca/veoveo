"""Fábrica de proveedores según `modelos.provider` de config/session.yaml.

- `mock`: MockVisionProvider (lee mock_vision.yaml del mismo directorio de
  config) y MockJudgeLLM (siempre null). Funciona sin red ni credenciales (RNF3).
- `genai`: Gemini con el SDK google-genai (AI Studio o Vertex AI, según el
  entorno; ver core/genai_provider.py). Cada interfaz tiene su modelo en
  `modelos.<interfaz>` y, opcional, su nivel de razonamiento en
  `modelos.razonamiento.<interfaz>`. Si falta un modelo o una credencial, falla de
  forma explícita en lugar de caer en el mock, para que una sesión nunca use
  pistas falsas sin darse cuenta.
- `openai`: cualquier backend OpenAI-compatible (Ollama, Docker Model Runner, LM
  Studio, vLLM…) en `modelos.base_url` o VEOVEO_LLM_BASE_URL. Mismos puertos, prompts,
  plazos y reintentos que `genai`; solo cambia el transporte (core/openai_compat.py).
  Es para desarrollo y pruebas locales, no un proveedor del estudio (issue #3).
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import yaml

from veoveo.core.catalog import Catalog, load_catalog
from veoveo.core.clue_llm import ClueLLM, MockClueLLM
from veoveo.core.disyuntor import ConfigDisyuntor, Disyuntor
from veoveo.core.frases import BancoFrases, load_banco
from veoveo.core.judge_llm import JudgeLLM, MockJudgeLLM
from veoveo.core.prompts import load_prompts
from veoveo.core.vision import MockVisionProvider, VisionProvider

PROVIDERS = ('mock', 'genai', 'openai')
DEFAULT_PROVIDER = 'mock'
# Una clave de modelo por interfaz: detección, pista 1, pista 2 (ClueLLM) y juez.
INTERFACES = ('vision', 'pista1', 'pista2', 'juez')
RAZONAMIENTOS = ('minimal', 'low', 'medium', 'high')


class ProviderError(ValueError):
    pass


@dataclass
class Providers:
    nombre: str
    vision: VisionProvider
    judge_llm: JudgeLLM
    clue_llm: ClueLLM
    # Con genai u openai: el del cliente compartido (core/disyuntor.py). El nodo le
    # pone `al_cambiar` para avisar al operador. None con mock.
    disyuntor: Optional[Disyuntor] = None


def load_session(path) -> dict:
    with open(path, encoding='utf-8') as f:
        return yaml.safe_load(f) or {}


def provider_name(session: dict) -> str:
    nombre = ((session.get('modelos') or {}).get('provider') or DEFAULT_PROVIDER)
    nombre = str(nombre).strip().lower()
    if nombre not in PROVIDERS:
        raise ProviderError(f'modelos.provider={nombre!r} no es uno de {PROVIDERS}')
    return nombre


# [lp:modelos]
def modelos_por_interfaz(session: dict) -> dict:
    """{interfaz: (modelo, razonamiento)} de `modelos`. Falla si falta alguno."""
    m = session.get('modelos') or {}
    faltan = [i for i in INTERFACES if not str(m.get(i) or '').strip()]
    if faltan:
        raise ProviderError('modelos.provider=genai necesita un modelo por interfaz; faltan '
                            + ', '.join(f'modelos.{i}' for i in faltan))
    razon = m.get('razonamiento') or {}
    if not isinstance(razon, dict):
        raise ProviderError('modelos.razonamiento debe ser {interfaz: nivel}')
    fuera = sorted(set(razon) - set(INTERFACES))
    if fuera:
        raise ProviderError(f'modelos.razonamiento: interfaces desconocidas {fuera}')
    out = {}
    for i in INTERFACES:
        nivel = razon.get(i)
        nivel = None if nivel in (None, '') else str(nivel).strip().lower()
        if nivel is not None and nivel not in RAZONAMIENTOS:
            raise ProviderError(f'modelos.razonamiento.{i}={nivel!r} no es uno de {RAZONAMIENTOS}')
        out[i] = (str(m[i]).strip(), nivel)
    return out
# [/lp]


def respaldos_de(session: dict) -> dict:
    """`modelos.respaldo`: {modelo: modelo de respaldo ante un 429}. Falla si no es un mapa
    de textos o si un modelo se respalda a sí mismo."""
    r = (session.get('modelos') or {}).get('respaldo') or {}
    if not isinstance(r, dict) or not all(isinstance(k, str) and isinstance(v, str)
                                          for k, v in r.items()):
        raise ProviderError('modelos.respaldo debe ser {modelo: modelo de respaldo}')
    propios = [k for k, v in r.items() if k.strip() == v.strip()]
    if propios:
        raise ProviderError(f'modelos.respaldo: {propios[0]} se respalda a sí mismo')
    return {k.strip(): v.strip() for k, v in r.items()}


# [lp:make-providers]
def make_providers(session: dict, config_dir, catalog: Catalog = None,
                   banco: BancoFrases = None, transporte=None) -> Providers:
    """`catalog` y `banco` se cargan de `config_dir` si no se pasan. El banco del mock
    usa su propia semilla, distinta de la del banco de reacciones del juego.
    `transporte` reemplaza al SDK en los tests del proveedor genai."""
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
        vision = MockVisionProvider(mock_path, version_prompt=prompts['pista1'].version,
                                    version_deteccion=prompts['deteccion'].version)
        clue = MockClueLLM(version_prompt=prompts['pista2'].version)
        return Providers(nombre, vision, llm, clue)
    return _make_genai(session, config_dir, transporte, nombre)


def _make_genai(session: dict, config_dir: Path, transporte=None,
                nombre: str = 'genai') -> Providers:
    from veoveo.core.genai_provider import (ClienteGemini, GenaiClueLLM, GenaiError,
                                            GenaiJudgeLLM, GenaiVisionProvider)
    modelos = modelos_por_interfaz(session)
    prompts = load_prompts(config_dir)
    timeout = float((session.get('juez') or {}).get('llm_timeout_s', 2.0))
    try:
        if nombre == 'openai':
            import os
            from veoveo.core.openai_compat import ENV_API_KEY, TransporteOpenAI, base_url_de
            transporte = transporte or TransporteOpenAI(base_url_de(session),
                                                        os.environ.get(ENV_API_KEY))
            cliente = ClienteGemini(timeout_s=timeout, transporte=transporte, backend='openai',
                                    respaldos=respaldos_de(session))
        else:
            cliente = ClienteGemini(timeout_s=timeout, transporte=transporte,
                                    respaldos=respaldos_de(session))
    except GenaiError as e:
        raise ProviderError(f'provider {nombre}: {e}') from None
    try:
        cfg_d = ConfigDisyuntor.desde_dict((session.get('modelos') or {}).get('disyuntor'))
    except (TypeError, ValueError) as e:
        raise ProviderError(str(e)) from None
    modelo_sonda, razon_sonda = modelos['juez']
    disyuntor = None
    if cfg_d.fallas:
        disyuntor = Disyuntor(
            cfg_d, sondear=lambda: cliente.preflight(modelo_sonda, razon_sonda, sonda=True)[0])
        cliente.disyuntor = disyuntor
    vision = GenaiVisionProvider(cliente, modelos['vision'][0], prompts['deteccion'],
                                 modelos['pista1'][0], prompts['pista1'],
                                 razonamiento_deteccion=modelos['vision'][1],
                                 razonamiento_pista1=modelos['pista1'][1],
                                 timeout_s=float((session.get('vision') or {})
                                                 .get('timeout_s', timeout)))
    juez = GenaiJudgeLLM(cliente, modelos['juez'][0], prompts['juez'],
                         razonamiento=modelos['juez'][1])
    clue = GenaiClueLLM(cliente, modelos['pista2'][0], prompts['pista2'],
                        razonamiento=modelos['pista2'][1])
    return Providers(nombre, vision, juez, clue, disyuntor)
# [/lp]
