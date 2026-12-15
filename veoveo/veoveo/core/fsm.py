"""Máquina de estados de la sesión del Veo veo (docs/diseno.md § Flujo de una ronda).

Python puro, sin ROS. El nodo `game_manager` le pasa entradas (métodos públicos)
y ejecuta los efectos que devuelve cada llamada:

- `Plan`: un plan para el `behavior_renderer`. Lo arma `plans.py` a partir de
  `tipo` y `datos`. La FSM espera su `plan_done` antes de avanzar.
- `Barrer`, `PedirPistas`: trabajo de visión (solo en Barrido y Elección, RNF2).
- `AbrirTurno`, `CerrarTurno`: turnos de escucha del `mic_client`.
- `Evento`: una línea del registro (el nodo agrega `ts`).
- `Alerta`: aviso para la consola del operador.

Turnos por puesto o por nombre (`core/participantes.py`): el operador elige el modo en
`start`. En modo nombres `seat` es el id del participante, y los nombres solo viajan en
`/veoveo/state`, en `AbrirTurno` (para el celular) y en el plan ya armado: ningún
`Evento` ni `Alerta` los lleva (`test_participantes_fsm.py`).

El tiempo entra por `clock` (segundos, monótono). Los relojes de la ronda solo
corren fuera de pausa: se miden en "tiempo activo" (`_active()`). Los
vencimientos se revisan en `tick()`, que el nodo llama a 10 Hz.
"""

import copy
import dataclasses
import random
import re
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from veoveo.core.catalog import Catalog
from veoveo.core.frases import (MARCA_NOMBRE, BancoFrases, Muletillas, banco_por_defecto,
                                guion_por_defecto)
from veoveo.core.guion import GuionInteligente
from veoveo.core.judge import ACIERTO, AMBIGUO, FALLO, RENDICION, Judge
from veoveo.core.participantes import (TURNOS, TURNOS_NOMBRES, TURNOS_PUESTOS, Participantes,
                                       ParticipantesError)
from veoveo.core.reacciones import FiltroPistas, FiltroReacciones, Reacciones
from veoveo.core.salud_robot import VozRobot
from veoveo.core.text import normalize

# Estados
INICIO = 'inicio'
BARRIDO = 'barrido'
ELECCION = 'eleccion'
CORO = 'coro'
PISTA = 'pista'
ESPERA_INTENTO = 'espera_intento'
JUICIO = 'juicio'
REVELAR = 'revelar'
RETIRO = 'retiro'
FIN_SESION = 'fin_sesion'

MODO_LLM = 'llm'          # el sistema del estudio
MODO_GUION = 'guion'      # solo desarrollo sin red ni Vertex; no es parte del estudio
MODOS = (MODO_LLM, MODO_GUION)
CURSO_RE = re.compile(r'[A-Za-z0-9_-]{1,16}')  # un código, nunca un nombre

ZONAS = ('izquierda', 'centro', 'derecha')
SECUENCIA_BARRIDO = ('izquierda', 'centro', 'derecha', 'centro')

# Motivos de revelar (diseño § Registro de datos)
M_ACIERTO = 'acierto'
M_FALLOS = '9_fallos'
M_RENDICION = 'rendicion'
M_TIEMPO = 'tiempo'

# Método del veredicto cuando nadie habla en `espera_unmute_s` (no está en el diseño).
METODO_TIMEOUT = 'timeout'
METODO_OPERADOR = 'operador'


# --- Efectos -----------------------------------------------------------------

@dataclass
class Plan:
    plan_id: str
    tipo: str            # coro | pista | turno | revelar | correccion | repetir
    datos: dict


@dataclass
class Barrer:
    secuencia: tuple = SECUENCIA_BARRIDO


@dataclass
class PedirPistas:
    """Modo llm: descripción del objeto y pista 1 al vision_node (en Elección)."""
    objeto: str
    zona: Optional[str]
    box_2d: Optional[list]


@dataclass
class Juzgar:
    """Juzgar un intento. El nodo lo hace fuera del callback y responde con juicio_listo."""
    turn_id: str
    texto: str
    objeto: str
    solo_local: bool = False      # puesto sin registro: nunca se llama al LLM


@dataclass
class GenerarPista2:
    """Modo llm: pista 2 con ClueLLM, al agotar los intentos de la pista 1."""
    token: int
    objeto: str
    rasgos: list
    pista1: str
    intentos_fallidos: list


@dataclass
class AbrirTurno:
    turn_id: str
    seat: int
    sin_registro: bool
    hints: list
    nombre: Optional[str] = None     # modo nombres: para el celular (/veoveo/turn), nunca al registro


@dataclass
class CerrarTurno:
    turn_id: str


@dataclass
class MedirTemperatura:
    """Al entrar a Retiro: el nodo lee la temperatura de las piernas y responde con
    temperatura_medida."""


@dataclass
class Evento:
    datos: dict


@dataclass
class Alerta:
    mensaje: str


# --- Configuración -----------------------------------------------------------

@dataclass
class FsmConfig:
    sesion: str = 'S0'
    n_puestos: int = 25
    sin_registro: list = field(default_factory=list)
    modo: str = MODO_LLM               # llm en el estudio; guion solo para desarrollo sin red
    curso: str = ''                    # código del curso, sin nombres
    rondas: int = 8                    # rondas que cuentan (session.yaml)
    practica: bool = True              # ronda de práctica antes, en el mismo modo
    intentos_por_pista: int = 3
    pistas: int = 3
    ronda_s: float = 210.0
    espera_unmute_s: float = 30.0
    pausa_coro_s: float = 2.0
    temperatura_alerta_c: float = 68.0  # alerta al operador desde aquí (piernas)
    muletilla_s: float = 2.0           # desde el mute sin juicio: el robot dice una muletilla
    pausa_tras_planes_sin_voz: int = 0  # N planes seguidos con say fallido: pausa (0 = nunca)
    # Reconexión con el robot (/veoveo/robot): qué falta pausa la sesión, cuánto tiempo
    # estable antes de reanudar sola y a los cuántos segundos se le pide ayuda al operador.
    robot_pausar_si_falta: list = field(
        default_factory=lambda: ['NAOqi', '/nao/say', '/nao/joint_states'])
    robot_reanudar_tras_s: float = 3.0
    robot_avisar_tras_s: float = 90.0
    objetos: list = field(default_factory=list)   # los que hay hoy (session.yaml); vacío = todos

    def __post_init__(self):
        if self.modo not in MODOS:
            raise ValueError(f'modo debe ser llm o guion, no {self.modo!r}')
        if self.curso and not CURSO_RE.fullmatch(self.curso):
            raise ValueError(f'curso debe ser un código corto (letras, números, - y _), '
                             f'no {self.curso!r}')
        if (not isinstance(self.rondas, int) or isinstance(self.rondas, bool)
                or self.rondas < 1):
            raise ValueError(f'rondas debe ser un entero >= 1, no {self.rondas!r}')

    @property
    def max_fallos(self) -> int:
        return self.intentos_por_pista * self.pistas

    # [lp:secuencia]
    def secuencia(self, hay_objeto_practica: bool = True) -> list:
        """[practica] por ronda: la práctica (True) y luego `rondas` rondas que cuentan.
        Todas se juegan en el modo de la sesión."""
        practica = [True] if self.practica and hay_objeto_practica else []
        return practica + [False] * self.rondas
    # [/lp]

    @classmethod
    def from_session(cls, session: dict) -> 'FsmConfig':
        lim = session.get('limites') or {}
        if 'condicion' in session:
            raise ValueError('session.yaml: `condicion` ya no existe; usa `modo: llm` '
                             '(o `modo: guion` solo para desarrollo sin red)')
        return cls(
            sesion=str(session.get('sesion', 'S0')),
            n_puestos=int(session.get('n_puestos', 25)),
            sin_registro=list(session.get('sin_registro') or []),
            modo=str(session.get('modo', MODO_LLM)),
            curso=str(session.get('curso') or ''),
            rondas=session.get('rondas', 8),
            intentos_por_pista=int(lim.get('intentos_por_pista', 3)),
            pistas=int(lim.get('pistas', 3)),
            ronda_s=float(lim.get('ronda_s', 210)),
            espera_unmute_s=float(lim.get('espera_unmute_s', 30)),
            pausa_coro_s=float(lim.get('pausa_coro_s', 2)),
            muletilla_s=float(lim.get('muletilla_s', 2)),
            temperatura_alerta_c=float((session.get('robot') or {}).get(
                'temperatura_alerta_c', 68)),
            objetos=list(session.get('objetos') or []),
            pausa_tras_planes_sin_voz=int((session.get('robot') or {}).get(
                'pausa_tras_planes_sin_voz', 0)),
            robot_pausar_si_falta=list((session.get('robot') or {}).get(
                'pausar_si_falta', ['NAOqi', '/nao/say']) or []),
            robot_reanudar_tras_s=float((session.get('robot') or {}).get('reanudar_tras_s', 3)),
            robot_avisar_tras_s=float((session.get('robot') or {}).get('avisar_tras_s', 60)),
        )


