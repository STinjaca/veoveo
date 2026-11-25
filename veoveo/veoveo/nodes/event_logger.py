"""event_logger: escribe /veoveo/events en <logs_dir>/<sesion>.jsonl (docs/diseno.md § event_logger).

Wrapper delgado de `veoveo.core.event_log.EventLog`: una línea JSON por evento,
flush (y fsync) por línea, un archivo por sesión en modo append.

Parámetros:
- `logs_dir`: directorio de los JSONL. Vacío = variable de entorno
  `VEOVEO_LOGS_DIR`, o `logs` relativo al directorio de trabajo.
- `fsync`: sincronizar a disco en cada línea (true por defecto).

Debe arrancar antes que la sesión: los eventos se publican sin historial
(QoS volátil) y lo que se emita antes de suscribirse no llega.

Publica en `/veoveo/registro` (QoS transient local) `{ok, error, perdidos}` al
arrancar y cada vez que deja de poder escribir o se recupera. El game_manager lo
lleva al estado de la sesión y alerta al operador: un registro que no se escribe
no puede pasar en silencio.
"""

import json
import os

import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import String

from veoveo.core.event_log import EstadoRegistro, EventLog

QOS_REGISTRO = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                          durability=DurabilityPolicy.TRANSIENT_LOCAL)


class EventLogger(Node):

    def __init__(self):
        super().__init__('event_logger')
        self.declare_parameter('logs_dir', '')
        self.declare_parameter('fsync', True)
        self.logs_dir = (self.get_parameter('logs_dir').value
                         or os.environ.get('VEOVEO_LOGS_DIR') or 'logs')
        self.fsync = bool(self.get_parameter('fsync').value)
        self.estado = EstadoRegistro()
        self.pub_registro = self.create_publisher(String, '/veoveo/registro', QOS_REGISTRO)
        self.log = None
        self._abrir(perdido=False)
        self._publicar(self.estado.como_dict())
        self.create_subscription(String, '/veoveo/events', self._on_event, 1000)
        self.get_logger().info(f'Registrando /veoveo/events en {os.path.abspath(self.logs_dir)}')

    def _abrir(self, perdido: bool) -> bool:
        """Crea el EventLog (y el directorio). Si no se puede, el logger sigue vivo y lo
        reintenta con el próximo evento."""
        try:
            self.log = EventLog(self.logs_dir, fsync=self.fsync)
            return True
        except OSError as e:
            self._fallo(e, perdido)
            return False

    def _fallo(self, e, perdido: bool = True):
        self.get_logger().error(f'No se pudo escribir el registro: {e}')
        self._publicar(self.estado.fallo(e, perdido))

    def _publicar(self, estado):
        if estado is not None:
            self.pub_registro.publish(String(data=json.dumps(estado, ensure_ascii=False)))

    # [lp:logger-on-event]
    def _on_event(self, msg: String):
        if self.log is None and not self._abrir(perdido=True):
            return
        try:
            avisos = self.log.write_raw(msg.data)
        except OSError as e:     # disco lleno, permisos: se avisa fuerte, no se cae
            self._fallo(e)
            return
        self._publicar(self.estado.exito())
        for a in avisos or []:
            self.get_logger().warning(f'{a}: {msg.data[:200]}')
    # [/lp]

    def destroy_node(self):
        if self.log is not None:
            self.log.close()
            self.get_logger().info(f'{self.log.escritos} eventos escritos, '
                                   f'{len(self.log.advertencias)} advertencias, '
                                   f'{self.estado.perdidos} perdidos')
        super().destroy_node()


def main(args=None):
    rclpy.init(args=args)
    node = EventLogger()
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
