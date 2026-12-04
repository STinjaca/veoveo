"""Cámara de Orion en la vista del operador, sin ROS.

Tres cosas para que el operador vea qué ve el robot y calibre antes de la sesión:

- Miniaturas del último barrido, una por zona, con las cajas de lo detectado
  (`mensaje_barrido`, tópico `/veoveo/barrido`). Las publica el `vision_node`
  después de cada `Detect` de zona.
- Vista en vivo a baja frecuencia, solo mientras la consola la renueva
  (`VistaEnVivo`, tópicos `/veoveo/camara_cmd` y `/veoveo/camara_vista`).
- Mover la cabeza a una zona y probar la detección en una zona fuera de una
  ronda (`ControlCamara`, comandos `mirar_zona` y `probar_deteccion` de
  `/veoveo/control`, que atiende el `game_manager`).

Las imágenes solo viajan en memoria a la vista del operador: ningún nodo las
escribe a disco y el `event_logger` no se suscribe a estos tópicos (RNF4).
Todo se apaga con `consola.camara: false` en session.yaml.
"""

import base64
from dataclasses import dataclass
from typing import Callable, Optional

from veoveo.core.plans import asentar, breathing, look_at

ZONAS_CAMARA = ('izquierda', 'centro', 'derecha')
DESTINOS_MIRAR = ZONAS_CAMARA + ('clase',)

CMD_MIRAR = 'mirar_zona'
CMD_PROBAR = 'probar_deteccion'
COMANDOS = (CMD_MIRAR, CMD_PROBAR)

# Estados de la máquina de estados (fsm.py); se repiten como texto para no
# importar la FSM desde aquí.
_INICIO, _FIN, _RETIRO = 'inicio', 'fin_sesion', 'retiro'
_VISION = ('barrido', 'eleccion')


# [lp:camara-config]
@dataclass
class ConfigCamara:
    """`consola` de session.yaml. Sin la sección, todo encendido con estos valores."""
    habilitada: bool = True
    miniatura_px: int = 480         # lado mayor de las miniaturas del barrido
    vista_px: int = 320             # lado mayor de la vista en vivo
    vista_fps: float = 2.0
    vista_renovar_s: float = 45.0   # sin renovación de la consola en este plazo, se apaga
    vista_max_s: float = 300.0      # tope desde que se encendió, aunque se renueve
    calidad_jpeg: int = 70
    prueba_intervalo_s: float = 10.0  # mínimo entre dos pruebas de detección (cuota)
    plan_timeout_s: float = 15.0    # sin plan_done del movimiento: se da por fallido

    def __post_init__(self):
        if self.miniatura_px < 32 or self.vista_px < 32:
            raise ValueError('consola: miniatura_px y vista_px deben ser >= 32')
        if not 0 < self.vista_fps <= 10:
            raise ValueError('consola.vista_fps debe estar entre 0 y 10')
        if not 1 <= self.calidad_jpeg <= 100:
            raise ValueError('consola.calidad_jpeg debe estar entre 1 y 100')
        if self.vista_renovar_s <= 0 or self.vista_max_s <= 0 or self.plan_timeout_s <= 0:
            raise ValueError('consola: los plazos deben ser positivos')
        if self.prueba_intervalo_s < 0:
            raise ValueError('consola.prueba_intervalo_s no puede ser negativo')

    @classmethod
    def from_session(cls, session: dict) -> 'ConfigCamara':
        c = (session or {}).get('consola') or {}
        if not isinstance(c, dict):
            raise ValueError('consola debe ser un diccionario')
        d = cls()
        return cls(
            habilitada=bool(c.get('camara', d.habilitada)),
            miniatura_px=int(c.get('miniatura_px', d.miniatura_px)),
            vista_px=int(c.get('vista_px', d.vista_px)),
            vista_fps=float(c.get('vista_fps', d.vista_fps)),
            vista_renovar_s=float(c.get('vista_renovar_s', d.vista_renovar_s)),
            vista_max_s=float(c.get('vista_max_s', d.vista_max_s)),
            calidad_jpeg=int(c.get('calidad_jpeg', d.calidad_jpeg)),
            prueba_intervalo_s=float(c.get('prueba_intervalo_s', d.prueba_intervalo_s)),
            plan_timeout_s=float(c.get('plan_timeout_s', d.plan_timeout_s)),
        )
