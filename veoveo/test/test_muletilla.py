"""Muletilla por latencia (Cambios aprobados, punto 8)."""

import os

import pytest

import veoveo.core.fsm as F
from veoveo.core.fsm import FsmConfig, Plan
from veoveo.core.frases import BancoError, Muletillas, load_muletillas
from veoveo.core.latencia import MedidorLatencia
from veoveo.core.plans import PlanBuilder
from test_fsm import events, hasta_escucha, make, of

CONFIG = os.path.join(os.path.dirname(__file__), '..', 'config')


class Reloj:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_a_los_2_s_sin_juicio_una_sola_vez_por_turno():
    r = Reloj()
    m = MedidorLatencia(r)
    m.mute('t1')
    r.t = 1.9
    assert m.muletillas_vencidas(2.0) == []
    r.t = 2.05
    assert m.muletillas_vencidas(2.0) == [('t1', 2050)]
    r.t = 3.0
    assert m.muletillas_vencidas(2.0) == []          # ya se dijo en este turno


def test_si_el_juez_responde_antes_no_hay_muletilla():
    r = Reloj()
    m = MedidorLatencia(r)
    m.mute('t1')
    r.t = 1.2
    m.juzgado('t1')
    r.t = 5.0
    assert m.muletillas_vencidas(2.0) == []


def test_un_turno_nuevo_vuelve_a_tener_muletilla():
    r = Reloj()
    m = MedidorLatencia(r)
    m.mute('t1')
    r.t = 2.5
    assert [t for t, _ in m.muletillas_vencidas(2.0)] == ['t1']
    m.mute('t2')
    r.t = 4.6
    assert [t for t, _ in m.muletillas_vencidas(2.0)] == ['t2']


def test_frases_yaml_trae_muletillas_reproducibles():
    a = load_muletillas(os.path.join(CONFIG, 'frases.yaml'), semilla=7)
    b = load_muletillas(os.path.join(CONFIG, 'frases.yaml'), semilla=7)
    assert len(a.frases) >= 3
    assert [a.elegir() for _ in range(5)] == [b.elegir() for _ in range(5)]


def test_sin_muletillas_falla():
    with pytest.raises(BancoError):
        Muletillas([])


def test_muletilla_del_umbral_de_session_yaml():
    assert FsmConfig.from_session({'limites': {'muletilla_s': 1.5}}).muletilla_s == 1.5
    assert FsmConfig.from_session({}).muletilla_s == 2.0


def test_fsm_dice_la_muletilla_y_la_registra(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    m.mute(m.turn_id)
    eff = m.muletilla(m.turn_id, 2010)
    ev, = events(eff, 'muletilla')
    assert (ev['turn_id'], ev['ms'], ev['texto']) == (m.turn_id, 2010, 'Déjame pensar un momento.')
    assert ev['indice'] == 0 and 'semilla' in ev
    p, = of(eff, Plan)
    assert p.tipo == 'muletilla' and p.datos == {'texto': 'Déjame pensar un momento.'}
    assert m.estado == F.ESPERA_INTENTO                   # no avanza la ronda


def test_fsm_ignora_la_muletilla_de_otro_turno_o_en_pausa(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    assert m.muletilla('otro', 2000) == []
    m.control('pause', {})
    assert m.muletilla(m.turn_id, 2000) == []


def test_plan_de_muletilla_solo_habla(catalogo_real):
    p = PlanBuilder(catalogo_real).build(Plan('p1', 'muletilla', {'texto': 'A ver, a ver...'}))
    assert [a['type'] for a in p['actions']] == ['say']