@dataclass
class Pista:
    k: int
    tipo: str            # color | forma | material | uso | letra
    texto: str           # lo que dice el robot
    fuente: str          # ficha | regla | llm
    texto_generado: Optional[str] = None   # lo que generó el LLM, aunque se haya filtrado
    descartados: list = field(default_factory=list)   # regla: ids dichos que descarta


@dataclass
class Ronda:
    """Todo lo que se reinicia en cada ronda. Se copia para poder corregir veredictos."""
    numero: int
    modo: str                            # llm | guion, el de la sesión
    practica: bool = False               # ronda de práctica (no cuenta)
    objeto: Optional[str] = None
    zona: Optional[str] = None
    box_2d: Optional[list] = None
    pistas: list = field(default_factory=list)
    k: int = 0                           # pista actual (1..3), 0 antes de la primera
    intentos_en_pista: int = 0
    fallos: int = 0
    intentos: int = 0
    inicio_pista1: Optional[float] = None   # tiempo activo
    acierto: Optional[bool] = None
    motivo: Optional[str] = None
    degradada: bool = False              # alguna parte corrió en modo degradado (RNF3)
    rasgos: list = field(default_factory=list)            # descripción del objeto (modo llm)
    pista2_llm: bool = False             # la pista 2 la genera ClueLLM
    pista2_respaldo: Optional['Pista'] = None   # regla del guion si se veta la del LLM
    intentos_fallidos: list = field(default_factory=list)  # textos de la ronda, sin puestos sin registro
    objetos_fallidos: list = field(default_factory=list)   # ids que nombraron sin acertar, ídem
    alertas: set = field(default_factory=set)   # tipos de degradación ya alertados


