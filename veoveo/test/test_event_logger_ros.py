"""event_logger (nodo): si no puede escribir, lo publica en /veoveo/registro.

Necesita rclpy: en el host se salta y en el contenedor falla si falta (requisitos.py).
"""

import json

import pytest

from requisitos import requiere_en_contenedor

requiere_en_contenedor('rclpy')

import rclpy  # noqa: E402
from std_msgs.msg import String  # noqa: E402

from veoveo.nodes.event_logger import EventLogger  # noqa: E402


class PubFalso:
    def __init__(self):
        self.msgs = []

    def publish(self, msg):
        self.msgs.append(json.loads(msg.data))


@pytest.fixture
def ros():
    rclpy.init()
    yield
    rclpy.shutdown()


def evento(n):
    return String(data=json.dumps({'ts': '2026-11-24T10:00:00-05:00', 'sesion': 's1',
                                   'curso': 'C', 'ronda': n, 'modo': 'llm',
                                   'estado': 'pista', 'tipo': 'pista_dicha', 'k': 1,
                                   'texto': 'Es roja.'}))


def test_sin_poder_crear_logs_publica_la_falla_y_cuenta_los_perdidos(ros, tmp_path, monkeypatch):
    bloqueo = tmp_path / 'archivo'
    bloqueo.write_text('no es un directorio')
    monkeypatch.setenv('VEOVEO_LOGS_DIR', str(bloqueo / 'logs'))
    nodo = EventLogger()
    try:
        assert nodo.log is None and nodo.estado.ok is False
        nodo.pub_registro = PubFalso()
        nodo._on_event(evento(1))
        nodo._on_event(evento(2))
        assert nodo.pub_registro.msgs == []              # ya estaba caído: no repite
        assert nodo.estado.perdidos == 2
        bloqueo.unlink()                                 # se arregla el disco
        nodo._on_event(evento(3))
        assert nodo.pub_registro.msgs == [{'ok': True, 'error': nodo.estado.error,
                                           'perdidos': 2}]
        assert (bloqueo / 'logs' / 's1.jsonl').read_text().count('\n') == 1
    finally:
        nodo.destroy_node()


def test_un_error_al_escribir_publica_ok_falso(ros, tmp_path, monkeypatch):
    monkeypatch.setenv('VEOVEO_LOGS_DIR', str(tmp_path))
    nodo = EventLogger()
    try:
        nodo.pub_registro = PubFalso()

        def lleno(_):
            raise OSError(28, 'No space left on device')
        nodo.log.write_raw = lleno
        nodo._on_event(evento(1))
        assert nodo.pub_registro.msgs[0]['ok'] is False
        assert 'No space left' in nodo.pub_registro.msgs[0]['error']
    finally:
        nodo.destroy_node()
