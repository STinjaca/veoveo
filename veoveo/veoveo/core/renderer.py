"""behavior_renderer sin ROS: cola de planes, normalización y ejecución de acciones.

Origen y créditos
-----------------
Adaptado del `behavior_renderer` de Juan Pablo Peña Jaime, proyecto
"Implementación de un modelo afectivo para el robot NAO V6 en interacciones
sociales" (Peña, 2026), https://github.com/juanppjaime/ArquitecturaEmocionalNAO,
commit af42b33522d8eec01772cc737c2591c1560c061d, archivo
`src/behavior_renderer/behavior_renderer/behavior_renderer_node.py` (autoría
única de Peña según `git blame`). Publicado con fines académicos; se reutiliza
citando el proyecto y conservando los créditos (ver CREDITS.md).

De Peña se conservan la cola de acciones, la normalización del plan
(`_preprocess_actions`: duplicados consecutivos, posturas que faltan antes de un
gesto, cadenas de `go_to_posture` colapsadas, `explicit`), `_ensure_posture`,
`_parse_color` y la forma de `say`, `set_leds`, `go_to_posture`, `point_at` y
`play_animation`.

Qué se cambió aquí
------------------
- La lógica se separó de ROS: este módulo habla con el robot por el puerto
  `Robot`, que el nodo implementa con publishers y clientes de servicio de `/nao`
  y los tests con fakes. El reloj se inyecta.
- Los planes se ejecutan en orden, uno a la vez, y cada uno termina con
  `plan_done {plan_id, ok, ms, says, say_fallidos, say_error}`. Peña vaciaba la cola cuando llegaba un plan con
  otro `plan_id`; aquí el `game_manager` espera el `plan_done` de cada plan.
- `say` siempre va con `asynchronous: false`. Cuándo termina la frase lo decide
  una estrategia `FinDeHabla` (bloqueante o por duración estimada), en lugar de
  la espera fija de Peña según el largo del texto. Antes del primer `say` de cada
  plan se avisa `habla_inicio` (para `ms_mute_a_voz`).
- La normalización corre cuando el plan empieza, con la postura de ese momento,
  no cuando llega.
- Sin `move_to` (el robot no camina), sin los ojos morados ni
  `/interaction/state` al terminar la cola.
- Acciones nuevas: `look_at`, `wait`, `breathing` y `eyes_spin`; `point_at`
  elige el brazo por el lado del objeto y `play_animation` resuelve nombres
  lógicos con la configuración (ver cada acción).
"""

import json
import queue
import re
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Callable, Optional

from veoveo.core.salud_robot import ConfigSalud
from veoveo.core.tts import preparar as preparar_tts

FINES_DE_HABLA = ('bloqueante', 'duracion')
MAX_ERROR = 200          # largo máximo del mensaje de error que viaja en plan_done


# ---------------------------------------------------------------- puertos

@dataclass
class Resultado:
    ok: bool
    mensaje: str = ''


# [lp:puerto-robot]
class Robot(ABC):
    """Lo que el renderer necesita del robot. El nodo lo implementa con las
    interfaces de SinfonIA bajo `/nao`; los tests, con fakes que registran."""

    @abstractmethod
    def say(self, texto: str, idioma: str, animado: bool, asincrono: bool) -> Resultado:
        """Servicio `say` de naoqi_speech."""

    @abstractmethod
    def postura(self, nombre: str) -> Resultado:
        """Servicio `go_to_posture` de naoqi_manipulation."""

    @abstractmethod
    def leds(self, nombre: str, r: int, g: int, b: int, duracion: float) -> None:
        """Tópico `set_leds` de naoqi_miscellaneous (fadeRGB, no bloquea)."""

    @abstractmethod
    def cabeza(self, yaw: float, pitch: float, velocidad: float, t: float) -> None:
        """Tópico `joint_trajectory` de naoqi_driver (setAngles, no bloquea)."""

    @abstractmethod
    def point_at(self, effector: str, x: float, y: float, z: float, frame: int,
                 velocidad: float) -> Resultado:
        """Servicio `point_at` de naoqi_perception (ALTracker.pointAt)."""

    @abstractmethod
    def mano(self, nombre: str, abierta: bool) -> Resultado:
        """Servicio `set_open_close_hand` de naoqi_manipulation (setAngles, no bloquea)."""

    @abstractmethod
    def respiracion(self, grupo: str, activa: bool) -> Resultado:
        """Servicio `toggle_breathing` de naoqi_manipulation (ALMotion.setBreathEnabled)."""

    @abstractmethod
    def animacion(self, nombre: str) -> Resultado:
        """Servicio `play_animation` de naoqi_manipulation (startBehavior, no bloquea)."""
# [/lp]


class Reloj:
    """Reloj real. Los tests usan uno falso que avanza con `sleep`."""

    def now(self) -> float:
        return time.monotonic()

    def sleep(self, s: float) -> None:
        if s > 0:
            time.sleep(s)


