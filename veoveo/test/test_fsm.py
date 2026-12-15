import random

import pytest

from veoveo.core import fsm as F
from veoveo.core.fsm import (AbrirTurno, Alerta, Barrer, CerrarTurno, Evento, FsmConfig,
                             PedirPistas, Plan, SessionFSM)
from veoveo.core.judge import Judge
from veoveo.core.judge_llm import MockJudgeLLM
from veoveo.core.reacciones import FiltroReacciones, Reacciones
from veoveo.core.vision import Detection

from conftest import banco_test, guion_test


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


def make(catalog, clock=None, **cfg):
    base = dict(sesion='T', curso='C9', n_puestos=5, sin_registro=[4], modo='guion',
                rondas=2, practica=False)
    base.update(cfg)
    clock = clock or Clock()
    m = SessionFSM(catalog, Judge(catalog, MockJudgeLLM(catalog, banco_test())), FsmConfig(**base),
                   clock=clock, rng=random.Random(0),
                   reacciones=Reacciones(FiltroReacciones(catalog), banco_test(), guion_test()))
    return m, clock


def of(effects, kind):
    return [e for e in effects if isinstance(e, kind)]


def plan(effects):
    plans = of(effects, Plan)
    assert plans, f'no hay plan en {effects}'
    return plans[-1]


def events(effects, tipo=None):
    evs = [e.datos for e in of(effects, Evento)]
    return [e for e in evs if tipo is None or e['tipo'] == tipo]


def ve(*ids, zona='izquierda'):
    return {zona: [Detection(i, True, [1, 2, 3, 4]) for i in ids]}


def done(m, effects):
    return m.plan_done(plan(effects).plan_id)


def hasta_escucha(m, visibles=('taza',), clues=None):
    """start/retiro → barrido → elección → coro → pista 1 → turno abierto."""
    eff = m.start() if m.estado == F.INICIO else m.retiro_confirmado()
    assert of(eff, Barrer)
    eff = m.barrido_listo(ve(*visibles))
    if of(eff, PedirPistas):
        eff = m.pistas_listas(clues)
    assert m.estado == F.CORO
    eff = done(m, eff)
    assert m.estado == F.PISTA and m.ronda.k == 1
    eff = done(m, eff)                          # pista dicha → anuncia puesto
    assert m.estado == F.ESPERA_INTENTO
    eff = done(m, eff)                          # puesto anunciado → abre turno
    assert of(eff, AbrirTurno)
    return eff


def fallar(m, texto='no sé qué es'):
    """Un intento fallido desde un turno abierto. Devuelve los efectos del juicio."""
    return m.asr(m.turn_id, texto)


def siguiente_turno(m, eff, pista2='Piensen en otra cosa.'):
    """Desde los efectos de un fallo, ejecuta planes hasta tener el turno abierto.
    En modo llm responde la pista 2 si la piden."""
    while not m._escuchando:
        pide = of(eff, F.GenerarPista2)
        eff = m.pista2_lista(pide[0].token, pista2, {'ms': 7}) if pide else done(m, eff)
    return eff


# --- Recorrido completo ------------------------------------------------------

def test_recorre_todos_los_estados_y_termina_la_sesion(catalogo_real):
    m, _ = make(catalogo_real)
    vistos = []
    eff = hasta_escucha(m)
    eff = m.asr(m.turn_id, 'es la taza')
    vistos.append(m.estado)
    assert m.estado == F.REVELAR
    done(m, eff)
    assert m.estado == F.RETIRO and 'taza' in m.usados
    # Ronda 2 con otro objeto.
    hasta_escucha(m, visibles=('taza', 'gorra'))
    assert m.ronda.numero == 2 and m.ronda.modo == 'guion' and m.ronda.objeto == 'gorra'
    eff = m.asr(m.turn_id, 'una gorra')
    done(m, eff)
    eff = m.retiro_confirmado()
    assert m.estado == F.FIN_SESION
    assert events(eff, 'fin_sesion')


def test_acierto_al_primer_intento(catalogo_real):
    m, clock = make(catalogo_real)
    hasta_escucha(m)
    clock.advance(12)
    eff = m.asr(m.turn_id, 'creo que es la taza', stt_ms=300)
    intento, = events(eff, 'intento')
    assert intento['texto'] == 'creo que es la taza' and intento['stt_ms'] == 300
    ver, = events(eff, 'veredicto')
    # Un solo candidato: decide la comparación local, sin juez_llm.
    assert (ver['resultado'], ver['metodo'], ver['via']) == ('acierto', 'exacto', 'local')
    assert events(eff, 'juez_llm') == []
    rev, = events(eff, 'revelar')
    assert rev == {**rev, 'acierto': True, 'motivo': 'acierto', 'intentos': 1, 'pistas': 1,
                   'ms_desde_pista1': 12000}
    p = plan(eff)
    assert p.tipo == 'revelar' and p.datos['acierto'] and p.datos['objeto'] == 'taza'


def test_eventos_llevan_campos_comunes(catalogo_real):
    m, _ = make(catalogo_real)
    eff = hasta_escucha(m)
    t, = events(eff, 'turno')
    assert {k: t[k] for k in ('sesion', 'curso', 'ronda', 'modo', 'estado')} == {
        'sesion': 'T', 'curso': 'C9', 'ronda': 1, 'modo': 'guion', 'estado': F.ESPERA_INTENTO}
    assert 'practica' not in t


# --- 3 pistas × 3 intentos y 9 fallos ----------------------------------------

def test_tres_pistas_por_tres_intentos_y_nueve_fallos(catalogo_real):
    m, _ = make(catalogo_real)
    eff = hasta_escucha(m)
    seats, ks = [], []
    for n in range(1, 10):
        seats.append(m.seat)
        ks.append(m.ronda.k)
        eff = fallar(m)
        if n < 9:
            if n % 3 == 0:
                p = plan(eff)
                assert m.estado == F.PISTA and p.tipo == 'pista' and p.datos['k'] == n // 3 + 1
                assert p.datos['tras_fallo']
            else:
                assert m.estado == F.ESPERA_INTENTO and plan(eff).tipo == 'turno'
            eff = siguiente_turno(m, eff)
    assert ks == [1, 1, 1, 2, 2, 2, 3, 3, 3]
    assert seats == [1, 2, 3, 4, 5, 1, 2, 3, 4]       # rotación cíclica de 5 puestos
    rev, = events(eff, 'revelar')
    assert (rev['motivo'], rev['acierto'], rev['intentos'], rev['pistas']) == ('9_fallos', False, 9, 3)
    assert m.estado == F.REVELAR


