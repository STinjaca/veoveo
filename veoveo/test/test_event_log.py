import datetime
import json

import pytest

from veoveo.core.event_log import TIPOS, EventLog, nombre_archivo

BASE = {'ts': '2026-11-08T10:00:00.000-05:00', 'sesion': 'S1', 'curso': 'C1', 'ronda': 1,
        'modo': 'llm', 'estado': 'espera_intento'}

# Un evento de ejemplo por cada tipo de docs/diseno.md § Registro de datos.
EJEMPLOS = {
    'barrido_zona': {'zona': 'izquierda', 'detectados': ['taza'], 'ms_vision': 800},
    'eleccion': {'objeto': 'taza', 'zona': 'izquierda', 'visibles': ['taza', 'dado']},
    'pista_generada': {'k': 1, 'fuente': 'vision', 'texto': 'morada', 'coincide_ficha': True,
                       'filtrada': False},
    'pista_dicha': {'k': 1, 'texto': 'morada'},
    'pista_vetada': {'k': 1, 'texto_original': 'azul'},
    'turno': {'seat': 3, 'turn_id': 'r1-t1', 'sin_registro': False},
    'intento': {'seat': 3, 'texto': 'la taza', 't_unmute': 1.0, 't_mute': 2.0, 'stt_ms': 300},
    'veredicto': {'resultado': 'acierto', 'metodo': 'exacto', 'ms_juez': 0.4},
    'transcripcion_corregida': {'antes': 'la tapa', 'despues': 'la taza'},
    'revelar': {'acierto': True, 'motivo': 'acierto', 'intentos': 1, 'pistas': 1,
                'ms_desde_pista1': 12000},
    'latencia': {'ms_mute_a_voz': 1800},
    'control': {'cmd': 'pause', 'quien': 'tallerista'},
    'ronda_saltada': {'objeto': 'taza', 'intentos': 0, 'pistas': 1, 'ms_desde_pista1': 3000},
    'alerta': {'mensaje': 'No se vio ningún objeto disponible: se usa el de reserva.'},
    'juez_llm': {'modelo': 'mock', 'version_prompt': 'juez-v1', 'respuesta_cruda': '{}',
                 'ms': 420.0, 'ambiguo': False,
                 'veredicto_determinista': {'objeto': 'taza', 'metodo': 'exacto'},
                 'acuerdo': True},
    'reaccion': {'texto': '¡Muy bien!', 'fuente': 'llm', 'filtrada': False},
    'fin_sesion': {},
}


def evento(tipo, **extra):
    return {**BASE, 'tipo': tipo, **EJEMPLOS.get(tipo, {}), **extra}


def leer(path):
    with open(path, encoding='utf-8') as f:
        return [json.loads(line) for line in f]


@pytest.fixture
def log(tmp_path):
    lg = EventLog(tmp_path / 'logs')
    yield lg
    lg.close()


def test_los_ejemplos_cubren_la_tabla_del_diseno():
    assert set(EJEMPLOS) == TIPOS


def test_todos_los_tipos_se_escriben_una_linea_cada_uno(log):
    for tipo in sorted(TIPOS):
        assert log.write(evento(tipo)) == []
    lineas = leer(log.ruta('S1'))
    assert [e['tipo'] for e in lineas] == sorted(TIPOS)
    assert lineas[0] == evento(sorted(TIPOS)[0])          # ida y vuelta sin cambios
    assert log.escritos == len(TIPOS) and log.advertencias == []


def test_flush_por_linea_se_lee_con_el_archivo_abierto(log):
    log.write(evento('control'))
    assert len(leer(log.ruta('S1'))) == 1                  # sin cerrar el archivo
    log.write(evento('alerta'))
    assert len(leer(log.ruta('S1'))) == 2


def test_un_archivo_por_sesion(log):
    log.write(evento('control', sesion='S1'))
    log.write(evento('control', sesion='S2'))
    log.write(evento('control', sesion='S1'))
    assert len(leer(log.ruta('S1'))) == 2 and len(leer(log.ruta('S2'))) == 1


def test_reinicio_agrega_sin_pisar(tmp_path):
    a = EventLog(tmp_path)
    a.write(evento('control'))
    a.close()
    b = EventLog(tmp_path)
    b.write(evento('alerta'))
    b.close()
    assert [e['tipo'] for e in leer(tmp_path / 'S1.jsonl')] == ['control', 'alerta']