class SessionFSM:

    def __init__(self, catalog: Catalog, judge: Judge, config: FsmConfig,
                 clock: Callable[[], float] = time.monotonic,
                 rng: Optional[random.Random] = None,
                 zonas_objetos: Optional[dict] = None,
                 reacciones: Optional[Reacciones] = None,
                 muletillas: Optional[Muletillas] = None,
                 rng_participantes: Optional[random.Random] = None):
        self.catalog = catalog
        self.judge = judge
        self.cfg = config
        self.clock = clock
        self.rng = rng or random.Random()
        # {id: zona} de calibration.yaml: respaldo de la elección si la visión falla.
        self.zonas_objetos = dict(zonas_objetos or {})
        self.reacciones = reacciones or Reacciones(FiltroReacciones(catalog), banco_por_defecto(),
                                                   guion_por_defecto())
        self.filtro_pistas = FiltroPistas(catalog)
        self.muletillas = muletillas or Muletillas(['Déjame pensar un momento.'])
        self.guion = GuionInteligente(catalog)
        # Contadores que no vuelven a cero con una sesión nueva: un plan_done, un turno o
        # una pista 2 de la sesión anterior que llegue tarde nunca coincide con uno nuevo.
        self._pista2_token = 0
        self._plan_seq = 0
        self._turn_seq = 0
        # Varias sesiones en el mismo proceso (`nueva_sesion`): la primera usa el id de
        # session.yaml y las siguientes `<id>-2`, `<id>-3`... (un JSONL por sesión).
        self._sesion_base = config.sesion
        self.numero_sesion = 1
        self._rng_participantes = rng_participantes or random.Random()
        self.precarga: list = []            # lista local para la consola (solo en Inicio)
        # Conexión con el robot (de /veoveo/robot): es del robot, no de la sesión.
        self._robot_caido_desde: Optional[float] = None   # falta algo de pausar_si_falta
        self._robot_ok_desde: Optional[float] = None      # volvió: cuenta reanudar_tras_s
        self._robot_avisado = False                        # ya se le pidió ayuda al operador
        self._reiniciar_sesion()

    # [lp:reiniciar-sesion]
    def _reiniciar_sesion(self) -> None:
        """Todo lo que vive una sesión, en su valor de Inicio. Lo usan el constructor y
        `nueva_sesion`; lo que no está aquí (catálogo, juez, reacciones, generadores y
        contadores) se conserva entre sesiones."""
        self._esperando_pista2: Optional[int] = None   # token de la pista 2 pendiente
        self._juicio_pendiente: Optional[tuple] = None  # (turn_id, texto, sin_registro)
        self._reaccion_pista2: Optional[str] = None

        self.estado = INICIO
        self.ronda: Optional[Ronda] = None
        self._rondas: list = []
        self.usados: set = set()
        self.sin_registro = set(self.cfg.sin_registro)
        self._seat_idx = 0                  # índice en la lista de rotación
        self.seat: Optional[int] = None     # puesto (o id del participante) del turno actual
        # Modo de turnos, elegido en `start`. En modo nombres, la lista y su rotación (con
        # su propio generador: el orden no cambia la elección de objetos).
        self.turnos = TURNOS_PUESTOS
        self.participantes = Participantes(self._rng_participantes)

        self._plan_esperado: Optional[str] = None   # el único plan_done que avanza el estado
        self._ultimo_plan: Optional[Plan] = None    # para `repeat`
        self.turn_id: Optional[str] = None
        self._escuchando = False            # el turno está abierto en el mic
        self._unmute = False
        self._deadline_unmute: Optional[float] = None
        self._tiempo_vencido = False

        self._pausado_desde: Optional[float] = None
        self._pausado_total = 0.0
        self._buffer: list = []             # efectos retenidos durante la pausa
        # La pausa la puso el sistema ('robot' o 'sin_voz'), no el operador: se reanuda
        # sola cuando el robot vuelve. Con ella, la frase a repetir al volver.
        self._pausa_sistema: Optional[str] = None
        self._plan_a_repetir: Optional[tuple] = None      # (ronda, Plan)

        self._ultimo_juicio: Optional[dict] = None  # para corregir veredicto o transcripción
        self.voz = VozRobot(self.cfg.pausa_tras_planes_sin_voz)
    # [/lp]

    # ------------------------------------------------------------------ util

    # [lp:tiempo-activo]
    def _active(self) -> float:
        now = self.clock()
        pausa = self._pausado_total
        if self._pausado_desde is not None:
            pausa += now - self._pausado_desde
        return now - pausa
    # [/lp]

    @property
    def pausado(self) -> bool:
        return self._pausado_desde is not None

    def evento(self, tipo: str, **campos) -> Evento:
        """Evento con los campos comunes del estado actual (para el nodo)."""
        return self._evento(tipo, **campos)

    def _evento(self, tipo: str, **campos) -> Evento:
        r = self.ronda
        datos = {
            'sesion': self.cfg.sesion,
            'curso': self.cfg.curso,
            'ronda': r.numero if r else None,
            'modo': self.cfg.modo,
            'estado': self.estado,
            'tipo': tipo,
        }
        if r and r.practica:
            datos['practica'] = True
        datos.update(campos)
        return Evento(datos)

    # [lp:reaccion]
    def _reaccion(self, momento: str, texto_llm: Optional[str] = None,
                  degradado: bool = False, intento: Optional[str] = None,
                  sin_registro: bool = False, tono: bool = False, **fmt) -> tuple:
        """(efectos, texto): elige la frase y registra el evento. G: plantilla del guion
        inteligente para un fallo que comparte algo con el elegido, o la frase fija.
        L: la del LLM filtrada, o el banco. `intento`: id del objeto nombrado. La
        plantilla repite lo que dijo el estudiante: en un puesto sin registro se dice,
        pero el evento se guarda sin texto."""
        if self.cfg.modo == MODO_GUION and momento == FALLO:
            texto, atributo = self.guion.reaccion_fallo(intento, self.ronda.objeto)
            if texto:
                return [self._evento('reaccion', degradado=degradado,
                                     texto=None if sin_registro else texto,
                                     fuente='regla', filtrada=False, momento=momento,
                                     atributo=atributo, sin_registro=sin_registro)], texto
        datos = self.reacciones.para(momento, texto_llm, modo=self.cfg.modo, tono=tono, **fmt)
        return [self._evento('reaccion', degradado=degradado, **datos)], datos['texto']
    # [/lp]

    # [lp:degradar]
    def _degradar(self, tipo: str, mensaje: str) -> list:
        """Marca la ronda como degradada y alerta al operador una vez por tipo y ronda."""
        r = self.ronda
        r.degradada = True
        if tipo in r.alertas:
            return []
        r.alertas.add(tipo)
        return [Alerta(mensaje)]
    # [/lp]

    def _plan(self, tipo_plan: str, /, avanza: bool = True, **datos) -> Plan:
        self._plan_seq += 1
        num = self.ronda.numero if self.ronda else 0
        plan = Plan(f'r{num}-p{self._plan_seq}', tipo_plan, datos)
        if avanza:
            self._plan_esperado = plan.plan_id
        if tipo_plan in ('pista', 'turno', 'coro'):
            self._ultimo_plan = plan
        return plan

    # [lp:pausa-salida]
    def _salida(self, efectos: list) -> list:
        """En pausa retiene todo menos los eventos y las alertas."""
        if not self.pausado:
            return efectos
        # Eventos, alertas y trabajo de fondo (juicio, pista 2) salen ya; los planes,
        # los turnos y la visión esperan a reanudar.
        pasan = (Evento, Alerta, Juzgar, GenerarPista2)
        inmediatos = [e for e in efectos if isinstance(e, pasan)]
        self._buffer.extend(e for e in efectos if not isinstance(e, pasan))
        return inmediatos
    # [/lp]

    @property
    def por_nombres(self) -> bool:
        return self.turnos == TURNOS_NOMBRES

    # [lp:turnos-nombres]
    def _siguiente_seat(self) -> int:
        """Puestos: en orden, sin cortar entre rondas. Nombres: al azar entre quienes no
        participaron en la vuelta (core/participantes.py); si nadie está presente, que
        la edición no permite, se queda el mismo."""
        if self.por_nombres:
            pid = self.participantes.siguiente()
            return self.seat if pid is None else pid
        seat = self._seat_idx % self.cfg.n_puestos + 1
        self._seat_idx += 1
        return seat

    def _es_sin_registro(self, seat) -> bool:
        """Misma semántica en los dos modos: nunca al LLM, sin texto en el registro."""
        if self.por_nombres:
            p = self.participantes.get(seat)
            return bool(p and p.sin_registro)
        return seat in self.sin_registro
    # [/lp]

    def _tiempo_restante(self) -> Optional[float]:
        r = self.ronda
        if not r or r.inicio_pista1 is None:
            return None
        return max(0.0, self.cfg.ronda_s - (self._active() - r.inicio_pista1))

    def snapshot(self) -> dict:
        """Estado para `/veoveo/state`. `objeto` solo debe verlo el operador."""
        r = self.ronda
        restante = self._tiempo_restante()
        return {
            'sesion': self.cfg.sesion,
            'estado': self.estado,
            'pausado': self.pausado,
            'ronda': r.numero if r else None,
            'curso': self.cfg.curso,
            'modo': self.cfg.modo,
            'practica': bool(r and r.practica),
            'k': r.k if r else 0,
            'intentos_en_pista': r.intentos_en_pista if r else 0,
            'fallos': r.fallos if r else 0,
            'seat': self.seat,
            'turn_id': self.turn_id,
            'objeto': r.objeto if r else None,
            'tiempo_restante_s': None if restante is None else round(restante, 1),
            'n_puestos': self.cfg.n_puestos,
            'sin_registro': (self.participantes.sin_registro() if self.por_nombres
                             else sorted(self.sin_registro)),
            'pistas': self._pistas_snapshot(),
            'ultimo_juicio': self._juicio_snapshot(),
            'voz': self.voz.como_dict(),
            **self._reconexion_snapshot(),
            **self._participantes_snapshot(),
        }

    # [lp:snapshot-participantes]
    def _participantes_snapshot(self) -> dict:
        """Modo de turnos y, en modo nombres, la lista con quién ya participó en la vuelta.
        /veoveo/state no lo guarda el event_logger: los nombres se quedan en memoria."""
        d = {'turnos': self.turnos, 'nombre': None, 'vuelta': None, 'participantes': []}
        if self.por_nombres:
            d.update(nombre=self.participantes.nombre(self.seat),
                     vuelta=self.participantes.vuelta,
                     participantes=self.participantes.snapshot(actual=self.seat))
        elif self.estado == INICIO and self.precarga:
            d['precarga'] = self.precarga
        return d
    # [/lp]

    # [lp:snapshot-consola]
    def _pistas_snapshot(self) -> list:
        """Pistas ya preparadas de la ronda, para que el operador las revise y las vete.
        La pista 2 por preparar (sin texto) no aparece."""
        r = self.ronda
        if not r:
            return []
        return [{'k': p.k, 'tipo': p.tipo, 'texto': p.texto, 'fuente': p.fuente,
                 'dicha': p.k <= r.k} for p in r.pistas if p.texto]

    def _juicio_snapshot(self) -> Optional[dict]:
        """El último veredicto, el único que el operador puede corregir. Sin el texto
        si el puesto es sin registro."""
        j = self._ultimo_juicio
        if not j:
            return None
        return {'turn_id': j['turn_id'], 'seat': j['seat'], 'resultado': j['resultado'],
                'metodo': j['metodo'], 'revision': j['revision'],
                'texto': None if j['sin_registro'] else j['texto'],
                'nombre': self.participantes.nombre(j['seat']) if self.por_nombres else None}
    # [/lp]

    # -------------------------------------------------------------- sesión

    def _plan_rondas(self) -> list:
        practica = self.catalog.practica
        return self.cfg.secuencia(practica is not None and self._hoy(practica.id))

    # [lp:objetos-hoy-eleccion]
    def _hoy(self, obj_id: str) -> bool:
        """El objeto está hoy en el salón (`objetos` de session.yaml; vacío = todos)."""
        return not self.cfg.objetos or obj_id in self.cfg.objetos
    # [/lp]

    def start(self, turnos: str = TURNOS_PUESTOS, participantes: Optional[list] = None) -> list:
        """Inicia la sesión. `turnos`: puestos (por defecto) o nombres, con la lista
        [{nombre, pronunciacion?, sin_registro?}]. Si la lista no sirve, no inicia y
        alerta al operador con el motivo (sin nombres)."""
        if self.estado == FIN_SESION:
            return [Alerta('La sesión ya terminó: usa Nueva sesión para preparar otra.')]
        if self.estado != INICIO:
            return []
        try:
            efectos = self._elegir_turnos(turnos, participantes)
        except ParticipantesError as e:
            return [Alerta(f'No se inició la sesión: {e}.')]
        self._rondas = self._plan_rondas()
        # El robot se pone de pie al iniciar la sesión (se sentó al terminar la anterior).
        efectos = (efectos + [self._plan('postura', avanza=False, nombre='Stand')]
                   + self._nueva_ronda())
        if self._robot_caido_desde is not None:
            # El robot ya estaba caído: la sesión arranca en pausa y sigue sola cuando vuelva.
            efectos = self._pausar_sistema('robot') + efectos
        return self._salida(efectos)

    # [lp:start-turnos]
    def _elegir_turnos(self, turnos, participantes) -> list:
        if turnos not in TURNOS:
            raise ParticipantesError(f'turnos debe ser {" o ".join(TURNOS)}')
        if turnos == TURNOS_PUESTOS:
            if participantes:
                raise ParticipantesError('la lista de participantes es solo para el modo nombres')
            return []
        lista = Participantes(self.participantes.rng)
        ids = lista.cargar(participantes)          # valida todo antes de cambiar nada
        self.participantes, self.turnos, self.precarga = lista, TURNOS_NOMBRES, []
        return [self._evento('participantes', accion='inicio', turnos=TURNOS_NOMBRES, ids=ids,
                             sin_registro=lista.sin_registro())]
    # [/lp]

    def _nueva_ronda(self) -> list:
        idx = 0 if self.ronda is None else self._ronda_idx + 1
        if idx >= len(self._rondas):
            self.estado = FIN_SESION
            return [self._evento('fin_sesion'), self._plan_sentarse()]
        self._ronda_idx = idx
        practica = self._rondas[idx]
        numero = idx if self._rondas[0] else idx + 1   # práctica = ronda 0
        self.ronda = Ronda(numero=numero, modo=self.cfg.modo, practica=practica)
        self._tiempo_vencido = False
        self._ultimo_juicio = None
        self._esperando_pista2 = None
        self._juicio_pendiente = None
        self.seat = None
        self.estado = BARRIDO
        return [Barrer()]

    # -------------------------------------------------- barrido y elección

    def barrido_listo(self, resultados: dict, ms_vision: Optional[dict] = None,
                      fallidas: Optional[dict] = None, info_vision: Optional[dict] = None) -> list:
        """`resultados`: {zona: [Detection]}. `fallidas`: {zona: error} de las zonas
        donde la visión falló. `info_vision`: {modelo, version_prompt} de la detección,
        para el registro. Une las zonas y elige el objeto."""
        if self.estado != BARRIDO:
            return []
        ms_vision = ms_vision or {}
        fallidas = dict(fallidas or {})
        efectos = []
        visibles = {}   # id -> (zona, box)
        for zona in ZONAS:
            dets = resultados.get(zona) or []
            vistos = [d.id for d in dets if d.visible]
            efectos.append(self._evento('barrido_zona', zona=zona, detectados=vistos,
                                        ms_vision=ms_vision.get(zona),
                                        degradado=zona in fallidas, error=fallidas.get(zona),
                                        **(info_vision or {})))
            for d in dets:
                if d.visible and d.id not in visibles:
                    visibles[d.id] = (zona, d.box_2d)
        if fallidas:
            efectos += self._degradar('vision', 'La visión falló en ' + ', '.join(sorted(fallidas))
                                      + ': el objeto se elige con la calibración y las pistas'
                                      ' salen del catálogo.')
        self.estado = ELECCION
        efectos += self._elegir(visibles, set(fallidas))
        return self._salida(efectos)

    # [lp:eleccion]
    def _elegir(self, visibles: dict, zonas_fallidas: set = frozenset()) -> list:
        r = self.ronda
        efectos = []
        # Si la visión falló en una zona, se suponen presentes los objetos que la
        # calibración ubica ahí (diseño: RNF3).
        # Solo cuentan los objetos que hay hoy en el salón: los demás no se eligen ni
        # aunque la visión crea verlos, ni por calibración, ni como reserva.
        por_calibracion = {o.id for o in self.catalog.juego
                           if self.zonas_objetos.get(o.id) in zonas_fallidas and self._hoy(o.id)}
        reserva = self.catalog.reserva
        if r.practica:
            obj, metodo = self.catalog.practica, 'practica'
        else:
            candidatos = sorted(o.id for o in self.catalog.juego
                                if (o.id in visibles or o.id in por_calibracion)
                                and o.id not in self.usados and self._hoy(o.id))
            if candidatos:
                obj = self.catalog.get(self.rng.choice(candidatos))
                metodo = 'vision' if obj.id in visibles else 'calibracion'
            elif reserva is not None and self._hoy(reserva.id):
                obj, metodo = reserva, 'reserva'
                efectos.append(Alerta('No se vio ningún objeto disponible: se usa el de reserva.'))
            else:
                # La reserva no está hoy: uno de los de hoy sin verlo, primero los no usados.
                hoy = [o.id for o in self.catalog.juego if self._hoy(o.id)]
                libres = [i for i in hoy if i not in self.usados] or hoy
                obj, metodo = self.catalog.get(self.rng.choice(sorted(libres))), 'sin_vision'
                efectos.append(Alerta('No se vio ningún objeto de hoy y la reserva no está en '
                                      f'el salón: se elige {obj.nombre} sin verlo.'))
        r.objeto = obj.id
        r.zona, r.box_2d = visibles.get(obj.id, (self.zonas_objetos.get(obj.id), None))
        efectos.append(self._evento('eleccion', objeto=obj.id, zona=r.zona,
                                    visibles=sorted(visibles), metodo=metodo,
                                    degradado=bool(zonas_fallidas)))
        if r.modo == MODO_LLM:
            if metodo == 'calibracion':
                # Sin frame de la zona no hay pistas de visión: se usa la ficha.
                return efectos + self._preparar_pistas(None, degradado=True)
            efectos.append(PedirPistas(obj.id, r.zona, r.box_2d))
            return efectos
        return efectos + self._preparar_pistas(None)
    # [/lp]

    def pistas_listas(self, clues: Optional[dict], error: Optional[str] = None,
                      ms: Optional[float] = None) -> list:
        """Modo llm: descripción {rasgos, pista} del vision_node. `None` si la visión
        falló: las pistas salen de la ficha y quedan degradadas."""
        if self.estado != ELECCION or self.ronda.modo != MODO_LLM:
            return []
        if clues is None:
            efectos = self._degradar('vision', 'La visión no describió el objeto'
                                     + (f' ({error})' if error else '')
                                     + ': las pistas salen de la ficha.')
            return self._salida(efectos + self._preparar_pistas(None, degradado=True, ms=ms))
        return self._salida(self._preparar_pistas(clues, ms=ms))

    def _evento_pista(self, p: 'Pista', filtrada: bool, ms=None, degradado=False,
                      intentos_previos=None, **extra) -> Evento:
        return self._evento('pista_generada', k=p.k, fuente=p.fuente,
                            texto=p.texto_generado or p.texto,
                            intentos_previos=list(intentos_previos or []), filtrada=filtrada,
                            ms=ms, degradado=degradado, **extra)

    # [lp:preparar-pistas]
    def _preparar_pistas(self, clues: Optional[dict], degradado: bool = False,
                         ms: Optional[float] = None) -> list:
        """Pistas 1 y 3 de la ficha; en L, la pista 1 sale de la descripción (filtrada).
        La pista 2 se arma al llegar a ella, con lo que la clase ya dijo: en G por la regla
        del guion inteligente y en L con ClueLLM (sin descripción, por la regla)."""
        r = self.ronda
        obj = self.catalog.get(r.objeto)
        p1 = Pista(1, 'color', obj.color, 'ficha')
        p2 = Pista(2, '', '', 'regla')              # pendiente: se arma al llegar a ella
        p3 = Pista(3, 'letra', obj.letra, 'ficha')
        r.pistas = [p1, p2, p3]
        efectos = []
        filtrada = False
        if clues is not None:
            r.rasgos = list(clues.get('rasgos') or [])[:5]
            generado = (clues.get('pista') or '').strip()
            p1.texto_generado = generado or None
            ok, _ = self.filtro_pistas.revisar(generado) if generado else (False, None)
            if ok:
                p1.texto, p1.fuente = generado, 'llm'
            else:
                filtrada = bool(generado)
            r.pista2_llm = True
        efectos.append(self._evento_pista(p1, filtrada, ms=ms if clues is not None else None,
                                          degradado=degradado,
                                          **self._info_vision(clues)))
        efectos.append(self._evento_pista(p3, False))
        self.estado = CORO
        ev, intro = self._reaccion('coro')
        efectos += ev
        efectos.append(self._plan('coro', pausa_s=self.cfg.pausa_coro_s, intro=intro))
        return efectos
    # [/lp]

    def _info_vision(self, clues) -> dict:
        if clues is None:
            return {}
        return {k: clues[k] for k in ('modelo', 'version_prompt') if k in clues}

    # -------------------------------------------------------- planes

    # [lp:resultado-voz]
    def resultado_voz(self, says: int, fallidos: int, error: Optional[str] = None) -> list:
        """Lo que dijo el renderer sobre los `say` de un plan, cualquiera que sea (el
        nodo lo llama con cada plan_done, antes de `plan_done`). Alerta cuando el robot
        deja de hablar y cuando vuelve; con `pausa_tras_planes_sin_voz`, pausa la
        sesión, y lo que el plan_done desencadene queda retenido hasta reanudar."""
        alertas, pausar = self.voz.plan(says, fallidos, error)
        efectos = [Alerta(m) for m in alertas]
        if pausar and not self.pausado and self.estado not in (INICIO, FIN_SESION):
            efectos += self._pausar_sistema('sin_voz')
        return efectos
    # [/lp]

    # [lp:reconexion]
    def robot_salud(self, estado: dict) -> list:
        """/veoveo/robot del renderer. Si falta algo de `robot_pausar_si_falta` (NAOqi no
        responde, no hay voz o el driver no publica), la sesión se pausa sola; cuando vuelve,
        `tick` la reanuda después de `robot_reanudar_tras_s` estable. Lo demás (LEDs,
        gestos) solo alerta."""
        criticos = [f for f in (estado.get('faltan') or [])
                    if f in self.cfg.robot_pausar_si_falta]
        if not criticos:
            if self._robot_caido_desde is not None:
                self._robot_caido_desde = None
                self._robot_ok_desde = self.clock()
            return []
        self._robot_ok_desde = None
        if self._robot_caido_desde is None:
            self._robot_caido_desde = self.clock()
            self._robot_avisado = False
        if self.estado in (INICIO, FIN_SESION):
            return []
        if self.pausado:
            if self._pausa_sistema:          # sin_voz: ahora se sabe que es la conexión
                self._pausa_sistema = 'robot'
            return []
        return self._pausar_sistema('robot')

    def _pausar_sistema(self, motivo: str) -> list:
        self._pausar()
        self._pausa_sistema = motivo
        r, p = self.ronda, self._ultimo_plan
        self._plan_a_repetir = (r.numero, p) if r and p else None
        return [self._evento('control', cmd='pause', quien='sistema', motivo=motivo)]

    def _tick_robot(self) -> list:
        """Reanuda sola la sesión cuando el robot volvió y sigue bien; si no vuelve,
        pide ayuda al operador una vez."""
        ahora = self.clock()
        efectos = []
        caido = self._robot_caido_desde
        if (caido is not None and not self._robot_avisado and self.estado != FIN_SESION
                and ahora - caido >= self.cfg.robot_avisar_tras_s):
            self._robot_avisado = True
            efectos.append(Alerta(
                f'El robot no responde hace {int(ahora - caido)} s. Revisa su conexión a la '
                'red (cable o wifi) y, si sigue igual, relanza make bringup.'))
        ok = self._robot_ok_desde
        if (ok is not None and ahora - ok >= self.cfg.robot_reanudar_tras_s):
            self._robot_ok_desde = None
            if self._pausa_sistema == 'robot' and self.pausado:
                efectos += [self._evento('control', cmd='resume', quien='sistema',
                                         motivo='robot_volvio')]
                efectos += self._reanudar_regreso()
        return efectos

    def _reanudar_regreso(self) -> list:
        """Reanuda tras una pausa del sistema: el robot avisa que volvió y repite la
        frase que se perdió (la pista o el turno de la ronda en curso), y después sale lo
        que quedó retenido."""
        repetir = self._plan_a_repetir
        buffer = self._reanudar()
        r = self.ronda
        if (not repetir or r is None or repetir[0] != r.numero
                or self.estado not in (CORO, PISTA, ESPERA_INTENTO, JUICIO)):
            return buffer
        p = repetir[1]
        ev, texto = self._reaccion('regreso')
        return ev + [self._plan('repetir', avanza=False, tipo_original=p.tipo,
                                regreso=texto, **p.datos)] + buffer

    def _reconexion_snapshot(self) -> dict:
        caido = self._robot_caido_desde
        return {'pausa_sistema': self._pausa_sistema if self.pausado else None,
                'robot_caido_s': None if caido is None else round(self.clock() - caido, 1),
                'robot_revisar': self._robot_avisado and caido is not None}
    # [/lp]

    # [lp:plan-done]
    def plan_done(self, plan_id: str, ok: bool = True) -> list:
        if plan_id != self._plan_esperado:
            return []           # repetición, corrección o plan viejo: no avanza
        self._plan_esperado = None
        r = self.ronda
        if self.estado == CORO:
            efectos = self._decir_pista(1)
        elif self.estado == PISTA:
            efectos = [self._evento('pista_dicha', k=r.k, texto=r.pistas[r.k - 1].texto)]
            efectos += self._pasar_a_turno() if not self._tiempo_vencido else self._revelar(M_TIEMPO)
        elif self.estado == ESPERA_INTENTO and not self._escuchando:
            efectos = self._revelar(M_TIEMPO) if self._tiempo_vencido else self._abrir_turno()
        elif self.estado == REVELAR:
            self.usados.add(r.objeto)
            self.estado = RETIRO
            efectos = [MedirTemperatura()]
        else:
            efectos = []
        return self._salida(efectos)
    # [/lp]

    def _decir_pista(self, k: int, tras_fallo: bool = False, reaccion: Optional[str] = None) -> list:
        r = self.ronda
        r.k = k
        r.intentos_en_pista = 0
        if k == 1:
            r.inicio_pista1 = self._active()
        self.estado = PISTA
        p = r.pistas[k - 1]
        return [self._plan('pista', k=k, tipo=p.tipo, texto=p.texto, fuente=p.fuente,
                           objeto=r.objeto, tras_fallo=tras_fallo, reaccion=reaccion)]

    def _pasar_a_turno(self, tras_fallo: bool = False, reaccion: Optional[str] = None,
                       ambiguo: bool = False) -> list:
        self.estado = ESPERA_INTENTO
        self._escuchando = False
        if not ambiguo:
            self.seat = self._siguiente_seat()
        if self.por_nombres:
            # El marcador {nombre} queda en el evento; plans.py lo reemplaza en memoria.
            efectos, anuncio = self._reaccion('anuncio_nombre', nombre=MARCA_NOMBRE)
            extra = {'participante': self.seat}
        else:
            efectos, anuncio = self._reaccion('anuncio', seat=self.seat)
            extra = {}
        return efectos + [self._plan('turno', seat=self.seat, tras_fallo=tras_fallo,
                                     ambiguo=ambiguo, anuncio=anuncio, reaccion=reaccion,
                                     **extra)]

    def _abrir_turno(self) -> list:
        self._turn_seq += 1
        self.turn_id = f'r{self.ronda.numero}-t{self._turn_seq}'
        self._escuchando = True
        self._unmute = False
        self._deadline_unmute = self._active() + self.cfg.espera_unmute_s
        sin_reg = self._es_sin_registro(self.seat)
        hints = [t for terms in self.catalog.terms().values() for t in terms]
        extra = {'vuelta': self.participantes.vuelta} if self.por_nombres else {}
        nombre = self.participantes.nombre(self.seat) if self.por_nombres else None
        return [AbrirTurno(self.turn_id, self.seat, sin_reg, hints, nombre),
                self._evento('turno', seat=self.seat, turn_id=self.turn_id, sin_registro=sin_reg,
                             turnos=self.turnos, **extra)]

    def _cerrar_turno(self) -> list:
        efectos = [CerrarTurno(self.turn_id)] if self._escuchando and self.turn_id else []
        self._escuchando = False
        self._deadline_unmute = None
        return efectos

    # -------------------------------------------------------- intentos

    # [lp:mic-unmute]
    def unmute(self, turn_id: str) -> list:
        """Empezó un intento: se cancela la espera de 30 s y el robot se pone a escuchar."""
        if self.estado == ESPERA_INTENTO and self._escuchando and turn_id == self.turn_id:
            self._unmute = True
            self._deadline_unmute = None
            return self._salida([self._plan('escuchando', avanza=False)])
        return []
    # [/lp]

    # [lp:muletilla-fsm]
    def muletilla(self, turn_id: str, ms: int) -> list:
        """El juez tarda: el robot dice una muletilla corta, sin tocar los LEDs de
        pensando (el plan solo tiene `say`). Solo para el turno actual, sin pausa."""
        if (self.pausado or turn_id != self.turn_id
                or self.estado not in (ESPERA_INTENTO, JUICIO)):
            return []
        texto, indice = self.muletillas.elegir()
        return self._salida([
            self._evento('muletilla', turn_id=turn_id, ms=ms, texto=texto, indice=indice,
                         semilla=self.muletillas.semilla),
            self._plan('muletilla', avanza=False, texto=texto)])
    # [/lp]

    # [lp:mic-mute]
    def mute(self, turn_id: str) -> list:
        """Terminó el intento (antes de transcribir): el robot "piensa" mientras llegan
        la transcripción y el juez."""
        if self.estado == ESPERA_INTENTO and self._escuchando and turn_id == self.turn_id:
            efectos, frase = self._reaccion('pensando')
            return self._salida(efectos + [self._plan('pensando', avanza=False, frase=frase)])
        return []
    # [/lp]

    # [lp:asr]
    def asr_recibida(self, turn_id: str, text: str, **extra) -> list:
        """Llegó la transcripción de un intento (`extra`: t_unmute, t_mute, stt_ms).
        Registra el intento, pasa a Juicio y pide `Juzgar`: el nodo llama al juez fuera
        de la máquina de estados y devuelve el resultado con `juicio_listo`."""
        if self.estado != ESPERA_INTENTO or not self._escuchando or turn_id != self.turn_id:
            return []
        self._escuchando = False
        self._deadline_unmute = None
        sin_reg = self._es_sin_registro(self.seat)
        campos = {k: extra.get(k) for k in ('t_unmute', 't_mute', 'stt_ms')}
        efectos = [self._evento('intento', seat=self.seat, turn_id=turn_id,
                                texto=None if sin_reg else text, sin_registro=sin_reg, **campos)]
        self.estado = JUICIO
        self._juicio_pendiente = (turn_id, text, sin_reg)
        return self._salida(efectos + [Juzgar(turn_id, text, self.ronda.objeto, sin_reg)])

    def juicio_listo(self, turn_id: str, juicio) -> list:
        """Resultado del juez para el intento pendiente. Si la ronda ya cambió (salto,
        fin de sesión), se ignora."""
        pendiente = self._juicio_pendiente
        if self.estado != JUICIO or not pendiente or pendiente[0] != turn_id:
            return []
        self._juicio_pendiente = None
        _, text, sin_reg = pendiente
        v = juicio.veredicto
        efectos = self._eventos_juicio(juicio, sin_reg)
        if v.degradado:
            efectos += self._degradar('llm', 'El juez LLM no respondió (' + (v.error or '')
                                      + '): decidió el juez determinista; veredicto para revisión.')
        self._ultimo_juicio = {'turn_id': turn_id, 'texto': text, 'resultado': v.resultado,
                               'metodo': v.metodo, 'revision': v.revision,
                               'seat': self.seat, 'sin_registro': sin_reg,
                               'ronda': copy.deepcopy(self.ronda), 'seat_idx': self._seat_idx,
                               'rotacion': self.participantes.rotacion()}
        if v.resultado == FALLO and not sin_reg:
            self.ronda.intentos_fallidos.append(text)
            if v.objeto:
                self.ronda.objetos_fallidos.append(v.objeto)
        reaccion = None
        if v.resultado != RENDICION:
            ev, reaccion = self._reaccion(v.resultado, juicio.reaccion_llm, degradado=v.degradado,
                                          intento=v.objeto if v.resultado == FALLO else None,
                                          sin_registro=sin_reg,
                                          tono=getattr(juicio, 'tono', False))
            efectos += ev
        if v.resultado == AMBIGUO:
            efectos += self._repetir_puesto(reaccion)
        else:
            efectos += self._aplicar(v.resultado, reaccion=reaccion)
        return self._salida(efectos)

    def asr(self, turn_id: str, text: str, **extra) -> list:
        """Versión síncrona (tests y herramientas): recibe, juzga aquí mismo y aplica."""
        efectos = self.asr_recibida(turn_id, text, **extra)
        pide = [e for e in efectos if isinstance(e, Juzgar)]
        if not pide:
            return efectos
        resto = [e for e in efectos if not isinstance(e, Juzgar)]
        return resto + self.juicio_listo(
            turn_id, self.judge.judge(text, pide[0].objeto, solo_local=pide[0].solo_local))
    # [/lp]

    # [lp:ambiguo]
    def _repetir_puesto(self, reaccion: Optional[str] = None) -> list:
        """Intento ambiguo: no cuenta; el mismo puesto vuelve a intentar.
        Si el tiempo de la ronda ya se acabó, se revela (caso borde del diseño)."""
        if self._tiempo_vencido:
            return self._revelar(M_TIEMPO)
        return self._pasar_a_turno(reaccion=reaccion, ambiguo=True)
    # [/lp]

    def _eventos_juicio(self, juicio, sin_reg: bool) -> list:
        """Eventos juez_llm (si hubo LLM) y veredicto de un juicio."""
        v = juicio.veredicto
        efectos = []
        if juicio.juez_llm is not None:
            info = dict(juicio.juez_llm)
            if sin_reg:          # la respuesta cruda podría repetir lo que dijo el estudiante
                info['respuesta_cruda'] = None
            efectos.append(self._evento('juez_llm', **info))
        efectos.append(self._evento('veredicto', resultado=v.resultado, metodo=v.metodo,
                                    via=v.via, turn_id=self.turn_id,
                                    objeto=None if sin_reg else v.objeto, ms_juez=v.ms_juez,
                                    degradado=v.degradado, revision=v.revision))
        return efectos

    # [lp:aplicar]
    def _aplicar(self, resultado: str, correccion: bool = False,
                 reaccion: Optional[str] = None) -> list:
        """Lleva la ronda al estado que sigue a un veredicto."""
        r = self.ronda
        r.intentos += 1
        if resultado == ACIERTO:
            return self._revelar(M_ACIERTO, correccion=correccion, reaccion=reaccion)
        if resultado == RENDICION:
            return self._revelar(M_RENDICION, correccion=correccion)
        r.fallos += 1
        r.intentos_en_pista += 1
        if self._tiempo_vencido:
            return self._revelar(M_TIEMPO, correccion=correccion)
        if r.fallos >= self.cfg.max_fallos:
            return self._revelar(M_FALLOS, correccion=correccion)
        if r.intentos_en_pista >= self.cfg.intentos_por_pista:
            if r.k + 1 == 2:
                if r.pista2_llm:
                    return self._pedir_pista2(reaccion)
                return ([self._pista2_regla(degradado=r.modo == MODO_LLM)]
                        + self._decir_pista(2, tras_fallo=True, reaccion=reaccion))
            return self._decir_pista(r.k + 1, tras_fallo=True, reaccion=reaccion)
        return self._pasar_a_turno(tras_fallo=True, reaccion=reaccion)
    # [/lp]

    # [lp:pista2]
    def _pedir_pista2(self, reaccion: Optional[str]) -> list:
        """Modo llm: la pista 2 se genera al agotar los intentos de la pista 1, con lo
        que la clase dijo sin acertar. La ronda espera en Pista hasta `pista2_lista`."""
        r = self.ronda
        self.estado = PISTA
        self._pista2_token += 1
        self._esperando_pista2 = self._pista2_token
        self._reaccion_pista2 = reaccion
        return [GenerarPista2(self._pista2_token, r.objeto, list(r.rasgos), r.pistas[0].texto,
                              list(r.intentos_fallidos))]

    def pista2_lista(self, token: int, texto: Optional[str], info: Optional[dict] = None) -> list:
        """Resultado de ClueLLM. `texto` None si falló o venció: se usa la regla del guion."""
        if self.estado != PISTA or token != self._esperando_pista2:
            return []
        self._esperando_pista2 = None
        r = self.ronda
        info = dict(info or {})
        ms = info.pop('ms', None)
        bloqueada = info.pop('bloqueada', False)    # filtro de seguridad: como filtrada
        efectos = []
        regla = self._calcular_pista2_regla()     # respaldo, y reemplazo si se veta
        filtrada = degradado = False
        if texto and self.filtro_pistas.revisar(texto)[0]:
            p2 = Pista(2, 'llm', texto, 'llm', texto_generado=texto)
            extra = {}
        else:
            p2 = regla
            p2.texto_generado = texto or None
            filtrada = bool(texto) or bloqueada
            degradado = not texto and not bloqueada
            extra = {'atributo': regla.tipo, 'descartados': regla.descartados}
            if bloqueada:
                extra['motivo_filtro'] = 'tono'
            if degradado:
                efectos += self._degradar('pista2', 'La pista 2 del LLM no llegó'
                                          + (f" ({info.get('error')})" if info.get('error') else '')
                                          + ': se usa la regla del guion.')
        r.pistas[1] = p2
        r.pista2_respaldo = regla
        efectos.append(self._evento_pista(p2, filtrada, ms=ms, degradado=degradado,
                                          intentos_previos=r.intentos_fallidos, **extra, **info))
        if self._tiempo_vencido:
            return self._salida(efectos + self._revelar(M_TIEMPO))
        return self._salida(efectos + self._decir_pista(2, tras_fallo=True,
                                                        reaccion=self._reaccion_pista2))
    # [/lp]

    # [lp:pista2-regla]
    def _calcular_pista2_regla(self) -> 'Pista':
        """Pista 2 del guion inteligente con los objetos que la clase ya dijo."""
        r = self.ronda
        p = self.guion.pista2(r.objeto, r.objetos_fallidos)
        return Pista(2, p.tipo, p.valor, 'regla', descartados=p.descartados)

    def _pista2_regla(self, degradado: bool = False) -> Evento:
        """G (y L sin descripción): arma la pista 2 por la regla y registra el evento."""
        r = self.ronda
        r.pistas[1] = self._calcular_pista2_regla()
        return self._evento_pista(r.pistas[1], False, degradado=degradado,
                                  intentos_previos=r.intentos_fallidos,
                                  atributo=r.pistas[1].tipo,
                                  descartados=r.pistas[1].descartados)
    # [/lp]

    def _revelar(self, motivo: str, correccion: bool = False,
                 reaccion: Optional[str] = None) -> list:
        r = self.ronda
        efectos = self._cerrar_turno()
        r.acierto = motivo == M_ACIERTO
        r.motivo = motivo
        self.estado = REVELAR
        ms = None if r.inicio_pista1 is None else round((self._active() - r.inicio_pista1) * 1000)
        efectos.append(self._evento('revelar', acierto=r.acierto, motivo=motivo,
                                    intentos=r.intentos, pistas=r.k, ms_desde_pista1=ms,
                                    objeto=r.objeto, degradada=r.degradada))
        extra = {'participante': self.seat} if self.por_nombres and r.acierto else {}
        efectos.append(self._plan('revelar', objeto=r.objeto, acierto=r.acierto,
                                  motivo=motivo, zona=r.zona, correccion=correccion,
                                  reaccion=reaccion if r.acierto else None, **extra))
        return efectos

    def retiro_confirmado(self) -> list:
        """El observador confirma que retiró el objeto."""
        if self.estado != RETIRO:
            return []
        return self._salida(self._nueva_ronda())

    # -------------------------------------------------------- tiempo

    # [lp:tick]
    def tick(self) -> list:
        robot = self._tick_robot()
        if self.pausado or self.ronda is None:
            return robot
        efectos = []
        r = self.ronda
        # 3,5 min desde la Pista 1, en tiempo activo.
        if (not self._tiempo_vencido and r.inicio_pista1 is not None
                and self.estado in (PISTA, ESPERA_INTENTO)
                and self._active() - r.inicio_pista1 >= self.cfg.ronda_s):
            self._tiempo_vencido = True
            # Si hay un plan en curso, se revela al terminarlo; si alguien ya habló
            # (unmute), se espera su transcripción y se juzga.
            if self.estado == ESPERA_INTENTO and self._escuchando and not self._unmute:
                efectos += self._revelar(M_TIEMPO)
        # 30 s sin unmute: intento fallido.
        if (self.estado == ESPERA_INTENTO and self._escuchando
                and self._deadline_unmute is not None
                and self._active() >= self._deadline_unmute):
            efectos += self._cerrar_turno()
            efectos.append(self._evento('intento', seat=self.seat, turn_id=self.turn_id,
                                        texto=None, sin_unmute=True))
            efectos.append(self._evento('veredicto', resultado=FALLO, metodo=METODO_TIMEOUT,
                                        turn_id=self.turn_id, objeto=None, ms_juez=0))
            self._ultimo_juicio = None
            ev, reaccion = self._reaccion('timeout')
            efectos += ev + self._aplicar(FALLO, reaccion=reaccion)
        return robot + self._salida(efectos)
    # [/lp]

    # -------------------------------------------------------- control

    def control(self, cmd: str, args: Optional[dict] = None) -> list:
        args = args or {}
        efectos = [self._evento('control', cmd=cmd, quien=args.get('quien'))]
        handler = getattr(self, f'_cmd_{cmd}', None)
        if handler is None:
            return efectos + [Alerta(f'Comando desconocido: {cmd}')]
        return efectos + handler(args)

    def _cmd_start(self, args) -> list:
        """Inicia la sesión desde la consola (diseño: /veoveo/control). args:
        {turnos: puestos|nombres, participantes: [...]}; sin args, por puestos."""
        return self.start(args.get('turnos') or TURNOS_PUESTOS, args.get('participantes'))

    # [lp:cmd-participantes]
    def _cmd_participantes(self, args) -> list:
        """Edición en caliente de la lista (modo nombres): agregar, editar (nombre,
        pronunciación, sin registro, ausente) o quitar. El evento lleva ids, nunca nombres.
        Un cambio vale desde el próximo turno: el turno abierto sigue con quien lo tiene."""
        if not self.por_nombres or self.estado in (INICIO, FIN_SESION):
            return [Alerta('Participantes: solo se editan en una sesión en curso en modo nombres.')]
        try:
            campos = self.participantes.editar(args)
        except ParticipantesError as e:
            return [Alerta(f'Participantes: {e}.')]
        return [self._evento('participantes', **campos)]
    # [/lp]

    def _cmd_pause(self, args) -> list:
        """Pausa del operador: si el sistema ya había pausado, el operador toma el
        control y el juego ya no se reanuda solo."""
        self._pausa_sistema = None
        self._pausar()
        return []

    def _pausar(self) -> None:
        if not self.pausado:
            self._pausado_desde = self.clock()

    def _cmd_resume(self, args) -> list:
        """Reanudar del operador. Con el robot caído no reanuda (el robot no hablaría):
        el juego queda esperando y sigue solo cuando vuelva."""
        if not self.pausado:
            return []
        if self._robot_caido_desde is not None and self.estado not in (INICIO, FIN_SESION):
            self._pausa_sistema = 'robot'
            return [Alerta('El robot todavía no responde: el juego sigue solo cuando vuelva.')]
        if self._pausa_sistema:
            return self._reanudar_regreso()
        return self._reanudar()

    def _reanudar(self) -> list:
        self._pausado_total += self.clock() - self._pausado_desde
        self._pausado_desde = None
        self._pausa_sistema = None
        self._plan_a_repetir = None
        buffer, self._buffer = self._buffer, []
        return buffer

    def _cmd_repeat(self, args) -> list:
        if self._ultimo_plan is None or self.estado in (INICIO, FIN_SESION):
            return []
        p = self._ultimo_plan
        return self._salida([self._plan('repetir', avanza=False, tipo_original=p.tipo, **p.datos)])

    # [lp:skip]
    def _cmd_skip(self, args) -> list:
        """Salta la ronda: va a Retiro sin revelar, da el objeto por usado y
        registra la ronda como saltada (diseño § Casos borde)."""
        if self.estado in (INICIO, RETIRO, FIN_SESION):
            return []
        r = self.ronda
        efectos = self._cerrar_turno()
        if r.objeto:
            self.usados.add(r.objeto)
        r.motivo = 'saltada'
        ms = None if r.inicio_pista1 is None else round((self._active() - r.inicio_pista1) * 1000)
        efectos.append(self._evento('ronda_saltada', objeto=r.objeto, intentos=r.intentos,
                                    pistas=r.k, ms_desde_pista1=ms, degradada=r.degradada))
        self._esperando_pista2 = None
        self._plan_esperado = None
        self.estado = RETIRO
        return efectos + [MedirTemperatura()]
    # [/lp]

    def _cmd_retirado(self, args) -> list:
        """El observador confirma desde la consola que retiró el objeto."""
        return self.retiro_confirmado()

    def _cmd_end(self, args) -> list:
        efectos = self._cerrar_turno()
        self._esperando_pista2 = None
        self._plan_esperado = None
        self.estado = FIN_SESION
        return efectos + [self._evento('fin_sesion'), self._plan_sentarse()]

    # [lp:nueva-sesion]
    def _cmd_nueva_sesion(self, args) -> list:
        """Desde Fin de sesión vuelve a Inicio, sin reiniciar el game_manager: otra
        sesión con id `<sesion>-<n>`, que el event_logger escribe en su propio archivo.
        El robot sigue sentado hasta el próximo `start`, que lo pone de pie. El evento
        `control` de este comando queda en la sesión que termina."""
        if self.estado != FIN_SESION:
            return [Alerta('Nueva sesión: solo después de terminar la sesión actual.')]
        self.numero_sesion += 1
        self.cfg = dataclasses.replace(self.cfg,
                                       sesion=f'{self._sesion_base}-{self.numero_sesion}')
        self._reiniciar_sesion()
        return []
    # [/lp]

    # [lp:postura-temperatura]
    def _plan_sentarse(self) -> 'Plan':
        """Al terminar la sesión el robot se sienta: descansa los motores de las piernas."""
        return self._plan('postura', avanza=False, nombre='Sit')

    def temperatura_medida(self, lectura) -> list:
        """Evento `temperatura` de la ronda y alerta si las piernas pasan el umbral."""
        if self.ronda is None:
            return []
        u = self.cfg.temperatura_alerta_c
        efectos = [self._evento('temperatura', max_c=lectura.max_c,
                                articulacion=lectura.articulacion, fuente=lectura.fuente,
                                umbral_c=u, error=lectura.error)]
        if lectura.max_c is not None and lectura.max_c >= u:
            efectos.append(Alerta(f'Temperatura de las piernas: {lectura.max_c:.0f} °C en '
                                  f'{lectura.articulacion} (umbral {u:.0f} °C). Considera una '
                                  'pausa con el robot sentado.'))
        return self._salida(efectos)
    # [/lp]

    def _cmd_no_record(self, args) -> list:
        seat = args.get('seat', self.seat)
        if seat is None:
            return []
        if self.por_nombres:
            if self.participantes.marcar_sin_registro(seat):
                return [self._evento('participantes', accion='editar', id=int(seat),
                                     campos=['sin_registro'], sin_registro=True,
                                     ausente=self.participantes.get(seat).ausente)]
            return []
        self.sin_registro.add(int(seat))
        return []

    def _cmd_veto_clue(self, args) -> list:
        r = self.ronda
        k = int(args.get('k', r.k if r else 0))
        if not r or r.modo != MODO_LLM or not 1 <= k <= len(r.pistas):
            return []
        p = r.pistas[k - 1]
        if p.fuente != 'llm':
            return []
        original = p.texto
        if k == 2:            # la pista 2 vetada se reemplaza por la regla del guion
            p = r.pistas[1] = r.pista2_respaldo
        else:
            p.texto, p.fuente = getattr(self.catalog.get(r.objeto), p.tipo), 'ficha'
        efectos = [self._evento('pista_vetada', k=k, texto_original=original)]
        if k <= r.k:   # ya se dijo: se corrige en voz alta, sin avanzar
            efectos.append(self._plan('correccion', avanza=False, k=k, tipo=p.tipo, texto=p.texto))
        return self._salida(efectos)

    def _cmd_fix_transcript(self, args) -> list:
        j = self._ultimo_juicio
        if not j or 'texto' not in args:
            return []
        nuevo = args['texto']
        efectos = [self._evento('transcripcion_corregida', antes=j['texto'], despues=nuevo)]
        juicio = self.judge.judge(nuevo, self.ronda.objeto, solo_local=j['sin_registro'])
        v = juicio.veredicto
        if juicio.juez_llm is not None:     # cada llamada al LLM queda registrada
            efectos.append(self._evento('juez_llm', corrige_turno=j['turn_id'], **juicio.juez_llm))
        j['texto'] = nuevo
        resultado = FALLO if v.resultado == AMBIGUO else v.resultado
        return efectos + self._corregir(resultado, v.metodo, via=v.via)

    def _cmd_fix_verdict(self, args) -> list:
        if not self._ultimo_juicio or args.get('resultado') not in (ACIERTO, FALLO, RENDICION):
            return []
        return self._corregir(args['resultado'], METODO_OPERADOR)

    # [lp:corregir]
    def _corregir(self, resultado: str, metodo: str, via: Optional[str] = None) -> list:
        """Corrige el último veredicto. Si cambia, el robot pide perdón y la ronda
        sigue desde el estado correcto. Si el objeto ya se reveló, solo se registra
        (no tiene sentido seguir jugando con la respuesta dicha)."""
        j = self._ultimo_juicio
        efectos = [self._evento('veredicto', resultado=resultado, metodo=metodo, via=via,
                                corrige_turno=j['turn_id'], ms_juez=0)]
        j['metodo'], j['revision'] = metodo, False      # el operador ya lo revisó
        if resultado == j['resultado']:
            return efectos
        j['resultado'] = resultado
        if self.estado in (REVELAR, RETIRO):
            self.ronda.acierto = resultado == ACIERTO
            efectos.append(self._plan('correccion', avanza=False, acierto=self.ronda.acierto,
                                      objeto=self.ronda.objeto))
            return self._salida(efectos)
        efectos += self._cerrar_turno()
        self._esperando_pista2 = None        # una pista 2 en camino ya no aplica
        degradada, alertas = self.ronda.degradada, set(self.ronda.alertas)
        self.ronda = copy.deepcopy(j['ronda'])
        self.ronda.degradada |= degradada          # la degradación no se deshace
        self.ronda.alertas |= alertas
        self._seat_idx = j['seat_idx']
        self.participantes.restaurar(j['rotacion'])
        self.seat = j['seat']               # el acierto corregido es de quien habló
        self._tiempo_vencido = self._tiempo_restante() == 0.0
        efectos += self._aplicar(resultado, correccion=True)
        return self._salida(efectos)
    # [/lp]
