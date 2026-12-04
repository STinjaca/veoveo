"""Núcleo del behavior_renderer (core/renderer.py) contra un robot falso.

`RobotFalso` registra cada llamada con el instante del reloj falso, y su `say`
puede bloquear (avanza el reloj lo que dura la frase) o solo encolar (vuelve de
inmediato). Así se prueban las dos estrategias de fin de frase sin dormir.
"""

import json
import time

import pytest

from veoveo.core.renderer import (ConfigRenderer, FinBloqueante, FinPorDuracion, GiroOjos,
                                  Renderer, Resultado, Robot, _parse_color, cuadros_giro,
                                  efector_por_lado, estimar_habla_s)


class RelojFalso:
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def sleep(self, s):
        if s > 0:
            self.t += s


class RobotFalso(Robot):
    """Registra (t, acción, datos). `say_bloquea`: el servicio vuelve al terminar la frase."""

    def __init__(self, reloj, say_bloquea=True, palabras_por_s=3.0, fallan=()):
        self.reloj = reloj
        self.say_bloquea = say_bloquea
        self.pps = palabras_por_s
        self.fallan = set(fallan)
        self.llamadas = []
        self.habla = []          # (inicio, fin, texto): cuándo suena cada frase

    def _reg(self, accion, **datos):
        self.llamadas.append((self.reloj.now(), accion, datos))
        if accion in self.fallan:
            return Resultado(False, 'falla inyectada')
        return Resultado(True)

    def nombres(self):
        return [n for _, n, _ in self.llamadas]

    def datos(self, nombre):
        return [d for _, n, d in self.llamadas if n == nombre]

    def say(self, texto, idioma, animado, asincrono):
        r = self._reg('say', texto=texto, idioma=idioma, animado=animado, asincrono=asincrono)
        inicio = max([self.reloj.now()] + [f for _, f, _ in self.habla])  # el TTS encola
        dur = len(texto.split()) / self.pps
        self.habla.append((inicio, inicio + dur, texto))
        if self.say_bloquea:
            self.reloj.sleep(inicio + dur - self.reloj.now())
        return r

    def postura(self, nombre):
        return self._reg('postura', nombre=nombre)

    def leds(self, nombre, r, g, b, duracion):
        self._reg('leds', nombre=nombre, rgb=(r, g, b), duracion=duracion)

    # Acciones de las fases siguientes del renderer: los tests de cada una las usan.
    def cabeza(self, yaw, pitch, velocidad, t):
        self._reg('cabeza', yaw=yaw, pitch=pitch, velocidad=velocidad, t=t)

    def point_at(self, effector, x, y, z, frame, velocidad):
        return self._reg('point_at', effector=effector, x=x, y=y, z=z, frame=frame,
                         velocidad=velocidad)

    def mano(self, nombre, abierta):
        return self._reg('mano', nombre=nombre, abierta=abierta)

    def respiracion(self, grupo, activa):
        return self._reg('respiracion', grupo=grupo, activa=activa)

    def animacion(self, nombre):
        return self._reg('animacion', nombre=nombre)


class GiroFalso:
    """Registra el giro de ojos en lugar de correr su hilo."""

    def __init__(self, robot):
        self.robot = robot

    def iniciar(self, rgb, t):
        self.robot._reg('giro', rgb=rgb, t=t)

    def detener(self):
        self.robot._reg('giro_fin')


def hacer(cfg=None, **kw):
    reloj = RelojFalso()
    robot = RobotFalso(reloj, **kw)
    dones, progresos = [], []
    rend = Renderer(robot, ConfigRenderer.desde_dict(cfg or {}), reloj=reloj,
                    on_done=dones.append, on_progress=progresos.append, giro=GiroFalso(robot))
    return rend, robot, reloj, dones, progresos


def plan(pid, *actions):
    return json.dumps({'meta': {'plan_id': pid}, 'actions': list(actions)})


def say(text):
    return {'type': 'say', 'text': text, 'language': 'es', 'animated': False, 'async': False}


# --------------------------------------------------------------- cola y fin