# ---------------------------------------------------------- fin de la frase

def estimar_habla_s(texto: str, palabras_por_s: float, margen_s: float) -> float:
    """Duración estimada de una frase: palabras a `palabras_por_s`, más un margen."""
    return len(str(texto).split()) / palabras_por_s + margen_s


# [lp:fin-de-habla]
class FinDeHabla(ABC):
    """Cómo sabe el renderer que el robot terminó de decir una frase.

    No se sabe todavía si el servicio `say` de naoqi_speech bloquea hasta terminar
    de hablar o solo encola (checklist del lab, punto 1). Las dos estrategias
    mandan `asynchronous: false`; se elige con `fin_de_habla` en renderer.yaml o
    con el parámetro del nodo.
    """

    nombre = ''

    @abstractmethod
    def decir(self, robot: Robot, reloj: Reloj, texto: str, idioma: str,
              animado: bool) -> Resultado:
        """Dice la frase y vuelve cuando el robot terminó de decirla."""


class FinBloqueante(FinDeHabla):
    """Confía en el servicio: vuelve cuando `say` responde."""

    nombre = 'bloqueante'

    def decir(self, robot, reloj, texto, idioma, animado):
        return robot.say(texto, idioma, animado, False)


class FinPorDuracion(FinDeHabla):
    """Espera la duración estimada de la frase, contada desde que se pidió.

    Si `say` resulta bloquear, solo espera lo que falte de la estimación, así que
    la estrategia es segura en los dos casos: termina en el mayor entre la
    estimación y lo que tardó el servicio. Su costo es que la estimación sobre.
    """

    nombre = 'duracion'

    def __init__(self, palabras_por_s: float, margen_s: float):
        self.palabras_por_s = palabras_por_s
        self.margen_s = margen_s

    def decir(self, robot, reloj, texto, idioma, animado):
        t0 = reloj.now()
        r = robot.say(texto, idioma, animado, False)
        if r.ok:
            estimado = estimar_habla_s(texto, self.palabras_por_s, self.margen_s)
            reloj.sleep(estimado - (reloj.now() - t0))
        return r
# [/lp]


# ----------------------------------------------------------- ojos girando

# [lp:giro-ojos]
def cuadros_giro(rgb: tuple, segmentos: list, tenue: float) -> list:
    """Una vuelta de los ojos: cada cuadro enciende un segmento y atenúa el anterior.
    Cada cuadro es una lista de (nombre del LED, (r, g, b))."""
    bajo = tuple(int(c * tenue) for c in rgb)
    return [[(segmentos[i - 1], bajo), (seg, tuple(rgb))] for i, seg in enumerate(segmentos)]


class GiroOjos:
    """Ojos girando, como una secuencia de `set_leds` en un hilo propio.

    No hay una interfaz de giro en SinfonIA. El giro no bloquea la cola: el robot
    puede hablar mientras los ojos giran ("pensando"). Termina a los `t` segundos
    dejando los ojos en el color pedido, o antes si llega otra acción de LEDs.
    """

    def __init__(self, leds: Callable, grupo: str, segmentos: list, periodo_s: float,
                 tenue: float):
        self.leds = leds
        self.grupo = grupo
        self.segmentos = list(segmentos)
        self.periodo_s = periodo_s
        self.tenue = tenue
        self._hilo: Optional[threading.Thread] = None
        self._parar = threading.Event()

    def iniciar(self, rgb: tuple, t: float) -> None:
        self.detener()
        self._parar = threading.Event()
        self._hilo = threading.Thread(target=self._girar, args=(tuple(rgb), t, self._parar),
                                      daemon=True)
        self._hilo.start()

    def detener(self) -> None:
        self._parar.set()
        if self._hilo is not None and self._hilo is not threading.current_thread():
            self._hilo.join(timeout=1.0)
        self._hilo = None

    def _girar(self, rgb: tuple, t: float, parar: threading.Event) -> None:
        cuadros = cuadros_giro(rgb, self.segmentos, self.tenue)
        # Sin fundido: ALLeds.fadeRGB bloquea al nodo de LEDs durante el fundido, y con
        # fundidos del largo del periodo los cuadros se encolaban (en Orion el giro
        # cubría medio círculo). Cada cuadro es instantáneo.
        fade = 0.0
        self.leds(self.grupo, *(int(c * self.tenue) for c in rgb), fade)
        fin = time.monotonic() + t
        i = 0
        while not parar.wait(self.periodo_s) and time.monotonic() < fin:
            for nombre, (r, g, b) in cuadros[i % len(cuadros)]:
                self.leds(nombre, r, g, b, fade)
            i += 1
        if not parar.is_set():
            self.leds(self.grupo, *rgb, fade)
# [/lp]


# ------------------------------------------------------------ configuración

