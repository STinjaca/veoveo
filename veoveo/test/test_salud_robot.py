"""Salud del robot vista desde el juego (core/salud_robot.py), sin ROS."""

from pathlib import Path

import pytest

from veoveo.core.renderer import cargar_config
from veoveo.core.salud_robot import (NAOQI, ConfigSalud, MonitorSalud, SondaNaoqi, VozRobot,
                                     alerta_robot, evaluar_interfaces, joint_states_viejo)

CONFIG = Path(__file__).resolve().parents[1] / 'config'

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


# --- Interfaces de /nao (chequeo del behavior_renderer) ------------------------------

TODO_BIEN = ({'say': True, 'go_to_posture': True, 'point_at': True},
             {'set_leds': 1, 'joint_trajectory': 1})


def test_evaluar_todo_disponible():
    assert evaluar_interfaces(*TODO_BIEN) == {'ok': True, 'faltan': [], 'detalle': ''}


def test_evaluar_dice_que_falta_y_por_que():
    # naoqi_miscellaneous murió: /nao/set_leds quedó sin suscriptor.
    e = evaluar_interfaces({'say': False, 'point_at': True}, {'set_leds': 0, 'joint_trajectory': 2},
                           ns='nao/')
    assert e['ok'] is False
    assert e['faltan'] == ['/nao/say', '/nao/set_leds']
    assert e['detalle'] == 'servicio no disponible: /nao/say; nadie escucha: /nao/set_leds'


def test_monitor_publica_solo_al_cambiar_y_confirma_las_fallas():
    m = MonitorSalud(confirmar=2)
    bien = evaluar_interfaces(*TODO_BIEN)
    mal = evaluar_interfaces({'say': True}, {'set_leds': 0})
    assert m.revisar(bien) == bien                 # el primer estado se publica
    assert m.revisar(bien) is None
    assert m.revisar(mal) is None                  # una sola revisión mala: se espera
    assert m.revisar(mal) == mal                   # confirmada
    assert m.revisar(mal) is None
    peor = evaluar_interfaces({'say': False}, {'set_leds': 0})
    assert m.revisar(peor) == peor                 # cambió lo que falta
    assert m.revisar(bien) == bien                 # la recuperación sale de inmediato


def test_monitor_un_parpadeo_no_avisa():
    m = MonitorSalud(confirmar=2)
    bien = evaluar_interfaces(*TODO_BIEN)
    m.revisar(bien)
    assert m.revisar(evaluar_interfaces({'say': False}, {})) is None
    assert m.revisar(bien) is None                 # nunca se publicó la falla


def test_alerta_robot_al_caer_al_cambiar_y_al_volver():
    bien = evaluar_interfaces(*TODO_BIEN)
    mal = evaluar_interfaces({'say': True}, {'set_leds': 0})
    assert alerta_robot(None, bien) is None
    texto = alerta_robot(bien, mal)
    assert texto.startswith('Robot: nadie escucha: /nao/set_leds') and 'make bringup' in texto
    assert alerta_robot(None, mal) == texto        # el game_manager arrancó con el robot caído
    assert alerta_robot(mal, dict(mal)) is None
    assert alerta_robot(mal, bien) == 'Robot: volvieron todas las interfaces de /nao.'
    assert alerta_robot(bien, None) is None


def test_config_salud_del_renderer_yaml():
    s = cargar_config(CONFIG / 'renderer.yaml').salud
    assert s.periodo_s == 2 and s.confirmar == 2
    assert s.servicios == ['say', 'go_to_posture', 'point_at']
    assert s.suscriptores == ['set_leds', 'joint_trajectory']
    assert ConfigSalud.desde_dict(None) == ConfigSalud()
    assert ConfigSalud.desde_dict({'periodo_s': 0}).periodo_s == 0
    for malo in ({'servicios': ['bailar']}, {'suscriptores': ['speech']}, {'periodo_s': -1},
                 {'confirmar': 0}):
        with pytest.raises(ValueError):
            ConfigSalud.desde_dict(malo)


# --- Sonda de NAOqi: que el nodo de voz exista no dice que NAOqi responda ----------

class Reloj:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def test_sonda_una_llamada_a_la_vez_y_respuesta_buena():
    r = Reloj()
    s = SondaNaoqi(3.0, r)
    assert s.error is None and not s.en_curso
    assert s.lanzar() and s.en_curso
    assert not s.lanzar()                         # no apila llamadas
    s.respuesta(60)
    assert s.error is None and not s.en_curso
    assert s.lanzar()


def test_sonda_vencida_marca_error_y_permite_otra():
    r = Reloj()
    s = SondaNaoqi(3.0, r)
    s.lanzar()
    r.t += 3.0
    assert not s.vencida()                        # justo en el plazo, todavía no
    r.t += 0.1
    assert s.vencida() and 'sin respuesta en 3 s' in s.error and not s.en_curso
    assert not s.vencida()
    s.lanzar()
    s.respuesta(50)
    assert s.error is None                        # NAOqi volvió