# [/lp]


# ------------------------------------------------------------------ mensajes

def dimensiones_miniatura(ancho: int, alto: int, lado_max: int) -> tuple:
    """(ancho, alto) con el lado mayor en `lado_max`, sin agrandar nunca."""
    if ancho <= 0 or alto <= 0:
        raise ValueError('dimensiones inválidas')
    escala = min(1.0, lado_max / max(ancho, alto))
    return max(1, round(ancho * escala)), max(1, round(alto * escala))


def caja_valida(box) -> Optional[list]:
    """`[ymin, xmin, ymax, xmax]` en 0–1000, recortada al rango, o None si no sirve."""
    if not (isinstance(box, (list, tuple)) and len(box) == 4):
        return None
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in box):
        return None
    ymin, xmin, ymax, xmax = (int(round(min(1000, max(0, v)))) for v in box)
    if ymin >= ymax or xmin >= xmax:
        return None
    return [ymin, xmin, ymax, xmax]


def _b64(jpeg: Optional[bytes]) -> Optional[str]:
    return base64.b64encode(jpeg).decode('ascii') if jpeg else None


# [lp:mensaje-barrido]
def mensaje_barrido(zona: str, jpeg: Optional[bytes], ancho: Optional[int],
                    alto: Optional[int], detecciones, ts: str,
                    error: Optional[str] = None) -> dict:
    """Mensaje de `/veoveo/barrido` para una zona.

    `detecciones` son las `Detection` del proveedor (o dicts con `id`, `visible`,
    `box_2d`). Solo van las visibles; una visible sin caja válida va con
    `box_2d: null` para que el operador la vea en la lista aunque no se dibuje.
    Sin frame (cámara caída o proveedor mock sin robot), `jpeg_b64` es null y la
    consola dibuja las cajas sobre un fondo vacío. Si la detección falló, `error`
    lo dice y la imagen va sin cajas."""
    dets = []
    for d in detecciones or []:
        get = d.get if isinstance(d, dict) else lambda k, _d=d: getattr(_d, k, None)
        if not get('visible'):
            continue
        dets.append({'id': str(get('id')), 'box_2d': caja_valida(get('box_2d'))})
    return {'zona': zona, 'jpeg_b64': _b64(jpeg),
            'ancho': ancho if jpeg else None, 'alto': alto if jpeg else None,
            'detecciones': dets, 'error': error, 'ts': ts}
# [/lp]


def mensaje_vista(jpeg: Optional[bytes], ancho: Optional[int], alto: Optional[int],
                  restante_s: Optional[float], ts: str) -> dict:
    """Un cuadro de `/veoveo/camara_vista` mientras la vista está encendida."""
    return {'activa': True, 'jpeg_b64': _b64(jpeg),
            'ancho': ancho if jpeg else None, 'alto': alto if jpeg else None,
            'restante_s': None if restante_s is None else round(restante_s, 1),
            'motivo': None if jpeg else 'sin_frame', 'ts': ts}


def mensaje_vista_apagada(motivo: str, ts: str) -> dict:
    return {'activa': False, 'jpeg_b64': None, 'motivo': motivo, 'ts': ts}


# ------------------------------------------------------------------ vista en vivo

