"""scripts/preflight.py: lo que debe estar listo antes de una sesión real."""

import shutil
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))

import preflight as P  # noqa: E402
from veoveo.core.calibracion import a_yaml  # noqa: E402

CONFIG = Path(__file__).resolve().parents[1] / 'config'
SECRETO = 'valor-que-nunca-debe-salir-123'


@pytest.fixture
def repo(tmp_path):
    """Un repo mínimo: la configuración real, con provider genai y una calibración local
    completa armada desde el ejemplo."""
    cfg = tmp_path / 'veoveo' / 'config'
    shutil.copytree(CONFIG, cfg, ignore=shutil.ignore_patterns('calibration.local.yaml*'))
    sesion = yaml.safe_load((cfg / 'session.yaml').read_text())
    sesion['modelos']['provider'] = 'genai'
    (cfg / 'session.yaml').write_text(yaml.safe_dump(sesion, allow_unicode=True))
    cal = yaml.safe_load((cfg / 'calibration.yaml').read_text())
    cal['calibrado'] = True
    (cfg / 'calibration.local.yaml').write_text(yaml.safe_dump(cal, allow_unicode=True))
    return tmp_path


def mic_ok(url):
    return {'conectado': True}


ENV_AISTUDIO = {'GOOGLE_API_KEY': SECRETO}


def resultados(repo, env, abrir=mic_ok):
    return {n: (ok, d) for n, ok, d in P.revisar(repo, env, 'https://localhost:8443', abrir)}


def test_todo_listo(repo):
    r = resultados(repo, ENV_AISTUDIO)
    assert all(ok for ok, _ in r.values()), r


def test_provider_mock_falla(repo):
    cfg = repo / 'veoveo' / 'config'
    s = yaml.safe_load((cfg / 'session.yaml').read_text())
    s['modelos']['provider'] = 'mock'
    (cfg / 'session.yaml').write_text(yaml.safe_dump(s))
    ok, detalle = resultados(repo, ENV_AISTUDIO)['provider']
    assert not ok and 'mock' in detalle


def test_sin_calibracion_local_falla_aunque_exista_el_ejemplo(repo):
    (repo / 'veoveo' / 'config' / 'calibration.local.yaml').unlink()
    ok, detalle = resultados(repo, ENV_AISTUDIO)['calibración']
    assert not ok and 'make calibrar' in detalle


def test_calibracion_a_medias_falla(repo):
    local = repo / 'veoveo' / 'config' / 'calibration.local.yaml'
    cal = yaml.safe_load(local.read_text())
    cal['calibrado'] = False
    local.write_text(yaml.safe_dump(cal))
    assert not resultados(repo, ENV_AISTUDIO)['calibración'][0]


def test_calibracion_por_variable_con_ruta_del_contenedor(repo):
    local = repo / 'veoveo' / 'config' / 'calibration.local.yaml'
    otra = repo / 'cal' / 'salon.yaml'
    otra.parent.mkdir()
    local.rename(otra)
    env = dict(ENV_AISTUDIO, VEOVEO_CALIBRATION=P.EN_CONTENEDOR + '/cal/salon.yaml')
    assert resultados(repo, env)['calibración'][0]


def test_entorno_sin_credenciales_falla_sin_mostrar_valores(repo):
    ok, detalle = resultados(repo, {'VERTEX_PROJECT': SECRETO})['entorno']
    assert not ok and 'VERTEX_PROJECT' in detalle and 'GOOGLE_CLOUD_PROJECT' in detalle
    assert SECRETO not in detalle


