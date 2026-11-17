"""Las dos reglas de expresividad (docs/diseno.md § Expresividad del robot), verificadas
sobre todos los planes de sesiones completas, barrido incluido:

1. El cuerpo, los LED y los gestos son fijos: no dependen de quién redacta las frases.
   Para la misma ronda simulada en modo llm y en modo guion, los planes son idénticos
   si se ignora el texto de `say`.
2. Antes de Revelar, ningún plan mira (look_at) ni señala (point_at) el objeto.
"""

import os
import random

import yaml

from veoveo.core.fsm import (ELECCION, ESPERA_INTENTO, FIN_SESION, RETIRO, BARRIDO, Barrer,
                             FsmConfig, GenerarPista2, PedirPistas, Plan, SessionFSM)
from veoveo.core.judge import Judge
from veoveo.core.judge_llm import MockJudgeLLM
from veoveo.core.plans import PlanBuilder
from veoveo.core.reacciones import FiltroReacciones, Reacciones
from veoveo.core.text import lema
from veoveo.core.vision import MockVisionProvider

from conftest import banco_test, guion_test

CONFIG = os.path.join(os.path.dirname(__file__), '..', 'config')
# Guion de cada ronda: ambiguo, tres fallos (pasa a la pista 2) y acierto. El primer
# fallo nombra otro objeto del mismo color que el elegido (siempre hay uno), para que en
# G salga la plantilla del guion inteligente; el segundo, la práctica.
MISMO_COLOR = object()
GUION = ['la taza o la pelota', MISMO_COLOR, 'la olla', 'ni idea', None]


def mismo_color(catalog, objeto_id):
    elegido = catalog.get(objeto_id)
    return next(o.nombre for o in catalog.juego
                if o.id != objeto_id and lema(o.color) == lema(elegido.color))


def cargar(nombre):
    with open(os.path.join(CONFIG, nombre), encoding='utf-8') as f:
        return yaml.safe_load(f)


def jugar(catalog, modo, seed=3, rondas=2):
    """Juega `rondas` rondas en un modo y devuelve [(ronda, objeto, plan_dict)]."""
    cal = cargar('calibration.yaml')
    vision = MockVisionProvider(os.path.join(CONFIG, 'mock_vision.yaml'))
    reloj = [0.0]
    m = SessionFSM(catalog, Judge(catalog, MockJudgeLLM(catalog, banco_test())),
                   FsmConfig(n_puestos=4, sin_registro=[], modo=modo,
                             rondas=rondas, practica=False),
                   clock=lambda: reloj[0], rng=random.Random(seed),
                   zonas_objetos={i: o['zona'] for i, o in cal['objetos'].items()},
                   reacciones=Reacciones(FiltroReacciones(catalog), banco_test(), guion_test()))
    pb = PlanBuilder(catalog, cal)
    planes, esperado, guion = [], [], []

    def run(efectos):
        for e in efectos:
            if isinstance(e, Plan):
                planes.append((m.ronda.numero, m.ronda.objeto, pb.build(e)))
                if e.plan_id == m._plan_esperado:
                    esperado.append(e.plan_id)
            elif isinstance(e, Barrer):
                for i, zona in enumerate(e.secuencia):
                    planes.append((m.ronda.numero, None, pb.mirar(f'b{i}', zona)))
            elif isinstance(e, PedirPistas):
                # Pistas del LLM siempre distintas de la ficha, para que G y L digan
                # cosas diferentes y la comparación de expresividad tenga sentido.
                run(m.pistas_listas({'rasgos': ['de un tono muy claro', 'lisa'], 'pista': 'Es de un tono muy claro.'}, ms=5))
            elif isinstance(e, GenerarPista2):
                run(m.pista2_lista(e.token, 'Piensen en algo que no han dicho.', {'ms': 5}))
        return efectos

    run(m.start())
    for _ in range(500):
        if m.estado == FIN_SESION:
            break
        if m.estado == BARRIDO:
            run(m.barrido_listo({z: vision.detect(z, None, catalog)
                                 for z in ('izquierda', 'centro', 'derecha')}))
            guion[:] = list(GUION)
        elif m.estado == RETIRO:
            run(m.retiro_confirmado())
        elif m.estado == ESPERA_INTENTO and m._escuchando:
            texto = guion.pop(0) if guion else None
            if texto is MISMO_COLOR:
                texto = mismo_color(catalog, m.ronda.objeto)
            texto = texto or catalog.get(m.ronda.objeto).nombre
            run(m.unmute(m.turn_id))
            run(m.mute(m.turn_id))
            run(m.asr(m.turn_id, texto))
        elif m.estado != ELECCION:
            run(m.plan_done(esperado[-1]))
    assert m.estado == FIN_SESION
    return planes


