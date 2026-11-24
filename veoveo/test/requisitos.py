"""Dependencias de los tests que solo existen en el contenedor (ROS 2 y SinfonIA).

En el host (`make test`) esos tests se saltan. En el contenedor de veoveo
(`make ros-test`, que define VEOVEO_CONTENEDOR=1 en docker/compose.yaml) fallan si
falta una dependencia: un SinfonIA sin compilar (`make sinfonia-build`) no debe
dejar el behavior_renderer sin probar en silencio.
"""

import importlib
import os

import pytest

VAR = 'VEOVEO_CONTENEDOR'


def en_contenedor(env=None) -> bool:
    env = os.environ if env is None else env
    return (env.get(VAR) or '').strip() == '1'


def requiere_en_contenedor(*modulos, env=None):
    """Importa los módulos. Si falta uno: en el contenedor falla con qué hacer; en el
    host salta el módulo de tests entero."""
    for nombre in modulos:
        try:
            importlib.import_module(nombre)
        except ImportError as e:
            if en_contenedor(env):
                pytest.fail(f'{nombre} no está en el contenedor ({e}). Corre make sinfonia-build: '
                            'naoqi_utilities_msgs llega compilado con SinfonIA como underlay.',
                            pytrace=False)
            pytest.skip(f'{nombre} no está (solo corre en el contenedor: make ros-test)',
                        allow_module_level=True)