def test_sonda_volumen_cero_o_sin_respuesta_es_falla():
    s = SondaNaoqi(3.0, Reloj())
    s.lanzar()
    s.respuesta(0)                                # lo que devuelve naoqi_speech si NAOqi falla
    assert 'devolvió 0' in s.error
    s.lanzar()
    s.respuesta(None)
    assert s.error == 'get_volume sin respuesta'


def test_sonda_sin_servicio_no_opina():
    s = SondaNaoqi(3.0, Reloj())
    s.lanzar()
    s.respuesta(0)
    s.sin_servicio()
    assert s.error is None and not s.en_curso


def test_evaluar_con_naoqi_caido_y_alertas():
    bien = evaluar_interfaces(*TODO_BIEN)
    caido = evaluar_interfaces(*TODO_BIEN, naoqi='get_volume devolvió 0')
    assert caido['ok'] is False and caido['faltan'] == [NAOQI]
    assert caido['detalle'] == 'NAOqi no responde (get_volume devolvió 0)'
    texto = alerta_robot(bien, caido)
    assert texto.startswith('Robot: NAOqi no responde') and 'make bringup' in texto
    assert alerta_robot(caido, bien).startswith('Robot: NAOqi responde otra vez')
    ambos = evaluar_interfaces({'say': False}, {'set_leds': 1}, naoqi='x')
    assert ambos['faltan'] == ['/nao/say', NAOQI]


def test_monitor_confirma_la_caida_de_naoqi():
    m = MonitorSalud(confirmar=2)
    bien = evaluar_interfaces(*TODO_BIEN)
    caido = evaluar_interfaces(*TODO_BIEN, naoqi='get_volume sin respuesta en 3 s')
    assert m.revisar(bien) is not None
    assert m.revisar(caido) is None               # una sola revisión mala no avisa
    assert m.revisar(caido)['faltan'] == [NAOQI]
    assert m.revisar(bien)['ok'] is True


def test_config_sonda():
    s = cargar_config(CONFIG / 'renderer.yaml').salud
    assert s.sonda_naoqi is True and s.sonda_timeout_s == 2
    assert ConfigSalud.desde_dict({'sonda_naoqi': False}).sonda_naoqi is False
    with pytest.raises(ValueError):
        ConfigSalud.desde_dict({'sonda_timeout_s': 0})


def test_alerta_con_lo_critico_dice_reconectando_sin_pedir_nada():
    bien = evaluar_interfaces(*TODO_BIEN)
    caido = evaluar_interfaces(*TODO_BIEN, naoqi='x')
    criticos = ('NAOqi', '/nao/say')
    texto = alerta_robot(bien, caido, criticos)
    assert 'Reconectando' in texto and 'make bringup' not in texto
    leds = evaluar_interfaces({'say': True}, {'set_leds': 0})
    assert 'make bringup' in alerta_robot(bien, leds, criticos)


# --- joint_states: NAOqi responde, pero el driver quedó mudo tras un corte ------------

def test_joint_states_viejo_solo_pasado_el_limite():
    assert joint_states_viejo(100.0, 104.9, 5.0) is None
    assert joint_states_viejo(100.0, 108.0, 5.0) == pytest.approx(8.0)
    assert joint_states_viejo(100.0, 900.0, 0) is None          # 0 = sin chequeo
    assert joint_states_viejo(None, 900.0, 5.0) is None


def test_evaluar_con_el_driver_mudo_y_alertas():
    bien = evaluar_interfaces(*TODO_BIEN)
    mudo = evaluar_interfaces(*TODO_BIEN, joint_states_hace_s=12.3)
    assert mudo['ok'] is False and mudo['faltan'] == ['/nao/joint_states']
    assert 'la cabeza no obedece' in mudo['detalle'] and '12 s' in mudo['detalle']
    criticos = ('NAOqi', '/nao/say', '/nao/joint_states')
    assert 'Reconectando' in alerta_robot(bien, mudo, criticos)
    assert alerta_robot(mudo, bien, criticos) == (
        'Robot: el driver volvió a publicar y la cabeza obedece otra vez.')
    ambos = evaluar_interfaces(*TODO_BIEN, naoqi='x', joint_states_hace_s=9)
    assert ambos['faltan'] == ['NAOqi', '/nao/joint_states']


def test_config_joint_states():
    s = cargar_config(CONFIG / 'renderer.yaml').salud
    assert s.joint_states_max_s == 5
    assert ConfigSalud.desde_dict({'joint_states_max_s': 0}).joint_states_max_s == 0
    with pytest.raises(ValueError):
        ConfigSalud.desde_dict({'joint_states_max_s': -1})
