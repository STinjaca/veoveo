#!/usr/bin/env python3
"""Prueba de la calibración sin robot (`make cierre-calibracion`).

Corre en el contenedor, con el paquete compilado:

1. Arranca `fake_joint_states` (cabeza falsa en /nao/joint_states que obedece a
   /nao/joint_trajectory).
2. Arranca `calibrar` con la entrada por un pipe y responde como un operador:
   en cada pose, un empujón `a` (yaw +0.05) y Enter; en cada objeto, su punto.
   El primer paso lleva además un `w` (pitch -0.05). Cada línea se manda solo
   cuando `calibrar` ya mostró su prompt.
3. Comprueba que `calibrar` sale con 0, que el archivo pasa el cargador del
   game_manager sin alertas y que cada pose es la que tenía la cabeza falsa.
4. Repite un paso con `--solo` y comprueba que el resto no cambia.
5. Con `--objetos` y `--solo` desde la primera vez, calibra solo los objetos de hoy.

El archivo va a logs/ (ignorado por git), nunca a config/calibration.yaml.
"""

import argparse
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / 'veoveo'))

from veoveo.core.calibracion import cargar_calibracion, plan_de_pasos  # noqa: E402
from veoveo.core.catalog import load_catalog  # noqa: E402
from veoveo.core.fsm import ZONAS  # noqa: E402

import yaml  # noqa: E402

CONFIG = RAIZ / 'veoveo' / 'config'
PROMPT = '> '
PASO = 0.05

fallas = []


def check(cond, msg):
    print(('  ok   ' if cond else '  FALLA ') + msg)
    if not cond:
        fallas.append(msg)