@dataclass
class ConfigCabeza:
    t_defecto_s: float = 0.8
    vel_max_yaw: float = 8.27       # rad/s, NAO V6
    vel_max_pitch: float = 7.19
    vel_min: float = 0.05           # fracción de la velocidad máxima
    yaw_lim: tuple = (-2.0857, 2.0857)
    pitch_lim: tuple = (-0.672, 0.5149)

    @classmethod
    def desde_dict(cls, d: Optional[dict]) -> 'ConfigCabeza':
        d = d or {}
        vel = d.get('vel_max') or {}
        lim = d.get('limites') or {}
        return cls(t_defecto_s=float(d.get('t_defecto_s', cls.t_defecto_s)),
                   vel_max_yaw=float(vel.get('yaw', cls.vel_max_yaw)),
                   vel_max_pitch=float(vel.get('pitch', cls.vel_max_pitch)),
                   vel_min=float(d.get('vel_min', cls.vel_min)),
                   yaw_lim=tuple(float(x) for x in lim.get('yaw', cls.yaw_lim)),
                   pitch_lim=tuple(float(x) for x in lim.get('pitch', cls.pitch_lim)))


@dataclass
class ConfigPointAt:
    velocidad: float = 0.3          # Peña
    sostener_s: float = 1.0         # Peña: espera después de señalar
    bajar_brazo: bool = True        # go_to_posture(Stand) forzado al terminar
    abrir_mano: bool = True         # abre la mano del brazo que señala y la cierra al bajar

    @classmethod
    def desde_dict(cls, d: Optional[dict]) -> 'ConfigPointAt':
        d = d or {}
        return cls(velocidad=float(d.get('velocidad', cls.velocidad)),
                   sostener_s=float(d.get('sostener_s', cls.sostener_s)),
                   bajar_brazo=bool(d.get('bajar_brazo', cls.bajar_brazo)),
                   abrir_mano=bool(d.get('abrir_mano', cls.abrir_mano)))


SEGMENTOS_OJOS = [f'FaceLed{i}' for i in range(8)]


@dataclass
class ConfigOjos:
    grupo: str = 'FaceLeds'
    segmentos: list = field(default_factory=lambda: list(SEGMENTOS_OJOS))
    periodo_s: float = 0.08
    tenue: float = 0.15
    t_defecto_s: float = 1.5
    fade_s: float = 0.5        # fundido de set_leds (ALLeds.fadeRGB bloquea ese tiempo)
    colores: dict = field(default_factory=dict)   # momento del juego -> color

    @classmethod
    def desde_dict(cls, d: Optional[dict]) -> 'ConfigOjos':
        d = d or {}
        segs = list(d.get('segmentos') or SEGMENTOS_OJOS)
        if not segs:
            raise ValueError('ojos.segmentos no puede estar vacío')
        return cls(grupo=str(d.get('grupo', cls.grupo)), segmentos=segs,
                   periodo_s=float(d.get('periodo_s', cls.periodo_s)),
                   tenue=float(d.get('tenue', cls.tenue)),
                   t_defecto_s=float(d.get('t_defecto_s', cls.t_defecto_s)),
                   fade_s=float(d.get('fade_s', cls.fade_s)),
                   colores={str(k): v for k, v in (d.get('colores') or {}).items()})

    def color(self, valor):
        """RGB de un momento del juego (`colores` en renderer.yaml) o de un color directo."""
        if isinstance(valor, str) and valor in self.colores:
            valor = self.colores[valor]
        return _parse_color(valor)


@dataclass
class Animacion:
    behavior: str          # ruta sin "animations/": naoqi_manipulation la antepone
    s: float = 0.0         # cuánto espera la cola después de lanzarla


def _animaciones(d: Optional[dict]) -> dict:
    out = {}
    for nombre, v in (d or {}).items():
        v = v if isinstance(v, dict) else {'behavior': v}
        if not v.get('behavior'):
            raise ValueError(f'animaciones.{nombre}: falta behavior')
        out[str(nombre)] = Animacion(_sin_prefijo(str(v['behavior'])), float(v.get('s', 0.0)))
    return out


def _sin_prefijo(behavior: str) -> str:
    return behavior[len('animations/'):] if behavior.startswith('animations/') else behavior


