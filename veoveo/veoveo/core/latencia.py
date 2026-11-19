"""Latencia de mute a voz (RNF1), con un solo reloj: el del contenedor.

El game_manager anota la llegada del mic_event "mute" y cada /veoveo/plan_progress
"habla_inicio" del renderer (docs/diseno.md § Registro de datos › latencia). Se miden
dos tiempos por intento:

- `ms_mute_a_voz`: hasta que el robot empieza a hablar, sea lo que sea (normalmente
  la frase de "pensando").
- `ms_mute_a_respuesta`: hasta que empieza a decir la respuesta al intento (el primer
  plan publicado después del juicio). El evento se emite en ese momento.

También decide la muletilla: si pasan `muletilla_s` desde el mute y el intento aún no
se juzgó, el robot dice una muletilla, una sola vez por turno.
"""

import time
from typing import Optional


class MedidorLatencia:

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self._turnos = {}           # turn_id -> {t_mute, t_voz, plan_respuesta}
        self._esperando_plan = []   # turnos juzgados cuyo plan de respuesta aún no sale

    def mute(self, turn_id: str):
        self._turnos[turn_id] = {'t_mute': self.clock(), 't_voz': None, 'plan': None,
                                 'juzgado': False, 'muletilla': False}

    def juzgado(self, turn_id: str):
        """El intento ya se juzgó: el próximo plan publicado es su respuesta."""
        if turn_id in self._turnos:
            self._turnos[turn_id]['juzgado'] = True
            self._esperando_plan.append(turn_id)

    def plan_publicado(self, plan_id: str):
        while self._esperando_plan:
            turno = self._turnos.get(self._esperando_plan.pop(0))
            if turno is not None and turno['plan'] is None:
                turno['plan'] = plan_id
                return

    # [lp:latencia]
    def habla_inicio(self, plan_id: str) -> Optional[dict]:
        """Si el plan que empezó a hablar es la respuesta de un intento, devuelve los
        campos del evento latencia."""
        ahora = self.clock()
        for turno in self._turnos.values():
            if turno['t_voz'] is None:
                turno['t_voz'] = ahora
        for turn_id, turno in list(self._turnos.items()):
            if turno['plan'] == plan_id:
                del self._turnos[turn_id]
                return {'turn_id': turn_id, 'plan_id': plan_id,
                        'ms_mute_a_voz': round((turno['t_voz'] - turno['t_mute']) * 1000),
                        'ms_mute_a_respuesta': round((ahora - turno['t_mute']) * 1000)}
        return None
    # [/lp]

    # [lp:muletilla]
    def muletillas_vencidas(self, umbral_s: float) -> list:
        """[(turn_id, ms desde el mute)] de los turnos que llevan `umbral_s` sin juicio y
        aún no tuvieron muletilla. Los marca: la muletilla se dice una vez por turno.
        Después del juicio no: la muletilla quedaría en cola detrás de la respuesta."""
        ahora = self.clock()
        out = []
        for turn_id, t in self._turnos.items():
            ms = (ahora - t['t_mute']) * 1000
            if not t['juzgado'] and not t['muletilla'] and ms >= umbral_s * 1000:
                t['muletilla'] = True
                out.append((turn_id, round(ms)))
        return out
    # [/lp]

    def olvidar(self, turn_id: str):
        self._turnos.pop(turn_id, None)
