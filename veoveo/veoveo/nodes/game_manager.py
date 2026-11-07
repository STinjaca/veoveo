"""Nodo game_manager: wrapper ROS 2 de la FSM, el juez, los planes y los proveedores.

Toda la lógica está en `veoveo.core`; este nodo solo traduce mensajes a llamadas
de la FSM y ejecuta los efectos que devuelve:

    /veoveo/plan_done, /veoveo/asr, /veoveo/mic_event, /veoveo/control  → FSM
    FSM → /veoveo/plan, /veoveo/turn, /veoveo/events, /veoveo/state, /veoveo/detect

El barrido (look_at a cada zona + Detect) lo orquesta el nodo, porque mezcla
planes y llamadas de servicio; el resultado entra a la FSM con `barrido_listo`.
"""

import datetime
import json
import random
import time
from pathlib import Path

import rclpy
import yaml
from ament_index_python.packages import get_package_share_directory
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import String
from veoveo_interfaces.srv import Detect

from veoveo.core.catalog import load_catalog
from veoveo.core.fsm import (AbrirTurno, Alerta, Barrer, CerrarTurno, Evento, FsmConfig,
                             PedirPistas, Plan, SessionFSM)
from veoveo.core.judge import Judge
from veoveo.core.plans import PlanBuilder, look_at
from veoveo.core.providers import load_session, make_providers
from veoveo.core.vision import Detection

QOS_STATE = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                       durability=DurabilityPolicy.TRANSIENT_LOCAL)


def iso_now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec='milliseconds')


def dumps(obj) -> String:
    return String(data=json.dumps(obj, ensure_ascii=False))


