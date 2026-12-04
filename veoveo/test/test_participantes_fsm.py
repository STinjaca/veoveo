"""Modo nombres en la máquina de estados y en los planes.

Lo más importante es la privacidad: ningún evento ni alerta lleva un nombre ni una
pronunciación de la lista (test_ningun_evento_ni_alerta_lleva_un_nombre). Los nombres
son inventados: nunca de estudiantes reales."""

import json
import random

from veoveo.core import fsm as F
from veoveo.core.fsm import AbrirTurno, Alerta, Barrer, Evento, Plan
from veoveo.core.plans import PlanBuilder, vocativo
from veoveo.core.text import strip_accents

from test_fsm import done, events, fallar, make, of, plan, siguiente_turno, ve

LISTA = [
    {'nombre': 'Zoraida'},
    {'nombre': 'Gumersindo', 'pronunciacion': 'Gúmer Sindo'},
    {'nombre': 'Eufrasio', 'sin_registro': True},
    {'nombre': 'Zoraida'},                      # mismo nombre, otra persona
]
NUEVO = {'nombre': 'Casimira', 'pronunciacion': 'Casimirita'}
RENOMBRE = 'Filomeno'
TODOS = ['Zoraida', 'Gumersindo', 'Gúmer Sindo', 'Eufrasio', 'Casimira', 'Casimirita', RENOMBRE]


class Grabadora:
    """Envuelve la FSM y guarda todos los efectos que devuelve, para revisar el registro."""

    def __init__(self, m):
        self.__dict__['m'] = m
        self.__dict__['efectos'] = []

    def __getattr__(self, nombre):
        attr = getattr(self.m, nombre)
        if not callable(attr) or nombre.startswith('__'):
            return attr

        def llamar(*a, **k):
            r = attr(*a, **k)
            if isinstance(r, list):
                self.efectos.extend(r)
            return r
        return llamar

    def __setattr__(self, nombre, valor):
        setattr(self.m, nombre, valor)


def make_n(catalogo, semilla=7, **cfg):
    m, clock = make(catalogo, **cfg)
    m.participantes.rng = random.Random(semilla)
    return m, clock


def start_nombres(m, lista=LISTA):
    return m.control('start', {'turnos': 'nombres', 'participantes': lista, 'quien': 'operador'})


def hasta_turno(m, eff, visibles=('taza',)):
    """Desde start o retiro: barrido → elección → coro → pista 1 → turno abierto."""
    assert of(eff, Barrer)
    eff = m.barrido_listo(ve(*visibles))
    if of(eff, F.PedirPistas):
        eff = m.pistas_listas(None)
    eff = done(m, eff)
    eff = done(m, eff)
    turno = plan(eff)
    assert turno.tipo == 'turno'
    eff2 = done(m, eff)
    assert of(eff2, AbrirTurno)
    return eff + eff2


# --- inicio --------------------------------------------------------------------

def test_start_en_modo_nombres_asigna_ids_y_registra_solo_ids(catalogo_real):
    m, _ = make_n(catalogo_real)
    eff = start_nombres(m)
    ev, = events(eff, 'participantes')
    assert ev == {**ev, 'accion': 'inicio', 'turnos': 'nombres', 'ids': [1, 2, 3, 4],
                  'sin_registro': [3]}
    s = m.snapshot()
    assert s['turnos'] == 'nombres' and s['sin_registro'] == [3]
    assert [p['nombre'] for p in s['participantes']] == ['Zoraida', 'Gumersindo', 'Eufrasio',
                                                         'Zoraida']


def test_start_sin_args_sigue_por_puestos(catalogo_real):
    m, _ = make(catalogo_real)
    eff = m.control('start', {'quien': 'operador'})
    assert of(eff, Barrer) and m.turnos == 'puestos'
    assert m.snapshot()['participantes'] == [] and m.snapshot()['turnos'] == 'puestos'


def test_start_con_lista_invalida_no_inicia_y_dice_por_que(catalogo_real):
    m, _ = make(catalogo_real)
    for args, motivo in [({'turnos': 'nombres', 'participantes': []}, 'vacía'),
                         ({'turnos': 'nombres', 'participantes': [{'nombre': 'Zoraida'},
                                                                   {'nombre': ' '}]}, 'fila 2'),
                         ({'turnos': 'apodos'}, 'puestos o nombres'),
                         ({'turnos': 'puestos', 'participantes': LISTA}, 'solo para el modo')]:
        eff = m.control('start', args)
        alerta, = of(eff, Alerta)
        assert 'No se inició' in alerta.mensaje and motivo in alerta.mensaje
        assert 'Zoraida' not in alerta.mensaje
        assert m.estado == F.INICIO and not of(eff, Barrer) and m.turnos == 'puestos'


# --- turnos ----------------------------------------------------------------------

