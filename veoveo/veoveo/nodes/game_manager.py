"""Nodo game_manager: wrapper ROS 2 de la FSM, el juez, los planes y los proveedores.

Toda la lógica está en `veoveo.core`; este nodo solo traduce mensajes a llamadas
de la FSM y ejecuta los efectos que devuelve:

    /veoveo/plan_done, /veoveo/asr, /veoveo/mic_event, /veoveo/control  → FSM
    FSM → /veoveo/plan, /veoveo/turn, /veoveo/events, /veoveo/state, /veoveo/detect

El barrido (look_at a cada zona + Detect) lo orquesta el nodo, porque mezcla
planes y llamadas de servicio; el resultado entra a la FSM con `barrido_listo`.

Los comandos de cámara de la consola (`mirar_zona`, `probar_deteccion`) no entran
a la FSM: los valida `core/camara.py` (solo fuera de una ronda) y el nodo responde
en `/veoveo/camara_resp`.
"""

import datetime
import functools
import json
import queue
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import rclpy
from ament_index_python.packages import get_package_share_directory
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import String
from veoveo_interfaces.srv import Detect

from veoveo.core import camara
from veoveo.core.calibracion import (cargar_calibracion, objetos_de_sesion,
                                     resolver_calibracion)
from veoveo.core.catalog import load_catalog
from veoveo.core.clue_llm import GeneradorPista2
from veoveo.core.frases import load_frases, load_muletillas
from veoveo.core.reacciones import FiltroReacciones, Reacciones, load_prohibidas
from veoveo.core.event_log import alerta_registro
from veoveo.core.fsm import (AbrirTurno, Alerta, Barrer, CerrarTurno, Evento, FsmConfig,
                             GenerarPista2, Juzgar, MedirTemperatura, PedirPistas, Plan,
                             SessionFSM)
from veoveo.core.judge import Judge
from veoveo.core.participantes import ParticipantesError, leer_precarga
from veoveo.core.latencia import MedidorLatencia
from veoveo.core.temperatura import FUENTES as FUENTES_TEMPERATURA
from veoveo.core.temperatura import LectorDiagnostics, MockTemperatura
from veoveo.core.plans import ASENTAR_S, PlanBuilder
from veoveo.core.providers import load_session, make_providers
from veoveo.core.salud_robot import alerta_robot
from veoveo.core.vision import Detection

QOS_STATE = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                       durability=DurabilityPolicy.TRANSIENT_LOCAL)


def iso_now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec='milliseconds')


def dumps(obj) -> String:
    return String(data=json.dumps(obj, ensure_ascii=False))


def con_lock(metodo):
    """Toda entrada a la máquina de estados va bajo el lock del nodo: los callbacks
    corren en varios hilos (MultiThreadedExecutor)."""
    @functools.wraps(metodo)
    def envoltura(self, *args, **kwargs):
        with self._lock:
            return metodo(self, *args, **kwargs)
    return envoltura