@dataclass
class ConfigRenderer:
    """Contenido de `config/renderer.yaml`, con valores por defecto."""
    fin_de_habla: str = 'bloqueante'
    palabras_por_s: float = 2.5
    margen_habla_s: float = 0.3
    velocidad_tts: int = 100           # \rspd del TTS (core/tts.py); 100 = la del motor
    aperturas_tts: bool = True         # agrega ¿ y ¡ donde falten (core/tts.py)
    unir_oraciones: bool = False       # une oraciones cortas seguidas (core/tts.py)
    unir_max_palabras: int = 16
    postura_espera_s: float = 0.8      # Peña: espera después de go_to_posture
    ojos: ConfigOjos = field(default_factory=ConfigOjos)
    respiracion_grupo: str = 'Body'
    cabeza: ConfigCabeza = field(default_factory=ConfigCabeza)
    point_at: ConfigPointAt = field(default_factory=ConfigPointAt)
    animaciones: dict = field(default_factory=dict)
    salud: ConfigSalud = field(default_factory=ConfigSalud)

    @classmethod
    def desde_dict(cls, d: Optional[dict]) -> 'ConfigRenderer':
        d = d or {}
        habla = d.get('habla') or {}
        cfg = cls(
            fin_de_habla=str(d.get('fin_de_habla', cls.fin_de_habla)),
            palabras_por_s=float(habla.get('palabras_por_s', cls.palabras_por_s)),
            margen_habla_s=float(habla.get('margen_s', cls.margen_habla_s)),
            velocidad_tts=int(habla.get('velocidad', cls.velocidad_tts)),
            aperturas_tts=bool(habla.get('aperturas', cls.aperturas_tts)),
            unir_oraciones=bool(habla.get('unir_oraciones', cls.unir_oraciones)),
            unir_max_palabras=int(habla.get('unir_max_palabras', cls.unir_max_palabras)),
            postura_espera_s=float(d.get('postura_espera_s', cls.postura_espera_s)),
            ojos=ConfigOjos.desde_dict(d.get('ojos')),
            respiracion_grupo=str((d.get('respiracion') or {}).get('grupo', 'Body')),
            cabeza=ConfigCabeza.desde_dict(d.get('cabeza')),
            point_at=ConfigPointAt.desde_dict(d.get('point_at')),
            animaciones=_animaciones(d.get('animaciones')),
            salud=ConfigSalud.desde_dict(d.get('salud')),
        )
        cfg.validar()
        return cfg

    def validar(self) -> None:
        if self.fin_de_habla not in FINES_DE_HABLA:
            raise ValueError(f'fin_de_habla debe ser {" | ".join(FINES_DE_HABLA)}, '
                             f'no {self.fin_de_habla!r}')
        if self.palabras_por_s <= 0:
            raise ValueError('habla.palabras_por_s debe ser positivo')
        if not 50 <= self.velocidad_tts <= 400:
            raise ValueError('habla.velocidad va de 50 a 400 (% de la del motor)')

    def estrategia_fin(self) -> FinDeHabla:
        if self.fin_de_habla == 'duracion':
            return FinPorDuracion(self.palabras_por_s, self.margen_habla_s)
        return FinBloqueante()


def _log_nulo(nivel: str, texto: str) -> None:
    pass


# ----------------------------------------------------------------- renderer

