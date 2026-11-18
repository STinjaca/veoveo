"""Postura y temperatura (Cambios aprobados, punto 5)."""

import pytest

import veoveo.core.fsm as F
from veoveo.core.fsm import FsmConfig, MedirTemperatura, Plan
from veoveo.core.plans import PlanBuilder
from veoveo.core.temperatura import (LectorDiagnostics, Lectura, MockTemperatura,
                                     maxima_piernas, temperaturas_de_diagnostics)
from test_fsm import done, events, hasta_escucha, make, of, plan


def estados_diag(**temps):
    return [(f'naoqi_driver_joints:{j}', {'Temperature': str(c), 'Stiffness': '1.0'})
            for j, c in temps.items()]


def test_diagnostics_lee_las_piernas_y_toma_la_maxima():
    estados = estados_diag(LKneePitch=52.5, RAnklePitch=61, HeadYaw=80, LHipRoll=40)
    estados.append(('naoqi_driver_battery', {'Temperature': '90'}))
    assert temperaturas_de_diagnostics(estados)['HeadYaw'] == 80.0
    lector = LectorDiagnostics()
    assert lector.leer().error == 'no ha llegado /diagnostics'
    lector.actualizar(estados)
    lec = lector.leer()
    assert (lec.max_c, lec.articulacion, lec.fuente) == (61.0, 'RAnklePitch', 'diagnostics')


def test_diagnostics_ignora_valores_raros():
    assert temperaturas_de_diagnostics([('naoqi_driver_joints:LKneePitch', {'Temperature': 'x'}),
                                        ('naoqi_driver_joints:LHipRoll', {})]) == {}


def test_sin_piernas_no_hay_lectura():
    assert maxima_piernas({'HeadYaw': 70}, 'mock').error == 'sin temperaturas de las piernas'


def test_mock_devuelve_en_orden_y_repite_la_ultima():
    m = MockTemperatura([40, 70])
    assert [m.leer().max_c for _ in range(3)] == [40.0, 70.0, 70.0]


def test_umbral_desde_session_yaml():
    assert FsmConfig.from_session({'robot': {'temperatura_alerta_c': 72}}).temperatura_alerta_c == 72
    assert FsmConfig.from_session({}).temperatura_alerta_c == 68


def test_se_para_al_iniciar_y_se_sienta_al_terminar(catalogo_real):
    m, _ = make(catalogo_real, rondas=1)
    eff = m.start()
    pie, = [p for p in of(eff, Plan) if p.tipo == 'postura']
    assert pie.datos == {'nombre': 'Stand'} and of(eff, F.Barrer)
    eff = m.control('end', {})
    sit, = [p for p in of(eff, Plan) if p.tipo == 'postura']
    assert sit.datos == {'nombre': 'Sit'} and events(eff, 'fin_sesion')


def test_se_sienta_al_terminar_la_ultima_ronda(catalogo_real):
    m, _ = make(catalogo_real, rondas=1)
    hasta_escucha(m)
    eff = done(m, m.asr(m.turn_id, 'la taza'))          # revelar → retiro
    assert of(eff, MedirTemperatura) and m.estado == F.RETIRO
    eff = m.retiro_confirmado()
    assert events(eff, 'fin_sesion')
    assert [p.datos for p in of(eff, Plan) if p.tipo == 'postura'] == [{'nombre': 'Sit'}]


def test_una_lectura_por_ronda_tambien_al_saltar(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    assert of(m.control('skip', {}), MedirTemperatura)


def test_evento_temperatura_y_alerta_sobre_el_umbral(catalogo_real):
    m, _ = make(catalogo_real, temperatura_alerta_c=68)
    hasta_escucha(m)
    eff = m.temperatura_medida(Lectura(55.0, 'LKneePitch', 'mock'))
    ev, = events(eff, 'temperatura')
    assert (ev['max_c'], ev['articulacion'], ev['umbral_c'], ev['error']) == (
        55.0, 'LKneePitch', 68, None)
    assert of(eff, F.Alerta) == []
    eff = m.temperatura_medida(Lectura(69.5, 'RKneePitch', 'mock'))
    alerta, = of(eff, F.Alerta)
    assert '70 °C en RKneePitch' in alerta.mensaje and 'umbral 68' in alerta.mensaje


def test_sin_datos_se_registra_sin_alerta(catalogo_real):
    m, _ = make(catalogo_real)
    hasta_escucha(m)
    eff = m.temperatura_medida(LectorDiagnostics().leer())
    assert events(eff, 'temperatura')[0]['error'] and of(eff, F.Alerta) == []


@pytest.mark.parametrize('nombre, acciones', [
    ('Sit', [{'type': 'breathing', 'enabled': False}, {'type': 'go_to_posture', 'name': 'Sit'}]),
    ('Stand', [{'type': 'go_to_posture', 'name': 'Stand'}]),
])
def test_plan_de_postura(catalogo_real, nombre, acciones):
    p = PlanBuilder(catalogo_real).build(Plan('p1', 'postura', {'nombre': nombre}))
    assert p['actions'] == acciones
