"""calibrar: escribe calibration.yaml en el montaje del salón (CLAUDE.md § Checklist, punto 6).

    ros2 run veoveo calibrar --salida <calibration.yaml> [--continuar | --solo taza,clase]
    ros2 run veoveo calibrar --validar <calibration.yaml>

Para cada zona del barrido y cada objeto, el operador centra la cabeza en la
cámara (a mano, con `--soltar-cabeza`, o con a/d/w/s, que publican en
/nao/joint_trajectory) y pulsa Enter: se guardan HeadYaw y HeadPitch de
/nao/joint_states. El punto 3D de cada objeto se escribe a mano. El archivo se
guarda después de cada paso, con `calibrado: false` hasta que está completo, y al
final se valida con `cargar_calibracion`, el mismo cargador del game_manager.

Sin robot: `fake_joint_states` publica una cabeza falsa (`make calibrar-mock`).
"""

import argparse
import os
import shutil
import sys
import threading
import time
from pathlib import Path

import yaml

from veoveo.core.calibracion import (SesionCalibracion, a_yaml, cargar_calibracion,
                                     es_generado, objetos_de_sesion)
from veoveo.core.catalog import load_catalog
from veoveo.core.fsm import ZONAS

ESPERA_FRESCA_S = 2.0


def _config_por_defecto() -> Path:
    from ament_index_python.packages import get_package_share_directory
    return Path(get_package_share_directory('veoveo')) / 'config'


def objetos_pedidos(texto, cfg: Path, catalog):
    """Los objetos de hoy: --objetos o, si no viene, `objetos` de session.yaml. None =
    todo el catálogo. Sale con error si alguno no está en el catálogo."""
    if texto:
        sesion = {'objetos': [i.strip() for i in texto.split(',') if i.strip()]}
    else:
        ruta = cfg / 'session.yaml'
        sesion = yaml.safe_load(ruta.read_text(encoding='utf-8')) if ruta.is_file() else {}
    ids, errores = objetos_de_sesion(sesion or {}, catalog)
    if errores:
        raise SystemExit('✗ ' + '; '.join(errores))
    return ids


def validar(path: Path, catalog, objetos=None) -> int:
    cal, alertas = cargar_calibracion(path, catalog, objetos)
    for a in alertas:
        print(f'  ✗ {a}')
    if cal.get('calibrado') and not alertas:
        print(f'✓ {path} está completo y calibrado (cargador del game_manager).')
        return 0
    print(f'✗ {path} no queda listo para una sesión.')
    return 1


def escribir(path: Path, cal: dict):
    """Escritura atómica: un corte a mitad de camino no deja el archivo a medias."""
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(a_yaml(cal), encoding='utf-8')
    os.replace(tmp, path)


