"""vision_node (versión mínima de la fase 4): servicio /veoveo/detect sobre un VisionProvider.

Atiende `veoveo_interfaces/Detect` con el proveedor que elige `modelos.provider`
(hoy solo `mock`). Todavía no se suscribe a la cámara: eso llega en la fase 2,
junto con el proveedor `genai` y la adaptación del `context_node` de Peña.
El frame, cuando lo haya, se queda en memoria y nunca se escribe a disco (RNF4).

- `target_id` vacío: detección de la zona → `detections_json`.
- `target_id` con valor (condición LLM): descripción y pista 1 del objeto,
  `{rasgos, pista}` → `clues_json`, usando la caja de la última detección de ese
  objeto en esa zona.
"""

import json
from pathlib import Path

import rclpy
from ament_index_python.packages import get_package_share_directory
from rclpy.node import Node
from veoveo_interfaces.srv import Detect

from veoveo.core.catalog import Catalog, load_catalog
from veoveo.core.providers import load_session, make_providers


class VisionNode(Node):

    def __init__(self):
        super().__init__('vision_node')
        self.declare_parameter('config_dir', '')
        self.declare_parameter('session_file', 'session.yaml')
        # Solo para pruebas con provider mock: '' | 'error' | 'pista_con_nombre'.
        self.declare_parameter('mock_falla', '')
        cfg_dir = Path(self.get_parameter('config_dir').value or
                       Path(get_package_share_directory('veoveo')) / 'config')
        session = load_session(cfg_dir / self.get_parameter('session_file').value)
        self.catalog = load_catalog(cfg_dir / 'catalog.yaml')
        self.provider = make_providers(session, cfg_dir)
        self.frames = {}        # zona -> último frame (solo en memoria)
        self.cajas = {}         # (zona, id) -> box_2d de la última detección
        self._aplicar_falla(self.get_parameter('mock_falla').value)
        self.add_on_set_parameters_callback(self._on_set_parameters)
        self.create_service(Detect, '/veoveo/detect', self._on_detect)
        self.get_logger().info(f'provider={self.provider.nombre}')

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
        return Catalog(objects=objs, rendirse=self.catalog.rendirse)

    def _on_detect(self, req, resp):
        try:
            cat = self._subcatalogo(list(req.catalog_ids))
            frame = self.frames.get(req.zone)
            if req.target_id:
                box = self.cajas.get((req.zone, req.target_id))
                clues = self.provider.vision.clues(req.target_id, req.zone, frame, box, self.catalog)
                resp.clues_json = json.dumps(clues, ensure_ascii=False)
            else:
                dets = self.provider.vision.detect(req.zone, frame, cat)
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
