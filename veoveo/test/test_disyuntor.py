"""Disyuntor del LLM (core/disyuntor.py) y su uso en ClienteGemini, sin red."""

import pytest

from veoveo.core.disyuntor import ConfigDisyuntor, Disyuntor
from veoveo.core.genai_provider import ClienteGemini, GenaiBloqueo, GenaiError
from veoveo.core.providers import make_providers, load_session

from test_genai_provider import CONFIG, ENV, ErrorApi, ReadTimeout, Reloj, Transporte


class Sonda:
    """Sonda inyectada: responde lo que diga `ok` y cuenta las llamadas."""

    def __init__(self, ok=False):
        self.ok = ok
        self.n = 0

    def __call__(self):
        self.n += 1
        return self.ok


def disyuntor(fallas=3, reintentar_s=20.0, sonda=None):
    reloj = Reloj()
    cambios = []
    s = sonda or Sonda()
    d = Disyuntor(ConfigDisyuntor(fallas, reintentar_s), s, reloj=reloj,
                  lanzar=lambda f: f(), al_cambiar=lambda a, det: cambios.append((a, det)))
    return d, reloj, s, cambios


# ------------------------------------------------------------- el disyuntor solo

def test_se_abre_con_n_fallas_seguidas_y_un_exito_reinicia_la_cuenta():
    d, _, _, cambios = disyuntor(fallas=3)
    d.falla('timeout')
    d.falla('timeout')
    d.exito()                                   # una respuesta corta la racha
    d.falla('timeout')
    d.falla('timeout')
    assert d.permitir() and cambios == []
    d.falla('503')
    assert d.abierto and not d.permitir()
    assert cambios == [(True, '3 fallas seguidas (503)')]
    d.falla('timeout')                          # abierto: no vuelve a avisar
    assert len(cambios) == 1


def test_abierto_sondea_cada_intervalo_y_se_cierra_cuando_responde():
    d, reloj, sonda, cambios = disyuntor(fallas=2, reintentar_s=20)
    d.falla('x')
    d.falla('x')
    assert not d.permitir() and sonda.n == 0    # todavía no toca sondear
    reloj.t += 20
    assert not d.permitir() and sonda.n == 1    # la sonda falló: sigue abierto
    reloj.t += 5
    d.revisar()
    assert sonda.n == 1                         # el próximo intento es a los 20 s
    sonda.ok = True
    reloj.t += 15
    d.revisar()                                 # el tick del nodo, sin nadie llamando
    assert sonda.n == 2 and not d.abierto and d.permitir()
    assert cambios[-1] == (False, 'el LLM responde otra vez')
    assert d.como_dict()['abierto'] is False


def test_una_sonda_a_la_vez_y_una_sonda_rota_es_una_falla():
    pendientes = []
    reloj = Reloj()

    def rota():
        raise RuntimeError('sin red')
    d = Disyuntor(ConfigDisyuntor(1, 10), rota, reloj=reloj, lanzar=pendientes.append)
    d.falla('x')
    reloj.t += 10
    d.revisar()
    d.revisar()
    assert len(pendientes) == 1                 # la primera sigue en curso
    pendientes.pop()()
    assert d.abierto
    reloj.t += 10
    d.revisar()
    assert len(pendientes) == 1


def test_con_cero_fallas_no_se_abre_nunca():
    d, _, _, _ = disyuntor(fallas=0)
    for _ in range(10):
        d.falla('x')
    assert d.permitir()


def test_config():
    assert ConfigDisyuntor.desde_dict(None) == ConfigDisyuntor()
    sesion = load_session(f'{CONFIG}/session.yaml')
    cfg = ConfigDisyuntor.desde_dict(sesion['modelos']['disyuntor'])
    assert cfg.fallas == 3 and cfg.reintentar_s == 20
    for malo in ({'fallas': -1}, {'reintentar_s': 0}):
        with pytest.raises(ValueError):
            ConfigDisyuntor.desde_dict(malo)


# ------------------------------------------------- dentro de ClienteGemini

def cliente_con_disyuntor(respuestas, fallas=2):
    reloj = Reloj()
    t = Transporte(respuestas, reloj, costo_s=0.2)
    c = ClienteGemini(1.0, transporte=t, env=ENV, reloj=reloj, dormir=reloj.dormir)
    sonda = Sonda()
    c.disyuntor = Disyuntor(ConfigDisyuntor(fallas, 20), sonda, reloj=reloj,
                            lanzar=lambda f: f())
    return c, t, reloj, sonda


def test_abierto_falla_sin_llamar_ni_esperar():
    c, t, reloj, _ = cliente_con_disyuntor([ErrorApi(503)], fallas=2)
    for _ in range(2):
        with pytest.raises(GenaiError):
            c.json('m', ['hola'], {})
    llamadas, t0 = len(t.llamadas), reloj.t
    with pytest.raises(GenaiError, match='disyuntor abierto'):
        c.json('m', ['hola'], {})
    assert len(t.llamadas) == llamadas and reloj.t == t0      # ni red ni espera


def test_cuentan_timeout_conexion_saturacion_y_cuota_no_los_de_configuracion():
    for error in (ErrorApi(503), ErrorApi(504), ErrorApi(429), ReadTimeout('lento'),
                  ConnectionError('sin red')):
        c, _, _, _ = cliente_con_disyuntor([error], fallas=1)
        with pytest.raises(GenaiError):
            c.json('m', ['hola'], {})
        assert c.disyuntor.abierto, error
    c, _, _, _ = cliente_con_disyuntor([ErrorApi(400, 'modelo no existe')], fallas=1)
    with pytest.raises(GenaiError):
        c.json('m', ['hola'], {})
    assert not c.disyuntor.abierto


def test_una_respuesta_bloqueada_prueba_que_hay_conexion():
    # Los errores de conexión no se reintentan: una respuesta por llamada.
    c, _, _, _ = cliente_con_disyuntor([ConnectionError('a'), GenaiBloqueo('SAFETY'),
                                        ConnectionError('b')], fallas=2)
    for _ in range(3):
        with pytest.raises(GenaiError):
            c.json('m', ['hola'], {})
    assert not c.disyuntor.abierto


def test_la_sonda_sale_aunque_este_abierto_y_lo_cierra():
    c, t, _, _ = cliente_con_disyuntor([ErrorApi(503)], fallas=1)
    with pytest.raises(GenaiError):
        c.json('m', ['hola'], {})
    assert c.disyuntor.abierto
    t.respuestas = ['{"ok": true}']
    ok, _ = c.preflight('m', sonda=True)
    assert ok and not c.disyuntor.abierto
    assert c.json('m', ['hola'], {})[0] == '{"ok": true}'


def test_la_fabrica_pone_el_disyuntor_en_el_cliente_compartido(monkeypatch):
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    sesion = load_session(f'{CONFIG}/session.yaml')
    sesion['modelos'] = dict(sesion['modelos'], provider='genai', vision='a', pista1='b',
                             pista2='c', juez='d')
    p = make_providers(sesion, CONFIG, transporte=Transporte(['{"ok": true}']))
    assert p.disyuntor is not None
    assert p.judge_llm.cliente.disyuntor is p.disyuntor is p.clue_llm.cliente.disyuntor
    sesion['modelos']['disyuntor'] = {'fallas': 0}
    assert make_providers(sesion, CONFIG, transporte=Transporte(['x'])).disyuntor is None
    assert make_providers({'modelos': {'provider': 'mock'}}, CONFIG).disyuntor is None
