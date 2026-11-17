"""Guion inteligente (respaldo en modo llm, todo en modo guion): reacción a un fallo y pista 2 por regla."""

import itertools
import random

import pytest

from veoveo.core import fsm as F
from veoveo.core.catalog import ATRIBUTOS
from veoveo.core.frases import Guion
from veoveo.core.fsm import FsmConfig, Plan, SessionFSM
from veoveo.core.guion import ORDEN_PISTA2, GuionInteligente, comparten
from veoveo.core.judge import Judge
from veoveo.core.judge_llm import MockJudgeLLM
from veoveo.core.reacciones import FiltroReacciones, Reacciones
from veoveo.core.text import lema
from veoveo.core.vision import Detection

from conftest import GUION_TEST, banco_test


@pytest.fixture
def guion(catalogo_real):
    return GuionInteligente(catalogo_real)


# --- Reacción a un fallo ------------------------------------------------------------

@pytest.mark.parametrize('intento, elegido, texto, atributo', [
    ('manzana', 'pelota', 'La manzana también es roja, pero no es.', 'color'),
    ('reloj_despertador', 'dado', 'El reloj despertador también es blanco, pero no es.', 'color'),
    ('reloj_despertador', 'pelota', 'El reloj despertador también es redondo, pero no es.', 'forma'),
    ('pelota', 'reloj_despertador', 'La pelota también es redonda, pero no es.', 'forma'),
    ('zapato', 'gorra', 'El zapato también es café, pero no es.', 'color'),
    ('jarra', 'taza', 'La jarra también es de plástico, pero no es.', 'material'),
    ('esponja', 'dado', 'La esponja también es de espuma, pero no es.', 'material'),
])
def test_plantilla_con_lo_que_comparten_concordada_con_el_intento(guion, intento, elegido,
                                                                  texto, atributo):
    assert guion.reaccion_fallo(intento, elegido) == (texto, atributo)


@pytest.mark.parametrize('intento', ['banano', None, 'taza', 'jirafa'])
def test_sin_nada_en_comun_o_sin_objeto_no_hay_plantilla(guion, intento):
    # banano no comparte color, forma ni material con la taza; el uso no cuenta.
    assert guion.reaccion_fallo(intento, 'taza') == (None, None)


def test_nunca_menciona_un_atributo_del_elegido_que_no_comparta(catalogo_real, guion):
    """Para todo par (intento, elegido) del kit: lo que dice la plantilla es un atributo
    que comparten, y ningún atributo del elegido que no comparta aparece en la frase."""
    usadas = 0
    for intento, elegido in itertools.permutations(catalogo_real.objects, 2):
        texto, atributo = guion.reaccion_fallo(intento.id, elegido.id)
        if texto is None:
            continue
        usadas += 1
        assert comparten(intento, elegido, atributo)
        frase = f' {lema(texto)} '
        for a in ATRIBUTOS:
            valor = getattr(elegido, a)
            if valor and not comparten(intento, elegido, a):
                assert f' {lema(valor)} ' not in frase, (intento.id, elegido.id, a, texto)
    assert usadas > 20          # el kit tiene atributos compartidos a propósito


# --- Pista 2 por regla --------------------------------------------------------------

def test_pista2_elige_el_atributo_que_mas_descarta(guion):
    # pelota: redonda, de caucho, para jugar. Manzana y reloj son redondos; el dado es
    # para jugar. De caucho descarta a los tres.
    p = guion.pista2('pelota', ['manzana', 'reloj_despertador', 'dado'])
    assert (p.tipo, p.valor, p.descartados) == ('material', 'de caucho',
                                               ['manzana', 'reloj_despertador', 'dado'])
    # Cuchara: larga, de madera, para cocinar. La olla también es para cocinar, así que
    # el uso solo descarta al banano; forma y material descartan a los dos.
    p = guion.pista2('cuchara_de_palo', ['olla', 'banano'])
    assert (p.tipo, p.valor, p.descartados) == ('forma', 'larga', ['olla', 'banano'])
    p = guion.pista2('gorra', ['zapato', 'taza', 'manzana'])     # el zapato comparte tela y uso
    assert (p.tipo, p.descartados) == ('material', ['taza', 'manzana'])


def test_pista2_empates_por_orden_fijo_forma_material_uso(guion):
    assert ORDEN_PISTA2 == ('forma', 'material', 'uso')
    p = guion.pista2('pelota', [])                      # nada dicho: todos empatan en 0
    assert (p.tipo, p.valor, p.descartados) == ('forma', 'redonda', [])
    p = guion.pista2('pelota', ['dado'])                # forma y material descartan 1, uso 0
    assert p.tipo == 'forma'
    p = guion.pista2('taza', [])                        # la taza no tiene forma
    assert (p.tipo, p.valor) == ('material', 'de plástico')
    p = guion.pista2('banano', ['manzana'])             # sin material; forma curvo descarta
    assert (p.tipo, p.valor) == ('forma', 'curvo')


def test_pista2_cuenta_cada_objeto_una_vez_y_no_el_elegido(guion):
    p = guion.pista2('pelota', ['dado', 'dado', 'pelota', 'jirafa'])
    assert p.descartados == ['dado']


def test_pista2_tiene_al_menos_un_atributo_para_todo_el_kit(catalogo_real, guion):
    for o in catalogo_real.objects:
        assert guion.pista2(o.id, [x.id for x in catalogo_real.objects]).valor, o.id


# --- En la máquina de estados -------------------------------------------------------

