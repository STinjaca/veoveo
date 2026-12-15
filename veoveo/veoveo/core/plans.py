"""Plantillas de planes (docs/diseno.md § game_manager › Planes).

Convierte un `fsm.Plan` (tipo + datos) en el plan JSON del `behavior_renderer`,
con el formato de Peña: `{"meta": {"plan_id"}, "actions": [...]}`.

Acciones que usa. Las de Peña: `say`, `set_leds`, `point_at`, `play_animation`.
Las nuevas, que el renderer implementa en la fase 3: `look_at`, `wait`,
`breathing` y `eyes_spin`.
- `{"type": "say", "text", "language": "es", "animated": false, "async": false}`
  (`async: false` para que `plan_done` llegue cuando el robot terminó de hablar).
- `{"type": "set_leds", "color"}`: ojos (FaceLeds).
- `{"type": "look_at", "yaw", "pitch", "t"}`
- `{"type": "point_at", "x", "y", "z", "effector", "frame"}`
- `{"type": "wait", "s"}`
- `{"type": "play_animation", "nombre"}`: gesto con un nombre lógico (`ANIMACIONES`); la
  ruta real de NAOqi está en `config/renderer.yaml` › `animaciones`.
- `{"type": "breathing", "enabled"}`: respiración del modo de vida (micro-movimientos).
- `{"type": "eyes_spin", "color", "t"}`: ojos girando mientras piensa (no detiene la cola).

Expresividad (docs/diseno.md § Expresividad del robot). Dos reglas que prueba
`test_expresividad.py`: las plantillas no dependen del modo (llm o guion), y antes
de Revelar ningún plan mira (`look_at`) ni señala (`point_at`) el objeto. La
respiración se apaga antes de mover la cabeza o el brazo y se enciende al quedar
esperando (turno abierto, juez pensando, Retiro).

`calibration` es el contenido de `config/calibration.yaml`. Si falta la pose de
un objeto (por ejemplo, el de reserva sin calibrar), el plan omite el `look_at`
o el `point_at` en lugar de fallar.

Modo nombres: el plan de la FSM trae `participante` (un id), nunca el nombre. El
`PlanBuilder` lo resuelve con `voz_participante` (en memoria, la lista de la FSM) y lo
pone en la frase aquí, después de los filtros de pistas y reacciones: el LLM y el
registro nunca lo ven. Solo el plan JSON para el renderer lleva el nombre.
"""

import re
from typing import Callable, Optional

from veoveo.core.guion import articulo  # noqa: F401 — lo usan las plantillas
from veoveo.core.catalog import Catalog, CatalogObject
from veoveo.core.frases import MARCA_NOMBRE
from veoveo.core.fsm import Plan

LOOK_T = 0.8          # s que tarda el giro de cabeza
# Ojos por momento del juego: nombres lógicos; el color de cada uno va en
# config/renderer.yaml › ojos.colores (si falta, el renderer usa blanco).
LED_NORMAL = 'normal'
LED_CORO = 'coro'
LED_PISTA = 'pista'
LED_TURNO = 'turno'
LED_ESCUCHA = 'escucha'
LED_PENSANDO = 'pensando'
LED_FALLO = 'fallo'
LED_ACIERTO = 'acierto'
LED_REVELAR = 'revelar'
EYES_SPIN_S = 1.5
ESCUCHA_PITCH = 0.12  # rad que inclina la cabeza (hacia abajo) al escuchar, sobre la pose de la clase

# Gestos por momento, con nombre lógico. El behavior_renderer los traduce a la ruta
# de NAOqi con config/renderer.yaml › animaciones, que se verifica en Orion.
ANIMACIONES = ('coro', 'anuncio', 'acierto')

