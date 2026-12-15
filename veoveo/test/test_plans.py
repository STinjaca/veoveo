import random

import pytest

from veoveo.core.fsm import FsmConfig, GenerarPista2, Plan, SessionFSM
from veoveo.core.judge import Judge
from veoveo.core.judge_llm import MockJudgeLLM
from veoveo.core.plans import PlanBuilder, articulo
from veoveo.core.vision import Detection

from conftest import banco_test

CAL = {
    'zonas': {'izquierda': {'yaw': 0.6, 'pitch': 0.1},
              'centro': {'yaw': 0.0, 'pitch': 0.1},
              'derecha': {'yaw': -0.6, 'pitch': 0.1}},
    'objetos': {
        'taza': {'zona': 'izquierda', 'mirar': {'yaw': 0.72, 'pitch': 0.15},
                 'punto': {'x': 1.2, 'y': 0.9, 'z': -0.1}},
        'zapato': {'zona': 'derecha', 'mirar': {'yaw': -0.5, 'pitch': 0.2},
                   'punto': {'x': 1.0, 'y': -0.7, 'z': -0.2}},
    },
}


@pytest.fixture
def pb(catalogo_real):
    return PlanBuilder(catalogo_real, CAL)


def tipos(plan):
    return [a['type'] for a in plan['actions']]


def dichos(plan):
    return [a['text'] for a in plan['actions'] if a['type'] == 'say']


def test_formato_de_pena_y_say_bloqueante(pb):
    p = pb.build(Plan('r1-p1', 'turno', {'seat': 7, 'tras_fallo': False}))
    assert p['meta'] == {'plan_id': 'r1-p1', 'tipo': 'turno'}
    assert p['actions'][0] == {'type': 'set_leds', 'color': 'turno'}
    assert p['actions'][2] == {'type': 'say', 'text': 'Puesto 7, ¿qué es?', 'language': 'es',
                               'animated': False, 'async': False}
    assert tipos(p) == ['set_leds', 'play_animation', 'say', 'breathing']


def test_coro(pb):
    p = pb.build(Plan('x', 'coro', {'pausa_s': 2}))
    assert tipos(p) == ['breathing', 'set_leds', 'look_at', 'play_animation', 'say', 'wait',
                        'play_animation', 'say', 'wait']
    assert dichos(p) == ['Veo veo,', 'Una cosita.']
    assert [a['s'] for a in p['actions'] if a['type'] == 'wait'] == [2.0, 2.0]
    assert p['actions'][2] == {'type': 'look_at', 'yaw': 0.0, 'pitch': 0.1, 't': 0.8}


@pytest.mark.parametrize('datos, texto', [
    ({'k': 1, 'tipo': 'color', 'texto': 'morada'}, 'Es morada.'),
    ({'k': 2, 'tipo': 'forma', 'texto': 'redonda'}, 'Otra pista: es redonda.'),
    ({'k': 2, 'tipo': 'material', 'texto': 'de caucho'}, 'Otra pista: es de caucho.'),
    ({'k': 2, 'tipo': 'uso', 'texto': 'para jugar'}, 'Otra pista: es para jugar.'),
    ({'k': 2, 'tipo': 'uso', 'texto': 'se come'}, 'Otra pista: se come.'),
    ({'k': 3, 'tipo': 'letra', 'texto': 'T', 'tras_fallo': True},
     'No es eso. Otra pista: empieza con la letra T.'),
])
def test_pistas(pb, datos, texto):
    p = pb.build(Plan('x', 'pista', datos))
    assert tipos(p) == ['breathing', 'set_leds', 'look_at', 'say']   # diseño: leds, mirar a la clase, decir
    assert dichos(p) == [texto]


def test_pista_mira_a_la_clase_si_esta_calibrada(catalogo_real):
    cal = {**CAL, 'clase': {'yaw': 0.0, 'pitch': -0.2}}
    p = PlanBuilder(catalogo_real, cal).build(Plan('x', 'pista', {'k': 1, 'tipo': 'color', 'texto': 'azul'}))
    assert p['actions'][2]['pitch'] == -0.2


def test_turno_tras_fallo(pb):
    assert dichos(pb.build(Plan('x', 'turno', {'seat': 3, 'tras_fallo': True}))) == [
        'No es eso. Puesto 3, ¿qué es?']


def test_revelar_acierto_mira_senala_con_brazo_izquierdo_y_leds_verdes(pb):
    p = pb.build(Plan('x', 'revelar', {'objeto': 'taza', 'acierto': True, 'motivo': 'acierto'}))
    # Celebra primero (verde, frase, gesto) y después señala.
    assert tipos(p) == ['breathing', 'set_leds', 'say', 'play_animation', 'look_at', 'point_at',
                        'breathing']
    assert dichos(p) == ['¡Sí, era la taza!']
    assert p['actions'][1] == {'type': 'set_leds', 'color': 'acierto'}
    assert p['actions'][4] == {'type': 'look_at', 'yaw': 0.72, 'pitch': 0.15, 't': 0.8}
    assert p['actions'][5] == {'type': 'point_at', 'x': 1.2, 'y': 0.9, 'z': -0.1,
                               'effector': 'LArm', 'frame': 'TORSO'}


