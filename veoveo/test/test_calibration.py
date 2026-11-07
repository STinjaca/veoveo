import os

import yaml

from veoveo.core.vision import Detection  # noqa: F401  (asegura que el paquete importa)

CONFIG = os.path.join(os.path.dirname(__file__), '..', 'config')


def load(name):
    with open(os.path.join(CONFIG, name), encoding='utf-8') as f:
        return yaml.safe_load(f)


def test_calibracion_de_ejemplo_esta_marcada_como_no_calibrada():
    cal = load('calibration.yaml')
    assert cal['calibrado'] is False
    with open(os.path.join(CONFIG, 'calibration.yaml'), encoding='utf-8') as f:
        assert 'NO CALIBRADO' in f.read()


def test_calibracion_cubre_zonas_y_todos_los_objetos(catalogo_real):
    cal = load('calibration.yaml')
    assert set(cal['zonas']) == {'izquierda', 'centro', 'derecha'}
    assert set(cal['objetos']) == set(catalogo_real.ids)
    for obj_id, c in cal['objetos'].items():
        assert c['zona'] in cal['zonas'], obj_id
        assert set(c['mirar']) == {'yaw', 'pitch'}, obj_id
        assert set(c['punto']) == {'x', 'y', 'z'}, obj_id


def test_zonas_de_calibracion_y_mock_vision_coinciden():
    cal = load('calibration.yaml')
    mock = load('mock_vision.yaml')
    zona_mock = {d['id']: z for z, dets in mock['zonas'].items() for d in dets}
    assert {o: c['zona'] for o, c in cal['objetos'].items()} == zona_mock
