"""scripts/verificar_bringup.py: la parte sin ROS (qué tópicos faltan y la pose
de la cabeza en un JointState)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))

import verificar_bringup as vb  # noqa: E402


def test_faltantes_con_el_bringup_arriba():
    nombres = ['/nao/joint_states', '/nao/joint_trajectory', '/rosout', '/veoveo/plan']
    assert vb.faltantes(nombres) == []


def test_faltantes_en_otro_dominio():
    assert vb.faltantes(['/rosout', '/parameter_events']) == list(vb.REQUERIDOS)


def test_faltantes_sin_namespace():
    # El bringup sin namespace publica /joint_states: veoveo no lo ve.
    assert vb.faltantes(['/joint_states', '/joint_trajectory']) == list(vb.REQUERIDOS)


def test_cabeza_extrae_yaw_y_pitch():
    nombres = ['HeadYaw', 'HeadPitch', 'LShoulderPitch']
    assert vb.cabeza(nombres, [0.3, -0.1, 1.4]) == {'HeadYaw': 0.3, 'HeadPitch': -0.1}


def test_cabeza_sin_articulaciones_de_la_cabeza():
    assert vb.cabeza(['LShoulderPitch'], [1.4]) == {}