def test_revelar_sin_acierto_brazo_derecho_y_sin_leds_verdes(pb):
    p = pb.build(Plan('x', 'revelar', {'objeto': 'zapato', 'acierto': False, 'motivo': '9_fallos'}))
    assert dichos(p) == ['Era el zapato.']
    assert tipos(p) == ['breathing', 'set_leds', 'say', 'look_at', 'point_at', 'breathing']
    assert p['actions'][1] == {'type': 'set_leds', 'color': 'revelar'}
    assert p['actions'][4]['effector'] == 'RArm'


@pytest.mark.parametrize('motivo, texto', [
    ('tiempo', 'Se acabó el tiempo. Era la taza.'),
    ('rendicion', 'Era la taza.'),
])
def test_revelar_por_motivo(pb, motivo, texto):
    assert dichos(pb.build(Plan('x', 'revelar', {'objeto': 'taza', 'acierto': False,
                                                  'motivo': motivo}))) == [texto]


def test_revelar_tras_correccion_pide_perdon(pb):
    p = pb.build(Plan('x', 'revelar', {'objeto': 'taza', 'acierto': True, 'motivo': 'acierto',
                                       'correccion': True}))
    assert dichos(p) == ['Perdón, me equivoqué. ¡Sí, era la taza!']


def test_revelar_objeto_sin_calibrar_solo_habla(pb):
    p = pb.build(Plan('x', 'revelar', {'objeto': 'jarra', 'acierto': False, 'motivo': 'rendicion'}))
    assert tipos(p) == ['breathing', 'set_leds', 'say', 'breathing'] and dichos(p) == ['Era la jarra.']


def test_correcciones(pb):
    veto = pb.build(Plan('x', 'correccion', {'k': 1, 'tipo': 'color', 'texto': 'morada'}))
    assert dichos(veto) == ['Perdón, me equivoqué. La pista es otra: Es morada.']
    si = pb.build(Plan('x', 'correccion', {'objeto': 'taza', 'acierto': True}))
    assert dichos(si) == ['Perdón, me equivoqué. ¡Sí lo adivinaron! Era la taza.']
    no = pb.build(Plan('x', 'correccion', {'objeto': 'taza', 'acierto': False}))
    assert dichos(no)[0].startswith('Perdón, me equivoqué. No era')


def test_repetir_dice_lo_mismo_sin_el_no_es_eso(pb):
    p = pb.build(Plan('x', 'repetir', {'tipo_original': 'pista', 'k': 2, 'tipo': 'material',
                                       'texto': 'de tela', 'tras_fallo': True}))
    assert dichos(p) == ['Otra pista: es de tela.']


def test_repetir_al_volver_la_conexion_dice_el_regreso_primero(pb):
    p = pb.build(Plan('x', 'repetir', {'tipo_original': 'pista', 'k': 2, 'tipo': 'material',
                                       'texto': 'de tela', 'regreso': '¡Ya volví! Sigamos.',
                                       'reaccion': 'vieja'}))
    assert dichos(p) == ['¡Ya volví! Sigamos. Otra pista: es de tela.']
    t = pb.build(Plan('y', 'repetir', {'tipo_original': 'turno', 'seat': 3,
                                       'regreso': '¡Ya volví!'}))
    assert dichos(t)[0].startswith('¡Ya volví! ') and '3' in dichos(t)[0]
    ojos = [a for a in t['actions'] if a['type'] == 'set_leds']
    sin = pb.build(Plan('z', 'turno', {'seat': 3, 'tras_fallo': False}))
    assert ojos == [a for a in sin['actions'] if a['type'] == 'set_leds']   # no es un fallo
    c = pb.build(Plan('w', 'repetir', {'tipo_original': 'coro', 'regreso': '¡Ya volví!'}))
    assert dichos(c)[0] == '¡Ya volví!'


def test_articulos_del_catalogo_real(catalogo_real):
    esperados = {'banano': 'el', 'cuchara_de_palo': 'la', 'dado': 'el', 'esponja': 'la',
                 'gorra': 'la', 'manzana': 'la', 'pelota': 'la', 'reloj_despertador': 'el',
                 'taza': 'la', 'zapato': 'el', 'jarra': 'la', 'olla': 'la'}
    assert {o.id: articulo(o) for o in catalogo_real.objects} == esperados


def test_articulo_explicito_del_catalogo_manda():
    from veoveo.core.catalog import CatalogObject
    assert articulo(CatalogObject(id='mapa', nombre='mapa', articulo='el')) == 'el'
    assert articulo(CatalogObject(id='mapa', nombre='mapa')) == 'la'   # la heurística falla aquí