def test_plan_done_al_vaciar_cada_plan_en_orden():
    rend, robot, reloj, dones, _ = hacer()
    assert rend.recibir(plan('p1', say('uno dos tres')))
    assert rend.recibir(plan('p2', say('cuatro')))
    assert rend.paso() and rend.paso() and not rend.paso()
    assert [d['plan_id'] for d in dones] == ['p1', 'p2']
    assert all(d['ok'] for d in dones)
    assert dones[0]['ms'] == 1000            # 3 palabras a 3 palabras/s


def test_un_plan_nuevo_no_vacia_la_cola():
    """Distinto de Peña: el game_manager espera el plan_done de cada plan."""
    rend, robot, *_, dones, _ = hacer()
    rend.recibir(plan('a', say('hola')))
    rend.recibir(plan('b', say('chao')))
    while rend.paso():
        pass
    assert [d['plan_id'] for d in dones] == ['a', 'b']
    assert [d['texto'] for d in robot.datos('say')] == ['hola', 'chao']


def test_plan_invalido_se_descarta():
    rend, *_ = hacer()
    assert not rend.recibir('{no es json')
    assert not rend.recibir('[1, 2]')
    assert not rend.recibir(json.dumps({'meta': {'plan_id': 'x'}}))
    assert not rend.paso()


def test_plan_con_say_suelto_como_en_pena():
    rend, robot, *_ = hacer()
    assert rend.recibir(json.dumps({'say': 'hola clase'}))
    rend.paso()
    assert robot.datos('say')[0]['texto'] == 'hola clase'


def test_accion_que_falla_no_detiene_el_plan_pero_da_ok_false():
    rend, robot, *_, dones, _ = hacer(fallan={'say'})
    rend.recibir(plan('p', say('uno'), {'type': 'set_leds', 'color': 'verde'}))
    rend.paso()
    assert robot.nombres() == ['say', 'giro_fin', 'leds']
    assert dones[0]['plan_id'] == 'p' and dones[0]['ok'] is False


def test_plan_done_cuenta_los_say_fallidos_con_su_error():
    rend, robot, *_, dones, _ = hacer(fallan={'say'})
    rend.recibir(plan('p', say('uno'), say('dos'), {'type': 'set_leds', 'color': 'verde'}))
    rend.paso()
    d = dones[0]
    assert (d['says'], d['say_fallidos'], d['say_error']) == (2, 2, 'falla inyectada')


def test_plan_done_sin_say_fallido():
    rend, robot, *_, dones, _ = hacer(fallan={'leds'})
    rend.recibir(plan('p', say('uno'), {'type': 'set_leds', 'color': 'verde'}))
    rend.paso()
    d = dones[0]
    assert (d['says'], d['say_fallidos'], d['say_error']) == (1, 0, None)
    rend.recibir(plan('q', {'type': 'wait', 's': 0.1}))
    rend.paso()
    assert (dones[1]['says'], dones[1]['say_fallidos']) == (0, 0)


def test_accion_desconocida_y_move_to_dan_ok_false():
    rend, robot, *_, dones, _ = hacer()
    rend.recibir(plan('p', {'type': 'move_to', 'x': 1}, {'type': 'bailar'}))
    rend.paso()
    assert robot.llamadas == [] and dones[0]['ok'] is False


# ---------------------------------------------------------------------- say

def test_say_siempre_sincrono_y_en_espanol():
    rend, robot, *_ = hacer()
    rend.recibir(plan('p', {'type': 'say', 'text': 'hola', 'language': 'es', 'async': True}))
    rend.paso()
    d = robot.datos('say')[0]
    assert d['asincrono'] is False and d['idioma'] == 'Spanish'


def test_habla_inicio_antes_del_primer_say_una_vez_por_plan():
    rend, robot, reloj, dones, progresos = hacer()
    rend.recibir(plan('p', {'type': 'set_leds', 'color': 'blanco'}, say('uno'), say('dos')))
    rend.recibir(plan('q', {'type': 'set_leds', 'color': 'azul'}))      # sin say: sin aviso
    rend.paso()
    rend.paso()
    assert progresos == [{'plan_id': 'p', 'evento': 'habla_inicio'}]


def test_estimar_habla():
    assert estimar_habla_s('a b c d e', 2.5, 0.3) == pytest.approx(2.3)


