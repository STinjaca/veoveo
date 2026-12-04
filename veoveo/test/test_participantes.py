"""Lista de participantes del modo nombres y su rotación (core/participantes.py).

Nombres inventados: nunca de estudiantes reales."""

import random

import pytest

from veoveo.core.participantes import (MAX_NOMBRE, MAX_PARTICIPANTES, Participantes,
                                       ParticipantesError, leer_precarga, validar_lista)

LISTA = [{'nombre': 'Zoraida'}, {'nombre': 'Gumersindo', 'pronunciacion': 'Gumer'},
         {'nombre': 'Zoraida', 'sin_registro': True}, {'nombre': 'Eufrasio'}]


def nueva(lista=LISTA, semilla=3):
    p = Participantes(random.Random(semilla))
    p.cargar(lista)
    return p


def test_ids_estables_y_distintos_aunque_se_repita_el_nombre():
    p = Participantes(random.Random(0))
    assert p.cargar(LISTA) == [1, 2, 3, 4]
    assert p.nombre(1) == p.nombre(3) == 'Zoraida'
    assert p.sin_registro() == [3]
    assert p.voz(2) == 'Gumer' and p.voz(1) == 'Zoraida'


def test_los_ids_no_se_reutilizan_al_quitar():
    p = nueva()
    p.editar({'accion': 'quitar', 'id': 4})
    ev = p.editar({'accion': 'agregar', 'nombre': 'Casimira'})
    assert ev == {'accion': 'agregar', 'id': 5, 'sin_registro': False, 'ausente': False}
    assert [x.id for x in p.todos] == [1, 2, 3, 5]


def test_editar_cambia_solo_los_campos_que_vienen_y_el_evento_no_lleva_nombres():
    p = nueva()
    ev = p.editar({'accion': 'editar', 'id': '2', 'pronunciacion': 'Gúmer', 'sin_registro': True})
    assert ev == {'accion': 'editar', 'id': 2, 'campos': ['pronunciacion', 'sin_registro'],
                  'sin_registro': True, 'ausente': False}
    assert p.nombre(2) == 'Gumersindo' and p.voz(2) == 'Gúmer'
    p.editar({'accion': 'editar', 'id': 2, 'sin_registro': False, 'nombre': '  Gumer   Sindo '})
    assert p.nombre(2) == 'Gumer Sindo' and p.sin_registro() == [3]
    p.editar({'accion': 'editar', 'id': 2, 'pronunciacion': ''})
    assert p.voz(2) == 'Gumer Sindo'


@pytest.mark.parametrize('args, motivo', [
    ({'accion': 'bailar'}, 'acción desconocida'),
    ({'accion': 'editar', 'id': 99, 'nombre': 'Otra'}, 'no existe'),
    ({'accion': 'editar', 'id': 1}, 'nada que editar'),
    ({'accion': 'editar', 'id': 1, 'nombre': '   '}, 'falta el nombre'),
    ({'accion': 'editar', 'id': 1, 'ausente': 'si'}, 'true o false'),
    ({'accion': 'editar', 'id': 'uno', 'nombre': 'X'}, 'número'),
    ({'accion': 'agregar', 'nombre': 'x' * (MAX_NOMBRE + 1)}, 'caracteres'),
    ({'accion': 'agregar', 'nombre': 'Ana\x00'}, 'no permitidos'),
    ({'accion': 'agregar'}, 'falta el nombre'),
    ({'accion': 'quitar'}, 'falta el id'),
])
def test_rechazos_con_motivo_y_sin_nombres(args, motivo):
    p = nueva()
    with pytest.raises(ParticipantesError, match=motivo) as e:
        p.editar(args)
    for x in LISTA:
        assert x['nombre'] not in str(e.value)


def test_lista_inicial_invalida():
    for datos, motivo in [([], 'vacía'), (None, 'vacía'), (['Ana'], 'objeto'),
                          ([{'nombre': ''}], 'falta el nombre'),
                          ([{'nombre': 'A{seat}'}], 'llaves'),
                          ([{'nombre': f'P{i}'} for i in range(MAX_PARTICIPANTES + 1)], 'más de')]:
        with pytest.raises(ParticipantesError, match=motivo):
            validar_lista(datos)