def main(argv=None):
    ap = argparse.ArgumentParser(description='Calibración de zonas y objetos con /nao/joint_states.')
    ap.add_argument('--salida', type=Path, help='calibration.yaml a escribir')
    ap.add_argument('--validar', type=Path, help='solo valida este archivo y sale')
    ap.add_argument('--config-dir', type=Path, help='catalog.yaml y la plantilla (vacío = share/veoveo/config)')
    ap.add_argument('--plantilla', type=Path,
                    help='de dónde salen las zonas y la zona de cada objeto (por defecto, '
                         'calibration.yaml de --config-dir)')
    ap.add_argument('--objetos', help='los objetos de hoy, separados por comas (por defecto, '
                    'objetos de session.yaml; vacío = todo el catálogo)')
    ap.add_argument('--continuar', action='store_true', help='salta los pasos ya hechos en --salida')
    ap.add_argument('--solo', help='repite solo estos pasos: zonas, clase u objetos, separados por comas')
    ap.add_argument('--topic', default='/nao/joint_states')
    ap.add_argument('--trajectory-topic', default='/nao/joint_trajectory')
    ap.add_argument('--paso', type=float, default=0.05, help='radianes por empujón (a/d/w/s)')
    ap.add_argument('--soltar-cabeza', action='store_true',
                    help='quita la rigidez de la cabeza (/nao/set_stiffnesses) para moverla a mano')
    args = ap.parse_args(argv)

    cfg = args.config_dir or _config_por_defecto()
    catalog = load_catalog(cfg / 'catalog.yaml')
    objetos = objetos_pedidos(args.objetos, cfg, catalog)
    if args.validar:
        return validar(args.validar, catalog, objetos)
    if not args.salida:
        ap.error('falta --salida (o --validar)')

    # Las zonas son las del barrido (fsm.ZONAS); la plantilla solo dice en qué zona
    # está cada objeto. Si un objeto no tiene zona, se le pregunta al operador.
    plantilla, _ = cargar_calibracion(args.plantilla or cfg / 'calibration.yaml')
    zona_de = {i: o.get('zona') for i, o in (plantilla.get('objetos') or {}).items()}

    cal = {}
    if args.solo and not args.salida.exists():
        # Primera vez con --solo: se parte de un archivo vacío (nunca de los valores de
        # ejemplo) y se calibran solo esos pasos; el resto queda pendiente.
        print(f'{args.salida} no existe: se crea solo con los pasos de --solo.')
    elif args.continuar or args.solo:
        if not es_generado(args.salida):
            print(f'{args.salida} no lo escribió calibrar (o no existe): no se puede continuar '
                  'sobre valores de ejemplo. Corre sin --continuar ni --solo.')
            return 1
        cal, _ = cargar_calibracion(args.salida)
        zona_de.update({i: o['zona'] for i, o in (cal.get('objetos') or {}).items()
                        if o.get('zona')})
    elif args.salida.exists():
        respaldo = args.salida.with_name(args.salida.name + '.bak')
        shutil.copyfile(args.salida, respaldo)
        print(f'Respaldo del archivo anterior en {respaldo}')

    import rclpy
    from rclpy.executors import SingleThreadedExecutor
    from rclpy.node import Node
    from sensor_msgs.msg import JointState
    from trajectory_msgs.msg import JointTrajectory, JointTrajectoryPoint

    rclpy.init()
    node = Node('calibrar')
    ultimo = {'pose': None, 't': 0.0}
    cond = threading.Condition()

    def on_js(msg):
        pos = dict(zip(msg.name, msg.position))
        if 'HeadYaw' in pos and 'HeadPitch' in pos:
            with cond:
                ultimo['pose'] = (pos['HeadYaw'], pos['HeadPitch'])
                ultimo['t'] = time.monotonic()
                cond.notify_all()

    node.create_subscription(JointState, args.topic, on_js, 10)
    pub = node.create_publisher(JointTrajectory, args.trajectory_topic, 10)
    ex = SingleThreadedExecutor()
    ex.add_node(node)
    hilo = threading.Thread(target=ex.spin, daemon=True)
    hilo.start()

    def leer_cabeza():
        """La primera lectura que llega DESPUÉS de pedirla: no guarda una pose vieja."""
        pedido = time.monotonic()
        with cond:
            cond.wait_for(lambda: ultimo['t'] > pedido, timeout=ESPERA_FRESCA_S)
            return ultimo['pose'] if ultimo['t'] > pedido else None

    def mover(yaw, pitch):
        msg = JointTrajectory()
        msg.joint_names = ['HeadYaw', 'HeadPitch']
        msg.points = [JointTrajectoryPoint(positions=[float(yaw), float(pitch)],
                                           velocities=[0.1])]
        pub.publish(msg)
        time.sleep(0.3)

    def rigidez(valor: float):
        try:   # de SinfonIA (underlay de make sinfonia-build); no es dependencia de veoveo
            from naoqi_utilities_msgs.srv import SetStiffnesses
        except ImportError:
            print('✗ Falta naoqi_utilities_msgs (make sinfonia-build): mueve la cabeza con a/d/w/s.')
            return
        cli = node.create_client(SetStiffnesses, '/nao/set_stiffnesses')
        if not cli.wait_for_service(timeout_sec=3.0):
            print('✗ No responde /nao/set_stiffnesses: mueve la cabeza con a/d/w/s.')
            return
        fut = cli.call_async(SetStiffnesses.Request(joint_names=['Head'], stiffnesses=[valor]))
        fin = time.monotonic() + 3.0
        while not fut.done() and time.monotonic() < fin:
            time.sleep(0.05)

    sesion = SesionCalibracion(
        catalog=catalog, zonas=list(ZONAS), zona_de=zona_de, entrada=input,
        leer_cabeza=leer_cabeza, guardar=lambda c: escribir(args.salida, c), mover=mover,
        paso_rad=args.paso, cal=cal, objetos=objetos)
    hoy = objetos if objetos is not None else list(catalog.ids)
    print(f'Calibración → {args.salida}  (zonas: {", ".join(ZONAS)}; {len(hoy)} objetos: '
          f'{", ".join(hoy)})')
    if leer_cabeza() is None:
        print(f'✗ No llega {args.topic}: ¿está arriba make bringup (o fake_joint_states)?')
    try:
        if args.soltar_cabeza:
            rigidez(0.0)
        sesion.correr(solo=args.solo.split(',') if args.solo else None, continuar=args.continuar)
    except ValueError as e:
        print(f'✗ {e}')
        return 1
    finally:
        if args.soltar_cabeza:
            rigidez(1.0)
        ex.shutdown()
        node.destroy_node()
        rclpy.shutdown()

    print()
    return validar(args.salida, catalog, objetos)


if __name__ == '__main__':
    sys.exit(main())