# [lp:test-fin-de-habla]
@pytest.mark.parametrize('estrategia,say_bloquea,pisa', [
    ('bloqueante', True, False),
    ('duracion', False, False),
    ('duracion', True, False),     # si say bloquea, la duración no suma espera de más
    ('bloqueante', False, True),   # say que solo encola: el plan acaba antes de que calle
])
def test_fin_de_habla(estrategia, say_bloquea, pisa):
    cfg = {'fin_de_habla': estrategia, 'habla': {'palabras_por_s': 2.5, 'margen_s': 0.3}}
    rend, robot, reloj, dones, _ = hacer(cfg, say_bloquea=say_bloquea, palabras_por_s=3.0)
    rend.recibir(plan('p', say('veo veo una cosita'), {'type': 'set_leds', 'color': 'verde'}))
    rend.paso()
    fin_frase = robot.habla[0][1]
    t_leds = robot.llamadas[-1][0]
    assert (t_leds < fin_frase) is pisa
    assert (reloj.now() < fin_frase) is pisa
    if estrategia == 'duracion':
        # Espera lo que sea mayor: la estimación (1,9 s) o lo que tardó el servicio.
        assert reloj.now() == pytest.approx(max(estimar_habla_s('a b c d', 2.5, 0.3), fin_frase))
# [/lp]


def test_estrategia_por_configuracion():
    assert isinstance(ConfigRenderer.desde_dict({}).estrategia_fin(), FinBloqueante)
    assert isinstance(ConfigRenderer.desde_dict({'fin_de_habla': 'duracion'}).estrategia_fin(),
                      FinPorDuracion)
    with pytest.raises(ValueError):
        ConfigRenderer.desde_dict({'fin_de_habla': 'magia'})


# ---------------------------------------------------------------- set_leds

def test_set_leds_colores_de_pena():
    rend, robot, *_ = hacer()
    rend.recibir(plan('p', {'type': 'set_leds', 'color': 'verde'},
                      {'type': 'eyes', 'color': '#0000ff', 'duration': 9},
                      {'type': 'set_leds', 'color': [1.0, 0.5, 0.0], 'name': 'ChestLeds'}))
    rend.paso()
    d = robot.datos('leds')
    assert d[0] == {'nombre': 'FaceLeds', 'rgb': (0, 255, 0), 'duracion': 0.5}
    assert d[1]['rgb'] == (0, 0, 255) and d[1]['duracion'] == 2.0
    assert d[2]['nombre'] == 'ChestLeds' and d[2]['rgb'] == (255, 127, 0)


def test_parse_color():
    assert _parse_color('Azul') == (0, 0, 255)
    assert _parse_color('desconocido') == (255, 255, 255)
    assert _parse_color({'r': 10, 'g': 20, 'b': 30}) == (10, 20, 30)
    assert _parse_color(None) == (255, 255, 255)


# ----------------------------------------------------- posturas (de Peña)

def test_ensure_posture_no_repite_la_postura_actual():
    rend, robot, *_, dones, _ = hacer()
    rend.recibir(plan('p1', {'type': 'go_to_posture', 'name': 'Stand'}))
    rend.recibir(plan('p2', {'type': 'go_to_posture', 'name': 'Stand'}))
    rend.recibir(plan('p3', {'type': 'go_to_posture', 'name': 'Stand', 'explicit': True}))
    while rend.paso():
        pass
    assert robot.datos('postura') == [{'nombre': 'Stand'}, {'nombre': 'Stand'}]
    assert rend.current_posture == 'Stand'


def test_postura_fallida_no_se_anota():
    rend, robot, *_, dones, _ = hacer(fallan={'postura'})
    rend.recibir(plan('p', {'type': 'go_to_posture', 'name': 'Sit'}))
    rend.paso()
    assert rend.current_posture is None and dones[0]['ok'] is False


def test_normalizar_colapsa_posturas_y_duplicados():
    rend, *_ = hacer()
    rend.current_posture = 'Stand'
    acts = [{'type': 'go_to_posture', 'name': 'Sit'}, {'type': 'go_to_posture', 'name': 'Stand'},
            say('hola'), say('hola'), {'type': 'go_to_posture', 'name': 'Sit'}]
    # Como en Peña, la última postura antes de una acción queda (aquí Stand, que
    # _ensure_posture no repite) y la del final solo si cambia la postura actual.
    assert rend.normalizar(acts) == [{'type': 'go_to_posture', 'name': 'Stand'}, say('hola'),
                                     {'type': 'go_to_posture', 'name': 'Sit'}]


