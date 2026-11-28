import os

import pytest

from veoveo.core.clue_llm import MockClueLLM
from veoveo.core.judge_llm import MockJudgeLLM
from veoveo.core.providers import ProviderError, load_session, make_providers, provider_name
from veoveo.core.vision import MockVisionProvider

CONFIG = os.path.join(os.path.dirname(__file__), '..', 'config')


def test_session_yaml_real_usa_mock():
    s = load_session(os.path.join(CONFIG, 'session.yaml'))
    p = make_providers(s, CONFIG)
    assert p.nombre == 'mock'
    assert isinstance(p.vision, MockVisionProvider)
    assert isinstance(p.judge_llm, MockJudgeLLM)
    assert p.judge_llm.version_prompt == 'juez-v5'
    assert p.vision.version_prompt == 'pista1-v1' and p.clue_llm.version_prompt == 'pista2-v1'
    assert isinstance(p.clue_llm, MockClueLLM)


def copiar_config(dst, *nombres):
    import shutil
    for n in nombres:
        (dst / n).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(os.path.join(CONFIG, n), dst / n)


def test_mock_lee_mock_vision_del_directorio_de_config(tmp_path, catalogo_real):
    copiar_config(tmp_path, 'catalog.yaml', 'frases.yaml', 'prompts/juez.yaml',
                  'prompts/pista1.yaml', 'prompts/pista2.yaml', 'prompts/deteccion.yaml')
    (tmp_path / 'mock_vision.yaml').write_text(
        'zonas:\n  derecha:\n    - {id: dado, box_2d: [1, 2, 3, 4]}\n', encoding='utf-8')
    p = make_providers({'modelos': {'provider': 'mock'}}, tmp_path)
    vistos = [d.id for d in p.vision.detect('derecha', None, catalogo_real) if d.visible]
    assert vistos == ['dado']


def test_mock_sin_mock_vision_falla_claro(tmp_path):
    with pytest.raises(ProviderError, match='mock_vision.yaml'):
        make_providers({'modelos': {'provider': 'mock'}}, tmp_path)


@pytest.mark.parametrize('session, nombre', [
    ({}, 'mock'),                                   # por defecto
    ({'modelos': {}}, 'mock'),
    ({'modelos': {'provider': ' GenAI '}}, 'genai'),
])
def test_provider_name(session, nombre):
    assert provider_name(session) == nombre


def test_provider_desconocido_falla():
    with pytest.raises(ProviderError, match='ninguno'):
        provider_name({'modelos': {'provider': 'ninguno'}})


def test_genai_sin_modelos_no_cae_en_mock():
    with pytest.raises(ProviderError, match='modelos.vision'):
        make_providers({'modelos': {'provider': 'genai'}}, CONFIG)