class Renderer:
    """Ejecuta los planes del `game_manager` sobre el puerto `Robot`.

    `recibir` encola un plan (lo llama el callback de `/veoveo/plan`); `paso`
    ejecuta el siguiente plan completo (lo llama el hilo de trabajo del nodo, y
    los tests directamente). Al terminar cada plan se llama `on_done` con
    `{plan_id, ok, ms, says, say_fallidos, say_error}`, y antes del primer `say` de cada plan, `on_progress` con
    `{plan_id, evento: "habla_inicio"}`.
    """

    def __init__(self, robot: Robot, cfg: Optional[ConfigRenderer] = None, *,
                 reloj: Optional[Reloj] = None,
                 on_done: Callable[[dict], None] = lambda d: None,
                 on_progress: Callable[[dict], None] = lambda d: None,
                 log: Callable[[str, str], None] = _log_nulo,
                 fin_de_habla: Optional[FinDeHabla] = None,
                 giro: Optional[GiroOjos] = None):
        self.robot = robot
        self.cfg = cfg or ConfigRenderer()
        self.reloj = reloj or Reloj()
        self.on_done = on_done
        self.on_progress = on_progress
        self.log = log
        self.fin = fin_de_habla or self.cfg.estrategia_fin()
        o = self.cfg.ojos
        self.giro = giro or GiroOjos(robot.leds, o.grupo, o.segmentos, o.periodo_s, o.tenue)
        self.cola: 'queue.Queue' = queue.Queue()
        self.current_posture: Optional[str] = None
        self.pose_cabeza = (0.0, 0.0)   # última pose pedida; Stand deja la cabeza al frente

    # ------------------------------------------------------------ entrada

    def cerrar(self) -> None:
        self.giro.detener()

    def recibir(self, data) -> bool:
        """Valida y encola un plan (str JSON o dict). False si se descarta."""
        try:
            plan = json.loads(data.strip()) if isinstance(data, str) else data
        except ValueError as e:
            self.log('error', f'Plan no es JSON válido: {e}')
            return False
        if not isinstance(plan, dict):
            self.log('error', 'Plan no es un objeto JSON')
            return False
        actions = plan.get('actions')
        if not isinstance(actions, list):
            # Peña: un plan {"say": "..."} sin acciones se acepta como una frase.
            if isinstance(plan.get('say'), str):
                actions = [{'type': 'say', 'text': plan['say']}]
            else:
                self.log('warning', 'Plan sin "actions"; ignorado.')
                return False
        pid = (plan.get('meta') or {}).get('plan_id')
        self.cola.put((pid, actions))
        return True

    def paso(self, timeout: Optional[float] = None) -> bool:
        """Ejecuta el siguiente plan de la cola. False si no había ninguno."""
        try:
            pid, actions = self.cola.get(timeout=timeout) if timeout else self.cola.get_nowait()
        except queue.Empty:
            return False
        try:
            self.ejecutar(pid, actions)
        finally:
            self.cola.task_done()
        return True

    # [lp:ejecutar-plan]
    def ejecutar(self, plan_id, actions: list) -> dict:
        """Ejecuta un plan completo y avisa su fin. Una acción que falla no
        detiene el plan (una luz que no prende no debe callar al robot), pero el
        plan termina con `ok: false`."""
        t0 = self.reloj.now()
        ok = True
        hablo = False
        says = say_fallidos = 0
        say_error = None
        for act in self.normalizar(actions):
            es_say = (act.get('type') or '').lower() == 'say'
            if es_say and not hablo:
                hablo = True
                if plan_id is not None:
                    self.on_progress({'plan_id': plan_id, 'evento': 'habla_inicio'})
            try:
                r = self.ejecutar_accion(act)
            except Exception as e:  # noqa: BLE001 — como Peña: se registra y se sigue
                # Sin el texto del say: en modo nombres lleva el nombre de alguien, y el
                # log de ROS se escribe a disco.
                resumen = {k: v for k, v in act.items() if k != 'text'}
                self.log('error', f'Error ejecutando acción {resumen}: {e}')
                r = Resultado(False, str(e))
            ok = ok and r.ok
            if es_say:
                says += 1
                if not r.ok:
                    say_fallidos += 1
                    say_error = say_error or (r.mensaje or 'sin detalle')[:MAX_ERROR]
        # Un say fallido no detiene el plan, pero el game_manager tiene que saberlo:
        # sin voz la ronda sigue muda (docs/lp/fase-3.md § plan_done).
        done = {'plan_id': plan_id, 'ok': ok, 'ms': round((self.reloj.now() - t0) * 1000),
                'says': says, 'say_fallidos': say_fallidos, 'say_error': say_error}
        if plan_id is not None:
            self.on_done(done)
        return done
    # [/lp]

    # ------------------------------------------------- normalización (Peña)

    def _postura_requerida(self, act: dict) -> Optional[str]:
        if (act.get('type') or '').lower() == 'play_animation':
            return self._infer_posture_from_anim(self._behavior(act) or '')
        return None

    # [lp:normalizar]
    def normalizar(self, actions: list) -> list:
        """`_preprocess_actions` de Peña, con la postura del momento en que empieza el plan.

        - Elimina duplicados exactos consecutivos.
        - Inserta el `go_to_posture` que falta antes de un gesto.
        - Colapsa cadenas de `go_to_posture` dejando solo la necesaria.
        - Respeta `explicit: true` (no se colapsa ni se descarta).
        """
        raw = []
        for a in actions:
            if isinstance(a, dict) and 'type' in a:
                raw.append(a)
            else:
                self.log('warning', f'Acción inválida: {a}')

        dedup, prev = [], None
        for a in raw:
            if a != prev:
                dedup.append(a)
            prev = a

        expanded = []
        posture_shadow = self.current_posture
        for a in dedup:
            t = (a.get('type') or '').lower()
            if t == 'go_to_posture':
                name = (a.get('name') or '').strip()
                if not name:
                    continue
                if a.get('explicit', False):
                    expanded.append({'type': 'go_to_posture', 'name': name, 'explicit': True})
                    posture_shadow = name
                    continue
                if posture_shadow and _misma_postura(name, posture_shadow):
                    continue
                expanded.append({'type': 'go_to_posture', 'name': name})
                posture_shadow = name
                continue
            req = self._postura_requerida(a)
            if req and not _misma_postura(req, posture_shadow):
                expanded.append({'type': 'go_to_posture', 'name': req})
                posture_shadow = req
            expanded.append(a)

        compact, last_gtp = [], None
        for a in expanded:
            t = (a.get('type') or '').lower()
            if t == 'go_to_posture' and not a.get('explicit', False):
                last_gtp = a
                continue
            if t == 'go_to_posture':
                if not compact or compact[-1] != a:
                    compact.append(a)
                last_gtp = None
                continue
            if last_gtp is not None:
                req = self._postura_requerida(a)
                if req is None or _misma_postura(req, last_gtp.get('name')):
                    if not compact or compact[-1] != last_gtp:
                        compact.append(last_gtp)
                last_gtp = None
            compact.append(a)
        if last_gtp is not None and not _misma_postura(last_gtp.get('name'), self.current_posture):
            compact.append(last_gtp)

        final, prev = [], None
        for a in compact:
            if a != prev:
                final.append(a)
            prev = a
        return final
    # [/lp]

    # ------------------------------------------------------------ acciones

    def ejecutar_accion(self, action: dict) -> Resultado:
        at = (action.get('type') or '').lower()
        if at in ('leds', 'eyes', 'set_eyes_color'):
            at = 'set_leds'
        metodo = getattr(self, f'_accion_{at}', None)
        if metodo is None:
            if at == 'move_to':
                self.log('warning', 'move_to ignorado: el robot no camina')
            else:
                self.log('warning', f'Acción desconocida o no soportada: {at}')
            return Resultado(False, f'acción no soportada: {at}')
        return metodo(action)

    # [lp:ensure-posture]
    def _ensure_posture(self, needed: str, *, force: bool = False) -> Resultado:
        """Peña: pide la postura solo si hace falta (o si `force`) y espera a que se acomode.
        Aquí la postura se anota solo si el servicio respondió bien."""
        if not needed:
            return Resultado(True)
        if not force and _misma_postura(self.current_posture, needed):
            return Resultado(True)
        r = self.robot.postura(needed)
        if r.ok:
            self.current_posture = needed
            self.pose_cabeza = (0.0, 0.0)   # las posturas dejan la cabeza al frente
        else:
            self.log('warning', f'go_to_posture {needed!r} falló: {r.mensaje}')
        self.reloj.sleep(self.cfg.postura_espera_s)
        return r
    # [/lp]

    # [lp:accion-say]
    def _accion_say(self, action: dict) -> Resultado:
        text = preparar_tts(str(action.get('text', '')), self.cfg.velocidad_tts,
                            self.cfg.aperturas_tts, self.cfg.unir_oraciones,
                            self.cfg.unir_max_palabras)
        lang = str(action.get('language', '') or '').lower()
        idioma = 'Spanish' if lang in ('es', 'es-es', 'es_es', 'español', 'spanish', 'spa') else ''
        # `async` del plan se ignora: siempre false; el fin lo decide la estrategia.
        r = self.fin.decir(self.robot, self.reloj, text, idioma,
                           bool(action.get('animated', False)))
        if not r.ok:
            self.log('warning', f'say falló: {r.mensaje}')
        return r
    # [/lp]

    def _accion_set_leds(self, action: dict) -> Resultado:
        name = str(action.get('name', '') or self.cfg.ojos.grupo)
        r, g, b = self.cfg.ojos.color(action.get('color'))
        for k in ('red', 'green', 'blue'):
            if k in action:
                if k == 'red':
                    r = int(action['red'])
                if k == 'green':
                    g = int(action['green'])
                if k == 'blue':
                    b = int(action['blue'])
        try:
            duration = float(action.get('duration', self.cfg.ojos.fade_s))
        except (TypeError, ValueError):
            duration = self.cfg.ojos.fade_s
        self._leds(name, r, g, b, duration)
        return Resultado(True)

    def _leds(self, name: str, r, g, b, duration: float) -> None:
        self.giro.detener()          # otra acción de LEDs termina el giro
        self.robot.leds(name, _canal(r), _canal(g), _canal(b), max(0.05, min(2.0, duration)))

    # [lp:accion-look-at]
    def _accion_look_at(self, action: dict) -> Resultado:
        """Gira la cabeza a (yaw, pitch) en `t` segundos y espera a que llegue.

        El `joint_trajectory` de naoqi_driver llama `setAngles` con la fracción de
        velocidad de `velocities[0]` (no usa `time_from_start`) y no bloquea. Por
        eso la duración pedida se traduce a la fracción que recorre el giro más
        largo de los dos en `t`, y el renderer espera `t` (o lo que tarde a la
        velocidad máxima, si `t` es muy corto).
        """
        c = self.cfg.cabeza
        try:
            yaw = _limitar(float(action['yaw']), c.yaw_lim)
            pitch = _limitar(float(action['pitch']), c.pitch_lim)
            t = float(action.get('t') or c.t_defecto_s)
        except (KeyError, TypeError, ValueError):
            self.log('warning', f'Parámetros inválidos en look_at: {action}')
            return Resultado(False, 'look_at inválido')
        yaw0, pitch0 = self.pose_cabeza
        t_min = max(abs(yaw - yaw0) / c.vel_max_yaw, abs(pitch - pitch0) / c.vel_max_pitch)
        t = max(t, t_min)
        velocidad = _limitar(t_min / t if t > 0 else 1.0, (c.vel_min, 1.0))
        self.robot.cabeza(yaw, pitch, velocidad, t)
        self.pose_cabeza = (yaw, pitch)
        self.reloj.sleep(t)
        return Resultado(True)
    # [/lp]

    # [lp:accion-point-at]
    def _accion_point_at(self, action: dict) -> Resultado:
        """Señala (x, y, z) en el marco del torso con el brazo del lado del objeto.

        La regla del lado (LArm si y > 0, RArm si no) la aplica el renderer
        aunque el plan traiga otro `effector`: cruzar el brazo frente al cuerpo
        tapa la cara y puede chocar. Después sostiene el gesto y, si
        `point_at.bajar_brazo`, vuelve a Stand para bajar el brazo.
        """
        try:
            x, y, z = (float(action[k]) for k in ('x', 'y', 'z'))
        except (KeyError, TypeError, ValueError):
            self.log('warning', f'Parámetros inválidos en point_at: {action}')
            return Resultado(False, 'point_at inválido')
        effector = efector_por_lado(y)
        if action.get('effector') and action['effector'] != effector:
            self.log('warning', f'point_at: effector {action["effector"]} cambiado a {effector} '
                                f'(y = {y:.2f})')
        frame = FRAMES.get(str(action.get('frame', 'TORSO')).upper(), 0)
        try:
            speed = float(action.get('speed', self.cfg.point_at.velocidad))
        except (TypeError, ValueError):
            speed = self.cfg.point_at.velocidad
        speed = max(0.05, min(0.8, speed))
        r = self._ensure_posture('Stand')
        r2 = self.robot.point_at(effector, x, y, z, frame, speed)
        if not r2.ok:
            self.log('warning', f'point_at falló: {r2.mensaje}')
        mano = MANO_DEL_BRAZO[effector] if self.cfg.point_at.abrir_mano else None
        if mano:
            self._mano(mano, True)
        self.reloj.sleep(self.cfg.point_at.sostener_s)
        if mano:
            self._mano(mano, False)
        r3 = self._ensure_posture('Stand', force=True) if self.cfg.point_at.bajar_brazo \
            else Resultado(True)
        return Resultado(r.ok and r2.ok and r3.ok, r2.mensaje)
    # [/lp]

    def _mano(self, mano: str, abierta: bool) -> None:
        """Abrir o cerrar la mano acompaña al gesto: si falla, se registra y el plan sigue."""
        r = self.robot.mano(mano, abierta)
        if not r.ok:
            self.log('warning', f'{mano} {"abrir" if abierta else "cerrar"} falló: {r.mensaje}')

    # [lp:accion-wait]
    def _accion_wait(self, action: dict) -> Resultado:
        """Pausa la cola `s` segundos (las pausas del coro)."""
        try:
            s = float(action.get('s', 0))
        except (TypeError, ValueError):
            self.log('warning', f'Parámetros inválidos en wait: {action}')
            return Resultado(False, 'wait inválido')
        self.reloj.sleep(max(0.0, s))
        return Resultado(True)
    # [/lp]

    # [lp:accion-breathing]
    def _accion_breathing(self, action: dict) -> Resultado:
        """Respiración del cuerpo (grupo `Body`), la "vida" del robot mientras espera.

        Solo se enciende en Stand: sentado, naoqi_manipulation no la permite para
        el cuerpo y respondería con error. Apagarla se pide siempre.
        """
        activa = bool(action.get('enabled', False))
        if activa and not _misma_postura(self.current_posture, 'Stand'):
            self.log('info', f'breathing ignorado: el robot no está en Stand '
                             f'({self.current_posture})')
            return Resultado(True)
        r = self.robot.respiracion(self.cfg.respiracion_grupo, activa)
        if not r.ok:
            self.log('warning', f'toggle_breathing falló: {r.mensaje}')
        return r
    # [/lp]

    # [lp:accion-eyes-spin]
    def _accion_eyes_spin(self, action: dict) -> Resultado:
        """Ojos girando `t` segundos en el color pedido, sin detener la cola."""
        try:
            t = float(action.get('t') or self.cfg.ojos.t_defecto_s)
        except (TypeError, ValueError):
            t = self.cfg.ojos.t_defecto_s
        self.giro.iniciar(self.cfg.ojos.color(action.get('color')), t)
        return Resultado(True)
    # [/lp]

    # [lp:accion-play-animation]
    def _accion_play_animation(self, action: dict) -> Resultado:
        """Gesto de NAOqi. El plan dice un nombre lógico (`coro`, `anuncio`,
        `acierto`) y `animaciones` de renderer.yaml da la ruta real y cuánto
        esperar, porque los nombres se verifican en Orion. Un `animation_name`
        con la ruta (formato de Peña) se usa tal cual.

        La postura que pide el gesto ya la insertó `normalizar`; Peña la forzaba
        antes de cada gesto, aquí solo se pide si cambia.
        """
        behavior = self._behavior(action)
        if not behavior:
            self.log('warning', f'play_animation sin animación conocida: {action}')
            return Resultado(False, 'animación desconocida')
        r = self._ensure_posture(self._infer_posture_from_anim(behavior) or '')
        r2 = self.robot.animacion(behavior)
        if not r2.ok:
            self.log('warning', f'play_animation {behavior!r} falló: {r2.mensaje}')
        anim = self.cfg.animaciones.get(str(action.get('nombre', '')))
        self.reloj.sleep(anim.s if anim else 0.0)
        return Resultado(r.ok and r2.ok, r2.mensaje)
    # [/lp]

    def _accion_go_to_posture(self, action: dict) -> Resultado:
        name = str(action.get('name', '')).strip()
        if not name:
            self.log('warning', 'go_to_posture sin "name"; ignoro')
            return Resultado(False, 'go_to_posture sin name')
        return self._ensure_posture(name, force=bool(action.get('explicit', False)))

    # ---------------------------------------------------------- utilidades

    def _behavior(self, action: dict) -> Optional[str]:
        """Ruta del gesto: la de `animaciones[nombre]` o el `animation_name` del plan."""
        anim = self.cfg.animaciones.get(str(action.get('nombre', '')))
        if anim:
            return anim.behavior
        crudo = str(action.get('animation_name', '') or '').strip()
        return _sin_prefijo(crudo) or None

    @staticmethod
    def _infer_posture_from_anim(anim_name: str) -> Optional[str]:
        """Peña: la postura que pide un gesto, por su ruta (Stand/…, Sit/…)."""
        if not anim_name:
            return None
        for p in ('Stand', 'Sit', 'Rest'):
            if anim_name.startswith(f'{p}/'):
                return p
        m = re.search(r'(^|/)(stand|sit|rest)(/|$)', anim_name, re.IGNORECASE)
        if not m:
            return None
        return m.group(2).capitalize()