def test_turno_por_nombre_plan_evento_y_celular(catalogo_real):
    m, _ = make_n(catalogo_real)
    eff = hasta_turno(m, start_nombres(m))
    turno = [p for p in of(eff, Plan) if p.tipo == 'turno'][-1]
    pid = m.seat
    assert turno.datos['participante'] == pid and '{nombre}' in turno.datos['anuncio']
    abrir, = of(eff, AbrirTurno)
    assert abrir.seat == pid and abrir.nombre == m.participantes.nombre(pid)
    ev, = events(eff, 'turno')
    assert (ev['seat'], ev['turnos'], ev['vuelta']) == (pid, 'nombres', 1)
    reac = [e for e in events(eff, 'reaccion') if e['momento'] == 'anuncio_nombre']
    assert reac and '{nombre}' in reac[0]['texto']
    # El plan JSON sí lleva lo que dice el TTS: la pronunciación si la hay.
    pb = PlanBuilder(catalogo_real, voz_participante=m.participantes.voz)
    dicho = [a['text'] for a in pb.build(turno)['actions'] if a['type'] == 'say'][-1]
    assert m.participantes.voz(pid) in dicho and '{nombre}' not in dicho


def test_cada_vuelta_pasan_todos_y_la_vuelta_cruza_rondas(catalogo_real):
    m, _ = make_n(catalogo_real, rondas=3, practica=True)
    eff = hasta_turno(m, start_nombres(m))
    assert m.ronda.practica
    vistos = [m.seat]
    eff = m.asr(m.turn_id, 'la pelota')            # practica: objeto de práctica, falla
    eff = siguiente_turno(m, eff)
    vistos.append(m.seat)
    # Acierto en la práctica y sigue la ronda 1 sin reiniciar la vuelta.
    eff = m.asr(m.turn_id, m.catalog.practica.nombre)
    done(m, eff)
    eff = hasta_turno(m, m.retiro_confirmado())
    assert m.ronda.numero == 1 and m.participantes.vuelta == 1
    vistos.append(m.seat)
    eff = siguiente_turno(m, fallar(m))
    vistos.append(m.seat)
    assert sorted(vistos) == [1, 2, 3, 4]
    eff = siguiente_turno(m, fallar(m))
    assert m.participantes.vuelta == 2 and m.seat != vistos[-1]


def test_el_orden_es_reproducible_con_la_semilla(catalogo_real):
    def orden():
        m, _ = make_n(catalogo_real, semilla=21)
        hasta_turno(m, start_nombres(m))
        out = [m.seat]
        for _ in range(6):
            siguiente_turno(m, fallar(m))
            out.append(m.seat)
        return out
    assert orden() == orden()


def test_ambiguo_repite_la_misma_persona_sin_gastar_su_vuelta(catalogo_real):
    m, _ = make_n(catalogo_real)
    hasta_turno(m, start_nombres(m, LISTA[:2]))      # sin registro nunca es ambiguo
    pid, participaron = m.seat, set(m.participantes.participaron)
    eff = m.asr(m.turn_id, 'la taza o la pelota')
    assert events(eff, 'veredicto')[0]['resultado'] == 'ambiguo'
    turno = plan(eff)
    assert turno.tipo == 'turno' and turno.datos['participante'] == pid
    assert m.participantes.participaron == participaron


def test_participante_sin_registro_no_va_al_llm_ni_guarda_texto(catalogo_real):
    m, _ = make_n(catalogo_real, modo='llm')
    hasta_turno(m, start_nombres(m))
    while m.seat != 3:
        siguiente_turno(m, fallar(m, 'la gorra'))
    pide = of(m.asr_recibida(m.turn_id, 'la gorra o el zapato'), F.Juzgar)
    assert pide and pide[0].solo_local
    m2, _ = make_n(catalogo_real)
    eff = hasta_turno(m2, start_nombres(m2))
    m2.control('participantes', {'accion': 'editar', 'id': m2.seat, 'sin_registro': True})
    eff = m2.asr(m2.turn_id, 'la gorra')
    intento, = events(eff, 'intento')
    assert intento['texto'] is None and intento['sin_registro']


def test_acierto_felicita_por_nombre(catalogo_real):
    m, _ = make_n(catalogo_real)
    hasta_turno(m, start_nombres(m))
    pid = m.seat
    eff = m.asr(m.turn_id, 'es la taza')
    rev = plan(eff)
    assert rev.tipo == 'revelar' and rev.datos['participante'] == pid
    pb = PlanBuilder(catalogo_real, voz_participante=m.participantes.voz)
    texto = [a['text'] for a in pb.build(rev)['actions'] if a['type'] == 'say'][0]
    assert f', {m.participantes.voz(pid)}' in texto and texto.index(m.participantes.voz(pid)) < \
        texto.index('era la taza')