FRASES = {
    'veo_veo': 'Veo veo,',   # en Orion, con punto final el TTS recorta la última sílaba
    'una_cosita': 'Una cosita.',
    'pista_color': 'Es {valor}.',
    'pista_forma': 'Es {valor}.',
    'pista_material': 'Es {valor}.',
    'pista_uso': 'Es {valor}.',        # "para jugar"; si el uso es "se come", va tal cual
    'pista_letra': 'Empieza con la letra {valor}.',
    'otra_pista': 'Otra pista: ',
    'no_es': 'No es eso. ',
    'turno': 'Puesto {seat}, ¿qué es?',
    'turno_sin_nombre': 'Te toca, ¿qué es?',   # modo nombres, si el id ya no está en la lista
    'muy_bien': '¡Muy bien!',
    'revelar_acierto': '¡Sí, era {articulo} {nombre}!',
    'revelar': 'Era {articulo} {nombre}.',
    'revelar_tiempo': 'Se acabó el tiempo. Era {articulo} {nombre}.',
    'perdon': 'Perdón, me equivoqué. ',
    'correccion_pista': 'La pista es otra: {texto}',
    'correccion_acierto': '¡Sí lo adivinaron! Era {articulo} {nombre}.',
    'correccion_fallo': 'No era la respuesta correcta. Era {articulo} {nombre}.',
}


def say(text: str) -> dict:
    return {'type': 'say', 'text': text, 'language': 'es', 'animated': False, 'async': False}


def leds(color: str) -> dict:
    return {'type': 'set_leds', 'color': color}


def wait(s: float) -> dict:
    return {'type': 'wait', 's': float(s)}


# [lp:asentar]
# En Orion la cabeza empieza a moverse ~0,9 s después de la orden (0,7–1,1 s) y llega a
# los ~1,8–2 s, pero el renderer da el look_at por hecho a los `t` segundos (0,8 s): sin
# esta espera, la foto del barrido salía de la zona anterior. Solo los planes que
# terminan en una foto la llevan; las pistas no, porque están en la ruta mute → voz.
ASENTAR_S = 1.5


def asentar(s: float) -> list:
    """La espera para que la cabeza llegue y la cámara entregue un frame nuevo."""
    return [wait(s)] if s > 0 else []
# [/lp]


def breathing(enabled: bool) -> dict:
    return {'type': 'breathing', 'enabled': bool(enabled)}


def animation(momento: str) -> dict:
    if momento not in ANIMACIONES:
        raise KeyError(momento)
    return {'type': 'play_animation', 'nombre': momento}


def eyes_spin(color: str = LED_NORMAL, t: float = EYES_SPIN_S) -> dict:
    return {'type': 'eyes_spin', 'color': color, 't': float(t)}


def go_to_posture(nombre: str) -> dict:
    """Postura de NAOqi (formato del behavior_renderer de Peña): Stand, Sit, ..."""
    return {'type': 'go_to_posture', 'name': nombre}


def look_at(pose: Optional[dict], t: float = LOOK_T) -> list:
    if not pose:
        return []
    return [{'type': 'look_at', 'yaw': float(pose['yaw']), 'pitch': float(pose['pitch']), 't': t}]


# [lp:point-at]
def point_at(punto: Optional[dict]) -> list:
    """`point_at` con el brazo del lado del objeto: LArm si y > 0 (izquierda del robot)."""
    if not punto:
        return []
    y = float(punto['y'])
    return [{'type': 'point_at', 'x': float(punto['x']), 'y': y, 'z': float(punto['z']),
             'effector': 'LArm' if y > 0 else 'RArm', 'frame': 'TORSO'}]
# [/lp]


def _pose_clase(cal: dict) -> Optional[dict]:
    """Hacia dónde mira el robot para hablarle a la clase: `clase` o la zona centro."""
    return cal.get('clase') or (cal.get('zonas') or {}).get('centro')


def _pose_escucha(cal: dict) -> Optional[dict]:
    """La pose de la clase con la cabeza un poco inclinada."""
    clase = _pose_clase(cal)
    if not clase:
        return None
    return {'yaw': clase['yaw'], 'pitch': clase['pitch'] + ESCUCHA_PITCH}


def _texto_pista(tipo: str, texto: str) -> str:
    if tipo == 'uso' and texto.lower().startswith('se '):
        return texto[0].upper() + texto[1:] + '.'
    return FRASES[f'pista_{tipo}'].format(valor=texto)


