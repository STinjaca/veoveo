"""scripts/params_driver.py: el archivo de parámetros de naoqi_driver que usa
`make bringup` para encender o apagar el convertidor diag sin editar SinfonIA."""

import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))

import params_driver as pd  # noqa: E402

# Recorte con la misma forma que naoqi_driver_nao.yaml de SinfonIA.
BASE = {
    'bringup': {'namespace': 'nao', 'driver': {'boot_config_file': 'boot_config_NAO.json'}},
    'naoqi_driver': {'ros__parameters': {
        'nao_ip': '127.0.0.1',
        'converters.diag.enabled': False,
        'converters.diag.topic': '/diagnostics',
        'converters.info.enabled': True,
    }},
}


def test_enciende_diag_sin_tocar_lo_demas():
    salida = pd.aplicar(BASE, {pd.CLAVE_DIAG: True})
    params = salida['naoqi_driver']['ros__parameters']
    assert params[pd.CLAVE_DIAG] is True
    assert params['converters.info.enabled'] is True
    assert salida['bringup'] == BASE['bringup']
    assert BASE['naoqi_driver']['ros__parameters'][pd.CLAVE_DIAG] is False  # no muta la base


def test_acepta_el_formato_con_comodin():
    base = {'/**': {'ros__parameters': {pd.CLAVE_DIAG: False}}}
    assert pd.aplicar(base, {pd.CLAVE_DIAG: True})['/**']['ros__parameters'][pd.CLAVE_DIAG]


def test_falla_si_sinfonia_renombra_la_clave():
    base = {'naoqi_driver': {'ros__parameters': {'converters.diagnostics.enabled': False}}}
    with pytest.raises(pd.ParamsError, match='converters.diag.enabled'):
        pd.aplicar(base, {pd.CLAVE_DIAG: True})


def test_falla_sin_parametros_del_driver():
    with pytest.raises(pd.ParamsError):
        pd.aplicar({'bringup': {}}, {pd.CLAVE_DIAG: True})


@pytest.mark.parametrize('diag, esperado', [('on', True), ('off', False)])
def test_cli_escribe_la_copia(tmp_path, diag, esperado):
    base = tmp_path / 'naoqi_driver_nao.yaml'
    base.write_text(yaml.safe_dump(BASE), encoding='utf-8')
    out = tmp_path / 'salida.yaml'
    assert pd.main(['--base', str(base), '--out', str(out), '--diag', diag]) == 0
    params = yaml.safe_load(out.read_text(encoding='utf-8'))['naoqi_driver']['ros__parameters']
    assert params[pd.CLAVE_DIAG] is esperado
    assert yaml.safe_load(base.read_text(encoding='utf-8')) == BASE   # la base queda igual


def test_cli_sin_diag_copia_igual(tmp_path):
    base = tmp_path / 'b.yaml'
    base.write_text(yaml.safe_dump(BASE), encoding='utf-8')
    out = tmp_path / 'o.yaml'
    assert pd.main(['--base', str(base), '--out', str(out)]) == 0
    assert yaml.safe_load(out.read_text(encoding='utf-8')) == BASE


def test_cli_reporta_base_inexistente(tmp_path, capsys):
    assert pd.main(['--base', str(tmp_path / 'no.yaml'), '--out', str(tmp_path / 'o.yaml')]) == 1
    assert 'params_driver' in capsys.readouterr().err


def test_el_yaml_real_de_sinfonia_tiene_la_clave():
    """Si el workspace compartido está al lado, el YAML real conserva la clave."""
    real = (Path(__file__).resolve().parents[3] / 'naoqi_bringup2_sinfonIA' / 'config'
            / 'naoqi_driver_nao.yaml')
    if not real.is_file():
        pytest.skip('naoqi_bringup2_sinfonIA no está junto a este repo')
    base = yaml.safe_load(real.read_text(encoding='utf-8'))
    assert pd.CLAVE_DIAG in pd.parametros_driver(base)
