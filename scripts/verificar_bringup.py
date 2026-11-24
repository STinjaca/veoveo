#!/usr/bin/env python3
"""Verifica, desde un contenedor de veoveo, que el bringup de SinfonIA se ve.

Corre con `make bringup-check` mientras `make bringup` está arriba en otra
terminal. Usa el mismo entorno que los nodos de veoveo (dominio DDS, red
veoveo_default y underlay de SinfonIA) y revisa, en orden:

1. El dominio DDS (ROS_DOMAIN_ID).
2. Que aparezcan los tópicos /nao/... que usa veoveo (joint_states,
   joint_trajectory, la cámara frontal).
3. Que llegue un mensaje de /nao/joint_states con HeadYaw y HeadPitch.
4. Con `--diag`: que llegue /diagnostics con la temperatura de las piernas
   (bringup con DIAG=on), leída con el mismo lector que el game_manager.

Sale con 0 si todo pasa y con 1 si algo falla, diciendo qué.
"""

import argparse
import os
import sys
import time

# Los tópicos de Orion que usa veoveo (bajo el namespace nao del bringup).
REQUERIDOS = ('/nao/joint_states', '/nao/joint_trajectory')
OPCIONALES = ('/nao/camera/front/image_raw', '/nao/speech')


def faltantes(nombres, requeridos=REQUERIDOS) -> list:
    """Los tópicos requeridos que no están en `nombres`."""
    vistos = set(nombres)
    return [t for t in requeridos if t not in vistos]


def cabeza(nombres, posiciones) -> dict:
    """{HeadYaw, HeadPitch} de un JointState; falta la clave si el mensaje no la trae."""
    pos = dict(zip(nombres, posiciones))
    return {j: pos[j] for j in ('HeadYaw', 'HeadPitch') if j in pos}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description='Verifica el bringup de SinfonIA desde veoveo.')
    ap.add_argument('--timeout', type=float, default=15.0, help='segundos por paso')
    ap.add_argument('--diag', action='store_true', help='espera también /diagnostics')
    args = ap.parse_args(argv)

    import rclpy
    from rclpy.node import Node
    from sensor_msgs.msg import JointState

    dominio = os.environ.get('ROS_DOMAIN_ID', '0')
    print(f'ROS_DOMAIN_ID={dominio}')
    rclpy.init()
    node = Node('verificar_bringup')
    ok = True
    try:
        # 1. Descubrimiento de tópicos.
        fin = time.monotonic() + args.timeout
        nombres = []
        while time.monotonic() < fin:
            nombres = [n for n, _ in node.get_topic_names_and_types()]
            if not faltantes(nombres):
                break
            rclpy.spin_once(node, timeout_sec=0.5)
        nao = sorted(n for n in nombres if n.startswith('/nao/'))
        print(f'tópicos /nao/ vistos: {len(nao)}')
        for n in nao:
            print(f'  {n}')
        falta = faltantes(nombres)
        if falta:
            ok = False
            print(f'FALLA: no aparecen {falta}. ¿Está corriendo make bringup, con el mismo '
                  f'VEOVEO_ROS_DOMAIN_ID? (dominio aquí: {dominio})')
        for t in OPCIONALES:
            if t not in nombres:
                print(f'aviso: no aparece {t}')

        # 2. Un mensaje de joint_states.
        recibido = {}
        sub = node.create_subscription(
            JointState, '/nao/joint_states',
            lambda m: recibido.setdefault('cabeza', cabeza(m.name, m.position)), 10)
        fin = time.monotonic() + args.timeout
        while 'cabeza' not in recibido and time.monotonic() < fin:
            rclpy.spin_once(node, timeout_sec=0.2)
        node.destroy_subscription(sub)
        if 'cabeza' not in recibido:
            ok = False
            print('FALLA: no llegó ningún mensaje de /nao/joint_states')
        elif len(recibido['cabeza']) < 2:
            ok = False
            print(f'FALLA: /nao/joint_states no trae HeadYaw y HeadPitch: {recibido["cabeza"]}')
        else:
            c = recibido['cabeza']
            print(f'/nao/joint_states: HeadYaw={c["HeadYaw"]:.3f} HeadPitch={c["HeadPitch"]:.3f}')

        # 3. /diagnostics con la temperatura (solo con --diag).
        if args.diag:
            from diagnostic_msgs.msg import DiagnosticArray
            from veoveo.core.temperatura import LectorDiagnostics
            lector = LectorDiagnostics()
            sub = node.create_subscription(
                DiagnosticArray, '/diagnostics',
                lambda m: lector.actualizar(
                    (s.name, {kv.key: kv.value for kv in s.values}) for s in m.status), 10)
            fin = time.monotonic() + args.timeout
            lectura = lector.leer()
            while lectura.max_c is None and time.monotonic() < fin:
                rclpy.spin_once(node, timeout_sec=0.2)
                lectura = lector.leer()
            if lectura.max_c is None:
                ok = False
                print(f'FALLA: sin temperatura de /diagnostics ({lectura.error}). '
                      '¿make bringup DIAG=on?')
            else:
                print(f'/diagnostics: piernas a {lectura.max_c:.1f} °C ({lectura.articulacion})')
    finally:
        node.destroy_node()
        rclpy.shutdown()
    print('OK: el bringup se ve desde veoveo' if ok else 'Hay fallas (ver arriba).')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