# [lp:nombre-en-frase]
def vocativo(frase: str, voz: str) -> str:
    """Pone el nombre antes de la puntuación final: '¡Muy bien!' → '¡Muy bien, Ana!'."""
    f = frase.rstrip()
    m = re.search(r'[.!?…]+$', f)
    if not m:
        return f'{f}, {voz}.'
    return f'{f[:m.start()].rstrip(" ,")}, {voz}{m.group(0)}'
# [/lp]


class PlanBuilder:

    def __init__(self, catalog: Catalog, calibration: Optional[dict] = None,
                 voz_participante: Optional[Callable[[int], Optional[str]]] = None,
                 asentar_s: float = ASENTAR_S):
        self.catalog = catalog
        # Espera tras el look_at de una foto (vision.asentar_s): ver ASENTAR_S.
        self.asentar_s = max(0.0, float(asentar_s))
        self.cal = calibration or {}
        # Modo nombres: id → lo que dice el TTS (pronunciación o nombre). Solo en memoria.
        self.voz_participante = voz_participante or (lambda _pid: None)

    # [lp:anuncio-nombre]
    def _voz(self, d: dict) -> Optional[str]:
        pid = d.get('participante')
        return None if pid is None else self.voz_participante(pid)

    def _anuncio(self, d: dict) -> str:
        anuncio = d.get('anuncio') or FRASES['turno'].format(seat=d['seat'])
        if MARCA_NOMBRE not in anuncio:
            return anuncio
        voz = self._voz(d)
        return anuncio.replace(MARCA_NOMBRE, voz) if voz else FRASES['turno_sin_nombre']
    # [/lp]

    def build(self, plan: Plan) -> dict:
        actions = getattr(self, f'_{plan.tipo}')(plan.datos)
        return {'meta': {'plan_id': plan.plan_id, 'tipo': plan.tipo}, 'actions': actions}

    def mirar(self, plan_id: str, zona: str) -> dict:
        """Plan de una pose del barrido (lo arma el nodo, que orquesta el barrido)."""
        pose = (self.cal.get('zonas') or {}).get(zona)
        return {'meta': {'plan_id': plan_id, 'tipo': 'mirar', 'zona': zona},
                'actions': [breathing(False), *look_at(pose), *asentar(self.asentar_s)]}

    # --- plantillas -----------------------------------------------------------

    def _coro(self, d: dict) -> list:
        pausa = d.get('pausa_s', 2.0)
        intro = [say(d['intro'])] if d.get('intro') else []
        return [breathing(False), leds(LED_CORO), *look_at(_pose_clase(self.cal)), *intro,
                animation('coro'), say(FRASES['veo_veo']), wait(pausa),
                animation('coro'), say(FRASES['una_cosita']), wait(pausa)]

    def _pista(self, d: dict) -> list:
        # La pista del LLM ya es una frase; la de la ficha se arma con la plantilla.
        texto = d['texto'] if d.get('fuente') == 'llm' else _texto_pista(d['tipo'], d['texto'])
        prefijo = ''
        if d.get('reaccion'):
            prefijo += d['reaccion'].rstrip() + ' '
        elif d.get('tras_fallo'):
            prefijo += FRASES['no_es']
        if d['k'] > 1:
            prefijo += FRASES['otra_pista']
            texto = texto[0].lower() + texto[1:]
        return [breathing(False), leds(LED_PISTA), *look_at(_pose_clase(self.cal)),
                say(prefijo + texto)]

    def _turno(self, d: dict) -> list:
        if d.get('reaccion'):
            prefijo = d['reaccion'].rstrip() + ' '
        else:
            prefijo = FRASES['no_es'] if d.get('tras_fallo') else ''
        anuncio = self._anuncio(d)
        # Gesto abierto hacia la clase; nunca señala a un estudiante. Luego espera respirando.
        fallo = d.get('tras_fallo') or (d.get('reaccion') and not d.get('es_regreso'))
        color = LED_FALLO if fallo else LED_TURNO
        return [leds(color), animation('anuncio'), say(prefijo + anuncio), breathing(True)]

    # [lp:plan-escuchando]
    def _escuchando(self, d: dict) -> list:
        """Unmute: inclina la cabeza hacia la clase y pone los ojos en color de escucha."""
        return [breathing(False), *look_at(_pose_escucha(self.cal), t=0.5), leds(LED_ESCUCHA)]
    # [/lp]

    # [lp:plan-pensando]
    def _pensando(self, d: dict) -> list:
        """Mute: ojos girando mientras el juez decide; disimula su latencia."""
        frase = [say(d['frase'])] if d.get('frase') else []
        # Sin breathing(True) al final: el plan que sigue (juicio) lo apagaba a los pocos ms.
        return [eyes_spin(LED_PENSANDO), *frase]
    # [/lp]

    # [lp:plan-revelar]
    def _revelar(self, d: dict) -> list:
        obj = self.catalog.get(d['objeto'])
        nombre = {'articulo': articulo(obj), 'nombre': obj.nombre}
        if d.get('acierto'):
            frase = FRASES['revelar_acierto']
        elif d.get('motivo') == 'tiempo':
            frase = FRASES['revelar_tiempo']
        else:
            frase = FRASES['revelar']
        celebra = (d['reaccion'].rstrip() + ' ') if d.get('acierto') and d.get('reaccion') else ''
        voz = self._voz(d) if d.get('acierto') else None
        if voz:   # modo nombres: "¡Muy bien, Ana!"
            celebra = vocativo(celebra or FRASES['muy_bien'], voz) + ' '
        texto = (FRASES['perdon'] if d.get('correccion') else '') + celebra + frase.format(**nombre)
        cal_obj = (self.cal.get('objetos') or {}).get(obj.id) or {}
        senalar = [*look_at(cal_obj.get('mirar')), *point_at(cal_obj.get('punto'))]
        if d.get('acierto'):
            # Primero se celebra (ojos verdes, frase y gesto) y después se señala: en Orion,
            # con el verde y el gesto al final, la celebración llegaba 16 s tarde.
            return [breathing(False), leds(LED_ACIERTO), say(texto), animation('acierto'),
                    *senalar, breathing(True)]
        return [breathing(False), leds(LED_REVELAR), say(texto), *senalar, breathing(True)]
    # [/lp]

    def _correccion(self, d: dict) -> list:
        if 'texto' in d:   # pista vetada
            pista = _texto_pista(d['tipo'], d['texto'])
            return [say(FRASES['perdon'] + FRASES['correccion_pista'].format(texto=pista))]
        obj = self.catalog.get(d['objeto'])
        nombre = {'articulo': articulo(obj), 'nombre': obj.nombre}
        if d.get('acierto'):
            return [say(FRASES['perdon'] + FRASES['correccion_acierto'].format(**nombre)),
                    leds(LED_ACIERTO), animation('acierto')]
        return [say(FRASES['perdon'] + FRASES['correccion_fallo'].format(**nombre)),
                leds(LED_NORMAL)]

    def _muletilla(self, d: dict) -> list:
        """Solo voz: los LEDs de pensando siguen girando."""
        return [say(d['texto'])]

    def _postura(self, d: dict) -> list:
        """Sentarse apaga antes la respiración, que solo corre de pie."""
        if d['nombre'] == 'Sit':
            return [breathing(False), go_to_posture('Sit')]
        return [go_to_posture(d['nombre'])]

    def _repetir(self, d: dict) -> list:
        """Vuelve a decir un plan. Con `regreso` (el juego se reanudó solo tras perder la
        conexión con el robot), la frase de regreso va antes, como una reacción."""
        datos = {k: v for k, v in d.items()
                 if k not in ('tipo_original', 'reaccion', 'regreso')}
        datos['tras_fallo'] = False
        if d.get('regreso'):
            datos['intro' if d['tipo_original'] == 'coro' else 'reaccion'] = d['regreso']
            datos['es_regreso'] = True
        return getattr(self, f'_{d["tipo_original"]}')(datos)
