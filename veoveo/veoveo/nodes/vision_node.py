"""vision_node: servicio /veoveo/detect sobre un VisionProvider.

Atiende `veoveo_interfaces/Detect` con el proveedor que elige `modelos.provider`
(`mock` o `genai`). Se suscribe a la cámara frontal y guarda solo el último frame,
como el `_on_image` del `context_node` de Peña; al detectar una zona lo codifica a
JPEG y lo guarda para esa zona. Los frames se quedan en memoria y nunca se escriben
a disco (RNF4).

- `target_id` vacío: detección de la zona → `detections_json`.
- `target_id` con valor (modo llm): descripción y pista 1 del objeto,
  `{rasgos, pista}` → `clues_json`, usando la caja de la última detección de ese
  objeto en esa zona.

Para la vista del operador (core/camara.py; se apaga con `consola.camara: false`):

- Después de cada detección de zona publica una miniatura con las cajas en
  `/veoveo/barrido` (transient local: la consola que se conecta tarde ve el
  último barrido).
- Mientras la consola lo renueva en `/veoveo/camara_cmd` (`{vista: true|false}`),
  publica la cámara a baja frecuencia en `/veoveo/camara_vista`, y se apaga sola.

Las miniaturas tampoco se escriben a disco: viajan como base64 en el mensaje.
"""

import datetime

import json
import time
from pathlib import Path

import rclpy
from ament_index_python.packages import get_package_share_directory
from rclpy.node import Node
from veoveo_interfaces.srv import Detect

from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import Image
from std_msgs.msg import String

from veoveo.core import camara
from veoveo.core.catalog import Catalog, load_catalog
from veoveo.core.genai_provider import Imagen
from veoveo.core.providers import load_session, make_providers

CALIDAD_JPEG = 85
# Una miniatura por zona: con las tres en el historial, la consola que se conecta
# tarde las recibe todas (cada actualización republica las zonas guardadas).
QOS_BARRIDO = QoSProfile(depth=len(camara.ZONAS_CAMARA), reliability=ReliabilityPolicy.RELIABLE,
                         durability=DurabilityPolicy.TRANSIENT_LOCAL)


def iso_now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec='milliseconds')