def test_normalizar_inserta_postura_antes_de_un_gesto():
    rend, *_ = hacer()
    rend.current_posture = 'Sit'
    acts = [{'type': 'play_animation', 'animation_name': 'Stand/Gestures/Hey_1'}]
    assert rend.normalizar(acts) == [{'type': 'go_to_posture', 'name': 'Stand'}, acts[0]]
    rend.current_posture = 'Stand'
    assert rend.normalizar(acts) == acts


# ------------------------------------------------------------------ look_at

def test_look_at_traduce_t_a_velocidad_y_espera():
    rend, robot, reloj, dones, _ = hacer()
    rend.recibir(plan('p', {'type': 'look_at', 'yaw': 0.6, 'pitch': 0.1, 't': 0.8},
                      {'type': 'look_at', 'yaw': -0.6, 'pitch': 0.1, 't': 0.8}))
    rend.paso()
    a, b = robot.datos('cabeza')
    assert (a['yaw'], a['pitch'], a['t']) == (0.6, 0.1, 0.8)
    assert a['velocidad'] == pytest.approx(0.6 / 8.27 / 0.8)
    assert b['velocidad'] == pytest.approx(1.2 / 8.27 / 0.8)    # desde la pose anterior
    assert reloj.now() == pytest.approx(1.6) and dones[0]['ok']


def test_look_at_limita_angulos_y_velocidad():
    rend, robot, reloj, *_ = hacer({'cabeza': {'vel_min': 0.1}})
    rend.recibir(plan('p', {'type': 'look_at', 'yaw': 5.0, 'pitch': -3.0, 't': 0.01},
                      {'type': 'look_at', 'yaw': 2.0857, 'pitch': -0.672}))
    rend.paso()
    a, b = robot.datos('cabeza')
    assert (a['yaw'], a['pitch']) == (2.0857, -0.672)
    assert a['velocidad'] == 1.0 and a['t'] == pytest.approx(2.0857 / 8.27)
    assert b['velocidad'] == 0.1 and b['t'] == 0.8          # sin giro: t por defecto


def test_look_at_invalido():
    rend, robot, *_, dones, _ = hacer()
    rend.recibir(plan('p', {'type': 'look_at', 'yaw': 'x'}))
    rend.paso()
    assert robot.llamadas == [] and dones[0]['ok'] is False


# ----------------------------------------------------------------- point_at

@pytest.mark.parametrize('y,brazo', [(0.55, 'LArm'), (-0.7, 'RArm'), (0.0, 'RArm')])
def test_point_at_brazo_del_lado_del_objeto(y, brazo):
    rend, robot, *_ = hacer()
    rend.current_posture = 'Stand'
    otro = 'RArm' if brazo == 'LArm' else 'LArm'
    rend.recibir(plan('p', {'type': 'point_at', 'x': 1.2, 'y': y, 'z': -0.1,
                            'effector': otro, 'frame': 'TORSO'}))
    rend.paso()
    d = robot.datos('point_at')[0]
    assert d['effector'] == brazo and d['frame'] == 0 and d['velocidad'] == 0.3


def test_point_at_en_stand_sostiene_y_baja_el_brazo():
    rend, robot, reloj, dones, _ = hacer()
    rend.recibir(plan('p', {'type': 'point_at', 'x': 1.0, 'y': 0.5, 'z': 0.0}))
    rend.paso()
    # Stand, señala, abre la mano, la cierra y baja
    assert robot.nombres() == ['postura', 'point_at', 'mano', 'mano', 'postura']
    t_point = robot.llamadas[1][0]
    assert robot.llamadas[3][0] - t_point == pytest.approx(1.0)
    assert robot.llamadas[4][0] - t_point == pytest.approx(1.0)
    assert robot.datos('mano') == [{'nombre': 'LHand', 'abierta': True},
                                   {'nombre': 'LHand', 'abierta': False}]
    assert dones[0]['ok']


