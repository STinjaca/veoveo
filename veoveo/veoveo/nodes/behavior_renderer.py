"""behavior_renderer: ejecuta los planes del game_manager en el NAO por SinfonIA.

Origen y créditos: adaptado del `behavior_renderer` de Juan Pablo Peña Jaime
(Peña, 2026), https://github.com/juanppjaime/ArquitecturaEmocionalNAO, commit
af42b33522d8eec01772cc737c2591c1560c061d, archivo
`src/behavior_renderer/behavior_renderer/behavior_renderer_node.py`. La lógica
(cola, normalización, `_ensure_posture`, acciones) está en `veoveo/core/renderer.py`,
con el detalle de qué se conservó y qué se cambió; este nodo es el wrapper ROS.
Ver CREDITS.md.

Entradas y salidas:
- `/veoveo/plan` (std_msgs/String, JSON) → cola de planes.
- `/veoveo/plan_done` {plan_id, ok, ms, says, say_fallidos, say_error} al terminar cada plan.
- `/veoveo/plan_progress` {plan_id, evento: "habla_inicio"} antes del primer `say`.
- `/veoveo/robot` (QoS transient local) {ok, faltan, detalle} cuando cambia la salud
  de las interfaces de `/nao` o NAOqi deja de responder a la sonda `get_volume`
  (renderer.yaml › salud).

Interfaces de SinfonIA, bajo `robot_ns` (por defecto `/nao`):

| Acción | Interfaz | Tipo |
|---|---|---|
| say | servicio `say` | naoqi_utilities_msgs/srv/Say |
| go_to_posture | servicio `go_to_posture` | naoqi_utilities_msgs/srv/GoToPosture |
| play_animation | servicio `play_animation` | naoqi_utilities_msgs/srv/PlayAnimation |
| breathing | servicio `toggle_breathing` | naoqi_utilities_msgs/srv/SetBreathing |
| point_at | servicio `point_at` | naoqi_utilities_msgs/srv/PointAt |
| point_at (mano) | servicio `set_open_close_hand` | naoqi_utilities_msgs/srv/SetOpenCloseHand |
| set_leds, eyes_spin | tópico `set_leds` | naoqi_utilities_msgs/msg/LedParameters |
| look_at | tópico `joint_trajectory` | trajectory_msgs/msg/JointTrajectory |

Parámetros: `config_dir` (vacío = share/veoveo/config), `renderer_file`
(renderer.yaml), `fin_de_habla` (vacío = el de renderer.yaml; `bloqueante` o
`duracion`) y `robot_ns`.
"""

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import rclpy
from ament_index_python.packages import get_package_share_directory
from builtin_interfaces.msg import Duration
from geometry_msgs.msg import Point
from naoqi_utilities_msgs.msg import LedParameters
from naoqi_utilities_msgs.srv import (GetVolume, GoToPosture, PlayAnimation, PointAt, Say,
                                      SetBreathing, SetOpenCloseHand)
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from sensor_msgs.msg import JointState
from std_msgs.msg import String
from trajectory_msgs.msg import JointTrajectory, JointTrajectoryPoint

from veoveo.core.renderer import FINES_DE_HABLA, Renderer, Resultado, Robot, cargar_config
from veoveo.core.salud_robot import (MonitorSalud, SondaNaoqi, evaluar_interfaces,
                                     joint_states_viejo)

QOS_ROBOT = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                       durability=DurabilityPolicy.TRANSIENT_LOCAL)

TIPOS = SimpleNamespace(Say=Say, GoToPosture=GoToPosture, PlayAnimation=PlayAnimation,
                        PointAt=PointAt, SetBreathing=SetBreathing, SetOpenCloseHand=SetOpenCloseHand,
                        LedParameters=LedParameters,
                        JointTrajectory=JointTrajectory, JointTrajectoryPoint=JointTrajectoryPoint,
                        Point=Point, Duration=Duration)

SERVICIOS = {'say': 'Say', 'go_to_posture': 'GoToPosture', 'play_animation': 'PlayAnimation',
             'toggle_breathing': 'SetBreathing', 'point_at': 'PointAt',
             'set_open_close_hand': 'SetOpenCloseHand'}


