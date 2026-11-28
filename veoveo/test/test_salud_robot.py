"""Salud del robot vista desde el juego (core/salud_robot.py), sin ROS."""

import pytest

from veoveo.core.salud_robot import VozRobot

SOCKET = 'Error in say service: Socket is not connected'


# --- Voz: say fallidos en plan_done -----------------------------------------------

def test_plan_sin_say_no_cambia_nada():
    v = VozRobot(pausar_tras=2)
    assert v.plan(0, 0) == ([], False)
    assert v.como_dict() == {'ok': True, 'racha': 0, 'error': None}


def test_primera_falla_alerta_una_vez_y_la_recuperacion_tambien():
    v = VozRobot()
    alertas, pausar = v.plan(2, 2, SOCKET)
    assert not pausar and len(alertas) == 1
    assert 'no está hablando' in alertas[0] and 'Socket is not connected' in alertas[0]
    assert 'make bringup' in alertas[0]
    assert v.plan(1, 1, SOCKET) == ([], False)        # sigue mudo: sin alerta repetida
    assert v.como_dict() == {'ok': False, 'racha': 2, 'error': SOCKET}
    alertas, _ = v.plan(1, 0)
    assert alertas == ['El robot volvió a hablar, después de 2 planes sin voz.']
    assert v.ok and v.error is None
    assert v.plan(1, 0) == ([], False)


def test_pausa_tras_n_planes_seguidos_sin_voz():
    v = VozRobot(pausar_tras=2)
    assert v.plan(1, 1, SOCKET)[1] is False
    alertas, pausar = v.plan(1, 1, SOCKET)
    assert pausar and 'Sesión en pausa' in alertas[-1]
    assert v.plan(1, 1, SOCKET)[1] is True            # sigue mudo tras reanudar: otra pausa
    v.plan(1, 0)
    assert v.plan(1, 1, SOCKET)[1] is False           # la racha volvió a empezar


def test_sin_pausa_con_cero_y_error_largo_recortado():
    v = VozRobot(pausar_tras=0)
    for _ in range(10):
        assert v.plan(1, 1, 'x' * 1000)[1] is False
    assert len(v.error) == 200
    with pytest.raises(ValueError):
        VozRobot(pausar_tras=-1)
