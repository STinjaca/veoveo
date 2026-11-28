"""Salud del robot vista desde el juego, sin ROS.

- `VozRobot`: cuenta los planes cuyo `say` falló (campos `says`, `say_fallidos` y
  `say_error` de `/veoveo/plan_done`). Avisa al operador cuando el robot deja de
  hablar y cuando vuelve, y pide pausar la sesión tras N planes seguidos sin voz.
  Lo usa la máquina de estados (`SessionFSM.resultado_voz`).
"""

from typing import Optional

MAX_ERROR = 200
REMEDIO = 'Relanza el bringup (make bringup) y revisa la conexión con NAOqi.'


# [lp:voz-robot]
class VozRobot:
    """Racha de planes con algún `say` fallido. `pausar_tras` = 0: nunca pide pausa."""

    def __init__(self, pausar_tras: int = 0):
        if pausar_tras < 0:
            raise ValueError(f'pausar_tras debe ser >= 0, no {pausar_tras!r}')
        self.pausar_tras = pausar_tras
        self.racha = 0
        self.error: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.racha == 0

    def como_dict(self) -> dict:
        return {'ok': self.ok, 'racha': self.racha, 'error': self.error}

    def plan(self, says: int, fallidos: int, error: Optional[str] = None) -> tuple:
        """Resultado de un plan. Devuelve (alertas, pausar). Un plan sin `say` no
        cambia nada; uno con todos sus `say` bien corta la racha."""
        if not says:
            return [], False
        if not fallidos:
            if self.ok:
                return [], False
            racha, self.racha, self.error = self.racha, 0, None
            return [f'El robot volvió a hablar, después de {racha} planes sin voz.'], False
        self.racha += 1
        self.error = str(error or 'sin detalle')[:MAX_ERROR]
        alertas = []
        if self.racha == 1:
            alertas.append(f'El robot no está hablando: {fallidos} de {says} frases fallaron '
                           f'({self.error}). {REMEDIO}')
        pausar = bool(self.pausar_tras) and self.racha >= self.pausar_tras
        if pausar:
            alertas.append(f'Sesión en pausa: {self.racha} planes seguidos sin voz. '
                           f'{REMEDIO} Después, Reanudar.')
        return alertas, pausar
# [/lp]