# [lp:robot-ros]
class RobotRos(Robot):
    """El puerto `Robot` sobre las interfaces de SinfonIA.

    Recibe los publishers y clientes ya creados (`desde_nodo` los crea), para que
    los tests le pasen mocks. Cada servicio se espera `espera_s` y su respuesta
    hasta `timeout_s`; sin respuesta, la acción falla y el plan sigue.
    """

    def __init__(self, pub_cabeza, pub_leds, clientes: dict, *, espera_s: float = 1.0,
                 timeout_s: float = 30.0, tipos=TIPOS):
        self.pub_cabeza = pub_cabeza
        self.pub_leds = pub_leds
        self.clientes = clientes
        self.espera_s = espera_s
        self.timeout_s = timeout_s
        self.t = tipos

    @classmethod
    def desde_nodo(cls, node: Node, ns: str, cg, **kw) -> 'RobotRos':
        ns = '/' + ns.strip('/') if ns.strip('/') else ''
        clientes = {srv: node.create_client(getattr(TIPOS, tipo), f'{ns}/{srv}',
                                            callback_group=cg)
                    for srv, tipo in SERVICIOS.items()}
        return cls(node.create_publisher(JointTrajectory, f'{ns}/joint_trajectory', 10),
                   node.create_publisher(LedParameters, f'{ns}/set_leds', 10), clientes, **kw)

    def interfaces(self, servicios, topicos) -> tuple:
        """({servicio: disponible}, {tópico: suscriptores}) para el chequeo de salud.
        Solo consulta el grafo local de ROS: no espera ni llama al robot."""
        pubs = {'set_leds': self.pub_leds, 'joint_trajectory': self.pub_cabeza}
        return ({s: bool(self.clientes[s].service_is_ready()) for s in servicios},
                {t: int(pubs[t].get_subscription_count()) for t in topicos})

    def _llamar(self, srv: str, req) -> Resultado:
        cliente = self.clientes[srv]
        if not cliente.wait_for_service(timeout_sec=self.espera_s):
            return Resultado(False, f'servicio {srv} no disponible')
        fut = cliente.call_async(req)
        fin = time.monotonic() + self.timeout_s
        while not fut.done():               # lo completa el executor en otro hilo
            if time.monotonic() > fin:
                fut.cancel()
                return Resultado(False, f'{srv}: sin respuesta en {self.timeout_s} s')
            time.sleep(0.005)
        resp = fut.result()
        if resp is None:
            return Resultado(False, f'{srv}: sin respuesta')
        # PointAt no tiene campos de respuesta: si respondió, salió bien.
        return Resultado(bool(getattr(resp, 'success', True)), str(getattr(resp, 'message', '')))

    def say(self, texto, idioma, animado, asincrono):
        req = self.t.Say.Request()
        req.text, req.language = texto, idioma
        req.animated, req.asynchronous = bool(animado), bool(asincrono)
        return self._llamar('say', req)

    def postura(self, nombre):
        req = self.t.GoToPosture.Request()
        req.posture_name = nombre
        return self._llamar('go_to_posture', req)

    def animacion(self, nombre):
        req = self.t.PlayAnimation.Request()
        req.animation_name = nombre
        return self._llamar('play_animation', req)

    def respiracion(self, grupo, activa):
        req = self.t.SetBreathing.Request()
        req.joint_group, req.enabled = grupo, bool(activa)
        return self._llamar('toggle_breathing', req)

    def mano(self, nombre, abierta):
        req = self.t.SetOpenCloseHand.Request()
        req.hand, req.state = nombre, bool(abierta)
        return self._llamar('set_open_close_hand', req)

    def point_at(self, effector, x, y, z, frame, velocidad):
        req = self.t.PointAt.Request()
        req.effector_name = effector
        req.point = self.t.Point(x=float(x), y=float(y), z=float(z))
        req.frame, req.speed = int(frame), float(velocidad)
        return self._llamar('point_at', req)

    def leds(self, nombre, r, g, b, duracion):
        msg = self.t.LedParameters()
        msg.name, msg.red, msg.green, msg.blue = nombre, int(r), int(g), int(b)
        msg.duration = float(duracion)
        self.pub_leds.publish(msg)

    def cabeza(self, yaw, pitch, velocidad, t):
        """naoqi_driver toma `velocities[0]` como fracción de velocidad de setAngles;
        `time_from_start` va por si un driver futuro lo usa."""
        msg = self.t.JointTrajectory()
        msg.joint_names = ['HeadYaw', 'HeadPitch']
        p = self.t.JointTrajectoryPoint()
        p.positions = [float(yaw), float(pitch)]
        p.velocities = [float(velocidad), float(velocidad)]
        p.time_from_start = self.t.Duration(sec=int(t), nanosec=int((t % 1) * 1e9))
        msg.points = [p]
        self.pub_cabeza.publish(msg)
# [/lp]


