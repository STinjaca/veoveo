"""Plantillas de planes (docs/diseno.md § game_manager › Planes).

Convierte un `fsm.Plan` (tipo + datos) en el plan JSON del `behavior_renderer`,
con el formato de Peña: `{"meta": {"plan_id"}, "actions": [...]}`.

Acciones que usa (las de Peña, más `look_at` y `wait`, que agrega la fase 3):
- `{"type": "say", "text", "language": "es", "animated": false, "async": false}`
  (`async: false` para que `plan_done` llegue cuando el robot terminó de hablar).
- `{"type": "set_leds", "color"}`
- `{"type": "look_at", "yaw", "pitch", "t"}`
- `{"type": "point_at", "x", "y", "z", "effector", "frame"}`
- `{"type": "wait", "s"}`

`calibration` es el contenido de `config/calibration.yaml`. Si falta la pose de
un objeto (por ejemplo, el de reserva sin calibrar), el plan omite el `look_at`
o el `point_at` en lugar de fallar.
"""

from typing import Optional

from veoveo.core.catalog import Catalog, CatalogObject
from veoveo.core.fsm import Plan

LOOK_T = 0.8          # s que tarda el giro de cabeza
LED_NORMAL = 'blanco'
LED_ACIERTO = 'verde'

FRASES = {
    'veo_veo': 'Veo, veo.',
    'una_cosita': 'Una cosita.',
    'pista_color': 'Es {valor}.',
    'pista_forma_material': 'Es {valor}.',
    'pista_letra': 'Empieza con la letra {valor}.',
    'otra_pista': 'Otra pista: ',
    'no_es': 'No es eso. ',
    'turno': 'Puesto {seat}, ¿qué es?',
    'revelar_acierto': '¡Sí, era {articulo} {nombre}!',
    'revelar': 'Era {articulo} {nombre}.',
    'revelar_tiempo': 'Se acabó el tiempo. Era {articulo} {nombre}.',
    'perdon': 'Perdón, me equivoqué. ',
    'correccion_pista': 'La pista es otra: {texto}',
    'correccion_acierto': '¡Sí lo adivinaron! Era {articulo} {nombre}.',
    'correccion_fallo': 'No era la respuesta correcta. Era {articulo} {nombre}.',
}


def articulo(obj: CatalogObject) -> str:
    """`articulo` del catálogo, o el y la según la terminación de la primera palabra."""
    if getattr(obj, 'articulo', ''):
        return obj.articulo
    return 'la' if obj.nombre.split()[0].lower().endswith('a') else 'el'


def say(text: str) -> dict:
    return {'type': 'say', 'text': text, 'language': 'es', 'animated': False, 'async': False}


def leds(color: str) -> dict:
    return {'type': 'set_leds', 'color': color}


def wait(s: float) -> dict:
    return {'type': 'wait', 's': float(s)}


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


def _texto_pista(tipo: str, texto: str) -> str:
    return FRASES[f'pista_{tipo}'].format(valor=texto)


class PlanBuilder:

    def __init__(self, catalog: Catalog, calibration: Optional[dict] = None):
        self.catalog = catalog
        self.cal = calibration or {}

    def build(self, plan: Plan) -> dict:
        actions = getattr(self, f'_{plan.tipo}')(plan.datos)
        return {'meta': {'plan_id': plan.plan_id, 'tipo': plan.tipo}, 'actions': actions}

    # --- plantillas -----------------------------------------------------------

    def _coro(self, d: dict) -> list:
        pausa = d.get('pausa_s', 2.0)
        intro = [say(d['intro'])] if d.get('intro') else []
        return [leds(LED_NORMAL), *look_at(_pose_clase(self.cal)), *intro,
                say(FRASES['veo_veo']), wait(pausa),
                say(FRASES['una_cosita']), wait(pausa)]

    def _pista(self, d: dict) -> list:
        texto = _texto_pista(d['tipo'], d['texto'])
        prefijo = ''
        if d.get('reaccion'):
            prefijo += d['reaccion'].rstrip() + ' '
        elif d.get('tras_fallo'):
            prefijo += FRASES['no_es']
        if d['k'] > 1:
            prefijo += FRASES['otra_pista']
            texto = texto[0].lower() + texto[1:]
        return [leds(LED_NORMAL), *look_at(_pose_clase(self.cal)), say(prefijo + texto)]

    def _turno(self, d: dict) -> list:
        if d.get('reaccion'):
            prefijo = d['reaccion'].rstrip() + ' '
        else:
            prefijo = FRASES['no_es'] if d.get('tras_fallo') else ''
        anuncio = d.get('anuncio') or FRASES['turno'].format(seat=d['seat'])
        return [say(prefijo + anuncio)]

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
        texto = (FRASES['perdon'] if d.get('correccion') else '') + celebra + frase.format(**nombre)
        cal_obj = (self.cal.get('objetos') or {}).get(obj.id) or {}
        actions = [say(texto), *look_at(cal_obj.get('mirar')), *point_at(cal_obj.get('punto'))]
        if d.get('acierto'):
            actions.append(leds(LED_ACIERTO))
        return actions
    # [/lp]

    def _correccion(self, d: dict) -> list:
        if 'texto' in d:   # pista vetada
            pista = _texto_pista(d['tipo'], d['texto'])
            return [say(FRASES['perdon'] + FRASES['correccion_pista'].format(texto=pista))]
        obj = self.catalog.get(d['objeto'])
        nombre = {'articulo': articulo(obj), 'nombre': obj.nombre}
        if d.get('acierto'):
            return [say(FRASES['perdon'] + FRASES['correccion_acierto'].format(**nombre)),
                    leds(LED_ACIERTO)]
        return [say(FRASES['perdon'] + FRASES['correccion_fallo'].format(**nombre)),
                leds(LED_NORMAL)]

    def _repetir(self, d: dict) -> list:
        datos = {k: v for k, v in d.items() if k not in ('tipo_original', 'reaccion')}
        datos['tras_fallo'] = False
        return getattr(self, f'_{d["tipo_original"]}')(datos)
