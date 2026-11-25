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
"""

import json
import time
from pathlib import Path

import rclpy
from ament_index_python.packages import get_package_share_directory
from rclpy.node import Node
from veoveo_interfaces.srv import Detect

from sensor_msgs.msg import Image

from veoveo.core.catalog import Catalog, load_catalog
from veoveo.core.genai_provider import Imagen
from veoveo.core.providers import load_session, make_providers

CALIDAD_JPEG = 85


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
        self.get_logger().info(f'provider={self.provider.nombre} cámara={topic}')

    def _on_image(self, msg: Image):
        self._ultimo = (msg, time.monotonic())

    # [lp:frame-jpeg]
    def _frame_actual(self):
        """Último frame de la cámara como JPEG en memoria, o None si no hay uno reciente."""
        if self._ultimo is None:
            return None
        msg, t = self._ultimo
        if time.monotonic() - t > self.max_edad:
            return None
        import cv2
        from cv_bridge import CvBridge
        bgr = CvBridge().imgmsg_to_cv2(msg, desired_encoding='bgr8')
        ok, buf = cv2.imencode('.jpg', bgr, [cv2.IMWRITE_JPEG_QUALITY, CALIDAD_JPEG])
        return Imagen(buf.tobytes(), 'image/jpeg') if ok else None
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
                frame = self._frame_actual()
                self.frames[req.zone] = frame
                dets = self.provider.vision.detect(req.zone, frame, cat)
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