def test_point_at_abre_la_mano_del_brazo_que_senala():
    rend, robot, *_ = hacer()
    rend.current_posture = 'Stand'
    rend.recibir(plan('p', {'type': 'point_at', 'x': 1.0, 'y': -0.4, 'z': 0.0}))
    rend.paso()
    assert robot.datos('point_at')[0]['effector'] == 'RArm'
    assert [d['nombre'] for d in robot.datos('mano')] == ['RHand', 'RHand']


def test_point_at_sin_abrir_mano():
    rend, robot, *_ = hacer({'point_at': {'abrir_mano': False}})
    rend.current_posture = 'Stand'
    rend.recibir(plan('p', {'type': 'point_at', 'x': 1.0, 'y': 0.5, 'z': 0.0}))
    rend.paso()
    assert robot.nombres() == ['point_at', 'postura']


def test_point_at_sigue_si_la_mano_falla():
    rend, robot, *_, dones, _ = hacer(fallan={'mano'})
    rend.current_posture = 'Stand'
    rend.recibir(plan('p', {'type': 'point_at', 'x': 1.0, 'y': 0.5, 'z': 0.0}))
    rend.paso()
    assert robot.nombres() == ['point_at', 'mano', 'mano', 'postura']
    assert dones[0]['ok']


def test_point_at_sin_bajar_brazo():
    rend, robot, *_ = hacer({'point_at': {'bajar_brazo': False, 'sostener_s': 0.5}})
    rend.current_posture = 'Stand'
    rend.recibir(plan('p', {'type': 'point_at', 'x': 1.0, 'y': -0.5, 'z': 0.0, 'speed': 5}))
    rend.paso()
    assert robot.nombres() == ['point_at', 'mano', 'mano']
    assert robot.datos('point_at')[0]['velocidad'] == 0.8


def test_point_at_falla():
    rend, robot, *_, dones, _ = hacer(fallan={'point_at'})
    rend.current_posture = 'Stand'
    rend.recibir(plan('p', {'type': 'point_at', 'x': 1.0, 'y': -0.5, 'z': 0.0}))
    rend.paso()
    assert dones[0]['ok'] is False


def test_plans_y_renderer_eligen_el_mismo_brazo():
    from veoveo.core.plans import point_at
    for y in (0.9, 0.01, 0.0, -0.3):
        assert point_at({'x': 1, 'y': y, 'z': 0})[0]['effector'] == efector_por_lado(y)


# --------------------------------------------------------------------- wait

def test_wait_pausa_la_cola_entre_frases():
    rend, robot, reloj, dones, _ = hacer()
    rend.recibir(plan('coro', say('Veo, veo.'), {'type': 'wait', 's': 2.0}, say('Una cosita.'),
                      {'type': 'wait', 's': 2.0}))
    rend.paso()
    (i1, f1, _), (i2, f2, _) = robot.habla
    assert i2 - f1 == pytest.approx(2.0)
    assert dones[0]['ms'] == round((f2 + 2.0) * 1000)


@pytest.mark.parametrize('s', [-1, 'x'])
def test_wait_invalido_o_negativo(s):
    rend, robot, reloj, dones, _ = hacer()
    rend.recibir(plan('p', {'type': 'wait', 's': s}))
    rend.paso()
    assert reloj.now() == 0 and dones[0]['ok'] is (s == -1)


# --------------------------------------------------------------- breathing

def test_breathing_solo_en_stand():
    rend, robot, *_, dones, _ = hacer()
    rend.recibir(plan('p1', {'type': 'breathing', 'enabled': True}))        # postura desconocida
    rend.recibir(plan('p2', {'type': 'go_to_posture', 'name': 'Stand'},
                      {'type': 'breathing', 'enabled': True}))
    rend.recibir(plan('p3', {'type': 'go_to_posture', 'name': 'Sit'},
                      {'type': 'breathing', 'enabled': True},
                      {'type': 'breathing', 'enabled': False}))
    while rend.paso():
        pass
    assert robot.datos('respiracion') == [{'grupo': 'Body', 'activa': True},
                                          {'grupo': 'Body', 'activa': False}]
    assert all(d['ok'] for d in dones)


def test_breathing_falla():
    rend, robot, *_, dones, _ = hacer(fallan={'respiracion'})
    rend.recibir(plan('p', {'type': 'breathing', 'enabled': False}))
    rend.paso()
    assert dones[0]['ok'] is False