class BehaviorRenderer(Node):

    def __init__(self):
        super().__init__('behavior_renderer')
        self.declare_parameter('config_dir', '')
        self.declare_parameter('renderer_file', 'renderer.yaml')
        self.declare_parameter('fin_de_habla', '')
        self.declare_parameter('robot_ns', '/nao')
        self.declare_parameter('servicio_espera_s', 1.0)
        self.declare_parameter('servicio_timeout_s', 30.0)
        cfg_dir = Path(self.get_parameter('config_dir').value or
                       Path(get_package_share_directory('veoveo')) / 'config')
        cfg = cargar_config(cfg_dir / self.get_parameter('renderer_file').value)
        fin = self.get_parameter('fin_de_habla').value
        if fin:
            if fin not in FINES_DE_HABLA:
                raise ValueError(f'fin_de_habla debe ser {" | ".join(FINES_DE_HABLA)}')
            cfg.fin_de_habla = fin

        cg = ReentrantCallbackGroup()
        robot = RobotRos.desde_nodo(
            self, self.get_parameter('robot_ns').value, cg,
            espera_s=float(self.get_parameter('servicio_espera_s').value),
            timeout_s=float(self.get_parameter('servicio_timeout_s').value))
        self.pub_done = self.create_publisher(String, '/veoveo/plan_done', 10)
        self.pub_progress = self.create_publisher(String, '/veoveo/plan_progress', 10)
        self.renderer = Renderer(robot, cfg, on_done=self._publicar(self.pub_done),
                                 on_progress=self._publicar(self.pub_progress), log=self._log)
        self.create_subscription(String, '/veoveo/plan', self._on_plan, 10, callback_group=cg)

        # Salud del robot: fuera de la cola de planes, en su propio timer.
        self.robot = robot
        self.robot_ns = self.get_parameter('robot_ns').value
        self.cfg_salud = cfg.salud
        self.salud = MonitorSalud(cfg.salud.confirmar)
        self.pub_robot = self.create_publisher(String, '/veoveo/robot', QOS_ROBOT)
        ns = '/' + self.robot_ns.strip('/') if self.robot_ns.strip('/') else ''
        self.cli_volumen = self.create_client(GetVolume, f'{ns}/get_volume', callback_group=cg)
        self.sonda = SondaNaoqi(cfg.salud.sonda_timeout_s, time.monotonic)
        self._sonda_fut = None
        # Frescura de joint_states: tras un corte, el driver sigue vivo y mudo.
        self._ult_js = time.monotonic()
        if cfg.salud.joint_states_max_s > 0:
            self.create_subscription(JointState, f'{ns}/joint_states', self._on_joint_states,
                                     qos_profile_sensor_data, callback_group=cg)
        if cfg.salud.periodo_s > 0:
            self.create_timer(cfg.salud.periodo_s, self._revisar_salud, callback_group=cg)

        # Un hilo ejecuta los planes; el executor atiende las respuestas de los servicios.
        self._vivo = True
        self._hilo = threading.Thread(target=self._trabajar, daemon=True)
        self._hilo.start()
        self.get_logger().info(f'behavior_renderer listo: fin_de_habla={cfg.fin_de_habla} '
                               f'robot_ns={self.get_parameter("robot_ns").value}')

    @staticmethod
    def _publicar(pub):
        return lambda d: pub.publish(String(data=json.dumps(d, ensure_ascii=False)))

    def _log(self, nivel: str, texto: str) -> None:
        getattr(self.get_logger(), nivel, self.get_logger().info)(texto)

    # [lp:sonda-naoqi-nodo]
    def _sondear_naoqi(self):
        """Error de la sonda o None. No espera: recoge la respuesta de la llamada
        anterior (o la da por vencida) y lanza la siguiente; una a la vez."""
        sonda, fut = self.sonda, self._sonda_fut
        if sonda.en_curso and fut is not None:
            if fut.done():
                try:
                    r = fut.result()
                except Exception:  # noqa: BLE001 — una llamada rota es una sonda fallida
                    r = None
                sonda.respuesta(None if r is None else r.volume)
            elif sonda.vencida():
                fut.cancel()
        if not sonda.en_curso:
            if not self.cli_volumen.service_is_ready():
                sonda.sin_servicio()
            elif sonda.lanzar():
                self._sonda_fut = self.cli_volumen.call_async(GetVolume.Request())
        return sonda.error
    # [/lp]

    def _revisar_salud(self):
        s = self.cfg_salud
        servicios, subs = self.robot.interfaces(s.servicios, s.suscriptores)
        naoqi = self._sondear_naoqi() if s.sonda_naoqi else None
        js = joint_states_viejo(self._ult_js, time.monotonic(), s.joint_states_max_s)
        nuevo = self.salud.revisar(evaluar_interfaces(servicios, subs, self.robot_ns, naoqi, js))
        if nuevo is None:
            return
        if nuevo['ok']:
            self.get_logger().info('robot: todas las interfaces de /nao disponibles')
        else:
            self.get_logger().warning(f'robot: {nuevo["detalle"]}')
        self.pub_robot.publish(String(data=json.dumps(nuevo, ensure_ascii=False)))

    def _on_joint_states(self, _msg):
        self._ult_js = time.monotonic()

    def _on_plan(self, msg: String):
        self.renderer.recibir(msg.data)

    def _trabajar(self):
        while self._vivo and rclpy.ok():
            self.renderer.paso(timeout=0.2)

    def cerrar(self):
        self._vivo = False
        self._hilo.join(timeout=2.0)
        self.renderer.cerrar()


def main(args=None):
    rclpy.init(args=args)
    node = BehaviorRenderer()
    executor = MultiThreadedExecutor(num_threads=4)
    executor.add_node(node)
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        node.cerrar()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