# [lp:vista-en-vivo]
class VistaEnVivo:
    """Vista en vivo bajo demanda, con apagado automático.

    La consola manda `encender()` cada pocos segundos mientras el interruptor está
    encendido. Si deja de renovarla `renovar_s` segundos (pestaña cerrada, red
    caída), o pasan `max_s` desde que se encendió, se apaga sola: el robot no se
    queda transmitiendo. `tick()` lo llama el nodo con un timer y dice qué hacer:
    `('frame', restante_s)`, `('apagar', motivo)` o `None`."""

    def __init__(self, fps: float, renovar_s: float, max_s: float,
                 clock: Callable[[], float]):
        self.periodo = 1.0 / fps
        self.renovar_s = renovar_s
        self.max_s = max_s
        self.clock = clock
        self._desde: Optional[float] = None     # encendida desde
        self._renovada: Optional[float] = None  # última renovación
        self._ultimo_frame: Optional[float] = None
        self._motivo: Optional[str] = None      # apagado pendiente de avisar

    @property
    def activa(self) -> bool:
        return self._desde is not None

    def encender(self):
        ahora = self.clock()
        if self._desde is None:
            self._desde = ahora
            self._ultimo_frame = None
        self._renovada = ahora
        self._motivo = None

    def apagar(self, motivo: str = 'apagada'):
        if self._desde is not None:
            self._motivo = motivo
        self._desde = self._renovada = self._ultimo_frame = None

    def restante_s(self) -> Optional[float]:
        if self._desde is None:
            return None
        ahora = self.clock()
        return max(0.0, min(self._renovada + self.renovar_s, self._desde + self.max_s) - ahora)

    def tick(self) -> Optional[tuple]:
        if self._desde is None:
            if self._motivo:
                motivo, self._motivo = self._motivo, None
                return ('apagar', motivo)
            return None
        ahora = self.clock()
        if ahora - self._desde >= self.max_s:
            self.apagar('maximo')
            return self.tick()
        if ahora - self._renovada >= self.renovar_s:
            self.apagar('sin_renovar')
            return self.tick()
        # Un margen pequeño: el timer del nodo corre al mismo periodo y no debe
        # saltarse cuadros por unos milisegundos de diferencia.
        if self._ultimo_frame is None or ahora - self._ultimo_frame >= self.periodo * 0.9:
            self._ultimo_frame = ahora
            return ('frame', self.restante_s())
        return None
# [/lp]


# ------------------------------------------------------------------ límites y permisos

class LimiteFrecuencia:
    """Como mucho una vez cada `intervalo_s` (las pruebas de detección gastan cuota)."""

    def __init__(self, intervalo_s: float, clock: Callable[[], float]):
        self.intervalo_s = intervalo_s
        self.clock = clock
        self._ultimo: Optional[float] = None

    def espera_s(self) -> float:
        if self._ultimo is None:
            return 0.0
        return max(0.0, self.intervalo_s - (self.clock() - self._ultimo))

    def intentar(self) -> bool:
        if self.espera_s() > 0:
            return False
        self._ultimo = self.clock()
        return True


# [lp:permiso-camara]
def permiso(cmd: str, estado: str, pausado: bool) -> tuple:
    """(ok, motivo) para mover la cabeza o probar la detección desde la consola.

    - Nunca en Barrido ni en Elección: ahí la cabeza y la cámara son de la visión,
      aunque la sesión esté en pausa (el barrido lo orquesta el nodo y no se pausa).
    - Mover la cabeza: antes de iniciar, al terminar o en pausa.
    - Probar la detección: antes de iniciar, al terminar o en pausa durante el
      Retiro. Con una pista o un intento en juego no hay visión (RNF2), ni en pausa.
    """
    if estado in _VISION:
        return False, 'No durante el barrido ni la elección: la cabeza la mueve la visión.'
    libre = estado in (_INICIO, _FIN)
    if cmd == CMD_MIRAR:
        if libre or pausado:
            return True, None
        return False, 'Solo fuera de una ronda: antes de iniciar, en pausa o al terminar.'
    if cmd == CMD_PROBAR:
        if libre or (pausado and estado == _RETIRO):
            return True, None
        return False, ('Solo fuera de una ronda: antes de iniciar, al terminar o en pausa '
                       'durante el retiro (sin visión durante pistas e intentos, RNF2).')
    return False, f'Comando de cámara desconocido: {cmd}'
# [/lp]


@dataclass
class Pedido:
    cmd: str
    zona: str
    plan_id: str
    t0: float
    quien: Optional[str] = None


@dataclass
class Decision:
    ok: bool
    motivo: Optional[str] = None
    pedido: Optional[Pedido] = None
    pose: Optional[dict] = None


def pose_destino(destino: str, cal: dict) -> Optional[dict]:
    """La pose de una zona de la calibración, o la de la clase (con el centro de respaldo)."""
    zonas = cal.get('zonas') or {}
    if destino == 'clase':
        return cal.get('clase') or zonas.get('centro')
    return zonas.get(destino)


