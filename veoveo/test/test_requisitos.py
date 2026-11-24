"""requisitos.requiere_en_contenedor: salta en el host y falla en el contenedor."""

from pathlib import Path

import pytest

import requisitos as R

NO_EXISTE = 'modulo_que_no_existe_veoveo'


def test_en_el_host_salta():
    with pytest.raises(pytest.skip.Exception):
        R.requiere_en_contenedor(NO_EXISTE, env={})


def test_en_el_contenedor_falla_y_dice_que_hacer():
    with pytest.raises(pytest.fail.Exception, match='make sinfonia-build'):
        R.requiere_en_contenedor(NO_EXISTE, env={R.VAR: '1'})


def test_con_el_modulo_no_hace_nada():
    R.requiere_en_contenedor('json', env={R.VAR: '1'})


def test_el_compose_marca_el_contenedor():
    compose = (Path(__file__).resolve().parents[2] / 'docker' / 'compose.yaml').read_text()
    assert 'VEOVEO_CONTENEDOR: "1"' in compose