def _misma_postura(a: Optional[str], b: Optional[str]) -> bool:
    """naoqi_manipulation compara las posturas en minúsculas."""
    return bool(a) and bool(b) and a.lower() == b.lower()


MANO_DEL_BRAZO = {'LArm': 'LHand', 'RArm': 'RHand'}
FRAMES = {'TORSO': 0, 'WORLD': 1, 'ROBOT': 2}     # constantes de PointAt.srv


# [lp:efector-por-lado]
def efector_por_lado(y: float) -> str:
    """Brazo del lado del objeto: y > 0 es la izquierda del robot (marco TORSO)."""
    return 'LArm' if y > 0 else 'RArm'
# [/lp]


def _limitar(v: float, lim) -> float:
    return max(lim[0], min(lim[1], v))


def _canal(v) -> int:
    return max(0, min(255, int(v)))


# [lp:parse-color]
COLORES = {
    'white': (255, 255, 255), 'black': (0, 0, 0),
    'red': (255, 0, 0), 'green': (0, 255, 0), 'blue': (0, 0, 255),
    'yellow': (255, 255, 0), 'cyan': (0, 255, 255), 'magenta': (255, 0, 255),
    'orange': (255, 165, 0), 'purple': (128, 0, 128), 'pink': (255, 192, 203),
    'violet': (148, 0, 211), 'brown': (165, 42, 42),
    'blanco': (255, 255, 255), 'negro': (0, 0, 0),
    'rojo': (255, 0, 0), 'verde': (0, 255, 0), 'azul': (0, 0, 255),
    'amarillo': (255, 255, 0), 'cian': (0, 255, 255),
    'naranja': (255, 165, 0), 'morado': (128, 0, 128), 'rosado': (255, 192, 203),
    'violeta': (148, 0, 211), 'marron': (165, 42, 42), 'marrón': (165, 42, 42),
}


