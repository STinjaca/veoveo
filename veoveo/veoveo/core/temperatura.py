"""Temperatura de las piernas del robot (Cambios aprobados, punto 5).

El robot pasa la sesión de pie, y los motores de las piernas se calientan. El
game_manager registra un evento `temperatura` por ronda con la temperatura máxima
de las articulaciones de las piernas, y alerta al operador sobre un umbral.

La fuente está detrás de `FuenteTemperatura`:

- `MockTemperatura` (por defecto): un valor fijo o una secuencia, sin robot.
- `LectorDiagnostics`: lee el `diagnostic_msgs/DiagnosticArray` que publica el
  `DiagnosticsConverter` de naoqi_driver2 (un estado `naoqi_driver_joints:<Joint>`
  por articulación, con el valor `Temperature`). En `naoqi_bringup2_SinfonIA`
  ese convertidor está apagado (`converters.diag.enabled: false`, tópico
  `/diagnostics`): hay que encenderlo y verificarlo en Orion antes de usarlo.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Iterable, Optional

PREFIJO_DIAG = 'naoqi_driver_joints:'
# Articulaciones de las piernas del NAO V6. RHipYawPitch está acoplada a
# LHipYawPitch; si el driver no la reporta, simplemente no aparece.
PIERNAS = ('LHipYawPitch', 'LHipRoll', 'LHipPitch', 'LKneePitch', 'LAnklePitch', 'LAnkleRoll',
           'RHipYawPitch', 'RHipRoll', 'RHipPitch', 'RKneePitch', 'RAnklePitch', 'RAnkleRoll')
FUENTES = ('mock', 'diagnostics')


@dataclass
class Lectura:
    max_c: Optional[float]           # temperatura máxima de las piernas, en °C
    articulacion: Optional[str]      # la articulación más caliente
    fuente: str
    error: Optional[str] = None      # sin datos: por qué


class FuenteTemperatura(ABC):
    nombre = ''

    @abstractmethod
    def leer(self) -> Lectura:
        """Última temperatura máxima de las piernas. Nunca lanza."""


def maxima_piernas(temperaturas: dict, fuente: str) -> Lectura:
    piernas = {j: float(c) for j, c in temperaturas.items() if j in PIERNAS and c is not None}
    if not piernas:
        return Lectura(None, None, fuente, 'sin temperaturas de las piernas')
    j = max(piernas, key=piernas.get)
    return Lectura(round(piernas[j], 1), j, fuente)


class MockTemperatura(FuenteTemperatura):
    """`valores`: temperaturas que devuelve en orden (repite la última)."""
    nombre = 'mock'

    def __init__(self, valores: Iterable[float] = (40.0,), articulacion: str = 'LKneePitch'):
        self.valores = list(valores) or [40.0]
        self.articulacion = articulacion

    def leer(self) -> Lectura:
        c = self.valores.pop(0) if len(self.valores) > 1 else self.valores[0]
        return maxima_piernas({self.articulacion: c}, self.nombre)


# [lp:diagnostics]
def temperaturas_de_diagnostics(estados: Iterable) -> dict:
    """{articulación: °C} de los estados de un DiagnosticArray. `estados` son pares
    (name, {key: value}) para no depender de ROS aquí."""
    out = {}
    for nombre, valores in estados:
        if not str(nombre).startswith(PREFIJO_DIAG):
            continue
        try:
            out[str(nombre)[len(PREFIJO_DIAG):]] = float(valores['Temperature'])
        except (KeyError, TypeError, ValueError):
            continue
    return out
# [/lp]


class LectorDiagnostics(FuenteTemperatura):
    """Guarda las últimas temperaturas que llegaron por /diagnostics."""
    nombre = 'diagnostics'

    def __init__(self):
        self._temps = {}

    def actualizar(self, estados: Iterable):
        self._temps.update(temperaturas_de_diagnostics(estados))

    def leer(self) -> Lectura:
        if not self._temps:
            return Lectura(None, None, self.nombre, 'no ha llegado /diagnostics')
        return maxima_piernas(self._temps, self.nombre)
