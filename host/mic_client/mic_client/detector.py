"""Detección de unmute y mute del micrófono de mano (docs/diseno.md § mic_client).

- `DetectorCeros`: para un micrófono que, silenciado, entrega ceros digitales. Un
  micrófono activo siempre tiene algo de ruido del salón, aunque nadie hable; uno
  silenciado entrega exactamente cero. Por eso no hace falta un umbral de voz.
- `DetectorManual`: respaldo si el micrófono no entrega ceros. El operador marca el
  inicio y el fin del intento desde la consola (/veoveo/mic_manual).

Los dos devuelven 'unmute', 'mute' o None por cada llamada.
"""

from typing import Optional

import numpy as np


# [lp:detector-ceros]
class DetectorCeros:
    """`umbral`: amplitud máxima (int16) que todavía cuenta como cero digital.
    `ms_unmute` / `ms_mute`: cuánto tiempo seguido hace falta para cambiar de estado,
    para que un bloque suelto no abra ni cierre un intento."""

    def __init__(self, tasa: int = 16000, umbral: int = 0,
                 ms_unmute: float = 60.0, ms_mute: float = 200.0):
        self.umbral = umbral
        self.n_unmute = int(tasa * ms_unmute / 1000)
        self.n_mute = int(tasa * ms_mute / 1000)
        self.activo = False
        self._racha = 0          # muestras seguidas en el estado contrario

    def bloque(self, audio: np.ndarray) -> Optional[str]:
        silenciado = int(np.max(np.abs(audio.astype(np.int32)))) <= self.umbral if len(audio) else True
        if silenciado == (not self.activo):
            self._racha = 0      # sigue en el mismo estado
            return None
        self._racha += len(audio)
        if not self.activo and self._racha >= self.n_unmute:
            self.activo, self._racha = True, 0
            return 'unmute'
        if self.activo and self._racha >= self.n_mute:
            self.activo, self._racha = False, 0
            return 'mute'
        return None
# [/lp]


class DetectorManual:
    """Los cambios llegan de afuera (botones de la consola); el audio no decide."""

    def __init__(self):
        self.activo = False
        self._pendiente: Optional[str] = None

    def pulsar(self, accion: str):
        if accion == 'inicio' and not self.activo:
            self.activo, self._pendiente = True, 'unmute'
        elif accion == 'fin' and self.activo:
            self.activo, self._pendiente = False, 'mute'

    def bloque(self, audio) -> Optional[str]:
        cambio, self._pendiente = self._pendiente, None
        return cambio
