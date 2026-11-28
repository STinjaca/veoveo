"""scripts/conversacion.py: el registro de una sesión como conversación legible."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from conversacion import transcribir  # noqa: E402

BASE = {'sesion': 'S1', 'curso': 'C1', 'modo': 'llm', 'estado': 'x'}


def ev(ts, ronda, tipo, **datos):
    return json.dumps({'ts': ts, 'ronda': ronda, 'tipo': tipo, **BASE, **datos})


REGISTRO = [
    ev('2026-11-28T10:00:00', 1, 'pista_dicha', k=1, texto='Es negro.'),
    ev('2026-11-28T10:00:05', 1, 'intento', seat=3, texto='la sombrilla', stt_ms=271.4),
    ev('2026-11-28T10:00:06', 1, 'veredicto', resultado='fallo', objeto='sombrilla', via='local',
       ms_juez=0.27),
    ev('2026-11-28T10:00:06', 1, 'reaccion', texto='¡Casi!', momento='fallo', fuente='banco',
       degradado=True),
    ev('2026-11-28T10:00:07', 1, 'latencia', ms_mute_a_voz=3200.6),
    'no es json',
    ev('2026-11-28T11:00:00', 2, 'revelar', objeto='termo', acierto=True, intentos=2, pistas=1),
]


def test_conversacion_en_orden_con_rondas_y_marcas():
    md = transcribir(REGISTRO)
    assert '## S1 · ronda 1' in md and '## S1 · ronda 2' in md
    assert '🧑 **Puesto 3:** «la sombrilla»  _(STT 271 ms)_' in md
    assert 'vía local, juez 0 ms' in md
    assert '🤖 ¡Casi!  _(fallo, banco ⚠️ degradado)_' in md
    assert 'mute → voz: 3201 ms 🔴' in md
    assert md.index('Pista 1') < md.index('Puesto 3') < md.index('Revela')


def test_filtra_por_ronda_y_por_fecha():
    assert 'Revela' not in transcribir(REGISTRO, ronda=1)
    assert 'Puesto 3' not in transcribir(REGISTRO, desde='2026-11-28T10:30')