def jugar_ronda(catalog, modo, intentos):
    m = SessionFSM(catalog, Judge(catalog, MockJudgeLLM(catalog, banco_test())),
                   FsmConfig(n_puestos=5, modo=modo, rondas=1, practica=False),
                   clock=lambda: 0.0, rng=random.Random(0),
                   reacciones=Reacciones(FiltroReacciones(catalog), banco_test(),
                                         Guion(GUION_TEST)))
    eff = m.start() + m.barrido_listo({'izquierda': [Detection('taza', True, [1, 2, 3, 4])]})
    if modo == 'llm':
        eff = m.pistas_listas({'rasgos': ['brillante'], 'pista': 'Brilla mucho.'})
    todos = list(eff)
    for texto in intentos:
        while not m._escuchando:
            pide = [e for e in eff if isinstance(e, F.GenerarPista2)]
            if pide:
                eff = m.pista2_lista(pide[0].token, 'Piensen en algo de cocina.', {'ms': 5})
            else:
                planes = [e for e in eff if isinstance(e, Plan) and e.plan_id == m._plan_esperado]
                eff = m.plan_done(planes[-1].plan_id)
            todos += eff
        eff = m.asr(m.turn_id, texto)
        todos += eff
    while m.estado == F.PISTA or (m.estado == F.ESPERA_INTENTO and not m._escuchando):
        pide = [e for e in eff if isinstance(e, F.GenerarPista2)]
        if pide:
            eff = m.pista2_lista(pide[0].token, 'Piensen en algo de cocina.', {'ms': 5})
        else:
            planes = [e for e in eff if isinstance(e, Plan) and e.plan_id == m._plan_esperado]
            if not planes:
                break
            eff = m.plan_done(planes[-1].plan_id)
        todos += eff
    return m, todos


def eventos(efectos, tipo):
    return [e.datos for e in efectos if isinstance(e, F.Evento) and e.datos['tipo'] == tipo]


def test_ronda_g_reacciona_con_la_plantilla_y_arma_la_pista2_por_regla(catalogo_real):
    # Taza: roja, de plástico, para tomar. Pelota: roja. Banano: nada en común. Jarra: de plástico.
    m, efs = jugar_ronda(catalogo_real, 'guion', ['la pelota', 'el banano', 'la jarra'])
    reac = [(r['fuente'], r['texto'], r.get('atributo')) for r in eventos(efs, 'reaccion')
            if r['momento'] == 'fallo']
    assert reac == [('regla', 'La pelota también es roja, pero no es.', 'color'),
                    ('guion', 'guion de fallo', None),
                    ('regla', 'La jarra también es de plástico, pero no es.', 'material')]
    g2, = [g for g in eventos(efs, 'pista_generada') if g['k'] == 2]
    # "de plástico" descarta pelota y banano; "para tomar" descarta a los tres.
    assert (g2['fuente'], g2['atributo'], g2['texto'], g2['degradado']) == (
        'regla', 'uso', 'para tomar', False)
    assert g2['descartados'] == ['pelota', 'banano', 'jarra']
    assert g2['intentos_previos'] == ['la pelota', 'el banano', 'la jarra']
    p2 = [e for e in efs if isinstance(e, Plan) and e.tipo == 'pista' and e.datos['k'] == 2]
    assert p2[0].datos['texto'] == 'para tomar' and p2[0].datos['tipo'] == 'uso'
    assert p2[0].datos['reaccion'] == 'La jarra también es de plástico, pero no es.'


def test_ronda_l_no_usa_la_plantilla(catalogo_real):
    _, efs = jugar_ronda(catalogo_real, 'llm', ['la pelota', 'el banano', 'la jarra'])
    fuentes = {r['fuente'] for r in eventos(efs, 'reaccion') if r['momento'] == 'fallo'}
    assert fuentes <= {'llm', 'banco'}
    g2, = [g for g in eventos(efs, 'pista_generada') if g['k'] == 2]
    assert g2['fuente'] == 'llm'


def test_puesto_sin_registro_no_cuenta_para_la_regla(catalogo_real):
    """Como en L, lo de un puesto sin registro no se guarda ni alimenta la pista 2."""
    m = SessionFSM(catalogo_real, Judge(catalogo_real, MockJudgeLLM(catalogo_real, banco_test())),
                   FsmConfig(n_puestos=5, sin_registro=[1], modo='guion', rondas=1,
                             practica=False),
                   clock=lambda: 0.0, rng=random.Random(0))
    m.start()
    eff = m.barrido_listo({'izquierda': [Detection('taza', True, [1, 2, 3, 4])]})
    while not m._escuchando:
        eff = m.plan_done([e for e in eff if isinstance(e, Plan)][-1].plan_id)
    eff = m.asr(m.turn_id, 'la pelota')              # puesto 1, sin registro
    assert m.ronda.objetos_fallidos == [] and m.ronda.intentos_fallidos == []
    # El robot dice la plantilla, pero el evento no guarda lo que dijo el estudiante.
    reac, = [e.datos for e in eff if isinstance(e, F.Evento) and e.datos['tipo'] == 'reaccion'
             and e.datos['momento'] == 'fallo']
    assert (reac['fuente'], reac['texto'], reac['sin_registro']) == ('regla', None, True)
    turno = [e for e in eff if isinstance(e, Plan) and e.tipo == 'turno']
    assert turno[0].datos['reaccion'] == 'La pelota también es roja, pero no es.'