# ---------------------------------------------------------------- eyes_spin

def test_eyes_spin_no_detiene_la_cola_y_set_leds_lo_termina():
    rend, robot, reloj, dones, progresos = hacer()
    rend.recibir(plan('pensando', {'type': 'eyes_spin', 'color': 'blanco', 't': 1.5},
                      say('A ver.'), {'type': 'breathing', 'enabled': False}))
    rend.recibir(plan('escuchando', {'type': 'set_leds', 'color': 'azul'}))
    rend.paso()
    assert robot.nombres()[:2] == ['giro', 'say']
    assert robot.llamadas[1][0] == 0.0               # habla sin esperar el giro
    assert robot.datos('giro')[0] == {'rgb': (255, 255, 255), 't': 1.5}
    rend.paso()
    assert robot.nombres()[-2:] == ['giro_fin', 'leds']


def test_cuadros_giro():
    cuadros = cuadros_giro((200, 100, 0), ['A', 'B', 'C'], 0.5)
    assert cuadros == [[('C', (100, 50, 0)), ('A', (200, 100, 0))],
                       [('A', (100, 50, 0)), ('B', (200, 100, 0))],
                       [('B', (100, 50, 0)), ('C', (200, 100, 0))]]


def _giro_real(periodo=0.005):
    llamadas = []
    giro = GiroOjos(lambda n, r, g, b, d: llamadas.append((n, (r, g, b))), 'FaceLeds',
                    ['L0', 'L1'], periodo, 0.5)
    return giro, llamadas


def test_giro_real_termina_en_el_color_pedido():
    giro, llamadas = _giro_real()
    giro.iniciar((0, 0, 200), 0.05)
    giro._hilo.join(timeout=2)
    assert llamadas[0] == ('FaceLeds', (0, 0, 100))
    assert {n for n, _ in llamadas[1:-1]} <= {'L0', 'L1'} and len(llamadas) > 3
    assert llamadas[-1] == ('FaceLeds', (0, 0, 200))


def test_giro_real_detenido_no_restaura_el_color():
    giro, llamadas = _giro_real()
    giro.iniciar((0, 0, 200), 10)
    time.sleep(0.03)
    giro.detener()
    n = len(llamadas)
    time.sleep(0.03)
    assert len(llamadas) == n and llamadas[-1][0] != 'FaceLeds'


def test_plan_pensando_usa_t():
    from veoveo.core.plans import eyes_spin
    assert eyes_spin() == {'type': 'eyes_spin', 'color': 'normal', 't': 1.5}


# ----------------------------------------------------------- play_animation

CFG_ANIM = {'animaciones': {'coro': {'behavior': 'animations/Stand/Gestures/Hey_1', 's': 0},
                            'acierto': {'behavior': 'Stand/Emotions/Positive/Happy_4', 's': 2.5},
                            'sentado': 'Sit/Gestures/Hey_3'}}


def test_play_animation_por_nombre_logico():
    rend, robot, reloj, dones, _ = hacer(CFG_ANIM)
    rend.current_posture = 'Stand'
    rend.recibir(plan('p', {'type': 'play_animation', 'nombre': 'coro'}, say('Veo, veo.'),
                      {'type': 'play_animation', 'nombre': 'acierto'}))
    rend.paso()
    assert robot.datos('animacion') == [{'nombre': 'Stand/Gestures/Hey_1'},
                                        {'nombre': 'Stand/Emotions/Positive/Happy_4'}]
    assert robot.llamadas[1][0] == 0.0          # s: 0, la frase acompaña al gesto
    assert reloj.now() - robot.llamadas[2][0] == pytest.approx(2.5)
    assert 'postura' not in robot.nombres() and dones[0]['ok']


def test_play_animation_pide_la_postura_del_gesto_sin_forzarla():
    rend, robot, *_ = hacer(CFG_ANIM)
    rend.recibir(plan('p', {'type': 'play_animation', 'nombre': 'sentado'},
                      {'type': 'play_animation', 'nombre': 'sentado'}, say('x'),
                      {'type': 'play_animation', 'animation_name': 'animations/Sit/Hey'}))
    rend.paso()
    # El segundo gesto idéntico y seguido se descarta (duplicado consecutivo, Peña).
    assert robot.nombres() == ['postura', 'animacion', 'say', 'animacion']
    assert robot.datos('postura') == [{'nombre': 'Sit'}]
    assert robot.datos('animacion')[-1] == {'nombre': 'Sit/Hey'}