def test_utf8_legible(log):
    log.write(evento('intento', texto='¿la muñeca?'))
    with open(log.ruta('S1'), encoding='utf-8') as f:
        assert '¿la muñeca?' in f.read()


def test_intento_sin_registro_nunca_guarda_texto(log):
    avisos = log.write(evento('intento', sin_registro=True, texto='Juanita dijo la taza'))
    assert avisos and 'sin_registro' in avisos[0]
    e, = leer(log.ruta('S1'))
    assert e['texto'] is None and e['seat'] == 3


def test_evento_incompleto_o_desconocido_se_guarda_con_advertencia(log):
    assert log.write({'tipo': 'control', 'sesion': 'S1'})       # faltan comunes
    assert log.write(evento('bailar'))                           # tipo desconocido
    assert len(leer(log.ruta('S1'))) == 2
    assert len(log.advertencias) == 2


def test_fin_sesion_esta_en_la_tabla_del_diseno(log):
    assert log.write(evento('fin_sesion')) == []


def test_mensaje_que_no_es_json_va_a_invalidos(log):
    assert log.write_raw('{no es json') == ['mensaje que no es un objeto JSON']
    assert log.write_raw('[1, 2]')
    inval = leer(log.dir / '_invalidos.jsonl')
    assert [i['raw'] for i in inval] == ['{no es json', '[1, 2]']
    assert datetime.datetime.fromisoformat(inval[0]['ts_recepcion']).utcoffset() is not None
    assert log.write_raw(json.dumps(evento('control'))) == []


@pytest.mark.parametrize('sesion, nombre', [
    ('S1', 'S1'), ('../../etc/passwd', 'etc_passwd'), ('sesión 2', 'sesi_n_2'), ('', 'sin_sesion'),
])
def test_nombre_de_archivo_seguro(sesion, nombre):
    assert nombre_archivo(sesion) == nombre


def test_sesion_con_ruta_no_escapa_del_directorio(log):
    log.write(evento('control', sesion='../../fuera'))
    assert (log.dir / 'fuera.jsonl').is_file()
    assert not (log.dir.parent.parent / 'fuera.jsonl').exists()


# --- Estado del registro: si el logger no puede escribir, se avisa ----------------

from veoveo.core.event_log import EstadoRegistro, alerta_registro  # noqa: E402


def test_estado_registro_publica_solo_los_cambios():
    e = EstadoRegistro()
    assert e.como_dict() == {'ok': True, 'error': None, 'perdidos': 0}
    assert e.exito() is None                                  # sigue bien: nada que publicar
    caido = e.fallo(OSError(28, 'No space left on device'))
    assert caido['ok'] is False and 'No space left' in caido['error'] and caido['perdidos'] == 1
    assert e.fallo(OSError('otra vez')) is None               # sigue caído: solo cuenta
    assert e.perdidos == 2
    assert e.exito() == {'ok': True, 'error': 'otra vez', 'perdidos': 2}


def test_estado_registro_falla_al_abrir_sin_contar_evento():
    e = EstadoRegistro()
    assert e.fallo(PermissionError('logs/'), perdido=False)['perdidos'] == 0


def test_alerta_registro_al_caer_y_al_volver():
    ok = {'ok': True, 'error': None, 'perdidos': 0}
    caido = {'ok': False, 'error': 'disco lleno', 'perdidos': 1}
    assert 'no se está escribiendo (disco lleno)' in alerta_registro(None, caido)
    assert 'no se está escribiendo' in alerta_registro(ok, caido)
    assert alerta_registro(caido, dict(caido, perdidos=5)) is None     # una sola alerta
    assert 'se perdieron 5 eventos' in alerta_registro(caido, {'ok': True, 'perdidos': 5})
    assert alerta_registro(None, ok) is None and alerta_registro(ok, ok) is None
    assert alerta_registro(ok, None) is None


def test_un_logs_dir_que_no_se_puede_crear_falla_con_oserror(tmp_path):
    archivo = tmp_path / 'no_es_directorio'
    archivo.write_text('x')
    with pytest.raises(OSError):
        EventLog(archivo / 'logs')
