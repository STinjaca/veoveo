from veoveo.core.latencia import MedidorLatencia


class Reloj:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def test_mute_a_voz_y_a_respuesta():
    r = Reloj()
    m = MedidorLatencia(r)
    m.mute('t1')
    r.t += 0.4
    assert m.habla_inicio('pensando-1') is None        # empieza a hablar: "A ver..."
    r.t += 1.5
    m.juzgado('t1')
    m.plan_publicado('respuesta-1')
    r.t += 0.3
    ev = m.habla_inicio('respuesta-1')
    assert ev == {'turn_id': 't1', 'plan_id': 'respuesta-1',
                  'ms_mute_a_voz': 400, 'ms_mute_a_respuesta': 2200}
    assert m.habla_inicio('respuesta-1') is None       # una sola vez por intento


def test_sin_pensando_la_primera_voz_es_la_respuesta():
    r = Reloj()
    m = MedidorLatencia(r)
    m.mute('t1')
    m.juzgado('t1')
    m.plan_publicado('p9')
    r.t += 1.2
    ev = m.habla_inicio('p9')
    assert ev['ms_mute_a_voz'] == ev['ms_mute_a_respuesta'] == 1200


def test_sin_mute_no_hay_latencia():
    m = MedidorLatencia(Reloj())
    m.juzgado('t1')                    # p. ej., un timeout de 30 s
    m.plan_publicado('p1')
    assert m.habla_inicio('p1') is None


def test_la_respuesta_es_el_primer_plan_despues_del_juicio():
    r = Reloj()
    m = MedidorLatencia(r)
    m.mute('t1')
    m.plan_publicado('antes')          # un plan antes del juicio no es la respuesta
    m.juzgado('t1')
    m.plan_publicado('resp')
    m.plan_publicado('otro')
    assert m.habla_inicio('otro') is None
    assert m.habla_inicio('resp')['plan_id'] == 'resp'