def test_no_se_puede_dejar_a_nadie_presente():
    p = nueva([{'nombre': 'Zoraida'}, {'nombre': 'Eufrasio'}])
    p.editar({'accion': 'editar', 'id': 1, 'ausente': True})
    with pytest.raises(ParticipantesError, match='único presente'):
        p.editar({'accion': 'editar', 'id': 2, 'ausente': True})
    with pytest.raises(ParticipantesError, match='único presente'):
        p.editar({'accion': 'quitar', 'id': 2})
    p.editar({'accion': 'quitar', 'id': 1})        # el ausente sí se puede quitar


def test_cada_vuelta_pasan_todos_una_vez_en_orden_aleatorio():
    p = nueva(semilla=11)
    vueltas = {}
    for _ in range(12):
        pid = p.siguiente()
        vueltas.setdefault(p.vuelta, []).append(pid)
    assert sorted(vueltas) == [1, 2, 3]
    for orden in vueltas.values():
        assert sorted(orden) == [1, 2, 3, 4]
    assert len({tuple(o) for o in vueltas.values()}) > 1     # no siempre el mismo orden
    # nadie repite seguido entre vueltas
    assert vueltas[1][-1] != vueltas[2][0] and vueltas[2][-1] != vueltas[3][0]


def test_la_rotacion_es_reproducible_con_la_semilla():
    a, b = nueva(semilla=5), nueva(semilla=5)
    assert [a.siguiente() for _ in range(10)] == [b.siguiente() for _ in range(10)]


def test_ausentes_no_reciben_turno_y_los_nuevos_entran_en_la_vuelta():
    p = nueva(semilla=1)
    p.editar({'accion': 'editar', 'id': 2, 'ausente': True})
    primeros = [p.siguiente() for _ in range(2)]
    assert 2 not in primeros
    p.editar({'accion': 'agregar', 'nombre': 'Casimira'})      # id 5, pendiente en la vuelta 1
    resto = [p.siguiente() for _ in range(2)]
    assert sorted(primeros + resto) == [1, 3, 4, 5] and p.vuelta == 1
    p.editar({'accion': 'editar', 'id': 2, 'ausente': False})
    assert p.siguiente() == 2 and p.vuelta == 1                # vuelve y le toca en esta vuelta
    p.siguiente()
    assert p.vuelta == 2


def test_rotacion_se_restaura():
    p = nueva(semilla=2)
    p.siguiente()
    r = p.rotacion()
    siguiente = p.siguiente()
    p.restaurar(r)
    assert p.siguiente() == siguiente


def test_snapshot_marca_quien_participo_y_quien_tiene_el_turno():
    p = nueva(semilla=4)
    pid = p.siguiente()
    snap = {x['id']: x for x in p.snapshot(actual=pid)}
    assert snap[pid]['participo'] and snap[pid]['actual']
    assert sum(x['participo'] for x in snap.values()) == 1
    assert snap[2]['pronunciacion'] == 'Gumer' and snap[3]['sin_registro']


def test_precarga_desde_un_archivo_local(tmp_path):
    assert leer_precarga(tmp_path / 'no_existe.yaml') == []
    f = tmp_path / 'participantes.local.yaml'
    f.write_text('participantes:\n  - nombre: Zoraida\n  - {nombre: Eufrasio, '
                 'pronunciacion: Eufra, sin_registro: true}\n', encoding='utf-8')
    assert leer_precarga(f) == [
        {'nombre': 'Zoraida', 'pronunciacion': '', 'sin_registro': False},
        {'nombre': 'Eufrasio', 'pronunciacion': 'Eufra', 'sin_registro': True}]
    f.write_text('participantes:\n  - nombre: ""\n', encoding='utf-8')
    with pytest.raises(ParticipantesError):
        leer_precarga(f)


def test_precarga_con_yaml_roto_no_cita_el_archivo(tmp_path):
    f = tmp_path / 'participantes.local.yaml'
    f.write_text('participantes:\n  - nombre: [Zoraida\n', encoding='utf-8')
    with pytest.raises(ParticipantesError) as e:
        leer_precarga(f)
    assert 'Zoraida' not in str(e.value) and 'YAML' in str(e.value)