def _parse_color(val) -> tuple:
    """Peña: nombre (inglés o español), #rrggbb, [r, g, b] o {r, g, b}, en 0–1 o 0–255."""
    blanco = (255, 255, 255)
    if val is None:
        return blanco
    if isinstance(val, str):
        s = val.strip().lower()
        if s.startswith('#') and len(s) == 7:
            try:
                return (int(s[1:3], 16), int(s[3:5], 16), int(s[5:7], 16))
            except ValueError:
                return blanco
        return COLORES.get(s, blanco)
    if isinstance(val, (list, tuple)) and len(val) == 3:
        vals = val
    elif isinstance(val, dict):
        vals = (val.get('r', val.get('red', 255)), val.get('g', val.get('green', 255)),
                val.get('b', val.get('blue', 255)))
    else:
        return blanco
    try:
        r, g, b = (float(x) for x in vals)
    except (TypeError, ValueError):
        return blanco
    if 0.0 <= r <= 1.0 and 0.0 <= g <= 1.0 and 0.0 <= b <= 1.0:
        r, g, b = r * 255.0, g * 255.0, b * 255.0
    return (int(r), int(g), int(b))
# [/lp]


def cargar_config(path) -> ConfigRenderer:
    import yaml
    with open(path, encoding='utf-8') as f:
        return ConfigRenderer.desde_dict(yaml.safe_load(f) or {})
