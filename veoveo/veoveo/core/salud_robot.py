"""Salud del robot vista desde el juego, sin ROS.

- `VozRobot`: cuenta los planes cuyo `say` falló (campos `says`, `say_fallidos` y
  `say_error` de `/veoveo/plan_done`). Avisa al operador cuando el robot deja de
  hablar y cuando vuelve, y pide pausar la sesión tras N planes seguidos sin voz.
  Lo usa la máquina de estados (`SessionFSM.resultado_voz`).
- `evaluar_interfaces` y `MonitorSalud`: el `behavior_renderer` revisa cada
  `salud.periodo_s` (renderer.yaml) que estén los servicios y los suscriptores de
  `/nao` que usa, y publica `/veoveo/robot {ok, faltan, detalle}` cuando cambia.
- `SondaNaoqi`: que las interfaces estén en el grafo de ROS no dice que NAOqi
  responda. Tras un corte de red, el nodo de SinfonIA sigue publicando `say`, pero su
  sesión con el robot está muerta ("Socket is not connected"). La sonda le pregunta
  el volumen a NAOqi (`get_volume`, una lectura sin efectos, en el mismo nodo y la
  misma sesión que `say`) y marca `NAOqi` en `faltan` si no responde a tiempo.
  `alerta_robot` arma el texto que el `game_manager` le muestra al operador.
- Que NAOqi responda tampoco dice que la cabeza obedezca: tras un corte, `naoqi_driver`
  sigue vivo pero no vuelve a registrar sus convertidores, así que deja de publicar
  `/nao/joint_states` y no atiende `/nao/joint_trajectory`. Si `joint_states` lleva
  más de `salud.joint_states_max_s` sin llegar, `evaluar_interfaces` lo marca en
  `faltan`; el guardián del bringup (`guardian_driver.py`) relanza el driver.
"""

from dataclasses import dataclass, field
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


# ------------------------------------------------- interfaces de /nao (bringup)

# Lo que el behavior_renderer sabe consultar: los servicios para los que tiene
# cliente y los tópicos que publica (nodes/behavior_renderer.py).
SERVICIOS_CONOCIDOS = ('say', 'go_to_posture', 'play_animation', 'toggle_breathing',
                       'point_at', 'set_open_close_hand')
TOPICOS_CONOCIDOS = ('set_leds', 'joint_trajectory')
NAOQI = 'NAOqi'                   # en `faltan` cuando la sonda falla
JOINT_STATES = 'joint_states'     # en `faltan` (con el ns) cuando el driver no publica


@dataclass
class ConfigSalud:
    """`salud` de renderer.yaml: qué se revisa y cada cuánto."""
    periodo_s: float = 5.0           # 0 = sin chequeo
    confirmar: int = 2               # revisiones malas seguidas antes de avisar
    servicios: list = field(default_factory=lambda: ['say', 'go_to_posture', 'point_at'])
    suscriptores: list = field(default_factory=lambda: list(TOPICOS_CONOCIDOS))
    sonda_naoqi: bool = True         # preguntarle a NAOqi por `get_volume` en cada revisión
    sonda_timeout_s: float = 3.0     # sin respuesta en este plazo: NAOqi no responde
    joint_states_max_s: float = 5.0  # joint_states más viejo que esto: el driver no publica (0 = sin chequeo)

    @classmethod
    def desde_dict(cls, d: Optional[dict]) -> 'ConfigSalud':
        d = d or {}
        base = cls()
        cfg = cls(periodo_s=float(d.get('periodo_s', base.periodo_s)),
                  confirmar=int(d.get('confirmar', base.confirmar)),
                  servicios=list(d.get('servicios', base.servicios) or []),
                  suscriptores=list(d.get('suscriptores', base.suscriptores) or []),
                  sonda_naoqi=bool(d.get('sonda_naoqi', base.sonda_naoqi)),
                  sonda_timeout_s=float(d.get('sonda_timeout_s', base.sonda_timeout_s)),
                  joint_states_max_s=float(d.get('joint_states_max_s',
                                                 base.joint_states_max_s)))
        cfg.validar()
        return cfg

    def validar(self) -> None:
        if self.periodo_s < 0:
            raise ValueError('salud.periodo_s debe ser >= 0')
        if self.confirmar < 1:
            raise ValueError('salud.confirmar debe ser >= 1')
        if self.sonda_timeout_s <= 0:
            raise ValueError('salud.sonda_timeout_s debe ser > 0')
        if self.joint_states_max_s < 0:
            raise ValueError('salud.joint_states_max_s debe ser >= 0')
        malos = [s for s in self.servicios if s not in SERVICIOS_CONOCIDOS]
        if malos:
            raise ValueError(f'salud.servicios: {malos} no son de {SERVICIOS_CONOCIDOS}')
        malos = [t for t in self.suscriptores if t not in TOPICOS_CONOCIDOS]
        if malos:
            raise ValueError(f'salud.suscriptores: {malos} no son de {TOPICOS_CONOCIDOS}')