def test_play_animation_desconocida():
    rend, robot, *_, dones, _ = hacer(CFG_ANIM)
    rend.recibir(plan('p', {'type': 'play_animation', 'nombre': 'baile'}))
    rend.paso()
    assert robot.llamadas == [] and dones[0]['ok'] is False


def test_renderer_yaml_resuelve_todos_los_gestos_de_los_planes():
    import os
    from veoveo.core.plans import ANIMACIONES
    from veoveo.core.renderer import cargar_config
    cfg = cargar_config(os.path.join(os.path.dirname(__file__), '..', 'config', 'renderer.yaml'))
    assert set(ANIMACIONES) <= set(cfg.animaciones)
    for a in cfg.animaciones.values():
        assert not a.behavior.startswith('animations/') and a.behavior.startswith('Stand/')


# ------------------------------------------------------------- TTS y ojos

def test_say_pasa_por_el_preparador_del_tts():
    rend, robot, *_ = hacer({'habla': {'velocidad': 85}})
    rend.recibir(plan('p', say('Puesto 3, qué es?')))
    rend.paso()
    assert robot.datos('say')[0]['texto'] == '\\rspd=85\\Puesto 3, ¿qué es?'


def test_velocidad_100_no_agrega_etiqueta():
    rend, robot, *_ = hacer({'habla': {'velocidad': 100}})
    rend.recibir(plan('p', say('¿Qué es?')))
    rend.paso()
    assert robot.datos('say')[0]['texto'] == '¿Qué es?'


def test_velocidad_fuera_de_rango_falla_al_cargar():
    with pytest.raises(ValueError, match='habla.velocidad'):
        ConfigRenderer.desde_dict({'habla': {'velocidad': 20}})


def test_los_momentos_toman_su_color_de_la_config():
    rend, robot, *_ = hacer({'ojos': {'colores': {'pista': 'cian', 'fallo': '#ffa000'}}})
    rend.recibir(plan('p', {'type': 'set_leds', 'color': 'pista'},
                      {'type': 'set_leds', 'color': 'fallo'}, {'type': 'set_leds', 'color': 'verde'}))
    rend.paso()
    assert [d['rgb'] for d in robot.datos('leds')][:3] == [(0, 255, 255), (255, 160, 0), (0, 255, 0)]


def test_giro_sin_fundido_para_no_bloquear_el_nodo_de_leds():
    """ALLeds.fadeRGB bloquea durante el fundido: con fundidos el giro se encolaba."""
    fundidos = []
    giro = GiroOjos(lambda n, r, g, b, d: fundidos.append(d), 'FaceLeds', ['L0', 'L1'], 0.005, 0.5)
    giro.iniciar((0, 0, 200), 0.05)
    giro._hilo.join(timeout=2)
    assert fundidos and set(fundidos) == {0.0}


def test_set_leds_usa_el_fundido_de_la_config():
    rend, robot, *_ = hacer({'ojos': {'fade_s': 0.15}})
    rend.recibir(plan('p', {'type': 'set_leds', 'color': 'azul'}))
    rend.paso()
    assert robot.datos('leds')[0]['duracion'] == 0.15


def test_el_log_de_un_say_que_explota_no_copia_el_texto():
    """En modo nombres el say lleva el nombre de alguien; el log de ROS va a disco."""
    reloj = RelojFalso()

    class RobotQueExplota(RobotFalso):
        def say(self, texto, idioma, animado, asincrono):
            raise RuntimeError('sin conexión')

    logs = []
    rend = Renderer(RobotQueExplota(reloj), ConfigRenderer.desde_dict({}), reloj=reloj,
                    log=lambda nivel, texto: logs.append(texto), giro=GiroFalso(RobotFalso(reloj)))
    rend.ejecutar('p1', [say('Zoraida, ¿qué es?')])
    assert logs and 'sin conexión' in logs[0] and 'Zoraida' not in ' '.join(logs)