class Calibrar:
    """`calibrar` con stdin por pipe; manda cada línea cuando llega su prompt."""

    def __init__(self, args):
        env = dict(os.environ, PYTHONUNBUFFERED='1')
        self.p = subprocess.Popen(['ros2', 'run', 'veoveo', 'calibrar', *args],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, env=env)
        self.salida = ''
        self.lock = threading.Lock()
        threading.Thread(target=self._leer, daemon=True).start()

    def _leer(self):
        while True:
            c = self.p.stdout.read(1)
            if not c:
                return
            with self.lock:
                self.salida += c
            sys.stdout.write(c)
            sys.stdout.flush()

    def prompts(self) -> int:
        with self.lock:
            return self.salida.count(PROMPT)

    def responder(self, lineas, timeout=20.0):
        for n, linea in enumerate(lineas, 1):
            fin = time.monotonic() + timeout
            while self.prompts() < n:
                if self.p.poll() is not None or time.monotonic() > fin:
                    raise RuntimeError(f'calibrar no pidió la línea {n} ({linea!r})')
                time.sleep(0.05)
            self.p.stdin.write(linea + '\n')
            self.p.stdin.flush()
        self.p.stdin.close()
        return self.p.wait(timeout=timeout)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--salida', type=Path, default=RAIZ / 'logs' / 'calibracion_prueba.yaml')
    args = ap.parse_args()
    args.salida.parent.mkdir(parents=True, exist_ok=True)
    if args.salida.exists():
        args.salida.unlink()

    catalog = load_catalog(CONFIG / 'catalog.yaml')
    plantilla = yaml.safe_load((CONFIG / 'calibration.yaml').read_text(encoding='utf-8'))
    zona_de = {i: o['zona'] for i, o in plantilla['objetos'].items()}
    pasos = plan_de_pasos(ZONAS, catalog, zona_de)

    fake = subprocess.Popen(['ros2', 'run', 'veoveo', 'fake_joint_states'],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(2.0)   # que la cabeza falsa ya publique cuando calibrar pida la primera pose
    try:
        # 1. Calibración completa.
        lineas, esperado = [], {}
        yaw, pitch = 0.0, 0.0
        for k, paso in enumerate(pasos):
            if k == 0:
                lineas.append('w')
                pitch -= PASO
            lineas += ['a', '']
            yaw += PASO
            esperado[paso.id] = {'yaw': round(yaw, 3), 'pitch': round(pitch, 3)}
            if paso.tipo == 'objeto':
                lineas.append(f'1.{k % 10} 0.{k % 10} -0.1')
        print(f'== calibración completa: {len(pasos)} pasos, {len(lineas)} respuestas')
        cod = Calibrar(['--salida', str(args.salida)]).responder(lineas)
        check(cod == 0, f'calibrar sale con 0 (salió con {cod})')

        cal, alertas = cargar_calibracion(args.salida, catalog)
        check(cal.get('calibrado') is True, 'calibrado: true')
        check(alertas == [], f'el cargador del game_manager no da alertas: {alertas}')
        for k, paso in enumerate(pasos):
            if paso.tipo == 'zona':
                real = cal['zonas'].get(paso.id)
            elif paso.tipo == 'clase':
                real = cal.get('clase')
            else:
                real = cal['objetos'][paso.id].get('mirar')
                punto = cal['objetos'][paso.id].get('punto')
                check(punto == {'x': float(f'1.{k % 10}'), 'y': float(f'0.{k % 10}'), 'z': -0.1},
                      f'punto de {paso.id}: {punto}')
            check(real == esperado[paso.id], f'pose de {paso.id}: {real} == {esperado[paso.id]}')

        # 2. Repetir solo la clase; lo demás no cambia y sigue calibrado.
        print('== --solo clase')
        antes = yaml.safe_load(args.salida.read_text(encoding='utf-8'))
        cod = Calibrar(['--salida', str(args.salida), '--solo', 'clase']).responder(['d', ''])
        despues, alertas = cargar_calibracion(args.salida, catalog)
        check(cod == 0 and alertas == [], f'--solo clase queda calibrado ({cod}, {alertas})')
        check(despues['clase'] == {'yaw': round(yaw - PASO, 3), 'pitch': round(pitch, 3)},
              f'clase repetida: {despues["clase"]}')
        check(despues['objetos'] == antes['objetos'] and despues['zonas'] == antes['zonas'],
              'zonas y objetos intactos')

        # 3. Salir a mitad: archivo parcial, calibrado false, y --continuar lo termina.
        print('== salir a mitad y continuar')
        args.salida.unlink()
        cod = Calibrar(['--salida', str(args.salida)]).responder(['', 'q'])
        parcial, alertas = cargar_calibracion(args.salida, catalog)
        check(cod == 1 and parcial.get('calibrado') is False,
              f'parcial: sale con 1 y calibrado false ({cod})')
        check(any('calibrado: false' in a for a in alertas), 'el cargador avisa que no está calibrado')
        resto = []
        for k, paso in enumerate(pasos[1:], 1):
            resto.append('')
            if paso.tipo == 'objeto':
                resto.append('1 0 0')
        cod = Calibrar(['--salida', str(args.salida), '--continuar']).responder(resto)
        final, alertas = cargar_calibracion(args.salida, catalog)
        check(cod == 0 and final.get('calibrado') is True and alertas == [],
              f'--continuar termina la calibración ({cod}, {alertas})')
        check(final['zonas'][pasos[0].id] == parcial['zonas'][pasos[0].id],
              'el paso ya hecho no se repite')

        # 5. Objetos de hoy, con --solo desde la primera vez (el archivo no existe).
        hoy = list(catalog.ids)[:2]
        archivo_hoy = args.salida.with_name('calibracion_hoy.yaml')
        if archivo_hoy.exists():
            archivo_hoy.unlink()
        pasos_hoy = plan_de_pasos(ZONAS, catalog, zona_de, hoy)
        lineas = []
        for p in pasos_hoy:
            lineas.append('')
            if p.tipo == 'objeto':
                lineas.append('1.0 0.5 0.0')
        print(f'== objetos de hoy {hoy}: --solo desde la primera vez')
        cod = Calibrar(['--salida', str(archivo_hoy), '--objetos', ','.join(hoy),
                        '--solo', ','.join(p.id for p in pasos_hoy)]).responder(lineas)
        cal_hoy, alertas = cargar_calibracion(archivo_hoy, catalog, hoy)
        check(cod == 0 and cal_hoy.get('calibrado') is True and alertas == [],
              f'--objetos y --solo sin archivo previo calibran los de hoy ({cod}, {alertas})')
        check(sorted(cal_hoy.get('objetos') or {}) == sorted(hoy),
              f'solo quedan los objetos de hoy: {sorted(cal_hoy.get("objetos") or {})}')
        check(cargar_calibracion(archivo_hoy, catalog)[1] != [],
              'con todo el catálogo, el mismo archivo dice lo que falta')

        # 4. --validar sobre el ejemplo del repo: no está listo para una sesión.
        cod = subprocess.run(['ros2', 'run', 'veoveo', 'calibrar', '--validar',
                              str(CONFIG / 'calibration.yaml')],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
        check(cod == 1, '--validar rechaza el calibration.yaml de ejemplo')
    finally:
        fake.terminate()
        fake.wait(timeout=10)

    print('\nCIERRE CALIBRACIÓN: ' + ('OK' if not fallas else f'{len(fallas)} fallas'))
    return 0 if not fallas else 1


if __name__ == '__main__':
    sys.exit(main())