def test_textos_de_las_pistas_de_ficha(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    p1, p2, p3 = [(p.tipo, p.texto, p.fuente) for p in m.ronda.pistas]
    assert (p1, p3) == (('color', 'roja', 'ficha'), ('letra', 'T', 'ficha'))
    assert p2 == ('', '', 'regla')               # se arma al llegar a la pista 2


def test_la_rotacion_sigue_entre_rondas(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    eff = fallar(m)
    siguiente_turno(m, eff)
    done(m, m.asr(m.turn_id, 'la taza'))
    hasta_escucha(m, visibles=('gorra',), clues={'rasgos': [], 'pista': ''})
    assert m.seat == 3


# --- 30 s sin unmute ---------------------------------------------------------

def test_30s_sin_unmute_es_fallo(catalogo_real):
    m, clock = make(catalogo_real)
    hasta_escucha(m)
    turno = m.turn_id
    clock.advance(29.9)
    assert m.tick() == []
    clock.advance(0.1)
    eff = m.tick()
    assert CerrarTurno(turno) in eff
    intento, = events(eff, 'intento')
    assert intento['sin_unmute'] and intento['texto'] is None
    ver, = events(eff, 'veredicto')
    assert (ver['resultado'], ver['metodo']) == ('fallo', 'timeout')
    assert m.ronda.fallos == 1 and m.estado == F.ESPERA_INTENTO and plan(eff).tipo == 'turno'


def test_unmute_cancela_la_espera_de_30s(catalogo_real):
    m, clock = make(catalogo_real)
    hasta_escucha(m)
    clock.advance(10)
    m.unmute(m.turn_id)
    clock.advance(60)
    assert m.tick() == []
    eff = m.asr(m.turn_id, 'la taza')
    assert events(eff, 'revelar')[0]['motivo'] == 'acierto'


def test_la_espera_de_30s_empieza_al_abrir_el_turno(catalogo_real):
    m, clock = make(catalogo_real)
    eff = m.start()
    eff = m.barrido_listo(ve('taza'))
    eff = done(m, eff)           # coro
    eff = done(m, eff)           # pista 1 → plan de turno
    clock.advance(100)           # el anuncio tarda; no hay turno abierto
    assert m.tick() == []
    eff = done(m, eff)
    assert of(eff, AbrirTurno)
    clock.advance(29)
    assert m.tick() == []


# --- 3,5 min desde la Pista 1 ------------------------------------------------

def test_tiempo_de_ronda_revela(catalogo_real):
    m, clock = make(catalogo_real)
    hasta_escucha(m)
    m.unmute(m.turn_id)                         # para que no venzan los 30 s
    eff = fallar(m)
    eff = siguiente_turno(m, eff)
    m.unmute(m.turn_id)
    clock.advance(209)
    assert m.tick() == []
    # Hay un intento en curso (unmute): se espera la transcripción y se juzga.
    clock.advance(1)
    assert m.tick() == []
    eff = fallar(m)
    rev, = events(eff, 'revelar')
    assert (rev['motivo'], rev['acierto'], rev['ms_desde_pista1']) == ('tiempo', False, 210000)


def test_tiempo_vencido_esperando_unmute_revela_de_inmediato(catalogo_real):
    m, clock = make(catalogo_real, espera_unmute_s=1000)
    hasta_escucha(m)
    clock.advance(210)
    eff = m.tick()
    assert events(eff, 'revelar')[0]['motivo'] == 'tiempo'
    assert of(eff, CerrarTurno)


def test_tiempo_vencido_durante_un_plan_revela_al_terminarlo(catalogo_real):
    m, clock = make(catalogo_real, espera_unmute_s=1000)
    hasta_escucha(m)
    clock.advance(205)
    eff = fallar(m)                              # plan de turno en curso
    clock.advance(10)
    assert m.tick() == []
    eff = done(m, eff)
    assert events(eff, 'revelar')[0]['motivo'] == 'tiempo'


def test_el_reloj_arranca_en_la_pista_1(catalogo_real):
    m, clock = make(catalogo_real, espera_unmute_s=1000)
    eff = m.start()
    eff = m.barrido_listo(ve('taza'))
    clock.advance(500)                           # el coro no cuenta
    eff = done(m, eff)
    assert m.estado == F.PISTA
    eff = done(m, eff)
    eff = done(m, eff)
    clock.advance(209)
    assert m.tick() == []
    clock.advance(1)
    assert events(m.tick(), 'revelar')


def test_la_pausa_detiene_los_relojes(catalogo_real):
    m, clock = make(catalogo_real)
    hasta_escucha(m)
    clock.advance(20)
    m.control('pause')
    clock.advance(1000)
    assert m.tick() == []
    assert m.snapshot()['pausado']
    m.control('resume')
    clock.advance(9.9)
    assert m.tick() == []                        # 29,9 s activos de espera
    clock.advance(0.1)
    assert events(m.tick(), 'veredicto')[0]['metodo'] == 'timeout'
    # 3,5 min: 30 s activos ya pasaron; quedan 180.
    assert m.snapshot()['tiempo_restante_s'] == pytest.approx(180, abs=0.1)


def test_en_pausa_los_planes_se_retienen_hasta_reanudar(catalogo_real):
    m, _ = make(catalogo_real)
    eff = m.start()
    eff = m.barrido_listo(ve('taza'))
    m.control('pause')
    eff = done(m, eff)                           # termina el coro en pausa
    assert of(eff, Plan) == []
    assert m.estado == F.PISTA
    eff = m.control('resume')
    assert plan(eff).tipo == 'pista'


# --- Voz del robot (say fallidos en plan_done) ---------------------------------

SOCKET = 'Error in say service: Socket is not connected'


def test_say_fallido_alerta_y_queda_en_el_estado(catalogo_real):
    m, _ = make(catalogo_real)
    eff = m.start()
    eff = m.barrido_listo(ve('taza'))
    alerta = m.resultado_voz(1, 1, SOCKET)
    assert [a.mensaje for a in of(alerta, Alerta)][0].startswith('El robot no está hablando')
    assert m.snapshot()['voz'] == {'ok': False, 'racha': 1, 'error': SOCKET}
    assert not m.pausado                         # sin pausa configurada
    assert plan(done(m, eff)).tipo == 'pista'    # la ronda sigue
    assert of(m.resultado_voz(1, 0), Alerta)     # volvió a hablar
    assert m.snapshot()['voz']['ok'] is True


def test_n_planes_sin_voz_pausan_y_retienen_el_siguiente_plan(catalogo_real):
    m, _ = make(catalogo_real, pausa_tras_planes_sin_voz=2)
    eff = m.start()
    eff = m.barrido_listo(ve('taza'))
    assert m.resultado_voz(1, 1, SOCKET) and not m.pausado
    eff = done(m, eff)                           # coro mudo → pista 1
    efectos = m.resultado_voz(1, 1, SOCKET)      # pista 1 muda: pausa
    assert m.pausado
    ctl, = events(efectos, 'control')
    assert (ctl['cmd'], ctl['quien'], ctl['motivo']) == ('pause', 'sistema', 'sin_voz')
    assert 'Sesión en pausa' in of(efectos, Alerta)[-1].mensaje
    assert of(done(m, eff), Plan) == []          # lo que sigue espera a reanudar
    assert plan(m.control('resume')).tipo == 'turno'


def test_sin_voz_no_pausa_antes_de_iniciar(catalogo_real):
    m, _ = make(catalogo_real, pausa_tras_planes_sin_voz=1)
    m.resultado_voz(1, 1, SOCKET)
    assert not m.pausado and m.estado == F.INICIO


def test_pausa_sin_voz_desde_session_yaml():
    cfg = FsmConfig.from_session({'robot': {'pausa_tras_planes_sin_voz': 3}})
    assert cfg.pausa_tras_planes_sin_voz == 3
    assert FsmConfig.from_session({}).pausa_tras_planes_sin_voz == 0


# --- Rendición y otros objetos -------------------------------------------------

def test_rendicion_revela(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    eff = m.asr(m.turn_id, '¡Nos rendimos!')
    ver, = events(eff, 'veredicto')
    assert (ver['resultado'], ver['metodo']) == ('rendicion', 'comando')
    rev, = events(eff, 'revelar')
    assert (rev['motivo'], rev['acierto'], rev['intentos']) == ('rendicion', False, 1)
    assert plan(eff).datos['acierto'] is False


def test_nombrar_otro_objeto_es_fallo(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    eff = m.asr(m.turn_id, 'la cachucha')
    ver, = events(eff, 'veredicto')
    assert (ver['resultado'], ver['objeto']) == ('fallo', 'gorra')
    assert m.ronda.fallos == 1


# --- Corrección de veredicto y de transcripción -------------------------------

def test_corregir_fallo_a_acierto_revela_con_disculpa(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    eff = fallar(m, 'la tasa grandota')
    assert m.estado == F.ESPERA_INTENTO and m.ronda.fallos == 1
    plan_en_vuelo = plan(eff).plan_id            # anuncio del siguiente puesto
    eff = m.control('fix_verdict', {'resultado': 'acierto', 'quien': 'operador'})
    ver = events(eff, 'veredicto')[-1]
    assert (ver['resultado'], ver['metodo']) == ('acierto', 'operador')
    rev, = events(eff, 'revelar')
    assert (rev['motivo'], rev['intentos'], rev['acierto']) == ('acierto', 1, True)
    p = plan(eff)
    assert p.tipo == 'revelar' and p.datos['correccion']
    assert m.ronda.fallos == 0
    # El plan de turno que quedó en vuelo ya no avanza el estado.
    assert m.plan_done(plan_en_vuelo) == [] and m.estado == F.REVELAR


def test_corregir_transcripcion_rejuzga(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    fallar(m, 'la tapa')
    eff = m.control('fix_transcript', {'texto': 'la taza'})
    corr, = events(eff, 'transcripcion_corregida')
    assert (corr['antes'], corr['despues']) == ('la tapa', 'la taza')
    ver, = events(eff, 'veredicto')
    assert ver['corrige_turno'] == m._ultimo_juicio['turn_id'] and ver['metodo'] == 'exacto'
    assert events(eff, 'revelar')[0]['motivo'] == 'acierto'


def test_corregir_transcripcion_con_llm_registra_juez_llm(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    fallar(m, 'la tapa')
    eff = m.control('fix_transcript', {'texto': 'la taza o la pelota'})
    assert events(eff, 'juez_llm')[0]['corrige_turno'] == m._ultimo_juicio['turn_id']


def test_corregir_sin_cambio_solo_registra(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    fallar(m)
    eff = m.control('fix_verdict', {'resultado': 'fallo'})
    assert events(eff, 'veredicto') and of(eff, Plan) == []
    assert m.ronda.fallos == 1


def test_corregir_acierto_a_fallo_tras_revelar_solo_registra(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    m.asr(m.turn_id, 'la taza')
    eff = m.control('fix_verdict', {'resultado': 'fallo'})
    assert m.estado == F.REVELAR and m.ronda.acierto is False
    p = plan(eff)
    assert p.tipo == 'correccion' and p.datos['acierto'] is False


def test_corregir_el_paso_de_pista(catalogo_real):
    """El tercer fallo pasó a la pista 2; la corrección vuelve atrás y revela."""
    m, _ = make(catalogo_real)
    eff = hasta_escucha(m)
    for _ in range(2):
        eff = siguiente_turno(m, fallar(m))
    fallar(m)
    assert m.estado == F.PISTA and m.ronda.k == 2
    eff = m.control('fix_verdict', {'resultado': 'acierto'})
    rev, = events(eff, 'revelar')
    assert (rev['pistas'], rev['intentos']) == (1, 3)


# --- Elección -----------------------------------------------------------------

def test_sin_objetos_visibles_usa_la_reserva_y_alerta(catalogo_real):
    m, _ = make(catalogo_real)
    m.start()
    eff = m.barrido_listo({'izquierda': [], 'centro': [], 'derecha': []})
    assert of(eff, Alerta)
    assert m.ronda.objeto == 'jarra'
    assert len(events(eff, 'barrido_zona')) == 3


def test_no_repite_objetos_usados_ni_elige_reserva_o_practica(catalogo_real):
    m, _ = make(catalogo_real)
    m.start()
    m.barrido_listo(ve('taza', 'jarra', 'olla'))
    assert m.ronda.objeto == 'taza'
    m.usados.add('taza')
    m.estado, m.ronda = F.RETIRO, m.ronda
    m.retiro_confirmado()
    eff = m.barrido_listo(ve('taza', 'jarra', 'olla'))
    assert m.ronda.objeto == 'jarra' and of(eff, Alerta)


def test_eleccion_registra_zona_y_visibles(catalogo_real):
    m, _ = make(catalogo_real)
    m.start()
    eff = m.barrido_listo({'izquierda': [Detection('gorra', True, [1, 1, 2, 2])],
                           'centro': [Detection('taza', False)],
                           'derecha': [Detection('dado', True, [5, 5, 6, 6])]},
                          ms_vision={'izquierda': 800})
    el, = events(eff, 'eleccion')
    assert el['visibles'] == ['dado', 'gorra'] and el['objeto'] in ('dado', 'gorra')
    assert el['zona'] == ('izquierda' if el['objeto'] == 'gorra' else 'derecha')
    assert events(eff, 'barrido_zona')[0]['ms_vision'] == 800


def test_ronda_de_practica_primero(catalogo_real):
    m, _ = make(catalogo_real, practica=True, modo='llm')
    m.start()
    eff = m.barrido_listo(ve('taza'))
    assert (m.ronda.numero, m.ronda.modo, m.ronda.practica, m.ronda.objeto) == (0, 'llm', True, 'olla')
    assert all(e['practica'] is True and e['modo'] == 'llm' for e in events(eff))
    pide, = of(eff, PedirPistas)                      # la práctica se juega en el mismo modo
    assert pide.objeto == 'olla' and m.estado == F.ELECCION


# --- Pistas según el modo ------------------------------------------------------

def test_guion_las_tres_pistas_de_la_ficha_sin_pedir_vision(catalogo_real):
    m, _ = make(catalogo_real, modo='guion')
    m.start()
    eff = m.barrido_listo(ve('taza'))
    assert of(eff, PedirPistas) == []
    gen = events(eff, 'pista_generada')
    assert [(g['k'], g['fuente'], g['texto'], g['intentos_previos']) for g in gen] == [
        (1, 'ficha', 'roja', []), (3, 'ficha', 'T', [])]


def test_llm_pista1_de_la_descripcion_y_rasgos_en_memoria(catalogo_real):
    m, _ = make(catalogo_real, modo='llm')
    m.start()
    eff = m.barrido_listo(ve('taza'))
    pide, = of(eff, PedirPistas)
    assert (pide.objeto, pide.zona) == ('taza', 'izquierda')
    eff = m.pistas_listas({'rasgos': ['brillante', 'pequeña'], 'pista': 'Brilla con la luz.'}, ms=830)
    gen = events(eff, 'pista_generada')
    assert [(g['k'], g['fuente'], g['filtrada']) for g in gen] == [(1, 'llm', False), (3, 'ficha', False)]
    assert gen[0]['ms'] == 830 and gen[0]['texto'] == 'Brilla con la luz.'
    assert m.ronda.rasgos == ['brillante', 'pequeña']
    assert plan(done(m, eff)).datos['fuente'] == 'llm'


def test_llm_pista1_que_nombra_un_objeto_o_letra_se_filtra(catalogo_real):
    for pista in ('Parecida a una pelota.', 'Empieza con la letra T.'):
        m, _ = make(catalogo_real, modo='llm')
        m.start()
        m.barrido_listo(ve('taza'))
        eff = m.pistas_listas({'rasgos': ['x'], 'pista': pista})
        g1 = events(eff, 'pista_generada')[0]
        assert (g1['fuente'], g1['filtrada'], g1['texto']) == ('ficha', True, pista)
        assert m.ronda.pistas[0].texto == 'roja'


def test_llm_pista2_con_intentos_fallidos(catalogo_real):
    m, _ = make(catalogo_real, modo='llm', sin_registro=[2])
    hasta_escucha(m, clues={'rasgos': ['brillante', 'con oreja'], 'pista': 'Brilla mucho.'})
    textos = ['la pelota', 'el gorro', 'el banano']
    eff = None
    for i, t in enumerate(textos):
        eff = m.asr(m.turn_id, t)
        if i < 2:
            eff = siguiente_turno(m, eff)
    pide, = of(eff, F.GenerarPista2)
    assert (pide.objeto, pide.rasgos, pide.pista1) == ('taza', ['brillante', 'con oreja'], 'Brilla mucho.')
    assert pide.intentos_fallidos == ['la pelota', 'el banano']     # el puesto 2 es sin registro
    assert m.estado == F.PISTA and of(eff, Plan) == []              # espera la pista 2
    eff = m.pista2_lista(pide.token, 'No se come ni se viste.', {'ms': 640, 'modelo': 'mock'})
    g2, = events(eff, 'pista_generada')
    assert (g2['k'], g2['fuente'], g2['ms'], g2['intentos_previos']) == (2, 'llm', 640, ['la pelota', 'el banano'])
    p = plan(eff)
    assert (p.tipo, p.datos['k'], p.datos['texto'], p.datos['fuente']) == ('pista', 2, 'No se come ni se viste.', 'llm')


def test_llm_pista2_caida_usa_la_regla_degradada(catalogo_real):
    m, _ = make(catalogo_real, modo='llm')
    hasta_escucha(m, clues={'rasgos': ['x'], 'pista': 'Brilla mucho.'})
    for i in range(3):
        eff = m.asr(m.turn_id, 'no sé')
        if i < 2:
            eff = siguiente_turno(m, eff)
    pide, = of(eff, F.GenerarPista2)
    eff = m.pista2_lista(pide.token, None, {'ms': 2000, 'error': 'sin respuesta en 2 s'})
    g2, = events(eff, 'pista_generada')
    assert (g2['fuente'], g2['degradado'], g2['error']) == ('regla', True, 'sin respuesta en 2 s')
    assert (g2['atributo'], g2['descartados']) == ('material', [])
    assert of(eff, Alerta) and plan(eff).datos['texto'] == 'de plástico'


def test_llm_pista2_filtrada_o_vetada_usa_la_regla(catalogo_real):
    def hasta_pista2(texto):
        m, _ = make(catalogo_real, modo='llm')
        hasta_escucha(m, clues={'rasgos': ['x'], 'pista': 'Brilla mucho.'})
        for i in range(3):
            eff = m.asr(m.turn_id, 'la pelota')
            if i < 2:
                eff = siguiente_turno(m, eff)
        pide, = of(eff, F.GenerarPista2)
        return m, m.pista2_lista(pide.token, texto, {'ms': 9})
    m, eff = hasta_pista2('Empieza con la letra T.')
    g2, = events(eff, 'pista_generada')
    assert (g2['fuente'], g2['filtrada'], g2['degradado'], g2['texto']) == (
        'regla', True, False, 'Empieza con la letra T.')
    assert plan(eff).datos['texto'] == 'de plástico'      # la pelota es de caucho
    m, eff = hasta_pista2('Sirve para tomar algo.')
    assert plan(eff).datos['fuente'] == 'llm'
    eff = m.control('veto_clue', {'k': 2})
    p = plan(eff)
    assert (p.tipo, p.datos['tipo'], p.datos['texto']) == ('correccion', 'material', 'de plástico')
    assert m.ronda.pistas[1].fuente == 'regla'


def test_llm_pista2_vieja_se_ignora(catalogo_real):
    m, _ = make(catalogo_real, modo='llm')
    hasta_escucha(m, clues={'rasgos': ['x'], 'pista': 'Brilla mucho.'})
    for i in range(3):
        eff = m.asr(m.turn_id, 'no sé')
        if i < 2:
            eff = siguiente_turno(m, eff)
    pide, = of(eff, F.GenerarPista2)
    m.control('skip')
    assert m.pista2_lista(pide.token, 'tarde', {}) == []


def test_vision_caida_usa_la_ficha(catalogo_real):
    m, _ = make(catalogo_real, modo='llm')
    m.start()
    m.barrido_listo(ve('taza'))
    m.pistas_listas(None)
    assert [p.fuente for p in m.ronda.pistas] == ['ficha', 'regla', 'ficha']
    assert not m.ronda.pista2_llm                # sin descripción, la pista 2 es la regla


def test_vetar_pista_dicha_la_cambia_por_la_ficha(catalogo_real):
    m, _ = make(catalogo_real, modo='llm')
    hasta_escucha(m, clues={'rasgos': ['azul'], 'pista': 'Es azul como el cielo.'})
    eff = m.control('veto_clue', {'k': 1})
    vet, = events(eff, 'pista_vetada')
    assert vet['texto_original'] == 'Es azul como el cielo.'
    p = plan(eff)
    assert p.tipo == 'correccion' and p.datos['texto'] == 'roja'
    assert m.ronda.pistas[0].fuente == 'ficha'
    assert m.plan_done(p.plan_id) == []              # no avanza


def test_vetar_pista1_durante_el_coro_dice_la_ficha(catalogo_real):
    """La pista 1 existe desde Elección: el operador la ve y la puede vetar en el coro.
    Vetada antes de decirla, el robot dice la de la ficha y no hay corrección en voz alta."""
    m, _ = make(catalogo_real, modo='llm')
    m.start()
    m.barrido_listo(ve('taza'))
    eff = m.pistas_listas({'rasgos': ['roja'], 'pista': 'Brilla como un rubí.'})
    assert m.estado == F.CORO
    p1, = [p for p in m.snapshot()['pistas'] if p['k'] == 1]
    assert (p1['fuente'], p1['dicha'], p1['texto']) == ('llm', False, 'Brilla como un rubí.')
    coro = plan(eff)
    eff = m.control('veto_clue', {'k': 1})
    vet, = events(eff, 'pista_vetada')
    assert (vet['k'], vet['texto_original']) == (1, 'Brilla como un rubí.')
    assert of(eff, Plan) == [] and m.estado == F.CORO      # sin corrección: aún no se dijo
    eff = m.plan_done(coro.plan_id)
    pista = plan(eff)
    assert pista.tipo == 'pista' and pista.datos['texto'] == 'roja'
    assert m.ronda.pistas[0].fuente == 'ficha'


# --- Turnos, puestos sin registro y control -----------------------------------

def test_puesto_sin_registro_no_guarda_texto(catalogo_real):
    m, _ = make(catalogo_real, n_puestos=5, sin_registro=[1])
    eff = hasta_escucha(m)
    assert of(eff, AbrirTurno)[0].sin_registro
    eff = m.asr(m.turn_id, 'la taza')
    intento, = events(eff, 'intento')
    assert intento['texto'] is None and intento['sin_registro']
    assert events(eff, 'veredicto')[0]['resultado'] == 'acierto'


def test_no_record_marca_un_puesto(catalogo_real):
    m, _ = make(catalogo_real, sin_registro=[])
    m.control('no_record', {'seat': 2})
    hasta_escucha(m)
    eff = siguiente_turno(m, fallar(m))
    assert of(eff, AbrirTurno)[0].seat == 2 and of(eff, AbrirTurno)[0].sin_registro


def test_asr_de_otro_turno_y_plan_done_viejo_se_ignoran(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    assert m.asr('otro-turno', 'la taza') == []
    assert m.plan_done('r1-p1') == []
    assert m.estado == F.ESPERA_INTENTO


def test_repetir_no_avanza(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    eff = m.control('repeat')
    p = plan(eff)
    assert p.tipo == 'repetir' and p.datos['tipo_original'] == 'turno'
    assert m.plan_done(p.plan_id) == [] and m.estado == F.ESPERA_INTENTO


def test_saltar_ronda_va_a_retiro(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    eff = m.control('skip')
    assert of(eff, CerrarTurno) and m.estado == F.RETIRO and 'taza' in m.usados
    assert events(eff, 'control')[0]['cmd'] == 'skip'
    salt, = events(eff, 'ronda_saltada')
    assert (salt['objeto'], salt['intentos'], salt['pistas']) == ('taza', 0, 1)
    assert events(eff, 'revelar') == [] and of(eff, Plan) == []
    eff = m.control('retirado', {'quien': 'observador'})
    assert m.estado == F.BARRIDO and m.ronda.numero == 2 and of(eff, Barrer)


def test_terminar_sesion(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    eff = m.control('end')
    assert m.estado == F.FIN_SESION and of(eff, CerrarTurno)


# --- Nueva sesión sin reiniciar el game_manager --------------------------------

def test_start_despues_de_terminar_alerta_y_no_inicia(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    m.control('end')
    eff = m.control('start')
    assert m.estado == F.FIN_SESION and of(eff, Barrer) == []
    assert 'Nueva sesión' in of(eff, Alerta)[0].mensaje


def test_nueva_sesion_solo_desde_fin_de_sesion(catalogo_real):
    m, _ = make(catalogo_real)
    eff = m.control('nueva_sesion')
    assert m.estado == F.INICIO and m.cfg.sesion == 'T' and of(eff, Alerta)
    hasta_escucha(m)
    eff = m.control('nueva_sesion')
    assert m.estado == F.ESPERA_INTENTO and m.cfg.sesion == 'T' and of(eff, Alerta)


def test_nueva_sesion_vuelve_a_inicio_con_otro_id_y_se_juega_entera(catalogo_real):
    m, clock = make(catalogo_real)
    eff = hasta_escucha(m)
    m.usados.add('taza')
    m.control('pause')
    eff = m.control('end')
    assert m.estado == F.FIN_SESION and m.pausado

    eff = m.control('nueva_sesion', {'quien': 'operador'})
    ctl, = events(eff, 'control')               # el comando queda en la sesión que termina
    assert ctl['cmd'] == 'nueva_sesion' and ctl['sesion'] == 'T'
    assert ctl['estado'] == F.FIN_SESION
    assert of(eff, Plan) == []                  # el robot sigue sentado hasta el start
    assert m.estado == F.INICIO and m.cfg.sesion == 'T-2' and m.numero_sesion == 2
    assert m.ronda is None and m.usados == set() and not m.pausado
    assert m.turn_id is None and m.voz.ok
    snap = m.snapshot()
    assert snap['sesion'] == 'T-2' and snap['estado'] == F.INICIO and snap['ronda'] is None

    # La sesión nueva se juega igual que la primera: de pie, ronda 1, eventos con su id.
    eff = m.control('start')
    assert [p.datos.get('nombre') for p in of(eff, Plan) if p.tipo == 'postura'] == ['Stand']
    assert of(eff, Barrer) and m.estado == F.BARRIDO and m.ronda.numero == 1
    assert all(e['sesion'] == 'T-2' for e in events(eff))
    m.control('end')
    m.control('nueva_sesion')
    assert m.cfg.sesion == 'T-3' and m.estado == F.INICIO


def test_nueva_sesion_ignora_lo_que_llega_tarde_de_la_anterior(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    viejo_turno = m.turn_id
    plan_viejo = m._ultimo_plan.plan_id
    m.control('end')
    m.control('nueva_sesion')
    m.control('start')
    assert m.estado == F.BARRIDO
    m.asr(viejo_turno, 'una taza')
    m.plan_done(plan_viejo)
    assert m.estado == F.BARRIDO and m.ronda.intentos == 0


def test_nueva_sesion_olvida_la_lista_y_puede_cambiar_de_modo(catalogo_real):
    m, _ = make(catalogo_real)
    m.control('start', {'turnos': 'nombres',
                        'participantes': [{'nombre': 'Zoraida'}, {'nombre': 'Eufrasio'}]})
    assert m.turnos == 'nombres'
    m.control('end')
    m.control('nueva_sesion')
    assert m.turnos == 'puestos' and m.snapshot()['participantes'] == []
    m.precarga = [{'nombre': 'Zoraida'}]         # el nodo vuelve a poner la lista local
    assert m.snapshot()['precarga'] == [{'nombre': 'Zoraida'}]
    m.control('start')
    assert m.turnos == 'puestos' and m.estado == F.BARRIDO


def test_start_desde_la_consola_inicia_una_sola_vez(catalogo_real):
    m, _ = make(catalogo_real)
    eff = m.control('start', {'quien': 'tallerista'})
    assert of(eff, Barrer) and m.estado == F.BARRIDO
    assert events(eff, 'control')[0]['cmd'] == 'start'
    assert of(m.control('start'), Barrer) == []


def test_comando_desconocido_alerta(catalogo_real):
    m, _ = make(catalogo_real)
    assert of(m.control('bailar'), Alerta)


def test_config_desde_session_yaml():
    import os
    import yaml
    path = os.path.join(os.path.dirname(__file__), '..', 'config', 'session.yaml')
    with open(path, encoding='utf-8') as f:
        cfg = FsmConfig.from_session(yaml.safe_load(f))
    assert (cfg.intentos_por_pista, cfg.pistas, cfg.max_fallos) == (3, 3, 9)
    assert (cfg.ronda_s, cfg.espera_unmute_s) == (210, 30)
    assert (cfg.modo, cfg.curso, cfg.rondas, cfg.practica) == ('llm', 'C1', 8, True)
    assert cfg.n_puestos == 25


def test_rondas_desde_session_yaml_y_validadas():
    assert FsmConfig.from_session({'rondas': 3}).secuencia() == [True, False, False, False]
    assert FsmConfig.from_session({}).rondas == 8
    for malo in (0, -1, 2.5, '8', True, None):
        with pytest.raises(ValueError, match='rondas'):
            FsmConfig.from_session({'rondas': malo})


# --- Resiliencia (RNF3) ---------------------------------------------------------

ZONAS_CAL = {'taza': 'izquierda', 'gorra': 'centro', 'dado': 'derecha', 'zapato': 'derecha'}


def make_degradable(catalogo_real, falla='', **cfg):
    m, clock = make(catalogo_real, **cfg)
    m.judge = Judge(catalogo_real, MockJudgeLLM(catalogo_real, banco_test(), falla=falla))
    m.zonas_objetos = dict(ZONAS_CAL)
    return m, clock


def test_sin_fallas_nada_queda_degradado(catalogo_real):
    m, _ = make_degradable(catalogo_real)
    eff = hasta_escucha(m)
    eff = m.asr(m.turn_id, 'la taza')
    assert not any(e.get('degradado') for e in events(eff))
    assert events(eff, 'revelar')[0]['degradada'] is False
    assert of(eff, Alerta) == []


def test_llm_caido_la_ronda_sigue_con_el_determinista(catalogo_real):
    m, _ = make_degradable(catalogo_real, falla='error')
    hasta_escucha(m)
    eff = fallar(m)
    ver, = events(eff, 'veredicto')
    assert ver['degradado'] and ver['revision'] and ver['metodo'] == 'determinista'
    assert events(eff, 'juez_llm')[0]['degradado'] is True
    assert len(of(eff, Alerta)) == 1 and 'juez LLM' in of(eff, Alerta)[0].mensaje
    assert m.estado == F.ESPERA_INTENTO                 # la ronda no se detiene
    eff = siguiente_turno(m, eff)
    eff = m.asr(m.turn_id, 'es la taza')
    assert of(eff, Alerta) == []                        # una alerta por ronda y tipo
    rev, = events(eff, 'revelar')
    assert (rev['motivo'], rev['degradada']) == ('acierto', True)


def test_vision_caida_en_una_zona_elige_con_la_calibracion(catalogo_real):
    m, _ = make_degradable(catalogo_real)
    m.start()
    eff = m.barrido_listo({'izquierda': [], 'centro': []}, fallidas={'derecha': 'timeout'})
    zonas = {e['zona']: e for e in events(eff, 'barrido_zona')}
    assert zonas['derecha']['degradado'] and zonas['derecha']['error'] == 'timeout'
    assert not zonas['izquierda']['degradado']
    el, = events(eff, 'eleccion')
    assert el['objeto'] in ('dado', 'zapato') and el['metodo'] == 'calibracion'
    assert el['zona'] == 'derecha' and el['degradado'] is True
    assert len(of(eff, Alerta)) == 1 and m.ronda.degradada


def test_vision_caida_en_modo_llm_usa_pistas_de_ficha_sin_pedirlas(catalogo_real):
    m, _ = make_degradable(catalogo_real, modo='llm')
    m.start()
    fallidas = {z: 'falla simulada' for z in ('izquierda', 'centro', 'derecha')}
    eff = m.barrido_listo({}, fallidas=fallidas)
    assert of(eff, PedirPistas) == [] and m.estado == F.CORO
    gen = events(eff, 'pista_generada')
    assert [(g['k'], g['fuente'], g['degradado']) for g in gen] == [
        (1, 'ficha', True), (3, 'ficha', False)]                 # la letra siempre es ficha


def test_pistas_de_vision_caidas_degradan(catalogo_real):
    m, _ = make_degradable(catalogo_real, modo='llm')
    m.start()
    m.barrido_listo(ve('taza'))
    eff = m.pistas_listas(None, error='Detect sin respuesta')
    assert [g['degradado'] for g in events(eff, 'pista_generada')][:1] == [True]
    assert 'Detect sin respuesta' in of(eff, Alerta)[0].mensaje


def test_modo_llm_sin_red_cae_entero_al_respaldo(catalogo_real):
    """Modo llm con la visión, el juez LLM y ClueLLM caídos: pista 1 de la ficha,
    pista 2 por la regla del guion, reacciones del banco y juez determinista, todo
    con degradado: true. La ronda se juega igual."""
    m, _ = make_degradable(catalogo_real, falla='error', modo='llm')
    m.start()
    m.barrido_listo(ve('taza'))
    eff = m.pistas_listas(None, error='sin red')
    p1 = events(eff, 'pista_generada')[0]
    assert (p1['k'], p1['fuente'], p1['texto'], p1['degradado']) == (1, 'ficha', 'roja', True)
    eff = done(m, eff)
    eff = done(m, eff)
    eff = done(m, eff)
    evs = []
    # Intentos con varios candidatos: van al LLM, que está caído.
    for i, texto in enumerate(('la pelota o el banano', 'el banano o la gorra',
                               'la gorra o el dado')):
        eff = fallar(m, texto)
        evs += events(eff)
        if i < 2:
            eff = siguiente_turno(m, eff)
    # Sin descripción del objeto no se llama a ClueLLM: la pista 2 sale de la regla.
    assert of(eff, F.GenerarPista2) == [] and m.ronda.k == 2
    p2, = [e for e in evs if e['tipo'] == 'pista_generada']
    assert (p2['k'], p2['fuente'], p2['degradado']) == (2, 'regla', True)
    assert p2['descartados'] and p2['atributo'] in ('forma', 'material', 'uso')
    vers = [e for e in evs if e['tipo'] == 'veredicto']
    assert len(vers) == 3 and all(v['metodo'] in ('exacto', 'similitud') and v['degradado']
                                  and v['revision'] for v in vers)     # juez determinista
    reacs = [e for e in evs if e['tipo'] == 'reaccion' and e['momento'] == 'fallo']
    assert reacs and all(r['fuente'] == 'banco' and r['degradado'] for r in reacs)
    assert m.ronda.degradada and m.ronda.pistas[1].fuente == 'regla'
    # Un intento con un solo candidato se decide local aunque no haya red.
    eff = siguiente_turno(m, eff)
    eff = m.asr(m.turn_id, 'la taza')
    ver, = events(eff, 'veredicto')
    assert (ver['resultado'], ver['via'], ver['degradado']) == ('acierto', 'local', False)


def test_corregir_no_borra_la_degradacion(catalogo_real):
    m, _ = make_degradable(catalogo_real, falla='error')
    hasta_escucha(m)
    fallar(m)
    eff = m.control('fix_verdict', {'resultado': 'acierto'})
    assert events(eff, 'revelar')[0]['degradada'] is True


# --- Intento ambiguo ------------------------------------------------------------

def test_ambiguo_mismo_puesto_repite_sin_gastar_intento(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    seat, turno = m.seat, m.turn_id
    eff = m.asr(m.turn_id, 'la taza o la pelota')
    ver, = events(eff, 'veredicto')
    assert (ver['resultado'], ver['metodo']) == ('ambiguo', 'llm')
    p = plan(eff)
    assert p.tipo == 'turno' and p.datos['ambiguo'] and p.datos['seat'] == seat
    assert (m.ronda.fallos, m.ronda.intentos, m.ronda.intentos_en_pista) == (0, 0, 0)
    eff = done(m, eff)
    abre, = of(eff, AbrirTurno)
    assert abre.seat == seat and abre.turn_id != turno
    eff = m.asr(m.turn_id, 'la taza')
    rev, = events(eff, 'revelar')
    assert (rev['acierto'], rev['intentos'], rev['pistas']) == (True, 1, 1)


def test_varios_ambiguos_no_avanzan_la_pista(catalogo_real):
    m, _ = make(catalogo_real)
    eff = hasta_escucha(m)
    for _ in range(4):
        eff = done(m, m.asr(m.turn_id, 'el banano o la manzana'))
    assert m.ronda.k == 1 and m.ronda.fallos == 0 and m.seat == 1


def test_ambiguo_con_el_tiempo_vencido_revela(catalogo_real):
    m, clock = make(catalogo_real)
    hasta_escucha(m)
    m.unmute(m.turn_id)
    clock.advance(211)
    m.tick()
    eff = m.asr(m.turn_id, 'la taza o la pelota')
    assert events(eff, 'revelar')[0]['motivo'] == 'tiempo'


def test_corregir_un_ambiguo_a_acierto(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    m.asr(m.turn_id, 'la taza o la pelota')
    eff = m.control('fix_verdict', {'resultado': 'acierto'})
    assert events(eff, 'revelar')[0]['intentos'] == 1


# --- Reacciones -------------------------------------------------------------------

class LLMFijo:
    """LLM de prueba que siempre responde lo mismo."""
    modelo, version_prompt = 'fijo', 'v'

    def __init__(self, objeto, reaccion, ambiguo=False):
        from veoveo.core.judge_llm import LLMRespuesta
        self.r = LLMRespuesta(objeto, ambiguo, reaccion, '{}')

    def resolve(self, text, target_id, candidates):
        return self.r

    def preflight(self):
        return True, ''


def test_guion_coro_y_anuncio_fijos(catalogo_real):
    m, _ = make(catalogo_real)                       # la ronda 1 es de guion
    m.start()
    eff = m.barrido_listo(ve('taza'))
    coro = [e for e in events(eff, 'reaccion') if e['momento'] == 'coro']
    assert (coro[0]['texto'], coro[0]['fuente']) == ('guion de coro', 'guion')
    assert plan(eff).datos['intro'] == 'guion de coro'
    eff = done(m, done(m, eff))
    anuncio, = events(eff, 'reaccion')
    assert (anuncio['momento'], anuncio['texto'], anuncio['fuente']) == ('anuncio', 'guion de anuncio 1', 'guion')
    assert plan(eff).datos['anuncio'] == 'guion de anuncio 1'


def test_llm_coro_y_anuncio_salen_del_banco(catalogo_real):
    m, _ = make(catalogo_real, modo='llm')
    m.start()
    m.barrido_listo(ve('taza'))
    eff = m.pistas_listas({'rasgos': ['x'], 'pista': 'Brilla mucho.'})
    coro = [e for e in events(eff, 'reaccion') if e['momento'] == 'coro']
    assert (coro[0]['texto'], coro[0]['fuente']) == ('frase de coro', 'banco')
    eff = done(m, done(m, eff))
    anuncio, = events(eff, 'reaccion')
    assert (anuncio['texto'], anuncio['fuente']) == ('frase de anuncio 1', 'banco')


def test_guion_ignora_la_frase_del_llm(catalogo_real):
    m, _ = make(catalogo_real)
    m.judge = Judge(catalogo_real, LLMFijo(None, '¡Sigan así!'))
    hasta_escucha(m)
    eff = fallar(m)
    reac = [e for e in events(eff, 'reaccion') if e['momento'] == 'fallo'][0]
    assert (reac['fuente'], reac['texto']) == ('guion', 'guion de fallo')
    assert plan(eff).datos['reaccion'] == 'guion de fallo'
    assert events(eff, 'juez_llm')                   # el juez es el mismo en G y L


def test_llm_reaccion_del_juez_va_al_plan(catalogo_real):
    m, _ = make(catalogo_real, modo='llm')
    m.judge = Judge(catalogo_real, LLMFijo(None, '¡Sigan así!'))
    hasta_escucha(m, clues={'rasgos': ['x'], 'pista': 'Brilla mucho.'})
    eff = fallar(m)
    reac = [e for e in events(eff, 'reaccion') if e['momento'] == 'fallo'][0]
    assert (reac['fuente'], reac['texto'], reac['filtrada']) == ('llm', '¡Sigan así!', False)
    assert plan(eff).datos['reaccion'] == '¡Sigan así!'


def test_llm_reaccion_que_da_pistas_se_reemplaza(catalogo_real):
    m, _ = make(catalogo_real, modo='llm')
    m.judge = Judge(catalogo_real, LLMFijo(None, 'Casi, es roja'))
    hasta_escucha(m, clues={'rasgos': ['x'], 'pista': 'Brilla mucho.'})
    eff = fallar(m)
    reac = [e for e in events(eff, 'reaccion') if e['momento'] == 'fallo'][0]
    assert (reac['fuente'], reac['filtrada'], reac['texto']) == ('banco', True, 'frase de fallo')
    assert 'roja' in reac['motivo_filtro']


def test_llm_caido_reaccion_del_banco_degradada(catalogo_real):
    m, _ = make_degradable(catalogo_real, falla='error', modo='llm')
    hasta_escucha(m, clues={'rasgos': ['x'], 'pista': 'Brilla mucho.'})
    eff = fallar(m)
    reac = [e for e in events(eff, 'reaccion') if e['momento'] == 'fallo'][0]
    assert (reac['fuente'], reac['degradado']) == ('banco', True)


def test_acierto_celebra_en_revelar(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    eff = m.asr(m.turn_id, 'la taza')
    assert plan(eff).datos['reaccion'] == 'guion de acierto'


def test_rendicion_no_tiene_reaccion(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    eff = m.asr(m.turn_id, 'nos rendimos')
    assert events(eff, 'reaccion') == [] and plan(eff).datos['reaccion'] is None


def test_timeout_tiene_su_reaccion(catalogo_real):
    m, clock = make(catalogo_real)
    hasta_escucha(m)
    clock.advance(30)
    eff = m.tick()
    reac = [e for e in events(eff, 'reaccion') if e['momento'] == 'timeout']
    assert reac[0]['texto'] == 'guion de timeout' and plan(eff).datos['reaccion'] == 'guion de timeout'


# --- Modo por sesión ---------------------------------------------------------------

def test_secuencia_practica_y_ocho_rondas():
    assert FsmConfig().secuencia() == [True] + [False] * 8
    assert FsmConfig(rondas=2, practica=False).secuencia() == [False, False]
    assert FsmConfig().secuencia(hay_objeto_practica=False) == [False] * 8


def test_modo_y_curso_se_validan():
    for malo in ('G', 'L', 'LLM', ''):
        with pytest.raises(ValueError):
            FsmConfig(modo=malo)
    with pytest.raises(ValueError):
        FsmConfig(curso='Noveno de Ana')
    assert FsmConfig(modo='guion', curso='9B').curso == '9B'
    assert FsmConfig().modo == 'llm'


def test_modo_por_defecto_llm_y_condicion_rechazada():
    assert FsmConfig.from_session({}).modo == 'llm'
    assert FsmConfig.from_session({'modo': 'guion'}).modo == 'guion'
    with pytest.raises(ValueError, match='condicion'):
        FsmConfig.from_session({'condicion': 'L'})


@pytest.mark.parametrize('modo', ['llm', 'guion'])
def test_toda_la_sesion_en_un_modo_con_la_practica_marcada(catalogo_real, modo):
    m, _ = make(catalogo_real, practica=True, modo=modo, rondas=3)
    vistos, evs = [], []
    evs += events(m.start())
    while m.estado != F.FIN_SESION:
        vistos.append((m.ronda.numero, m.ronda.modo, m.ronda.practica))
        evs += events(m.control('skip')) + events(m.control('retirado'))
    assert vistos == [(0, modo, True)] + [(n, modo, False) for n in (1, 2, 3)]
    assert {(e['modo'], e['curso']) for e in evs} == {(modo, 'C9')}
    assert not any('condicion' in e or 'bloque' in e for e in evs)
    assert {e['ronda'] for e in evs if e.get('practica')} == {0}


# --- Juicio fuera del callback (asr_recibida → Juzgar → juicio_listo) ------------

def test_juicio_diferido_y_la_ronda_sigue_viva_mientras_tanto(catalogo_real):
    m, clock = make(catalogo_real)
    hasta_escucha(m)
    turno = m.turn_id
    eff = m.asr_recibida(turno, 'la taza')
    pide, = of(eff, F.Juzgar)
    assert (pide.turn_id, pide.texto, pide.objeto) == (turno, 'la taza', 'taza')
    assert m.estado == F.JUICIO and events(eff, 'intento')
    clock.advance(1)
    assert m.tick() == []                                 # el tick sigue funcionando
    assert of(m.control('pause'), Alerta) == []
    m.control('resume')
    eff = m.juicio_listo(turno, m.judge.judge('la taza', 'taza'))
    assert events(eff, 'revelar')[0]['acierto'] is True


def test_juicio_que_llega_tarde_se_ignora(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    turno = m.turn_id
    m.asr_recibida(turno, 'la taza')
    m.control('skip')
    assert m.juicio_listo(turno, m.judge.judge('la taza', 'taza')) == []
    assert m.estado == F.RETIRO


def test_en_pausa_el_juicio_sale_y_el_plan_espera(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    turno = m.turn_id
    m.control('pause')
    eff = m.asr_recibida(turno, 'no sé')
    assert of(eff, F.Juzgar)                              # el juicio no espera a reanudar
    eff = m.juicio_listo(turno, m.judge.judge('no sé', 'taza'))
    assert of(eff, Plan) == [] and events(eff, 'veredicto')
    assert plan(m.control('resume')).tipo == 'turno'


# --- Estado para la consola (fase 6) ---------------------------------------------

def test_snapshot_lleva_puestos_pistas_y_ultimo_juicio(catalogo_real):
    m, _ = make(catalogo_real, modo='llm')
    s = m.snapshot()
    assert (s['n_puestos'], s['sin_registro'], s['pistas'], s['ultimo_juicio']) == (5, [4], [], None)
    assert s['modo'] == 'llm' and 'condicion' not in s
    hasta_escucha(m, clues={'rasgos': ['brillante'], 'pista': 'Brilla mucho.'})
    p1, p3 = m.snapshot()['pistas']                 # la pista 2 de ClueLLM aún no existe
    assert (p1['k'], p1['fuente'], p1['texto'], p1['dicha']) == (1, 'llm', 'Brilla mucho.', True)
    assert (p3['k'], p3['tipo'], p3['dicha']) == (3, 'letra', False)
    turno, seat = m.turn_id, m.seat
    eff = fallar(m, 'la gorra')
    ver, = events(eff, 'veredicto')
    assert ver['turn_id'] == turno
    j = m.snapshot()['ultimo_juicio']
    assert j == {'turn_id': turno, 'seat': seat, 'resultado': 'fallo', 'metodo': ver['metodo'],
                 'revision': ver['revision'], 'texto': 'la gorra', 'nombre': None}
    m.control('fix_verdict', {'resultado': 'acierto', 'quien': 'operador'})
    j = m.snapshot()['ultimo_juicio']
    assert (j['resultado'], j['metodo'], j['revision']) == ('acierto', 'operador', False)


def test_snapshot_no_muestra_el_texto_de_un_puesto_sin_registro(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    m.control('no_record', {'seat': m.seat})
    assert m.seat in m.snapshot()['sin_registro']
    fallar(m, 'la gorra')
    j = m.snapshot()['ultimo_juicio']
    assert j['texto'] is None and j['resultado'] == 'fallo'


def test_barrido_zona_registra_modelo_y_version_de_la_deteccion(catalog):
    m, _ = make(catalog)
    m.start()
    eff = m.barrido_listo(ve('taza'), info_vision={'modelo': 'gemini-x',
                                                   'version_prompt': 'deteccion-v1'})
    for e in events(eff, 'barrido_zona'):
        assert e['modelo'] == 'gemini-x' and e['version_prompt'] == 'deteccion-v1'



# --- Juez híbrido en la máquina de estados -----------------------------------------

def test_veredicto_registra_via(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    eff = m.asr(m.turn_id, 'la taza o la pelota')
    assert events(eff, 'veredicto')[0]['via'] == 'llm'
    eff = siguiente_turno(m, eff)
    eff = m.asr(m.turn_id, 'la pelota')
    assert events(eff, 'veredicto')[0]['via'] == 'local'


def test_puesto_sin_registro_nunca_pide_al_llm(catalogo_real):
    """Sin registro: el efecto Juzgar va con solo_local, y aunque el LLM esté caído
    el intento se decide sin degradar; si no decide, es fallo para revisión."""
    m, _ = make_degradable(catalogo_real, falla='error', modo='llm')
    hasta_escucha(m)
    m.control('no_record', {'seat': m.seat})
    pide = of(m.asr_recibida(m.turn_id, 'la taza o la pelota'), F.Juzgar)
    assert pide and pide[0].solo_local
    eff = m.juicio_listo(m.turn_id, m.judge.judge('la taza o la pelota', 'taza', solo_local=True))
    ver, = events(eff, 'veredicto')
    assert (ver['resultado'], ver['via'], ver['revision'], ver['degradado']) == (
        'fallo', 'local', True, False)
    assert events(eff, 'juez_llm') == [] and 'llm' not in m.ronda.alertas
    reac = [e for e in events(eff, 'reaccion') if e['momento'] == 'fallo']
    assert reac and reac[0]['fuente'] == 'banco'


# --- Objetos de hoy: la elección solo toma los que están en el salón ---------------

def test_from_session_lee_los_objetos_de_hoy():
    assert F.FsmConfig.from_session({'objetos': ['taza', 'gorra']}).objetos == ['taza', 'gorra']
    assert F.FsmConfig.from_session({}).objetos == []


def test_un_objeto_visible_que_no_esta_hoy_no_se_elige(catalogo_real):
    for semilla in range(5):
        m, _ = make(catalogo_real, objetos=['gorra', 'jarra'])
        m.rng = random.Random(semilla)
        m.start()
        m.barrido_listo(ve('taza', 'gorra', 'pelota'))
        assert m.ronda.objeto == 'gorra'


def test_sin_objetos_de_hoy_visibles_usa_la_reserva_si_esta_hoy(catalogo_real):
    m, _ = make(catalogo_real, objetos=['gorra', 'jarra'])
    m.start()
    eff = m.barrido_listo(ve('taza', 'pelota'))
    el, = events(eff, 'eleccion')
    assert (m.ronda.objeto, el['metodo']) == ('jarra', 'reserva') and of(eff, Alerta)


def test_si_la_reserva_no_esta_hoy_elige_uno_de_hoy_sin_verlo_y_alerta(catalogo_real):
    m, _ = make(catalogo_real, objetos=['gorra', 'dado'])
    m.start()
    eff = m.barrido_listo(ve('taza'))
    el, = events(eff, 'eleccion')
    assert m.ronda.objeto in ('gorra', 'dado') and el['metodo'] == 'sin_vision'
    alerta, = of(eff, Alerta)
    assert 'reserva no está' in alerta.mensaje


def test_respaldo_por_calibracion_solo_con_objetos_de_hoy(catalogo_real):
    m, _ = make_degradable(catalogo_real, objetos=['zapato', 'jarra'])
    m.start()
    eff = m.barrido_listo({'izquierda': [], 'centro': []}, fallidas={'derecha': 'timeout'})
    el, = events(eff, 'eleccion')
    assert (el['objeto'], el['metodo']) == ('zapato', 'calibracion')   # dado no está hoy


def test_sin_el_objeto_de_practica_hoy_no_hay_ronda_de_practica(catalogo_real):
    m, _ = make(catalogo_real, practica=True, objetos=['taza', 'jarra'])
    assert m._plan_rondas() == [False, False]
    m2, _ = make(catalogo_real, practica=True, objetos=['taza', 'jarra', 'olla'])
    assert m2._plan_rondas() == [True, False, False]
    m3, _ = make(catalogo_real, practica=True)                          # vacío = todos
    assert m3._plan_rondas() == [True, False, False]


# --- Reconexión con el robot: pausa y reanudación solas ---------------------------

CAIDO = {'ok': False, 'faltan': ['NAOqi'], 'detalle': 'NAOqi no responde (x)'}
SIN_LEDS = {'ok': False, 'faltan': ['/nao/set_leds'], 'detalle': 'nadie escucha: /nao/set_leds'}
BIEN = {'ok': True, 'faltan': [], 'detalle': ''}


def controles(eff):
    return [(e['cmd'], e['quien'], e.get('motivo')) for e in events(eff, 'control')]


def test_robot_caido_pausa_la_sesion_sola(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    eff = m.robot_salud(CAIDO)
    assert m.pausado and controles(eff) == [('pause', 'sistema', 'robot')]
    snap = m.snapshot()
    assert snap['pausa_sistema'] == 'robot' and snap['robot_caido_s'] == 0
    assert m.robot_salud(CAIDO) == []           # sigue caído: nada nuevo


def test_lo_que_no_es_critico_solo_alerta(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    assert m.robot_salud(SIN_LEDS) == [] and not m.pausado
    assert m.snapshot()['robot_caido_s'] is None


def test_vuelve_estable_y_reanuda_sola_repitiendo_la_frase_perdida(catalogo_real):
    m, clock = make(catalogo_real)
    eff = m.start()
    eff = m.barrido_listo(ve('taza'))
    if of(eff, F.PedirPistas):
        eff = m.pistas_listas(None)
    eff = done(m, eff)                          # coro dicho → sale la pista 1
    pista = plan(eff)
    assert m.estado == F.PISTA and pista.tipo == 'pista'
    m.robot_salud(CAIDO)                        # se cae mientras dice la pista
    eff = m.plan_done(pista.plan_id)            # la pista "terminó" (sin voz)
    assert of(eff, Plan) == []                  # el turno queda retenido
    clock.advance(30)
    assert m.tick() == [] and m.pausado         # 30 s caído: aún sin pedir ayuda

    m.robot_salud(BIEN)
    clock.advance(2)
    assert m.tick() == [] and m.pausado         # todavía no está estable
    clock.advance(1.5)
    eff = m.tick()
    assert not m.pausado and controles(eff) == [('resume', 'sistema', 'robot_volvio')]
    regreso, = [e for e in events(eff, 'reaccion') if e['momento'] == 'regreso']
    planes = of(eff, Plan)
    assert [p.tipo for p in planes] == ['repetir', 'turno']   # primero la pista perdida
    assert planes[0].datos['tipo_original'] == 'pista'
    assert planes[0].datos['regreso'] == regreso['texto']
    assert m.snapshot()['pausa_sistema'] is None


def test_si_parpadea_no_reanuda(catalogo_real):
    m, clock = make(catalogo_real)
    hasta_escucha(m)
    m.robot_salud(CAIDO)
    m.robot_salud(BIEN)
    clock.advance(2)
    m.robot_salud(CAIDO)                        # se volvió a caer antes de 3 s
    clock.advance(5)
    assert m.tick() == [] and m.pausado


def test_reanudar_con_el_robot_caido_no_reanuda_y_espera_que_vuelva(catalogo_real):
    m, clock = make(catalogo_real)
    hasta_escucha(m)
    m.control('pause', {'quien': 'operador'})
    m.robot_salud(CAIDO)                        # pausó el operador: no cambia
    eff = m.control('resume', {'quien': 'operador'})
    assert m.pausado and 'todavía no responde' in of(eff, Alerta)[0].mensaje
    m.robot_salud(BIEN)
    clock.advance(3)
    eff = m.tick()                              # el Reanudar quedó pedido: sigue sola
    assert not m.pausado and ('resume', 'sistema', 'robot_volvio') in controles(eff)


def test_si_el_operador_pausa_toma_el_control(catalogo_real):
    m, clock = make(catalogo_real)
    hasta_escucha(m)
    m.robot_salud(CAIDO)
    m.control('pause', {'quien': 'operador'})
    m.robot_salud(BIEN)
    clock.advance(10)
    assert m.tick() == [] and m.pausado
    eff = m.control('resume', {'quien': 'operador'})
    assert not m.pausado and [p.tipo for p in of(eff, Plan)] == []


def test_tras_el_corte_espera_al_driver_antes_de_reanudar(catalogo_real):
    # Medido en Orion: la voz vuelve sola, el driver queda mudo hasta que el guardián
    # del bringup lo relanza. Mientras la cabeza no obedezca, el juego sigue en pausa.
    m, clock = make(catalogo_real)
    hasta_escucha(m)
    m.robot_salud(CAIDO)
    clock.advance(30)
    mudo = {'ok': False, 'faltan': ['/nao/joint_states'], 'detalle': 'driver mudo'}
    assert m.robot_salud(mudo) == [] and m.pausado
    clock.advance(10)
    assert m.tick() == [] and m.pausado         # NAOqi responde, la cabeza todavía no
    clock.advance(30)
    m.robot_salud(BIEN)                         # el driver relanzado publica otra vez
    clock.advance(3)
    eff = m.tick()
    assert not m.pausado and controles(eff) == [('resume', 'sistema', 'robot_volvio')]
    assert not of(eff, Alerta)                  # 73 s caído: sin pedirle nada al operador


def test_si_no_vuelve_pide_ayuda_una_vez(catalogo_real):
    m, clock = make(catalogo_real)
    hasta_escucha(m)
    m.robot_salud(CAIDO)
    clock.advance(89)
    assert of(m.tick(), Alerta) == []           # corte + relanzar el driver: ~70 s
    clock.advance(1)
    alerta, = of(m.tick(), Alerta)
    assert 'hace 90 s' in alerta.mensaje and 'make bringup' in alerta.mensaje
    assert m.snapshot()['robot_revisar'] is True
    clock.advance(60)
    assert of(m.tick(), Alerta) == []


def test_sin_voz_con_el_robot_bien_no_reanuda_solo(catalogo_real):
    m, clock = make(catalogo_real, pausa_tras_planes_sin_voz=1)
    hasta_escucha(m)
    eff = m.resultado_voz(1, 1, 'Socket is not connected')
    assert m.pausado and ('pause', 'sistema', 'sin_voz') in controles(eff)
    clock.advance(10)
    assert m.tick() == [] and m.pausado         # la sonda no vio nada: decide el operador
    eff = m.control('resume', {'quien': 'operador'})
    assert not m.pausado and [p.tipo for p in of(eff, Plan)] == ['repetir']


def test_sin_voz_y_despues_la_sonda_confirma_reanuda_sola(catalogo_real):
    m, clock = make(catalogo_real, pausa_tras_planes_sin_voz=1)
    hasta_escucha(m)
    m.resultado_voz(1, 1, 'Socket is not connected')
    m.robot_salud(CAIDO)
    assert m.snapshot()['pausa_sistema'] == 'robot'
    m.robot_salud(BIEN)
    clock.advance(3)
    assert not of(m.tick(), Alerta) and not m.pausado


def test_en_inicio_no_pausa_pero_la_sesion_arranca_en_pausa(catalogo_real):
    m, clock = make(catalogo_real)
    assert m.robot_salud(CAIDO) == [] and not m.pausado
    eff = m.start()
    assert m.pausado and ('pause', 'sistema', 'robot') in controles(eff)
    assert of(eff, Barrer) == [] and of(eff, Plan) == []     # Stand y barrido esperan
    m.robot_salud(BIEN)
    clock.advance(3)
    eff = m.tick()
    assert not m.pausado and of(eff, Barrer)
    assert [p.datos.get('nombre') for p in of(eff, Plan)] == ['Stand']