# [lp:control-camara]
class ControlCamara:
    """Pedidos de cámara del operador en el `game_manager`: valida, arma el plan
    que mueve la cabeza y sigue el pedido hasta su `plan_done` (y, en la prueba,
    hasta la respuesta del `Detect`). Uno a la vez."""

    def __init__(self, cfg: ConfigCamara, cal: dict, clock: Callable[[], float]):
        self.cfg = cfg
        self.cal = cal or {}
        self.clock = clock
        self.limite = LimiteFrecuencia(cfg.prueba_intervalo_s, clock)
        self.pendiente: Optional[Pedido] = None
        self.cabeza_movida = False   # en pausa: al reanudar, la cabeza vuelve a la clase
        self._seq = 0

    def pedir(self, cmd: str, zona, estado: str, pausado: bool,
              quien: Optional[str] = None) -> Decision:
        if not self.cfg.habilitada:
            return Decision(False, 'La cámara de la consola está apagada (consola.camara: false).')
        if cmd not in COMANDOS:
            return Decision(False, f'Comando de cámara desconocido: {cmd}')
        destinos = DESTINOS_MIRAR if cmd == CMD_MIRAR else ZONAS_CAMARA
        if zona not in destinos:
            return Decision(False, f'Zona inválida: {zona!r}; una de {", ".join(destinos)}.')
        ok, motivo = permiso(cmd, estado, pausado)
        if not ok:
            return Decision(False, motivo)
        if self.pendiente is not None:
            return Decision(False, 'Hay otro movimiento o prueba en curso; espera a que termine.')
        pose = pose_destino(zona, self.cal)
        if not pose:
            return Decision(False, f'La calibración no tiene pose para {zona}.')
        if cmd == CMD_PROBAR and not self.limite.intentar():
            return Decision(False, f'Espera {self.limite.espera_s():.0f} s antes de otra prueba '
                                   '(cada una gasta una llamada a Gemini).')
        self._seq += 1
        pedido = Pedido(cmd, zona, f'camara-{self._seq}', self.clock(), quien)
        self.pendiente = pedido
        if pausado and estado not in (_INICIO, _FIN):
            self.cabeza_movida = True
        return Decision(True, pedido=pedido, pose=pose)

    def plan_terminado(self, plan_id: str) -> Optional[Pedido]:
        """El pedido cuyo plan terminó, o None si el plan no es de la cámara.
        Un `mirar_zona` termina aquí; una prueba sigue con el `Detect`."""
        p = self.pendiente
        if p is None or plan_id != p.plan_id:
            return None
        if p.cmd == CMD_MIRAR:
            self.pendiente = None
        return p

    def deteccion_terminada(self) -> Optional[Pedido]:
        p, self.pendiente = self.pendiente, None
        return p

    def vencido(self) -> Optional[Pedido]:
        """El pedido sin terminar después de `plan_timeout_s` (se suelta)."""
        p = self.pendiente
        if p is not None and self.clock() - p.t0 > self.cfg.plan_timeout_s:
            self.pendiente = None
            return p
        return None

    def al_reanudar(self) -> Optional[dict]:
        """Si el operador movió la cabeza en pausa, la pose de la clase para volver."""
        if not self.cabeza_movida:
            return None
        self.cabeza_movida = False
        return pose_destino('clase', self.cal)
# [/lp]


def plan_camara(pedido: Pedido, pose: dict, asentar_s: float = 0.0) -> dict:
    """Plan del renderer para un pedido. `mirar_zona` solo mueve la cabeza; la prueba
    apaga además la respiración, como el barrido, y espera `asentar_s` a que la cabeza
    llegue antes de la foto (plans.ASENTAR_S)."""
    if pedido.cmd == CMD_PROBAR:
        acciones = [breathing(False)] + look_at(pose) + asentar(asentar_s)
    else:
        acciones = look_at(pose)
    return {'meta': {'plan_id': pedido.plan_id, 'tipo': 'camara', 'zona': pedido.zona},
            'actions': acciones}


def plan_volver(plan_id: str, pose: dict) -> dict:
    """Al reanudar tras mover la cabeza en pausa: vuelve a mirar a la clase."""
    return {'meta': {'plan_id': plan_id, 'tipo': 'camara', 'zona': 'clase'},
            'actions': look_at(pose)}


def respuesta(cmd: str, zona, ok: bool, motivo: Optional[str], ts: str, **extra) -> dict:
    """Mensaje de `/veoveo/camara_resp` para la consola del operador."""
    return {'cmd': cmd, 'zona': zona, 'ok': ok, 'motivo': motivo, 'ts': ts, **extra}
