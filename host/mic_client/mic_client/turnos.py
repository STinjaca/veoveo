"""Turnos del mic_client, sin audio real ni ROS (docs/diseno.md § mic_client).

`GestorTurnos` recibe lo que llega de /veoveo/turn, los cambios del micrófono
(unmute y mute, de un detector) y los bloques de audio, y devuelve efectos: los
mensajes que hay que publicar y el audio que hay que transcribir. Cumple los
requisitos del game_manager (docs/lp/fase-4b.md § Requisitos para el mic_client):

1. Al empezar a grabar publica {turn_id, evento: "unmute"} en /veoveo/mic_event.
2. Al terminar publica {turn_id, evento: "mute"} antes de transcribir.
3. Publica /veoveo/asr con el turn_id del turno abierto.
4. Si llega {turn_id, cerrar: true}, descarta lo grabado de ese turno y no publica
   ni su mute ni su asr, aunque la transcripción ya esté en curso.

Un turn_id que se vuelve a abrir es un turno nuevo: al reiniciar el game_manager los
ids empiezan otra vez (`r1-t1`, …) y coinciden con turnos cerrados de la sesión
anterior. Por eso cada apertura lleva un número de serie propio, y lo que se descarta
es el trabajo de una apertura cerrada, no todo lo que lleve ese turn_id.
"""

from dataclasses import dataclass, field
from typing import Optional

MIC_EVENT = '/veoveo/mic_event'
ASR = '/veoveo/asr'


@dataclass
class Publicar:
    topic: str
    datos: dict


@dataclass
class Transcribir:
    """Audio de un intento, listo para Whisper. `bloques` son arrays int16 a 16 kHz."""
    turn_id: str
    seat: Optional[int]
    bloques: list
    t_unmute: float
    t_mute: float
    serie: int = 0                   # apertura del turno a la que pertenece


@dataclass
class _Turno:
    turn_id: str
    seat: Optional[int]
    serie: int = 0
    grabando: bool = False
    usado: bool = False              # ya se grabó su intento: no se graba otro
    t_unmute: Optional[float] = None
    bloques: list = field(default_factory=list)
    muestras: int = 0


class GestorTurnos:

    def __init__(self, max_s: float = 15.0, tasa: int = 16000):
        self.max_muestras = int(max_s * tasa)
        self.turno: Optional[_Turno] = None
        self.cerrados: set = set()     # turn_id cerrados y no reabiertos
        self._series_cerradas: set = set()   # aperturas cerradas: su transcripción se descarta
        self._serie = 0
        self.ignorados = 0             # unmutes fuera de turno (para el log)

    def _cerrar_actual(self):
        self.cerrados.add(self.turno.turn_id)
        self._series_cerradas.add(self.turno.serie)

    # [lp:mic-turno]
    def mensaje_turno(self, msg: dict) -> list:
        """Mensaje de /veoveo/turn: abre un turno o cierra el que indica."""
        turn_id = msg.get('turn_id')
        if not turn_id:
            return []
        if msg.get('cerrar'):
            self.cerrados.add(turn_id)
            if self.turno and self.turno.turn_id == turn_id:
                self._cerrar_actual()
                self.turno = None        # se descarta lo grabado, sin mute ni asr
            return []
        if self.turno and self.turno.turn_id != turn_id:
            self._cerrar_actual()        # un turno nuevo reemplaza al anterior
        self.cerrados.discard(turn_id)   # un turno que se abre es nuevo
        self._serie += 1
        self.turno = _Turno(turn_id, msg.get('seat'), self._serie)
        return []
    # [/lp]

    # [lp:mic-unmute-mute]
    def unmute(self, t: float) -> list:
        """El micrófono se activó. Solo se graba si hay un turno abierto sin intento."""
        tu = self.turno
        if not tu or tu.grabando or tu.usado:
            self.ignorados += 1
            return []
        tu.grabando, tu.t_unmute, tu.bloques, tu.muestras = True, t, [], 0
        return [Publicar(MIC_EVENT, {'turn_id': tu.turn_id, 'evento': 'unmute'})]

    def mute(self, t: float) -> list:
        """El micrófono se silenció: se publica el mute y se pide la transcripción."""
        tu = self.turno
        if not tu or not tu.grabando:
            return []
        tu.grabando, tu.usado = False, True
        audio, tu.bloques = tu.bloques, []
        return [Publicar(MIC_EVENT, {'turn_id': tu.turn_id, 'evento': 'mute'}),
                Transcribir(tu.turn_id, tu.seat, audio, tu.t_unmute, t, tu.serie)]

    def bloque(self, audio, t: float) -> list:
        """Un bloque de audio mientras se graba. Si el intento pasa de `max_s`, se
        cierra solo, como si hubieran silenciado el micrófono."""
        tu = self.turno
        if not tu or not tu.grabando:
            return []
        tu.bloques.append(audio)
        tu.muestras += len(audio)
        if tu.muestras >= self.max_muestras:
            return self.mute(t)
        return []
    # [/lp]

    # [lp:mic-asr]
    def descarte(self, trabajo: Transcribir) -> Optional[str]:
        """Motivo para no publicar la transcripción de `trabajo`, o None si vale."""
        if trabajo.serie in self._series_cerradas:
            return 'el turno se cerró'
        return None

    def transcripcion_lista(self, trabajo: Transcribir, texto: str, stt_ms: int) -> list:
        """Whisper terminó. Si el turno se cerró mientras tanto, no se publica nada."""
        if self.descarte(trabajo):
            return []
        return [Publicar(ASR, {'turn_id': trabajo.turn_id, 'seat': trabajo.seat,
                               'text': texto, 't_unmute': trabajo.t_unmute,
                               't_mute': trabajo.t_mute, 'stt_ms': stt_ms})]
    # [/lp]

    @property
    def grabando(self) -> bool:
        return bool(self.turno and self.turno.grabando)