def test_todos_los_planes_de_una_ronda_se_construyen(catalogo_real, pb):
    """Integración: cada Plan que emite la FSM tiene plantilla."""
    clock = [0.0]
    m = SessionFSM(catalogo_real, Judge(catalogo_real, MockJudgeLLM(catalogo_real, banco_test())),
                   FsmConfig(n_puestos=3, modo='llm', rondas=1),
                   clock=lambda: clock[0], rng=random.Random(1))
    m.start()
    vistos = []

    def run(effs):
        for e in effs:
            if isinstance(e, Plan):
                built = pb.build(e)
                assert built['actions'], e
                vistos.append(e.tipo)
            elif isinstance(e, GenerarPista2):
                return run(m.pista2_lista(e.token, 'Piensen en otra cosa.', {'ms': 3}))
        return effs

    efectos = run(m.barrido_listo({'izquierda': [Detection('taza', True, [1, 2, 3, 4])]}))
    efectos = run(m.pistas_listas({'rasgos': ['plateada', 'con asas'], 'pista': 'Brilla mucho.'}))
    for _ in range(300):
        if m.estado == 'retiro':
            efectos = run(m.retiro_confirmado())
            if m.estado == 'eleccion':
                efectos = run(m.pistas_listas({'rasgos': ['de un tono muy claro', 'lisa'], 'pista': 'Es de un tono muy claro.'}))
            elif m.estado == 'barrido':
                efectos = run(m.barrido_listo({'centro': [Detection('taza', True, [1, 2, 3, 4])]}))
                efectos = run(m.pistas_listas({'rasgos': ['de un tono muy claro', 'lisa'], 'pista': 'Es de un tono muy claro.'}))
            continue
        if m.estado == 'fin_sesion':
            break
        if m._escuchando:
            run(m.control('repeat'))
            efectos = run(m.asr(m.turn_id, 'no sé'))
            continue
        plans = [e for e in efectos if isinstance(e, Plan) and e.plan_id == m._plan_esperado]
        efectos = run(m.plan_done(plans[-1].plan_id))
    assert m.estado == 'fin_sesion'
    assert {'coro', 'pista', 'turno', 'revelar', 'repetir'} <= set(vistos)


def test_textos_de_la_maquina_de_estados_mandan(pb):
    coro = pb.build(Plan('x', 'coro', {'pausa_s': 2, 'intro': '¡Vamos!'}))
    assert dichos(coro) == ['¡Vamos!', 'Veo veo,', 'Una cosita.']
    turno = pb.build(Plan('x', 'turno', {'seat': 3, 'tras_fallo': True, 'reaccion': '¡Casi!',
                                         'anuncio': 'Puesto 3, tu turno.'}))
    assert dichos(turno) == ['¡Casi! Puesto 3, tu turno.']
    pista = pb.build(Plan('x', 'pista', {'k': 2, 'tipo': 'material', 'texto': 'de tela',
                                         'tras_fallo': True, 'reaccion': '¡Ánimo!'}))
    assert dichos(pista) == ['¡Ánimo! Otra pista: es de tela.']
    rev = pb.build(Plan('x', 'revelar', {'objeto': 'taza', 'acierto': True, 'motivo': 'acierto',
                                         'reaccion': '¡Bravo!'}))
    assert dichos(rev) == ['¡Bravo! ¡Sí, era la taza!']
    no = pb.build(Plan('x', 'revelar', {'objeto': 'taza', 'acierto': False, 'motivo': 'tiempo',
                                        'reaccion': '¡Bravo!'}))
    assert dichos(no) == ['Se acabó el tiempo. Era la taza.']


def test_turno_tras_fallo_pone_los_ojos_en_color_de_fallo(pb):
    p = pb.build(Plan('x', 'turno', {'seat': 2, 'tras_fallo': True}))
    assert p['actions'][0] == {'type': 'set_leds', 'color': 'fallo'}


def test_coro_y_pista_tienen_su_color(pb):
    coro = pb.build(Plan('c', 'coro', {}))
    pista = pb.build(Plan('x', 'pista', {'k': 1, 'tipo': 'color', 'texto': 'roja'}))
    assert {'type': 'set_leds', 'color': 'coro'} in coro['actions']
    assert {'type': 'set_leds', 'color': 'pista'} in pista['actions']


def test_el_barrido_espera_a_que_la_cabeza_llegue_antes_de_la_foto(catalogo_real):
    plan = PlanBuilder(catalogo_real, CAL, asentar_s=1.5).mirar('b-1', 'izquierda')
    assert tipos(plan) == ['breathing', 'look_at', 'wait']
    assert plan['actions'][-1] == {'type': 'wait', 's': 1.5}


def test_sin_asentar_el_barrido_no_espera(catalogo_real):
    assert tipos(PlanBuilder(catalogo_real, CAL, asentar_s=0).mirar('b-1', 'centro')) == \
        ['breathing', 'look_at']


def test_las_pistas_no_llevan_la_espera_de_la_foto(pb):
    p = pb.build(Plan('x', 'pista', {'k': 1, 'tipo': 'color', 'texto': 'roja'}))
    assert 'wait' not in tipos(p)
