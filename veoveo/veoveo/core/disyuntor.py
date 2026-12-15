"""Disyuntor (*circuit breaker*) para el LLM en la nube, sin ROS.

Sin red, cada llamada a Gemini espera el plazo completo (`juez.llm_timeout_s`) antes
de caer al respaldo determinista: con 3,5 s de plazo, cada intento de un estudiante
rompe por sí solo los 3 s del mute a la voz (RNF1). El disyuntor cuenta las fallas
de conexión seguidas; con `fallas` seguidas se abre y, mientras está abierto, las
llamadas fallan de inmediato y el llamador usa el respaldo sin esperar (las rondas
quedan `degradado: true`, como cualquier falla del LLM).

Abierto, prueba la conexión en segundo plano cada `reintentar_s` con una llamada
mínima (la del preflight), sin que ningún intento de la clase la espere. Si responde,
se cierra y el juego vuelve solo al LLM.

Qué cuenta como falla lo decide el llamador (`ClienteGemini`): un plazo vencido, un
error de conexión, un 5xx o un 429 sin respaldo. Una respuesta que llegó, aunque
venga bloqueada o mal formada, prueba que hay conexión y cuenta como éxito.
"""

import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional


@dataclass
class ConfigDisyuntor:
    """`modelos.disyuntor` de session.yaml."""
    fallas: int = 3                # fallas seguidas para abrir (0 = sin disyuntor)
    reintentar_s: float = 20.0     # abierto: cada cuánto se prueba la conexión

    @classmethod
    def desde_dict(cls, d: Optional[dict]) -> 'ConfigDisyuntor':
        d = d or {}
        base = cls()
        cfg = cls(fallas=int(d.get('fallas', base.fallas)),
                  reintentar_s=float(d.get('reintentar_s', base.reintentar_s)))
        if cfg.fallas < 0:
            raise ValueError('modelos.disyuntor.fallas debe ser >= 0')
        if cfg.reintentar_s <= 0:
            raise ValueError('modelos.disyuntor.reintentar_s debe ser > 0')
        return cfg


def _hilo(f: Callable[[], None]) -> None:
    threading.Thread(target=f, daemon=True, name='disyuntor-sonda').start()


# [lp:disyuntor]
class Disyuntor:
    """Cerrado: deja pasar todo. Abierto: no deja pasar nada y prueba en segundo plano.

    `sondear()` hace la llamada mínima y devuelve True si respondió; `lanzar` la corre
    fuera del hilo que pregunta (los tests la inyectan síncrona). `al_cambiar(abierto,
    detalle)` avisa cada apertura y cada cierre. Seguro entre hilos."""

    def __init__(self, cfg: ConfigDisyuntor, sondear: Callable[[], bool],
                 reloj: Callable[[], float] = time.monotonic,
                 lanzar: Callable[[Callable[[], None]], None] = _hilo,
                 al_cambiar: Optional[Callable[[bool, str], None]] = None):
        self.cfg = cfg
        self.sondear = sondear
        self.reloj = reloj
        self.lanzar = lanzar
        self.al_cambiar = al_cambiar or (lambda abierto, detalle: None)
        self._lock = threading.Lock()
        self._seguidas = 0
        self._abierto_desde: Optional[float] = None
        self._proxima_sonda = 0.0
        self._sondeando = False
        self.ultimo_error: Optional[str] = None

    @property
    def abierto(self) -> bool:
        return self._abierto_desde is not None

    def permitir(self) -> bool:
        """True si la llamada puede salir. Abierto, además lanza la sonda si toca."""
        with self._lock:
            if not self.abierto:
                return True
        self.revisar()
        return False

    def exito(self) -> None:
        with self._lock:
            self._seguidas = 0
            if not self.abierto:
                return
            self._cerrar_bajo_lock()
        self.al_cambiar(False, 'el LLM responde otra vez')

    def falla(self, detalle: str) -> None:
        if not self.cfg.fallas:
            return
        with self._lock:
            self._seguidas += 1
            self.ultimo_error = detalle
            if self.abierto or self._seguidas < self.cfg.fallas:
                return
            self._abierto_desde = self.reloj()
            self._proxima_sonda = self._abierto_desde + self.cfg.reintentar_s
            n = self._seguidas
        self.al_cambiar(True, f'{n} fallas seguidas ({detalle})')

    def revisar(self) -> None:
        """Abierto y vencido el intervalo: lanza una sonda (una a la vez). El nodo lo
        llama también desde su timer, para cerrarse aunque nadie use el LLM."""
        with self._lock:
            if (not self.abierto or self._sondeando
                    or self.reloj() < self._proxima_sonda):
                return
            self._sondeando = True
        self.lanzar(self._sonda)

    def _sonda(self) -> None:
        try:
            ok = bool(self.sondear())
        except Exception:  # noqa: BLE001 — una sonda rota es una sonda fallida
            ok = False
        with self._lock:
            self._sondeando = False
            if not ok:
                self._proxima_sonda = self.reloj() + self.cfg.reintentar_s
                return
        self.exito()

    def _cerrar_bajo_lock(self) -> None:
        self._abierto_desde = None
        self._seguidas = 0

    def como_dict(self) -> dict:
        """Para /veoveo/state: {abierto, desde_s, error}."""
        with self._lock:
            desde = (None if self._abierto_desde is None
                     else round(self.reloj() - self._abierto_desde, 1))
            return {'abierto': self.abierto, 'desde_s': desde, 'error': self.ultimo_error}
# [/lp]
