"""RobotRos (nodes/behavior_renderer.py) con publishers y servicios mock.

Necesita los mensajes de ROS 2 y de SinfonIA (naoqi_utilities_msgs). En el host
(`make test`) se salta; en el contenedor (`make ros-test`) falla si faltan, para que
un SinfonIA sin compilar no deje el nodo sin probar en silencio.
"""

import pytest

from requisitos import requiere_en_contenedor

requiere_en_contenedor('rclpy', 'naoqi_utilities_msgs')

from rclpy.task import Future  # noqa: E402

from veoveo.core.renderer import ConfigRenderer, Renderer  # noqa: E402
from veoveo.nodes.behavior_renderer import SERVICIOS, RobotRos  # noqa: E402


class PubMock:
    def __init__(self):
        self.msgs = []

    def publish(self, msg):
        self.msgs.append(msg)


class ClienteMock:
    """Cliente de servicio que responde de inmediato (o nunca, o no está)."""

    def __init__(self, tipo, disponible=True, responde=True, success=True):
        self.tipo = tipo
        self.disponible, self.responde, self.success = disponible, responde, success
        self.reqs = []

    def wait_for_service(self, timeout_sec=None):
        return self.disponible

    def call_async(self, req):
        self.reqs.append(req)
        fut = Future()
        if self.responde:
            resp = self.tipo.Response()
            if hasattr(resp, 'success'):
                resp.success = self.success
                resp.message = '' if self.success else 'falla del mock'
            fut.set_result(resp)
        return fut


def hacer(**por_servicio):
    from veoveo.nodes import behavior_renderer as br
    clientes = {srv: ClienteMock(getattr(br.TIPOS, tipo), **por_servicio.get(srv, {}))
                for srv, tipo in SERVICIOS.items()}
    cab, leds = PubMock(), PubMock()
    return RobotRos(cab, leds, clientes, espera_s=0.01, timeout_s=0.05), cab, leds, clientes


def test_say_va_sincrono_al_servicio_say():
    robot, _, _, cli = hacer()
    r = robot.say('Veo, veo.', 'Spanish', False, False)
    req = cli['say'].reqs[0]
    assert r.ok and (req.text, req.language, req.asynchronous) == ('Veo, veo.', 'Spanish', False)


def test_look_at_publica_headyaw_y_headpitch():
    robot, cab, _, _ = hacer()
    robot.cabeza(0.6, -0.1, 0.09, 0.8)
    msg = cab.msgs[0]
    assert list(msg.joint_names) == ['HeadYaw', 'HeadPitch']
    p = msg.points[0]
    assert list(p.positions) == pytest.approx([0.6, -0.1])
    assert list(p.velocities) == pytest.approx([0.09, 0.09])
    assert (p.time_from_start.sec, p.time_from_start.nanosec) == (0, 800000000)


def test_point_at_al_servicio_de_naoqi_perception():
    robot, _, _, cli = hacer()
    assert robot.point_at('LArm', 1.2, 0.55, -0.1, 0, 0.3).ok
    req = cli['point_at'].reqs[0]
    assert req.effector_name == 'LArm' and req.frame == 0
    assert (req.point.x, req.point.y, req.point.z) == pytest.approx((1.2, 0.55, -0.1))


def test_breathing_y_leds():
    robot, _, leds, cli = hacer()
    robot.respiracion('Body', True)
    robot.leds('FaceLeds', 0, 255, 0, 0.5)
    req = cli['toggle_breathing'].reqs[0]
    assert (req.joint_group, req.enabled) == ('Body', True)
    m = leds.msgs[0]
    assert (m.name, m.red, m.green, m.blue) == ('FaceLeds', 0, 255, 0)


def test_servicio_no_disponible_sin_respuesta_o_con_falla():
    robot, *_ = hacer(say={'disponible': False}, go_to_posture={'responde': False},
                      play_animation={'success': False})
    assert not robot.say('x', '', False, False).ok
    r = robot.postura('Stand')
    assert not r.ok and 'sin respuesta' in r.mensaje
    assert robot.animacion('Stand/Gestures/Hey_1').mensaje == 'falla del mock'


def test_renderer_completo_sobre_mocks():
    robot, cab, leds, cli = hacer()
    dones = []
    rend = Renderer(robot, ConfigRenderer.desde_dict({'postura_espera_s': 0,
                                                      'point_at': {'sostener_s': 0}}),
                    on_done=dones.append)
    rend.recibir({'meta': {'plan_id': 'r1-p9'}, 'actions': [
        {'type': 'go_to_posture', 'name': 'Stand'},
        {'type': 'say', 'text': '¡Sí, era la taza!', 'language': 'es'},
        {'type': 'look_at', 'yaw': 0.45, 'pitch': 0.15, 't': 0.01},
        {'type': 'point_at', 'x': 1.2, 'y': 0.55, 'z': -0.1, 'effector': 'LArm'},
        {'type': 'set_leds', 'color': 'verde'}, {'type': 'breathing', 'enabled': True}]})
    rend.paso()
    assert dones[0]['plan_id'] == 'r1-p9' and dones[0]['ok']
    assert [r.posture_name for r in cli['go_to_posture'].reqs] == ['Stand', 'Stand']
    assert cli['point_at'].reqs[0].effector_name == 'LArm'
    assert cab.msgs and leds.msgs[-1].green == 255


def test_interfaces_para_el_chequeo_de_salud():
    from veoveo.core.salud_robot import SERVICIOS_CONOCIDOS, TOPICOS_CONOCIDOS, evaluar_interfaces
    assert set(SERVICIOS_CONOCIDOS) == set(SERVICIOS)     # el core sabe qué puede pedir
    robot, cab, leds, cli = hacer()
    cli['say'].service_is_ready = lambda: False
    cli['go_to_posture'].service_is_ready = lambda: True
    cab.get_subscription_count = lambda: 1
    leds.get_subscription_count = lambda: 0
    servicios, subs = robot.interfaces(['say', 'go_to_posture'], list(TOPICOS_CONOCIDOS))
    assert servicios == {'say': False, 'go_to_posture': True}
    assert subs == {'set_leds': 0, 'joint_trajectory': 1}
    assert evaluar_interfaces(servicios, subs)['faltan'] == ['/nao/say', '/nao/set_leds']
