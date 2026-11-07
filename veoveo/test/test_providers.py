import os

import yaml

from veoveo.core.judge_llm import MockJudgeLLM
from veoveo.core.vision import Detection, MockVisionProvider

CONFIG = os.path.join(os.path.dirname(__file__), '..', 'config')


def test_mock_vision_detect_por_zona(tmp_path, catalog):
    path = tmp_path / 'mock_vision.yaml'
    path.write_text(yaml.safe_dump({
        'zonas': {'izquierda': [{'id': 'taza', 'box_2d': [1, 2, 3, 4]}], 'derecha': []},
    }))
    vp = MockVisionProvider(path)
    dets = {d.id: d for d in vp.detect('izquierda', frame=None, catalog=catalog)}
    assert set(dets) == set(catalog.ids)
    assert dets['taza'] == Detection('taza', True, [1, 2, 3, 4])
    assert dets['pelota'] == Detection('pelota', False, None)
    assert not any(d.visible for d in vp.detect('derecha', None, catalog))
    assert not any(d.visible for d in vp.detect('zona_inexistente', None, catalog))


def test_mock_vision_clues_y_fallback_a_ficha(catalog):
    vp = MockVisionProvider(data={'pistas': {'taza': {'color': 'rojo oscuro', 'forma_material': 'lisa'}}})
    assert vp.clues('taza', 'izquierda', None, None, catalog) == {'color': 'rojo oscuro', 'forma_material': 'lisa'}
    assert vp.clues('pelota', 'centro', None, None, catalog) == {'color': 'amarilla', 'forma_material': 'redonda'}


def test_mock_vision_yaml_de_config_carga(catalog):
    vp = MockVisionProvider(os.path.join(CONFIG, 'mock_vision.yaml'))
    assert any(d.visible for d in vp.detect('izquierda', None, catalog))


def test_mock_judge_llm_simula_una_respuesta(catalog, banco):
    r = MockJudgeLLM(catalog, banco).resolve('la taza', 'taza', catalog.terms())
    assert (r.objeto, r.ambiguo, r.reaccion) == ('taza', False, 'frase de acierto')


def test_session_yaml_tiene_provider_y_umbral():
    with open(os.path.join(CONFIG, 'session.yaml'), encoding='utf-8') as f:
        s = yaml.safe_load(f)
    assert s['modelos']['provider'] in ('mock', 'genai')
    assert 0.0 < s['juez']['similitud_umbral'] <= 1.0