def test_correccion_a_acierto_felicita_a_quien_hablo_y_restaura_la_vuelta(catalogo_real):
    m, _ = make_n(catalogo_real)
    hasta_turno(m, start_nombres(m))
    pid, participaron = m.seat, set(m.participantes.participaron)
    eff = fallar(m, 'la gorra')
    assert m.seat != pid                              # ya se eligió a la siguiente persona
    eff = m.control('fix_verdict', {'resultado': 'acierto'})
    rev = plan(eff)
    assert rev.tipo == 'revelar' and rev.datos['participante'] == pid
    assert m.participantes.participaron == participaron


# --- edición en caliente -----------------------------------------------------------

def test_edicion_en_caliente(catalogo_real):
    m, _ = make_n(catalogo_real)
    hasta_turno(m, start_nombres(m))
    actual = m.seat
    eff = m.control('participantes', {'accion': 'agregar', **NUEVO})
    ev, = events(eff, 'participantes')
    assert (ev['accion'], ev['id']) == ('agregar', 5)
    otros = [i for i in (1, 2, 3, 4) if i != actual]
    for i in otros:
        m.control('participantes', {'accion': 'editar', 'id': i, 'ausente': True})
    m.control('participantes', {'accion': 'editar', 'id': 5, 'nombre': RENOMBRE})
    assert m.seat == actual                          # el turno abierto no cambia
    siguiente_turno(m, fallar(m))
    assert m.seat == 5 and m.snapshot()['nombre'] == RENOMBRE
    eff = m.control('participantes', {'accion': 'quitar', 'id': actual})
    assert events(eff, 'participantes')[0] == {**events(eff, 'participantes')[0],
                                               'accion': 'quitar', 'id': actual}
    assert actual not in [p['id'] for p in m.snapshot()['participantes']]
    siguiente_turno(m, fallar(m))
    assert m.seat == 5                               # es la única presente


def test_edicion_rechazada_alerta_sin_cambiar_nada(catalogo_real):
    m, _ = make_n(catalogo_real)
    eff = m.control('participantes', {'accion': 'agregar', **NUEVO})
    assert 'sesión en curso' in of(eff, Alerta)[0].mensaje            # antes de start
    hasta_turno(m, start_nombres(m))
    antes = m.snapshot()['participantes']
    eff = m.control('participantes', {'accion': 'editar', 'id': 42, 'nombre': 'Zoraida'})
    alerta, = of(eff, Alerta)
    assert 'participante 42: no existe' in alerta.mensaje and 'Zoraida' not in alerta.mensaje
    assert events(eff, 'participantes') == [] and m.snapshot()['participantes'] == antes