# [lp:salud-robot]
def evaluar_interfaces(servicios: dict, suscriptores: dict, ns: str = '/nao',
                       naoqi: Optional[str] = None,
                       joint_states_hace_s: Optional[float] = None) -> dict:
    """{ok, faltan, detalle} a partir de lo que vio el nodo: `servicios` es
    {nombre: disponible}, `suscriptores` es {tópico: cuántos suscriptores}, `naoqi`
    el error de la sonda (None si respondió o no hay sonda) y `joint_states_hace_s`
    cuánto lleva `joint_states` sin llegar, solo si pasó del límite (None si está bien
    o no se revisa)."""
    ns = '/' + ns.strip('/') if ns.strip('/') else ''
    sin_servicio = [f'{ns}/{s}' for s, listo in servicios.items() if not listo]
    sin_suscriptor = [f'{ns}/{t}' for t, n in suscriptores.items() if not n]
    partes = []
    if sin_servicio:
        partes.append('servicio no disponible: ' + ', '.join(sin_servicio))
    if sin_suscriptor:
        partes.append('nadie escucha: ' + ', '.join(sin_suscriptor))
    faltan = sin_servicio + sin_suscriptor
    if naoqi:
        faltan.append(NAOQI)
        partes.append(f'NAOqi no responde ({naoqi})')
    if joint_states_hace_s is not None:
        faltan.append(f'{ns}/{JOINT_STATES}')
        partes.append(f'el driver no publica {ns}/{JOINT_STATES} hace '
                      f'{joint_states_hace_s:.0f} s: la cabeza no obedece')
    return {'ok': not faltan, 'faltan': faltan, 'detalle': '; '.join(partes)}


class MonitorSalud:
    """Decide cuándo publicar el estado del robot: solo cuando cambia. Una revisión
    mala se confirma `confirmar` veces seguidas antes de avisar (al arrancar, el
    descubrimiento de DDS tarda); la recuperación se avisa de inmediato."""

    def __init__(self, confirmar: int = 2):
        self.confirmar = max(1, int(confirmar))
        self.publicado: Optional[dict] = None
        self._malas = 0

    def revisar(self, estado: dict) -> Optional[dict]:
        """El estado a publicar si cambió; None si no hay nada que publicar."""
        if estado['ok']:
            self._malas = 0
        else:
            self._malas += 1
            if self._malas < self.confirmar:
                return None
        p = self.publicado
        if p is not None and p['ok'] == estado['ok'] and p['faltan'] == estado['faltan']:
            return None
        self.publicado = dict(estado)
        return self.publicado


RECONECTANDO = 'Reconectando: el juego queda en pausa y sigue solo cuando vuelva.'


def alerta_robot(antes: Optional[dict], nuevo: Optional[dict],
                 criticos: tuple = ()) -> Optional[str]:
    """Texto de la alerta al operador cuando cambia /veoveo/robot; None si no hace falta.
    Si lo que falta es de `criticos` (session.yaml › robot.pausar_si_falta), el juego se
    pausa y se reanuda solo: la alerta dice que está reconectando, no pide nada."""
    if not nuevo:
        return None
    if nuevo.get('ok') is False:
        if antes and antes.get('ok') is False and antes.get('faltan') == nuevo.get('faltan'):
            return None
        faltan = nuevo.get('faltan') or []
        remedio = (RECONECTANDO if faltan and any(f in criticos for f in faltan)
                   else REMEDIO)
        return f'Robot: {nuevo.get("detalle") or "faltan interfaces de /nao"}. {remedio}'
    if antes and antes.get('ok') is False:
        if NAOQI in (antes.get('faltan') or []):
            return 'Robot: NAOqi responde otra vez y volvieron todas las interfaces de /nao.'
        if any(f.endswith('/' + JOINT_STATES) for f in antes.get('faltan') or []):
            return 'Robot: el driver volvió a publicar y la cabeza obedece otra vez.'
        return 'Robot: volvieron todas las interfaces de /nao.'
    return None
# [/lp]

# [lp:sonda-naoqi]
class SondaNaoqi:
    """Una pregunta a NAOqi a la vez, con plazo. Sin ROS: el nodo lanza la llamada a
    `get_volume` cuando `lanzar` lo permite y le cuenta el resultado; el reloj se inyecta.

    `error` es None mientras NAOqi responda (o mientras no se sepa). `naoqi_speech`
    no avisa cuando la llamada a NAOqi falla: devuelve el volumen en 0. Un 0 se toma
    como falla: aunque fuera el volumen real, el robot no se oiría."""

    def __init__(self, timeout_s: float, clock):
        self.timeout_s = float(timeout_s)
        self.clock = clock
        self.error: Optional[str] = None
        self._desde: Optional[float] = None    # llamada en curso

    @property
    def en_curso(self) -> bool:
        return self._desde is not None

    def lanzar(self) -> bool:
        """True si toca lanzar otra llamada (no hay una en curso)."""
        if self.en_curso:
            return False
        self._desde = self.clock()
        return True

    def respuesta(self, volumen: Optional[int]) -> None:
        self._desde = None
        if volumen is None:
            self.error = 'get_volume sin respuesta'
        elif int(volumen) <= 0:
            self.error = 'get_volume devolvió 0: la llamada a NAOqi falló o el volumen está en 0'
        else:
            self.error = None

    def sin_servicio(self) -> None:
        """`get_volume` no está: lo reportan las interfaces (el nodo de voz se cayó),
        o el bringup no lo ofrece. La sonda no opina."""
        self._desde = None
        self.error = None

    def vencida(self) -> bool:
        """True si la llamada en curso pasó el plazo: la da por perdida y marca el error."""
        if self._desde is None or self.clock() - self._desde <= self.timeout_s:
            return False
        self._desde = None
        self.error = f'get_volume sin respuesta en {self.timeout_s:g} s'
        return True
# [/lp]


def joint_states_viejo(ultimo: Optional[float], ahora: float, max_s: float) -> Optional[float]:
    """Segundos sin `joint_states` si pasan de `max_s`; None si está fresco o `max_s` es 0.
    `ultimo` es la hora del último mensaje (o la del arranque, si aún no llega ninguno)."""
    if not max_s or ultimo is None:
        return None
    hace = ahora - ultimo
    return hace if hace > max_s else None