# [lp:regla-vf]
def sin_textos(plan):
    """La forma de un plan sin lo que se dice: tipo y acciones con sus parámetros,
    quitando solo el texto de las acciones say."""
    return (plan['meta']['tipo'],
            [{k: v for k, v in a.items() if not (a['type'] == 'say' and k == 'text')}
             for a in plan['actions']])
# [/lp]


# [lp:regla-mirada]
def violaciones_de_mirada(planes, calibracion):
    """Planes anteriores a Revelar que miran o señalan el objeto de la ronda."""
    malas = []
    for ronda, objeto, plan in planes:
        if plan['meta']['tipo'] in ('revelar', 'correccion') or objeto is None:
            continue
        mirar = calibracion['objetos'].get(objeto, {}).get('mirar')
        for a in plan['actions']:
            if a['type'] == 'point_at':
                malas.append((ronda, plan['meta']['tipo'], 'point_at'))
            if a['type'] == 'look_at' and mirar and (a['yaw'], a['pitch']) == (
                    mirar['yaw'], mirar['pitch']):
                malas.append((ronda, plan['meta']['tipo'], 'look_at al objeto'))
    return malas
# [/lp]


# --- Regla 1 --------------------------------------------------------------------

def test_misma_expresividad_en_guion_y_llm(catalogo_real):
    l_ = jugar(catalogo_real, 'llm')
    g = jugar(catalogo_real, 'guion')
    assert [o for _, o, _ in l_] == [o for _, o, _ in g]      # mismas rondas y objetos
    dichos = lambda planes: [a.get('text') for _, _, p in planes for a in p['actions']]  # noqa: E731
    assert dichos(l_) != dichos(g)                             # lo que se dice sí cambia
    assert any('también es' in (t or '') for t in dichos(g))   # el guion usó la plantilla
    assert [sin_textos(p) for _, _, p in l_] == [sin_textos(p) for _, _, p in g]


def test_la_sesion_usa_todos_los_momentos_expresivos(catalogo_real):
    tipos = {p['meta']['tipo'] for _, _, p in jugar(catalogo_real, 'llm')}
    assert {'mirar', 'coro', 'pista', 'turno', 'escuchando', 'pensando', 'revelar'} <= tipos
    acciones = {a['type'] for _, _, p in jugar(catalogo_real, 'guion') for a in p['actions']}
    assert {'breathing', 'eyes_spin', 'play_animation', 'set_leds', 'look_at', 'point_at'} <= acciones


# --- Regla 2 --------------------------------------------------------------------

def test_nunca_mira_ni_senala_el_objeto_antes_de_revelar(catalogo_real):
    cal = cargar('calibration.yaml')
    for modo in ('llm', 'guion'):
        planes = jugar(catalogo_real, modo)
        assert violaciones_de_mirada(planes, cal) == []
        # Revelar sí mira y señala el objeto.
        revelar = [p for _, _, p in planes if p['meta']['tipo'] == 'revelar']
        assert all(any(a['type'] == 'point_at' for a in p['actions']) for p in revelar)


def test_antes_de_revelar_solo_mira_zonas_clase_o_escucha(catalogo_real):
    cal = cargar('calibration.yaml')
    clase = cal['clase']
    permitidas = {(z['yaw'], z['pitch']) for z in cal['zonas'].values()}
    permitidas |= {(clase['yaw'], clase['pitch']), (clase['yaw'], clase['pitch'] + 0.12)}
    for _, _, plan in jugar(catalogo_real, 'llm'):
        if plan['meta']['tipo'] == 'revelar':
            continue
        for a in plan['actions']:
            if a['type'] == 'look_at':
                assert (a['yaw'], a['pitch']) in permitidas, plan['meta']


def test_el_verificador_detecta_una_violacion(catalogo_real):
    cal = cargar('calibration.yaml')
    mirar = cal['objetos']['taza']['mirar']
    malo = {'meta': {'tipo': 'pista'}, 'actions': [
        {'type': 'look_at', 'yaw': mirar['yaw'], 'pitch': mirar['pitch'], 't': 0.8},
        {'type': 'point_at', 'x': 1, 'y': 1, 'z': 0}]}
    assert len(violaciones_de_mirada([(1, 'taza', malo)], cal)) == 2


def test_la_respiracion_se_apaga_antes_de_mover_cabeza_o_brazo(catalogo_real):
    for _, _, plan in jugar(catalogo_real, 'guion'):
        activa = None
        for a in plan['actions']:
            if a['type'] == 'breathing':
                activa = a['enabled']
            if a['type'] in ('look_at', 'point_at'):
                assert activa is False, plan['meta']