def test_vertex_necesita_el_archivo_de_credenciales(repo):
    env = {'GOOGLE_GENAI_USE_ENTERPRISE': 'true', 'GOOGLE_CLOUD_PROJECT': SECRETO,
           'GOOGLE_CLOUD_LOCATION': 'global'}
    ok, detalle = resultados(repo, env)['entorno']
    assert not ok and 'GOOGLE_APPLICATION_CREDENTIALS' in detalle
    env['GOOGLE_APPLICATION_CREDENTIALS'] = P.EN_CONTENEDOR + '/.secrets/adc.json'
    assert not resultados(repo, env)['entorno'][0]                 # no existe
    (repo / '.secrets').mkdir()
    (repo / '.secrets' / 'adc.json').write_text('{}')
    ok, detalle = resultados(repo, env)['entorno']
    assert ok and SECRETO not in detalle


def test_logs_no_escribible_falla(repo):
    (repo / 'logs').write_text('un archivo, no un directorio')
    assert not resultados(repo, ENV_AISTUDIO)['logs'][0]


def test_mic_client_caido_o_sin_rosbridge_falla(repo):
    def caido(url):
        raise ConnectionRefusedError('conexión rechazada')
    ok, detalle = resultados(repo, ENV_AISTUDIO, caido)['mic_client']
    assert not ok and 'make mic' in detalle
    ok, detalle = resultados(repo, ENV_AISTUDIO, lambda u: {'conectado': False})['mic_client']
    assert not ok and 'rosbridge' in detalle


def test_main_sale_con_1_y_lista_lo_que_falta(repo, monkeypatch, capsys):
    monkeypatch.setattr(P, 'RAIZ', repo)
    for k in list(__import__('os').environ):
        if k.startswith(('GOOGLE_', 'GEMINI_', 'VERTEX_', 'VEOVEO_')):
            monkeypatch.delenv(k)
    env = repo / '.env'
    env.write_text(f'GOOGLE_API_KEY={SECRETO}\n')
    monkeypatch.setattr(P, '_abrir', lambda url: (_ for _ in ()).throw(OSError('caído')))
    assert P.main(['--env', str(env)]) == 1
    salida = capsys.readouterr().out
    assert 'FALTA mic_client' in salida and 'Falta: mic_client.' in salida
    assert SECRETO not in salida


def test_leer_env(tmp_path):
    f = tmp_path / '.env'
    f.write_text('# comentario\nA=1\nB="dos"\nVACIA=\nmal\n')
    assert P.leer_env(f) == {'A': '1', 'B': 'dos', 'VACIA': ''}
    assert P.leer_env(tmp_path / 'no') == {}


def _hoy(repo, ids):
    cfg = repo / 'veoveo' / 'config'
    s = yaml.safe_load((cfg / 'session.yaml').read_text())
    s['objetos'] = ids
    (cfg / 'session.yaml').write_text(yaml.safe_dump(s, allow_unicode=True))


def test_preflight_dice_que_falta_calibrar_de_los_objetos_de_hoy_y_cuales_no_se_usan(repo):
    local = repo / 'veoveo' / 'config' / 'calibration.local.yaml'
    cal = yaml.safe_load(local.read_text())
    del cal['objetos']['pelota']
    cal['calibrado'] = False
    local.write_text(a_yaml(cal), encoding='utf-8')     # como lo escribe make calibrar
    _hoy(repo, ['taza', 'pelota'])
    ok, detalle = resultados(repo, ENV_AISTUDIO)['calibración']
    assert not ok and 'faltan por calibrar: pelota (zona, mirar, punto)' in detalle
    assert 'no se usan hoy:' in detalle and 'manzana' in detalle and 'taza,' not in detalle
    _hoy(repo, ['taza'])                                  # sin la pelota, queda listo
    ok, detalle = resultados(repo, ENV_AISTUDIO)['calibración']
    assert ok and 'calibrados los 1 objetos de hoy' in detalle and 'pelota' in detalle


def test_preflight_rechaza_un_objeto_que_no_esta_en_el_catalogo(repo):
    _hoy(repo, ['taza', 'jirafa'])
    ok, detalle = resultados(repo, ENV_AISTUDIO)['calibración']
    assert not ok and "'jirafa' no está en catalog.yaml" in detalle