class VisionNode(Node):

    def __init__(self):
        super().__init__('vision_node')
        self.declare_parameter('config_dir', '')
        self.declare_parameter('session_file', 'session.yaml')
        # Solo para pruebas con provider mock: '' | 'error' | 'pista_con_nombre'.
        self.declare_parameter('mock_falla', '')
        self.declare_parameter('camera_topic', '/nao/camera/front/image_raw')
        # Un frame más viejo que esto no se usa: sería de otra pose de la cabeza.
        self.declare_parameter('frame_max_edad_s', 2.0)
        cfg_dir = Path(self.get_parameter('config_dir').value or
                       Path(get_package_share_directory('veoveo')) / 'config')
        session = load_session(cfg_dir / self.get_parameter('session_file').value)
        self.catalog = load_catalog(cfg_dir / 'catalog.yaml')
        self.provider = make_providers(session, cfg_dir)
        self.frames = {}        # zona -> Imagen JPEG de su última detección (solo en memoria)
        self._ultimo = None     # (sensor_msgs/Image, t de llegada)
        self.max_edad = float(self.get_parameter('frame_max_edad_s').value)
        self.cajas = {}         # (zona, id) -> box_2d de la última detección
        self._aplicar_falla(self.get_parameter('mock_falla').value)
        self.add_on_set_parameters_callback(self._on_set_parameters)
        topic = self.get_parameter('camera_topic').value
        self.create_subscription(Image, topic, self._on_image, 1)
        self.create_service(Detect, '/veoveo/detect', self._on_detect)
        self._iniciar_camara_consola(session)
        self.get_logger().info(f'provider={self.provider.nombre} cámara={topic}')

    def _on_image(self, msg: Image):
        self._ultimo = (msg, time.monotonic())

    # [lp:frame-jpeg]
    def _bgr_actual(self):
        """Último frame de la cámara (BGR, en memoria), o None si no hay uno reciente."""
        if self._ultimo is None:
            return None
        msg, t = self._ultimo
        if time.monotonic() - t > self.max_edad:
            return None
        from cv_bridge import CvBridge
        return CvBridge().imgmsg_to_cv2(msg, desired_encoding='bgr8')

    def _frame_actual(self, bgr=None):
        """El frame como JPEG en memoria, o None si no hay uno reciente."""
        bgr = self._bgr_actual() if bgr is None else bgr
        if bgr is None:
            return None
        import cv2
        ok, buf = cv2.imencode('.jpg', bgr, [cv2.IMWRITE_JPEG_QUALITY, CALIDAD_JPEG])
        return Imagen(buf.tobytes(), 'image/jpeg') if ok else None
    # [/lp]

    # ------------------------------------------------------------ cámara en la consola

    # [lp:vision-camara]
    def _iniciar_camara_consola(self, session: dict):
        self.cam = camara.ConfigCamara.from_session(session)
        self._miniaturas = {}       # zona -> último mensaje de /veoveo/barrido
        if not self.cam.habilitada:
            self.get_logger().info('consola.camara: false: sin imágenes para la consola')
            return
        self.pub_barrido = self.create_publisher(String, '/veoveo/barrido', QOS_BARRIDO)
        self.pub_vista = self.create_publisher(String, '/veoveo/camara_vista', 1)
        self.vista = camara.VistaEnVivo(self.cam.vista_fps, self.cam.vista_renovar_s,
                                        self.cam.vista_max_s, time.monotonic)
        self.create_subscription(String, '/veoveo/camara_cmd', self._on_camara_cmd, 10)
        self.create_timer(1.0 / self.cam.vista_fps, self._on_vista_tick)

    def _miniatura(self, bgr, lado_max: int):
        """(jpeg, ancho, alto) reducido, en memoria; (None, None, None) sin frame."""
        if bgr is None:
            return None, None, None
        import cv2
        alto, ancho = bgr.shape[:2]
        w, h = camara.dimensiones_miniatura(ancho, alto, lado_max)
        chica = cv2.resize(bgr, (w, h), interpolation=cv2.INTER_AREA) if (w, h) != (ancho, alto) else bgr
        ok, buf = cv2.imencode('.jpg', chica, [cv2.IMWRITE_JPEG_QUALITY, self.cam.calidad_jpeg])
        return (buf.tobytes(), w, h) if ok else (None, None, None)

    def _publicar_barrido(self, zona: str, bgr, dets, error=None):
        if not self.cam.habilitada:
            return
        jpeg, w, h = self._miniatura(bgr, self.cam.miniatura_px)
        self._miniaturas.pop(zona, None)
        self._miniaturas[zona] = camara.mensaje_barrido(zona, jpeg, w, h, dets, iso_now(),
                                                         error=error)
        # Todas las zonas guardadas, la actualizada al final: el historial transient
        # local queda con la última de cada zona.
        for m in self._miniaturas.values():
            self.pub_barrido.publish(String(data=json.dumps(m, ensure_ascii=False)))

    def _on_camara_cmd(self, msg: String):
        try:
            d = json.loads(msg.data)
        except ValueError:
            return
        if not isinstance(d, dict) or 'vista' not in d:
            return
        if d['vista']:
            self.vista.encender()
        else:
            self.vista.apagar()

    def _on_vista_tick(self):
        accion = self.vista.tick()
        if accion is None:
            return
        if accion[0] == 'apagar':
            m = camara.mensaje_vista_apagada(accion[1], iso_now())
        else:
            jpeg, w, h = self._miniatura(self._bgr_actual(), self.cam.vista_px)
            m = camara.mensaje_vista(jpeg, w, h, accion[1], iso_now())
        self.pub_vista.publish(String(data=json.dumps(m)))
    # [/lp]

    def _aplicar_falla(self, falla: str) -> bool:
        if self.provider.nombre != 'mock':
            return False
        self.provider.vision.falla = falla or ''
        return True

    def _on_set_parameters(self, params):
        from rcl_interfaces.msg import SetParametersResult
        for p in params:
            if p.name == 'mock_falla' and not self._aplicar_falla(p.value):
                return SetParametersResult(successful=False,
                                           reason='mock_falla solo aplica con provider mock')
        return SetParametersResult(successful=True)

    def _subcatalogo(self, ids) -> Catalog:
        if not ids:
            return self.catalog
        objs = [o for o in self.catalog.objects if o.id in set(ids)]
        return Catalog(objects=objs, rendirse=self.catalog.rendirse,
                       colores_compartidos=self.catalog.colores_compartidos)

    def _on_detect(self, req, resp):
        try:
            cat = self._subcatalogo(list(req.catalog_ids))
            if req.target_id:
                frame = self.frames.get(req.zone)
                box = self.cajas.get((req.zone, req.target_id))
                clues = self.provider.vision.clues(req.target_id, req.zone, frame, box, self.catalog)
                resp.clues_json = json.dumps(clues, ensure_ascii=False)
            else:
                bgr = self._bgr_actual()
                frame = self._frame_actual(bgr)
                self.frames[req.zone] = frame
                try:
                    dets = self.provider.vision.detect(req.zone, frame, cat)
                except Exception as e:  # noqa: BLE001 — el operador ve la imagen sin cajas
                    self._publicar_barrido(req.zone, bgr, [], error=f'{type(e).__name__}: {e}')
                    raise
                self._publicar_barrido(req.zone, bgr, dets)
                self.cajas = {k: v for k, v in self.cajas.items() if k[0] != req.zone}
                for d in dets:
                    if d.visible:
                        self.cajas[(req.zone, d.id)] = d.box_2d
                resp.detections_json = json.dumps(
                    [{'id': d.id, 'visible': d.visible, 'box_2d': d.box_2d} for d in dets])
            resp.ok = True
        except Exception as e:  # noqa: BLE001 — el gestor sigue con la ficha o la reserva
            resp.ok = False
            resp.error = f'{type(e).__name__}: {e}'
            self.get_logger().warning(f'Detect falló: {resp.error}')
        return resp


def main(args=None):
    rclpy.init(args=args)
    node = VisionNode()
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