class GameManager(Node):

    def __init__(self):
        super().__init__('game_manager')
        self.declare_parameter('config_dir', '')
        self.declare_parameter('session_file', 'session.yaml')
        self.declare_parameter('seed', -1)
        self.declare_parameter('autostart', False)   # solo para pruebas; en sesión, cmd start
        self.declare_parameter('autostart_delay_s', 1.0)
        self.declare_parameter('detect_timeout_s', 10.0)

        cfg_dir = self.get_parameter('config_dir').value or str(
            Path(get_package_share_directory('veoveo')) / 'config')
        cfg_dir = Path(cfg_dir)
        session = load_session(cfg_dir / self.get_parameter('session_file').value)
        catalog = load_catalog(cfg_dir / 'catalog.yaml')
        calibration = self._load_calibration(cfg_dir / 'calibration.yaml')
        for m in self._alertas_config:
            self.get_logger().warning(m)
        providers = make_providers(session, cfg_dir)
        umbral = float((session.get('juez') or {}).get('similitud_umbral', 0.8))
        seed = self.get_parameter('seed').value
        rng = random.Random(None if seed < 0 else seed)

        self.fsm = SessionFSM(catalog, Judge(catalog, providers.judge_llm, umbral_similitud=umbral),
                              FsmConfig.from_session(session), clock=time.monotonic, rng=rng)
        self.catalog = catalog
        self.cal = calibration
        self.plans = PlanBuilder(catalog, calibration)
        self.detect_timeout = float(self.get_parameter('detect_timeout_s').value)
        self.get_logger().info(
            f'config={cfg_dir} provider={providers.nombre} umbral={umbral} seed={seed}')

        self.pub_plan = self.create_publisher(String, '/veoveo/plan', 10)
        self.pub_turn = self.create_publisher(String, '/veoveo/turn', 10)
        self.pub_events = self.create_publisher(String, '/veoveo/events', 100)
        self.pub_state = self.create_publisher(String, '/veoveo/state', QOS_STATE)
        self.create_subscription(String, '/veoveo/plan_done', self._on_plan_done, 10)
        self.create_subscription(String, '/veoveo/asr', self._on_asr, 10)
        self.create_subscription(String, '/veoveo/mic_event', self._on_mic_event, 10)
        self.create_subscription(String, '/veoveo/control', self._on_control, 10)
        self.cli_detect = self.create_client(Detect, '/veoveo/detect')

        self._barrido = None
        self._barrido_seq = 0
        self._estado_publicado = None
        self._ultimo_state_t = 0.0
        self.create_timer(0.1, self._on_tick)
        if self.get_parameter('autostart').value:
            # Margen para que renderer, mic y logger alcancen a suscribirse.
            self._start_timer = self.create_timer(
                float(self.get_parameter('autostart_delay_s').value), self._autostart)

    def _load_calibration(self, path: Path) -> dict:
        """Carga la calibración. Los problemas se anotan para emitirlos como evento
        `alerta` al iniciar la sesión (ahora nadie está suscrito a /veoveo/events)."""
        self._alertas_config = []
        if not path.is_file():
            self._alertas_config.append(
                f'Falta {path.name}: los planes no llevarán look_at ni point_at.')
            return {}
        with open(path, encoding='utf-8') as f:
            cal = yaml.safe_load(f) or {}
        if not cal.get('calibrado', False):
            self._alertas_config.append(
                f'{path.name} no está calibrado (calibrado: false): poses y puntos de ejemplo.')
        return cal

    def _autostart(self):
        self._start_timer.cancel()
        self._run(self.fsm.start())

    # ------------------------------------------------------------ efectos

    # [lp:gm-run]
    def _run(self, efectos: list):
        if self._alertas_config and self.fsm.estado != 'inicio':
            # La sesión acaba de iniciar: alertas de configuración.
            efectos = [Alerta(m) for m in self._alertas_config] + list(efectos)
            self._alertas_config = []
        for e in efectos:
            if isinstance(e, Plan):
                self.pub_plan.publish(dumps(self.plans.build(e)))
            elif isinstance(e, Evento):
                self._publicar_evento(e.datos)
            elif isinstance(e, AbrirTurno):
                self.pub_turn.publish(dumps({'turn_id': e.turn_id, 'seat': e.seat,
                                             'hints': e.hints, 'sin_registro': e.sin_registro}))
            elif isinstance(e, CerrarTurno):
                self.pub_turn.publish(dumps({'turn_id': e.turn_id, 'cerrar': True}))
            elif isinstance(e, Barrer):
                self._iniciar_barrido(e)
            elif isinstance(e, PedirPistas):
                self._pedir_pistas(e)
            elif isinstance(e, Alerta):
                self.get_logger().warning(e.mensaje)
                self._publicar_evento(self.fsm.evento('alerta', mensaje=e.mensaje).datos)
        self._publicar_estado()
    # [/lp]

    def _publicar_evento(self, datos: dict):
        self.pub_events.publish(dumps({'ts': iso_now(), **datos}))

    def _publicar_estado(self, forzar: bool = False):
        snap = self.fsm.snapshot()
        clave = {k: v for k, v in snap.items() if k != 'tiempo_restante_s'}
        ahora = time.monotonic()
        if forzar or clave != self._estado_publicado or ahora - self._ultimo_state_t >= 1.0:
            self.pub_state.publish(dumps(snap))
            self._estado_publicado = clave
            self._ultimo_state_t = ahora

    # ------------------------------------------------------------ barrido

    def _iniciar_barrido(self, e: Barrer):
        self._barrido_seq += 1
        self._barrido = {'pasos': list(e.secuencia), 'i': 0, 'plan_id': None,
                         'resultados': {}, 'ms': {}, 'pendientes': {}}
        self._barrido_paso()

    def _barrido_paso(self):
        b = self._barrido
        if b['i'] >= len(b['pasos']):
            self._barrido_quizas_terminar()
            return
        zona = b['pasos'][b['i']]
        b['plan_id'] = f'barrido{self._barrido_seq}-{b["i"]}'
        pose = (self.cal.get('zonas') or {}).get(zona)
        self.pub_plan.publish(dumps({'meta': {'plan_id': b['plan_id'], 'tipo': 'mirar', 'zona': zona},
                                     'actions': look_at(pose)}))

    # [lp:gm-barrido]
    def _barrido_plan_done(self):
        b = self._barrido
        zona = b['pasos'][b['i']]
        if zona not in b['resultados'] and zona not in b['pendientes']:
            self._detectar(zona)
        b['i'] += 1
        self._barrido_paso()
    # [/lp]

    def _detectar(self, zona: str):
        b = self._barrido
        if not self.cli_detect.service_is_ready():
            self.get_logger().warning(f'/veoveo/detect no disponible: zona {zona} sin detecciones')
            b['resultados'][zona] = []
            return
        req = Detect.Request(zone=zona, catalog_ids=self.catalog.ids, target_id='')
        b['pendientes'][zona] = time.monotonic()
        fut = self.cli_detect.call_async(req)
        fut.add_done_callback(lambda f, z=zona, seq=self._barrido_seq: self._on_detect(f, z, seq))

    def _on_detect(self, fut, zona: str, seq: int):
        b = self._barrido
        if b is None or seq != self._barrido_seq or zona not in b['pendientes']:
            return
        t0 = b['pendientes'].pop(zona)
        b['ms'][zona] = round((time.monotonic() - t0) * 1000)
        dets = []
        try:
            resp = fut.result()
            if not resp.ok:
                raise RuntimeError(resp.error)
            dets = [Detection(d['id'], bool(d.get('visible')), d.get('box_2d'))
                    for d in json.loads(resp.detections_json or '[]')]
        except Exception as e:  # noqa: BLE001 — la ronda sigue sin esa zona
            self.get_logger().warning(f'Detect {zona} falló: {e}')
        b['resultados'][zona] = dets
        self._barrido_quizas_terminar()

    def _barrido_quizas_terminar(self):
        b = self._barrido
        if b is None or b['i'] < len(b['pasos']) or b['pendientes']:
            return
        self._barrido = None
        self._run(self.fsm.barrido_listo(b['resultados'], b['ms']))

    def _pedir_pistas(self, e: PedirPistas):
        if not self.cli_detect.service_is_ready():
            self._run(self.fsm.pistas_listas(None))
            return
        req = Detect.Request(zone=e.zona or '', catalog_ids=self.catalog.ids, target_id=e.objeto)
        self.cli_detect.call_async(req).add_done_callback(self._on_pistas)

    def _on_pistas(self, fut):
        clues = None
        try:
            resp = fut.result()
            if resp.ok:
                clues = json.loads(resp.clues_json or 'null')
            else:
                self.get_logger().warning(f'Pistas de visión fallaron: {resp.error}')
        except Exception as e:  # noqa: BLE001
            self.get_logger().warning(f'Pistas de visión fallaron: {e}')
        self._run(self.fsm.pistas_listas(clues))

    # ------------------------------------------------------------ entradas

    def _json(self, msg: String, topic: str):
        try:
            data = json.loads(msg.data)
            if not isinstance(data, dict):
                raise ValueError('no es un objeto JSON')
            return data
        except ValueError as e:
            self.get_logger().warning(f'{topic}: JSON inválido ({e}): {msg.data[:200]}')
            return None

    def _on_plan_done(self, msg: String):
        d = self._json(msg, '/veoveo/plan_done')
        if not d:
            return
        pid = d.get('plan_id')
        if self._barrido is not None and pid == self._barrido['plan_id']:
            self._barrido_plan_done()
            return
        self._run(self.fsm.plan_done(pid, bool(d.get('ok', True))))

    def _on_asr(self, msg: String):
        d = self._json(msg, '/veoveo/asr')
        if d:
            self._run(self.fsm.asr(d.get('turn_id'), str(d.get('text', '')),
                                   t_unmute=d.get('t_unmute'), t_mute=d.get('t_mute'),
                                   stt_ms=d.get('stt_ms')))

    def _on_mic_event(self, msg: String):
        d = self._json(msg, '/veoveo/mic_event')
        if d and d.get('evento') == 'unmute':
            self._run(self.fsm.unmute(d.get('turn_id')))

    def _on_control(self, msg: String):
        d = self._json(msg, '/veoveo/control')
        if d and d.get('cmd'):
            self._run(self.fsm.control(str(d['cmd']), d.get('args') or {}))

    def _on_tick(self):
        efectos = self.fsm.tick()
        b = self._barrido
        if b and b['pendientes']:
            ahora = time.monotonic()
            for zona, t0 in list(b['pendientes'].items()):
                if ahora - t0 > self.detect_timeout:
                    self.get_logger().warning(f'Detect {zona}: sin respuesta en {self.detect_timeout} s')
                    b['pendientes'].pop(zona)
                    b['resultados'][zona] = []
                    b['ms'][zona] = round((ahora - t0) * 1000)
            self._barrido_quizas_terminar()
        if efectos:
            self._run(efectos)
        else:
            self._publicar_estado()


def main(args=None):
    rclpy.init(args=args)
    node = GameManager()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
