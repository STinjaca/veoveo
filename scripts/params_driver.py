#!/usr/bin/env python3
"""Genera el archivo de parámetros de naoqi_driver para `make bringup`, sin editar
el repo de SinfonIA.

Lee el YAML de naoqi_bringup2_SinfonIA (config/naoqi_driver_nao.yaml), cambia
solo los convertidores pedidos y escribe una copia fuera del repo (en el
contenedor, en /tmp). El launch de SinfonIA la recibe con
`driver_params_file:=<copia>`.

    python3 scripts/params_driver.py --base <naoqi_driver_nao.yaml> \\
        --out /tmp/naoqi_driver_veoveo.yaml --diag on

`--diag on|off` enciende o apaga `converters.diag.enabled`, que publica
/diagnostics con la temperatura de las articulaciones (paso 7 del checklist de
CLAUDE.md; `robot.temperatura_fuente: diagnostics` en session.yaml).

Si la clave no existe en el YAML base (SinfonIA la renombró o la movió), falla
en vez de agregarla en silencio: el driver la ignoraría.
"""

import argparse
import sys
from pathlib import Path

import yaml

CLAVE_DIAG = 'converters.diag.enabled'
SI_NO = {'on': True, 'off': False}


class ParamsError(ValueError):
    pass


def parametros_driver(base: dict) -> dict:
    """Los `ros__parameters` de naoqi_driver, en el mismo orden de búsqueda que
    usa naoqi_driver.launch.py (`naoqi_driver` o `/**`)."""
    for nodo in ('naoqi_driver', '/**'):
        params = ((base.get(nodo) or {}).get('ros__parameters'))
        if isinstance(params, dict):
            return params
    raise ParamsError('el YAML no trae naoqi_driver.ros__parameters ni /**.ros__parameters')


def aplicar(base: dict, cambios: dict) -> dict:
    """Devuelve una copia de `base` con `cambios` aplicados a los parámetros del
    driver. Cada clave debe existir ya en la base."""
    import copy
    salida = copy.deepcopy(base)
    params = parametros_driver(salida)
    for clave, valor in cambios.items():
        if clave not in params:
            raise ParamsError(f'{clave} no está en los parámetros del driver de SinfonIA')
        params[clave] = valor
    return salida


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--base', required=True, type=Path, help='naoqi_driver_nao.yaml de SinfonIA')
    ap.add_argument('--out', required=True, type=Path, help='copia con los cambios')
    ap.add_argument('--diag', choices=sorted(SI_NO), help='converters.diag.enabled')
    args = ap.parse_args(argv)

    cambios = {}
    if args.diag is not None:
        cambios[CLAVE_DIAG] = SI_NO[args.diag]
    try:
        base = yaml.safe_load(args.base.read_text(encoding='utf-8')) or {}
        salida = aplicar(base, cambios)
    except (OSError, ParamsError) as e:
        print(f'params_driver: {e}', file=sys.stderr)
        return 1
    args.out.write_text(yaml.safe_dump(salida, sort_keys=False, allow_unicode=True),
                        encoding='utf-8')
    estado = parametros_driver(salida).get(CLAVE_DIAG)
    print(f'params_driver: {args.out} ({CLAVE_DIAG}: {str(estado).lower()})')
    return 0


if __name__ == '__main__':
    sys.exit(main())