class GameManager(Node):

    def __init__(self):
        super().__init__('game_manager')
        self.declare_parameter('config_dir', '')
        self.declare_parameter('session_file', 'session.yaml')
        # Calibración del salón; vacío = VEOVEO_CALIBRATION o calibration.local.yaml
        # junto a la configuración, y si no hay, el ejemplo del repo (con alerta).
        self.declare_parameter('calibration_file', '')
        # Lista para precargar en la consola (modo nombres); vacío = participantes.local.yaml
        # junto a la configuración, ignorado por git. Si no existe, no hay precarga.
        self.declare_parameter('participantes_file', '')
        self.declare_parameter('seed', -1)
        self.declare_parameter('autostart', False)   # solo para pruebas; en sesión, cmd start
        self.declare_parameter('autostart_delay_s', 1.0)
        self.declare_parameter('detect_timeout_s', 10.0)
        # Solo con modelos.provider: mock: inyecta fallas del LLM en pruebas
        # ('' | 'error' | 'lento' | 'bloqueo').
        self.declare_parameter('mock_llm_falla', '')
        self.declare_parameter('mock_clue_falla', '')   # '' | 'error' | 'lento' | 'pista_con_letra'
        self.declare_parameter('semilla_frases', -1)   # -1 = al azar; queda en el registro
        # Solo con robot.temperatura_fuente: mock: °C que reporta (pruebas de la alerta).
        self.declare_parameter('mock_temperatura_c', 40.0)

        cfg_dir = self.get_parameter('config_dir').value or str(
            Path(get_package_share_directory('veoveo')) / 'config')
        cfg_dir = Path(cfg_dir)
        session = load_session(cfg_dir / self.get_parameter('session_file').value)
        catalog = load_catalog(cfg_dir / 'catalog.yaml')
        calibration = self._load_calibration(cfg_dir, catalog, session)
        for m in self._alertas_config:
            self.get_logger().warning(m)
        # Cada sesión (también las de `nueva_sesion`) registra las alertas de configuración.
        self._alertas_config_sesion = list(self._alertas_config)
        providers = make_providers(session, cfg_dir)
        juez = session.get('juez') or {}
        umbral = float(juez.get('similitud_umbral', 0.8))
        llm_timeout = float(juez.get('llm_timeout_s', 2.0))
        seed = self.get_parameter('seed').value
        rng = random.Random(None if seed < 0 else seed)
        # Orden de los turnos del modo nombres: su propio generador, derivado de la semilla.
        rng_participantes = random.Random(None if seed < 0 else f'participantes-{seed}')
        zonas_objetos = {i: o.get('zona') for i, o in (calibration.get('objetos') or {}).items()}

        self.providers = providers
        # Disyuntor del LLM (core/disyuntor.py): avisa desde hilos de red; el tick vacía
        # la cola bajo el lock y emite las alertas.
        self._avisos_llm = queue.Queue()
        if providers.disyuntor is not None:
            providers.disyuntor.al_cambiar = (
                lambda abierto, detalle: self._avisos_llm.put((abierto, detalle)))
        self.pista2 = GeneradorPista2(providers.clue_llm, timeout_s=llm_timeout)
        judge = Judge(catalog, providers.judge_llm, umbral_similitud=umbral,
                      llm_timeout_s=llm_timeout)
        semilla_frases = self.get_parameter('semilla_frases').value
        guion, banco = load_frases(cfg_dir / 'frases.yaml',
                                   None if semilla_frases < 0 else semilla_frases)
        self.semilla_frases = banco.semilla
        prohibidas = load_prohibidas(cfg_dir / 'filtros.yaml')
        reacciones = Reacciones(FiltroReacciones(catalog, prohibidas=prohibidas), banco, guion)
        muletillas = load_muletillas(cfg_dir / 'frases.yaml', banco.semilla)
        self.fsm = SessionFSM(catalog, judge, FsmConfig.from_session(session),
                              clock=time.monotonic, rng=rng, zonas_objetos=zonas_objetos,
                              reacciones=reacciones, muletillas=muletillas,
                              rng_participantes=rng_participantes)
        self._precarga = self._load_precarga(cfg_dir)
        self.fsm.precarga = list(self._precarga)
        self._aplicar_falla_mock(self.get_parameter('mock_llm_falla').value)
        self._aplicar_falla_mock(self.get_parameter('mock_clue_falla').value, 'clue_llm')
        self.add_on_set_parameters_callback(self._on_set_parameters)
        self.catalog = catalog
        self.cal = calibration
        # Los nombres se ponen en la frase aquí, en memoria (el plan de la FSM trae el id).
        self.asentar_s = float((session.get('vision') or {}).get('asentar_s', ASENTAR_S))
        self.plans = PlanBuilder(catalog, calibration,
                                 voz_participante=lambda pid: self.fsm.participantes.voz(pid),
                                 asentar_s=self.asentar_s)
        self.detect_timeout = float(self.get_parameter('detect_timeout_s').value)
        self.camara = camara.ControlCamara(camara.ConfigCamara.from_session(session),
                                           calibration, time.monotonic)
        self.get_logger().info(
            f'config={cfg_dir} provider={providers.nombre} umbral={umbral} seed={seed}')

        self.pub_plan = self.create_publisher(String, '/veoveo/plan', 10)
        self.pub_turn = self.create_publisher(String, '/veoveo/turn', 10)
        self.pub_events = self.create_publisher(String, '/veoveo/events', 100)
        self.pub_state = self.create_publisher(String, '/veoveo/state', QOS_STATE)
        self.pub_camara = self.create_publisher(String, '/veoveo/camara_resp', 10)
        self.create_subscription(String, '/veoveo/plan_done', self._on_plan_done, 10)
        self.create_subscription(String, '/veoveo/asr', self._on_asr, 10)
        self.create_subscription(String, '/veoveo/mic_event', self._on_mic_event, 10)
        self.create_subscription(String, '/veoveo/control', self._on_control, 10)
        self.create_subscription(String, '/veoveo/plan_progress', self._on_plan_progress, 10)
        # Estado del event_logger: si no escribe, alerta y queda en /veoveo/state.
        self._registro = None
        self.create_subscription(String, '/veoveo/registro', self._on_registro, QOS_STATE)
        # Salud de las interfaces de /nao, del behavior_renderer: alerta y /veoveo/state.
        self._robot = None
        self.create_subscription(String, '/veoveo/robot', self._on_robot, QOS_STATE)
        self.latencia = MedidorLatencia(time.monotonic)
        self.temperatura = self._fuente_temperatura(session.get('robot') or {})
        self.cli_detect = self.create_client(Detect, '/veoveo/detect')

        # [lp:gm-hilos]
        # El juicio y la pista 2 llaman a la red: corren en un callback group propio,
        # como una cola de trabajos, mientras el tick y los demás mensajes siguen en
        # otros hilos del MultiThreadedExecutor. La máquina de estados se toca bajo lock.
        self._lock = threading.RLock()
        self._cg_lento = MutuallyExclusiveCallbackGroup()
        self._trabajos = queue.Queue()
        self.create_timer(0.02, self._on_trabajos, callback_group=self._cg_lento)
        # [/lp]

        self._barrido = None
        self._barrido_seq = 0
        self._estado_publicado = None
        self._ultimo_state_t = 0.0
        self.create_timer(0.1, self._on_tick)
        if self.get_parameter('autostart').value:
            # Margen para que renderer, mic y logger alcancen a suscribirse.
            self._start_timer = self.create_timer(
                float(self.get_parameter('autostart_delay_s').value), self._autostart)

    # [lp:fuente-temperatura]
    def _fuente_temperatura(self, robot: dict):
        """`robot.temperatura_fuente` de session.yaml: `mock` (por defecto) o
        `diagnostics` (DiagnosticArray de naoqi_driver2; hay que encender su
        convertidor `diag` en el bringup y verificarlo en Orion)."""
        fuente = str(robot.get('temperatura_fuente') or 'mock')
        if fuente not in FUENTES_TEMPERATURA:
            raise ValueError(f'robot.temperatura_fuente={fuente!r} no es uno de '
                             f'{FUENTES_TEMPERATURA}')
        if fuente == 'mock':
            return MockTemperatura([float(self.get_parameter('mock_temperatura_c').value)])
        from diagnostic_msgs.msg import DiagnosticArray
        lector = LectorDiagnostics()
        topic = str(robot.get('diagnostics_topic') or '/diagnostics')
        self.create_subscription(
            DiagnosticArray, topic,
            lambda m: lector.actualizar(
                (s.name, {kv.key: kv.value for kv in s.values}) for s in m.status), 1)
        self.get_logger().info(f'temperatura de las piernas desde {topic}')
        return lector
    # [/lp]

    def _load_calibration(self, cfg_dir: Path, catalog, session: dict) -> dict:
        """Carga la calibración con el mismo cargador que el script `calibrar`. Los
        problemas se anotan para emitirlos como evento `alerta` al iniciar la sesión
        (ahora nadie está suscrito a /veoveo/events)."""
        path, aviso = resolver_calibracion(
            cfg_dir, self.get_parameter('calibration_file').value)
        self.get_logger().info(f'calibración: {path}')
        objetos, errores = objetos_de_sesion(session, catalog)
        cal, self._alertas_config = cargar_calibracion(path, catalog, objetos)
        self._alertas_config = errores + self._alertas_config
        if aviso:
            self._alertas_config.insert(0, aviso)
        return cal

    def _load_precarga(self, cfg_dir: Path) -> list:
        """Lista local de participantes para la consola. Nunca se registra: solo viaja en
        /veoveo/state mientras la sesión no inicia. Los errores no llevan nombres."""
        path = Path(self.get_parameter('participantes_file').value
                    or cfg_dir / 'participantes.local.yaml')
        try:
            lista = leer_precarga(path)
        except (ParticipantesError, OSError, ValueError) as e:
            self._alertas_config.append(f'Precarga de participantes ignorada: {e}')
            return []
        if lista:
            self.get_logger().info(f'precarga: {len(lista)} participantes')
        return lista

    def _aplicar_falla_mock(self, falla: str, cual: str = 'judge_llm'):
        if self.providers.nombre != 'mock':
            return False
        getattr(self.providers, cual).falla = falla or ''
        if falla:
            self.get_logger().warning(f'{cual}: falla simulada {falla!r}')
        return True

    def _on_set_parameters(self, params):
        from rcl_interfaces.msg import SetParametersResult
        for p in params:
            if p.name == 'mock_temperatura_c':
                if not isinstance(self.temperatura, MockTemperatura):
                    return SetParametersResult(successful=False,
                                               reason='mock_temperatura_c solo aplica con mock')
                self.temperatura.valores = [float(p.value)]
                continue
            cual = {'mock_llm_falla': 'judge_llm', 'mock_clue_falla': 'clue_llm'}.get(p.name)
            if cual and not self._aplicar_falla_mock(p.value, cual):
                return SetParametersResult(successful=False,
                                           reason=f'{p.name} solo aplica con provider mock')
        return SetParametersResult(successful=True)

    # [lp:preflight]
    def _preflight(self) -> list:
        """Verifica la conexión antes de iniciar (RNF3): avisa, no bloquea.

        Con provider genai hace una llamada real mínima por servicio (juez, pista 2 y
        visión), en paralelo para que todo tome lo de la más lenta. La visión también
        exige el servicio /veoveo/detect. Con provider mock se salta y se registra."""
        p = self.providers
        with ThreadPoolExecutor(max_workers=3, thread_name_prefix='preflight') as pool:
            fut = {'juez_llm': pool.submit(p.judge_llm.preflight),
                   'pista2': pool.submit(p.clue_llm.preflight),
                   'vision': pool.submit(p.vision.preflight)}
            servicios = {k: f.result() for k, f in fut.items()}
        if not self.cli_detect.service_is_ready():
            ok, det = servicios['vision']
            servicios['vision'] = (False, f'sin /veoveo/detect; {det}')
        if p.nombre == 'mock':
            resultado = 'omitido'
        else:
            resultado = 'ok' if all(ok for ok, _ in servicios.values()) else 'fallo'
        campos = {k: {'ok': ok, 'detalle': det} for k, (ok, det) in servicios.items()}
        efectos = [self.fsm.evento('preflight', provider=p.nombre,
                                   semilla_frases=self.semilla_frases,
                                   resultado=resultado, **campos)]
        fallan = [f'{k}: {det}' for k, (ok, det) in servicios.items() if not ok]
        if fallan:
            efectos.append(Alerta('Verificación previa: ' + '; '.join(fallan)
                                  + '. La sesión puede iniciar en modo degradado.'))
        return efectos
    # [/lp]

    def _iniciar_sesion(self):
        if self.fsm.estado == 'inicio':
            self._run(self._preflight())
        self._run(self.fsm.start())

    @con_lock
    def _autostart(self):
        self._start_timer.cancel()
        self._iniciar_sesion()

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
                self.latencia.plan_publicado(e.plan_id)
            elif isinstance(e, Evento):
                self._publicar_evento(e.datos)
            elif isinstance(e, AbrirTurno):
                turno = {'turn_id': e.turn_id, 'seat': e.seat, 'hints': e.hints,
                         'sin_registro': e.sin_registro}
                if e.nombre:          # modo nombres: el celular muestra a quién pasárselo
                    turno['nombre'] = e.nombre
                self.pub_turn.publish(dumps(turno))
            elif isinstance(e, CerrarTurno):
                self.pub_turn.publish(dumps({'turn_id': e.turn_id, 'cerrar': True}))
            elif isinstance(e, Barrer):
                self._iniciar_barrido(e)
            elif isinstance(e, PedirPistas):
                self._pedir_pistas(e)
            elif isinstance(e, GenerarPista2):
                self._trabajos.put(e)
            elif isinstance(e, Juzgar):
                self._trabajos.put(e)
            elif isinstance(e, MedirTemperatura):
                self._run(self.fsm.temperatura_medida(self.temperatura.leer()))
            elif isinstance(e, Alerta):
                self.get_logger().warning(e.mensaje)
                self._publicar_evento(self.fsm.evento('alerta', mensaje=e.mensaje).datos)
        self._publicar_estado()
    # [/lp]

    # [lp:registro-alerta]
    def _on_registro(self, msg: String):
        try:
            nuevo = json.loads(msg.data)
        except ValueError:
            return
        antes = self._registro
        self._registro = nuevo
        mensaje = alerta_registro(antes, nuevo)
        if mensaje:
            self._run([Alerta(mensaje)])
        else:
            self._publicar_estado(forzar=True)
    # [/lp]

    @con_lock
    def _on_robot(self, msg: String):
        d = self._json(msg, '/veoveo/robot')
        if d is None:
            return
        antes, self._robot = self._robot, d
        mensaje = alerta_robot(antes, d, self.fsm.cfg.robot_pausar_si_falta)
        efectos = [Alerta(mensaje)] if mensaje else []
        efectos += self.fsm.robot_salud(d)       # pausa sola si falta NAOqi o la voz
        if efectos:
            self._run(efectos)
        else:
            self._publicar_estado(forzar=True)

    def _publicar_evento(self, datos: dict):
        self.pub_events.publish(dumps({'ts': iso_now(), **datos}))

    def _publicar_estado(self, forzar: bool = False):
        snap = self.fsm.snapshot()
        snap['registro'] = self._registro
        snap['robot'] = self._robot
        d = self.providers.disyuntor
        snap['llm'] = d.como_dict() if d is not None else None
        snap['camara'] = self.camara.cfg.habilitada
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
                         'resultados': {}, 'ms': {}, 'pendientes': {}, 'fallidas': {}}
        self._barrido_paso()

    def _barrido_paso(self):
        b = self._barrido
        if b['i'] >= len(b['pasos']):
            self._barrido_quizas_terminar()
            return
        zona = b['pasos'][b['i']]
        b['plan_id'] = f'barrido{self._barrido_seq}-{b["i"]}'
        self.pub_plan.publish(dumps(self.plans.mirar(b['plan_id'], zona)))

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
            b['fallidas'][zona] = 'servicio /veoveo/detect no disponible'
            return
        req = Detect.Request(zone=zona, catalog_ids=self.catalog.ids, target_id='')
        b['pendientes'][zona] = time.monotonic()
        fut = self.cli_detect.call_async(req)
        fut.add_done_callback(lambda f, z=zona, seq=self._barrido_seq: self._on_detect(f, z, seq))

    @con_lock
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
        except Exception as e:  # noqa: BLE001 — la ronda sigue sin esa zona (RNF3)
            self.get_logger().warning(f'Detect {zona} falló: {e}')
            b['fallidas'][zona] = str(e)
        b['resultados'][zona] = dets
        self._barrido_quizas_terminar()

    def _barrido_quizas_terminar(self):
        b = self._barrido
        if b is None or b['i'] < len(b['pasos']) or b['pendientes']:
            return
        self._barrido = None
        v = self.providers.vision
        info = {'modelo': v.modelo_deteccion, 'version_prompt': v.version_deteccion}
        self._run(self.fsm.barrido_listo(b['resultados'], b['ms'], b['fallidas'], info))

    def _pedir_pistas(self, e: PedirPistas):
        if not self.cli_detect.service_is_ready():
            self._run(self.fsm.pistas_listas(None, error='servicio /veoveo/detect no disponible'))
            return
        req = Detect.Request(zone=e.zona or '', catalog_ids=self.catalog.ids, target_id=e.objeto)
        t0 = time.monotonic()
        self.cli_detect.call_async(req).add_done_callback(
            lambda f: self._on_pistas(f, round((time.monotonic() - t0) * 1000)))

    # [lp:gm-trabajos]
    def _on_trabajos(self):
        """Trabajo lento, fuera del lock: llamar al juez o a ClueLLM (cada uno con su
        tiempo límite). Solo el resultado entra a la máquina de estados, bajo lock."""
        while True:
            try:
                e = self._trabajos.get_nowait()
            except queue.Empty:
                return
            if isinstance(e, Juzgar):
                juicio = self.fsm.judge.judge(e.texto, e.objeto, solo_local=e.solo_local)
                with self._lock:
                    efectos = self.fsm.juicio_listo(e.turn_id, juicio)
                    if efectos:
                        self.latencia.juzgado(e.turn_id)
                    self._run(efectos)
            elif isinstance(e, GenerarPista2):
                r = self.pista2.generar(e.objeto, e.rasgos, e.pista1, e.intentos_fallidos)
                with self._lock:
                    self._run(self.fsm.pista2_lista(e.token, r.texto, r.info))
    # [/lp]

    @con_lock
    def _on_pistas(self, fut, ms=None):
        clues = error = None
        try:
            resp = fut.result()
            if resp.ok:
                clues = json.loads(resp.clues_json or 'null')
            else:
                error = resp.error
        except Exception as e:  # noqa: BLE001
            error = str(e)
        if error:
            self.get_logger().warning(f'Pistas de visión fallaron: {error}')
        self._run(self.fsm.pistas_listas(clues, error=error, ms=ms))

    # ------------------------------------------------------------ cámara (consola)

    # [lp:gm-camara]
    def _on_camara(self, cmd: str, args: dict):
        """`mirar_zona` y `probar_deteccion` del operador: solo fuera de una ronda.
        Se registran como `control` (con `ok` y `motivo`), pero no pasan por la FSM."""
        zona = args.get('zona')
        dec = self.camara.pedir(cmd, zona, self.fsm.estado, self.fsm.pausado,
                                quien=args.get('quien'))
        self._publicar_evento(self.fsm.evento('control', cmd=cmd, quien=args.get('quien'),
                                              zona=zona, ok=dec.ok, motivo=dec.motivo).datos)
        if not dec.ok:
            self._camara_responder(cmd, zona, False, dec.motivo)
            return
        self.pub_plan.publish(dumps(camara.plan_camara(dec.pedido, dec.pose, self.asentar_s)))

    def _camara_plan_done(self, plan_id: str) -> bool:
        pedido = self.camara.plan_terminado(plan_id)
        if pedido is None:
            return str(plan_id or '').startswith('camara-')   # p. ej. el de volver a la clase
        if pedido.cmd == camara.CMD_MIRAR:
            self._camara_responder(pedido.cmd, pedido.zona, True, None)
        elif not self.cli_detect.service_is_ready():
            self.camara.deteccion_terminada()
            self._camara_responder(pedido.cmd, pedido.zona, False,
                                   'Servicio /veoveo/detect no disponible.')
        else:
            # El vision_node publica la miniatura con las cajas en /veoveo/barrido.
            req = Detect.Request(zone=pedido.zona, catalog_ids=self.catalog.ids, target_id='')
            t0 = time.monotonic()
            self.cli_detect.call_async(req).add_done_callback(
                lambda f: self._on_camara_detect(f, round((time.monotonic() - t0) * 1000)))
        return True

    @con_lock
    def _on_camara_detect(self, fut, ms: int):
        pedido = self.camara.deteccion_terminada()
        if pedido is None:              # venció antes: ya se respondió
            return
        try:
            resp = fut.result()
            if not resp.ok:
                raise RuntimeError(resp.error)
            dets = json.loads(resp.detections_json or '[]')
        except Exception as e:  # noqa: BLE001 — se informa al operador
            self._camara_responder(pedido.cmd, pedido.zona, False, f'La detección falló: {e}', ms=ms)
            return
        vistos = [d['id'] for d in dets if d.get('visible')]
        self._camara_responder(pedido.cmd, pedido.zona, True, None, ms=ms, detectados=vistos)

    def _camara_volver(self):
        """Al reanudar, si el operador movió la cabeza en pausa, vuelve a la clase
        antes que los planes retenidos (el renderer los ejecuta en orden)."""
        pose = self.camara.al_reanudar()
        if pose:
            self.pub_plan.publish(dumps(camara.plan_volver('camara-volver', pose)))

    def _camara_responder(self, cmd: str, zona, ok: bool, motivo, **extra):
        self.pub_camara.publish(dumps(camara.respuesta(cmd, zona, ok, motivo, iso_now(), **extra)))
    # [/lp]

    # ------------------------------------------------------------ entradas

    def _json(self, msg: String, topic: str):
        try:
            data = json.loads(msg.data)
            if not isinstance(data, dict):
                raise ValueError('no es un objeto JSON')
            return data
        except ValueError as e:
            # /veoveo/control puede traer nombres (modo nombres): no se copian al log.
            muestra = '' if topic == '/veoveo/control' else f': {msg.data[:200]}'
            self.get_logger().warning(f'{topic}: JSON inválido ({e}){muestra}')
            return None

    @con_lock
    def _on_plan_done(self, msg: String):
        d = self._json(msg, '/veoveo/plan_done')
        if not d:
            return
        pid = d.get('plan_id')
        # Primero la voz: si pide pausa, lo que desencadene este plan_done queda retenido.
        self._run(self.fsm.resultado_voz(int(d.get('says') or 0), int(d.get('say_fallidos') or 0),
                                         d.get('say_error')))
        if self._barrido is not None and pid == self._barrido['plan_id']:
            self._barrido_plan_done()
            return
        if self._camara_plan_done(pid):
            return
        self._run(self.fsm.plan_done(pid, bool(d.get('ok', True))))

    @con_lock
    def _on_asr(self, msg: String):
        d = self._json(msg, '/veoveo/asr')
        if d:
            self._run(self.fsm.asr_recibida(d.get('turn_id'), str(d.get('text', '')),
                                            t_unmute=d.get('t_unmute'), t_mute=d.get('t_mute'),
                                            stt_ms=d.get('stt_ms')))

    @con_lock
    def _on_mic_event(self, msg: String):
        d = self._json(msg, '/veoveo/mic_event')
        if d and d.get('evento') == 'unmute':
            self._run(self.fsm.unmute(d.get('turn_id')))
        elif d and d.get('evento') == 'mute':
            self.latencia.mute(d.get('turn_id'))
            self._run(self.fsm.mute(d.get('turn_id')))

    @con_lock
    def _on_plan_progress(self, msg: String):
        d = self._json(msg, '/veoveo/plan_progress')
        if d and d.get('evento') == 'habla_inicio':
            ev = self.latencia.habla_inicio(d.get('plan_id'))
            if ev:
                self._publicar_evento(self.fsm.evento('latencia', **ev).datos)

    @con_lock
    def _on_control(self, msg: String):
        d = self._json(msg, '/veoveo/control')
        if d and d.get('cmd') in camara.COMANDOS:
            self._on_camara(str(d['cmd']), d.get('args') or {})
            return
        if d and d.get('cmd') == 'resume' and self.fsm.pausado:
            self._camara_volver()
        if d and d.get('cmd'):
            if d['cmd'] == 'start' and self.fsm.estado == 'inicio':
                self._run(self._preflight())
            fin = self.fsm.estado == 'fin_sesion'
            self._run(self.fsm.control(str(d['cmd']), d.get('args') or {}))
            if d['cmd'] == 'nueva_sesion' and fin and self.fsm.estado == 'inicio':
                self._nueva_sesion()

    # [lp:gm-nueva-sesion]
    def _nueva_sesion(self):
        """Lo que el nodo guarda por sesión vuelve a cero junto con la máquina de estados
        (`SessionFSM._cmd_nueva_sesion`); el próximo `start` hace el preflight."""
        self.latencia = MedidorLatencia(time.monotonic)
        self._barrido = None
        self._alertas_config = list(self._alertas_config_sesion)
        self.fsm.precarga = list(self._precarga)    # el start en modo nombres la consume
        self.get_logger().info(f'nueva sesión: {self.fsm.cfg.sesion}')
        self._publicar_estado()
    # [/lp]

    # [lp:gm-disyuntor]
    def _avisos_disyuntor(self) -> list:
        """Alertas de apertura y cierre del disyuntor; con él abierto, le da la ocasión de
        probar la conexión aunque nadie esté llamando al LLM."""
        d = self.providers.disyuntor
        if d is None:
            return []
        d.revisar()
        efectos = []
        while True:
            try:
                abierto, detalle = self._avisos_llm.get_nowait()
            except queue.Empty:
                return efectos
            if abierto:
                efectos.append(Alerta(
                    f'El LLM no responde ({detalle}): el juego usa el respaldo sin esperar y '
                    f'prueba la conexión cada {d.cfg.reintentar_s:g} s.'))
            else:
                efectos.append(Alerta('El LLM responde otra vez: el juego vuelve a usarlo.'))
    # [/lp]

    @con_lock
    def _on_tick(self):
        efectos = self.fsm.tick() + self._avisos_disyuntor()
        b = self._barrido
        if b and b['pendientes']:
            ahora = time.monotonic()
            for zona, t0 in list(b['pendientes'].items()):
                if ahora - t0 > self.detect_timeout:
                    self.get_logger().warning(f'Detect {zona}: sin respuesta en {self.detect_timeout} s')
                    b['pendientes'].pop(zona)
                    b['resultados'][zona] = []
                    b['fallidas'][zona] = f'sin respuesta en {self.detect_timeout} s'
                    b['ms'][zona] = round((ahora - t0) * 1000)
            self._barrido_quizas_terminar()
        vencido = self.camara.vencido()
        if vencido:
            self._camara_responder(vencido.cmd, vencido.zona, False,
                                   'El robot no confirmó el movimiento a tiempo.')
        for turn_id, ms in self.latencia.muletillas_vencidas(self.fsm.cfg.muletilla_s):
            efectos = list(efectos) + self.fsm.muletilla(turn_id, ms)
        if efectos:
            self._run(efectos)
        else:
            self._publicar_estado()


def main(args=None):
    rclpy.init(args=args)
    node = GameManager()
    executor = MultiThreadedExecutor(num_threads=4)
    executor.add_node(node)
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
