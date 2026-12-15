"""guardian_driver: relanza `naoqi_driver` cuando queda vivo y mudo tras un corte de red.

Corre dentro del bringup (`launch/bringup.launch.py`), en el mismo contenedor que el
driver: lo busca por su línea de comando en /proc, le manda SIGINT (SIGKILL si no
termina en `parar_s`) y lo vuelve a lanzar con los mismos argumentos y el mismo
entorno. La decisión (cuándo) vive en `core/guardian_driver.py`; aquí solo hay ROS y
procesos. Configuración: `renderer.yaml › guardian`.

Parámetros: `config_dir` (por defecto el config/ del paquete), `renderer_file` y
`robot_ns` (/nao).
"""

import os
import signal
import subprocess
import threading
import time
from pathlib import Path

import rclpy
import yaml
from ament_index_python.packages import get_package_share_directory
from naoqi_utilities_msgs.srv import GetVolume
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import JointState

from veoveo.core.guardian_driver import ConfigGuardian, Guardian, buscar_procesos
from veoveo.core.salud_robot import SondaNaoqi


class GuardianDriver(Node):

    def __init__(self):
        super().__init__('guardian_driver')
        self.declare_parameter('config_dir', '')
        self.declare_parameter('renderer_file', 'renderer.yaml')
        self.declare_parameter('robot_ns', '/nao')
        cfg_dir = Path(self.get_parameter('config_dir').value or
                       Path(get_package_share_directory('veoveo')) / 'config')
        datos = yaml.safe_load((cfg_dir / self.get_parameter('renderer_file').value)
                               .read_text(encoding='utf-8')) or {}
        self.cfg = ConfigGuardian.desde_dict(datos.get('guardian'))
        self.guardian = Guardian(self.cfg, time.monotonic)
        self.sonda = SondaNaoqi(self.cfg.sonda_timeout_s, time.monotonic)
        self._fut = None
        self._argv = None          # línea de comando del driver, para relanzarlo
        self._hijos = []           # drivers que lanzó este nodo (se paran al cerrar)
        # Una revisión a la vez: relanzar bloquea hasta parar_s + 2 s y, mientras, otra
        # revisión vería el driver ya parado y perdería su línea de comando.
        self._lock = threading.Lock()
        ns = self.get_parameter('robot_ns').value.strip('/')
        ns = f'/{ns}' if ns else ''
        cg = ReentrantCallbackGroup()
        self.cli = self.create_client(GetVolume, f'{ns}/get_volume', callback_group=cg)
        self.create_subscription(JointState, f'{ns}/joint_states',
                                 lambda _m: self.guardian.joint_states(),
                                 qos_profile_sensor_data, callback_group=cg)
        if self.cfg.activo:
            self.create_timer(self.cfg.periodo_s, self._revisar, callback_group=cg)
        self.get_logger().info(
            f'guardian_driver listo: activo={self.cfg.activo} '
            f'sin_datos_s={self.cfg.sin_datos_s:g} gracia_s={self.cfg.gracia_s:g}')

    def _sondear(self) -> None:
        """Una llamada a get_volume a la vez, sin esperarla (igual que el renderer)."""
        s, fut = self.sonda, self._fut
        if s.en_curso and fut is not None:
            if fut.done():
                try:
                    r = fut.result()
                except Exception:  # noqa: BLE001 — una llamada rota es una sonda fallida
                    r = None
                s.respuesta(None if r is None else r.volume)
            elif s.vencida():
                fut.cancel()
        if not s.en_curso:
            if not self.cli.service_is_ready():
                s.sin_servicio()
                self.guardian.naoqi(False)      # sin el nodo de voz no se sabe: no relanzar
                return
            if s.lanzar():
                self._fut = self.cli.call_async(GetVolume.Request())
        self.guardian.naoqi(s.error is None)

    def _revisar(self) -> None:
        if not self._lock.acquire(blocking=False):
            return
        try:
            self._revisar_uno()
        finally:
            self._lock.release()

    def _revisar_uno(self) -> None:
        procs = buscar_procesos(self.cfg.patron)
        if procs:
            self._argv = procs[0][1]
        self._sondear()
        motivo = self.guardian.revisar()
        if motivo:
            self.get_logger().warning(f'driver mudo ({motivo}): lo relanzo')
            self._relanzar(procs)

    def _relanzar(self, procs) -> None:
        if self._argv is None:
            self.get_logger().error(f'no encuentro el proceso del driver ({self.cfg.patron}) '
                                    'ni sé con qué argumentos lanzarlo: no puedo relanzarlo')
            return
        for pid, _ in procs:
            _parar(pid, self.cfg.parar_s)
        self._hijos = [h for h in self._hijos if h.poll() is None]
        self._hijos.append(subprocess.Popen(self._argv))
        self.get_logger().info(f'driver relanzado (relanzamiento {self.guardian.relanzamientos}); '
                               f'tarda unos 35 s en publicar otra vez')

    def cerrar(self) -> None:
        for h in self._hijos:
            if h.poll() is None:
                _parar(h.pid, self.cfg.parar_s)


def _vivo(pid: int) -> bool:
    try:
        with open(f'/proc/{pid}/stat') as f:
            return f.read().split(') ')[-1][:1] != 'Z'     # un zombi ya terminó
    except OSError:
        return False


def _parar(pid: int, plazo_s: float) -> None:
    """SIGINT y, si no termina en `plazo_s`, SIGKILL (un proceso detenido no atiende SIGINT)."""
    for sig, espera in ((signal.SIGINT, plazo_s), (signal.SIGKILL, 2.0)):
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            return
        fin = time.monotonic() + espera
        while time.monotonic() < fin:
            if not _vivo(pid):
                return
            time.sleep(0.1)


def main(args=None):
    rclpy.init(args=args)
    node = GuardianDriver()
    ex = MultiThreadedExecutor(num_threads=2)
    ex.add_node(node)
    try:
        ex.spin()
    except KeyboardInterrupt:
        pass
    finally:
        node.cerrar()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