def test_edicion_en_modo_puestos_se_rechaza_y_no_record_sigue_igual(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_turno(m, m.control('start', {}))
    eff = m.control('participantes', {'accion': 'agregar', **NUEVO})
    assert of(eff, Alerta) and m.snapshot()['participantes'] == []
    m.control('no_record', {'seat': 2})
    assert 2 in m.snapshot()['sin_registro']


def test_no_record_en_modo_nombres_marca_al_participante(catalogo_real):
    m, _ = make_n(catalogo_real)
    hasta_turno(m, start_nombres(m))
    eff = m.control('no_record', {'seat': 1})
    assert events(eff, 'participantes')[0]['campos'] == ['sin_registro']
    assert 1 in m.snapshot()['sin_registro']


def test_snapshot_dice_quien_tiene_el_turno_y_quien_ya_participo(catalogo_real):
    m, _ = make_n(catalogo_real)
    hasta_turno(m, start_nombres(m))
    s = m.snapshot()
    assert s['nombre'] == m.participantes.nombre(m.seat) and s['vuelta'] == 1
    actual, = [p for p in s['participantes'] if p['actual']]
    assert actual['id'] == m.seat and actual['participo']
    assert sum(p['participo'] for p in s['participantes']) == 1
    fallar(m, 'la gorra')
    assert m.snapshot()['ultimo_juicio']['nombre'] == m.participantes.nombre(actual['id'])


def test_precarga_solo_en_inicio(catalogo_real):
    m, _ = make(catalogo_real)
    m.precarga = [{'nombre': 'Zoraida', 'pronunciacion': '', 'sin_registro': False}]
    assert m.snapshot()['precarga'] == m.precarga
    start_nombres(m)
    assert 'precarga' not in m.snapshot()


# --- privacidad ------------------------------------------------------------------

def _contiene_nombre(texto: str) -> list:
    t = strip_accents(texto).lower()
    return [n for n in TODOS if strip_accents(n).lower() in t]


def test_ningun_evento_ni_alerta_lleva_un_nombre(catalogo_real):
    """Sesión completa en modo nombres con todo lo que toca la lista: turnos, acierto,
    ambiguo, sin unmute, correcciones, edición en caliente y rechazos. Ningún evento
    (lo que va a /veoveo/events y al JSONL) ni alerta (que también se registra) contiene
    un nombre o una pronunciación. Los planes, que no se registran, sí los llevan."""
    m0, clock = make_n(catalogo_real, modo='llm', rondas=2, practica=True)
    m = Grabadora(m0)
    eff = start_nombres(m)
    eff = hasta_turno(m, eff)
    m.control('participantes', {'accion': 'agregar', **NUEVO})
    m.control('participantes', {'accion': 'editar', 'id': 5, 'nombre': RENOMBRE,
                                'pronunciacion': 'Filo'})
    m.control('participantes', {'accion': 'editar', 'id': 2, 'pronunciacion': 'Gúmer Sindo'})
    m.control('participantes', {'accion': 'editar', 'id': 99, 'nombre': 'Zoraida'})
    m.control('participantes', {'accion': 'agregar', 'nombre': 'Zoraida' * 10})
    m.control('participantes', {'accion': 'editar', 'id': 1, 'ausente': True})
    m.control('participantes', {'accion': 'editar', 'id': 1, 'ausente': False})
    m.control('no_record', {'seat': 4})
    eff = m.asr(m.turn_id, 'la taza o la pelota')         # ambiguo
    eff = siguiente_turno(m, eff)
    eff = siguiente_turno(m, fallar(m, 'la gorra'))
    m.control('fix_transcript', {'texto': 'el zapato'})
    eff = siguiente_turno(m, [])
    clock.advance(31)
    eff = m.tick()                                         # sin unmute
    eff = siguiente_turno(m, eff)
    eff = m.asr(m.turn_id, m.catalog.practica.nombre)      # acierto en la práctica
    done(m, eff)
    eff = hasta_turno(m, m.retiro_confirmado(), visibles=('taza', 'gorra'))
    for _ in range(3):
        eff = siguiente_turno(m, fallar(m, 'la manzana'))
    m.control('participantes', {'accion': 'quitar', 'id': 4})
    eff = m.asr(m.turn_id, 'no sé')
    m.control('fix_verdict', {'resultado': 'acierto'})
    m.control('retirado')
    m.control('end')
    m.control('participantes', {'accion': 'agregar', 'nombre': 'Zoraida'})   # ya terminó

    efectos = m.efectos
    registrados = [e.datos for e in efectos if isinstance(e, Evento)]
    registrados += [{'tipo': 'alerta', 'mensaje': e.mensaje} for e in efectos if isinstance(e, Alerta)]
    assert len(registrados) > 50
    tipos = {e['tipo'] for e in registrados}
    assert {'participantes', 'turno', 'reaccion', 'intento', 'veredicto', 'alerta',
            'transcripcion_corregida', 'revelar'} <= tipos
    for e in registrados:
        assert not _contiene_nombre(json.dumps(e, ensure_ascii=False)), e
    # Control: los planes armados sí dicen los nombres (si no, la prueba no probaría nada).
    pb = PlanBuilder(catalogo_real, voz_participante=m0.participantes.voz)
    dichos = ' '.join(a['text'] for p in efectos if isinstance(p, Plan)
                      for a in pb.build(p)['actions'] if a['type'] == 'say')
    assert _contiene_nombre(dichos)


def test_el_event_logger_solo_escucha_events():
    """Los nombres viajan por /veoveo/control, /veoveo/state y /veoveo/turn. El
    event_logger no se suscribe a ninguno de ellos: solo a /veoveo/events."""
    import re
    from pathlib import Path
    fuente = (Path(__file__).parent.parent / 'veoveo' / 'nodes' / 'event_logger.py').read_text(
        encoding='utf-8')
    temas = re.findall(r"create_subscription\(\s*\w+\s*,\s*'([^']+)'", fuente)
    assert temas == ['/veoveo/events']


def test_vocativo():
    assert vocativo('¡Muy bien!', 'Zoraida') == '¡Muy bien, Zoraida!'
    assert vocativo('¡Excelente, qué buen ojo!  ', 'Eufrasio') == '¡Excelente, qué buen ojo, Eufrasio!'
    assert vocativo('Lo lograste', 'Zoraida') == 'Lo lograste, Zoraida.'
    assert vocativo('¿Viste?...', 'Zoraida') == '¿Viste, Zoraida?...'


def test_plan_sin_participante_en_la_lista_usa_frase_generica(catalogo_real):
    pb = PlanBuilder(catalogo_real, voz_participante=lambda pid: None)
    p = pb.build(Plan('r1-p1', 'turno', {'seat': 9, 'participante': 9,
                                         'anuncio': '{nombre}, ¿qué es?'}))
    dicho = [a['text'] for a in p['actions'] if a['type'] == 'say'][-1]
    assert dicho == 'Te toca, ¿qué es?'

