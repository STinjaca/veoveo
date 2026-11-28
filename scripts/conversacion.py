#!/usr/bin/env python3
"""Transcribe una sesión del registro (logs/<sesion>.jsonl) como conversación legible.

    python3 scripts/conversacion.py logs/S1.jsonl                 # toda la sesión
    python3 scripts/conversacion.py logs/S1.jsonl --ronda 2       # una ronda
    python3 scripts/conversacion.py logs/S1.jsonl --desde 2026-11-28T11:00 > conversacion.md

Muestra, en orden: lo que dijo cada puesto (texto transcrito), cómo lo juzgó el
juego (local, LLM o degradado), lo que dijo el robot (pistas, reacciones,
muletillas, revelar), la latencia de mute a voz y los avisos del operador.

OJO: la salida trae lo que dijeron los participantes. Es un dato de sesión: no va al
repo (logs/ está ignorado) y no se comparte fuera del equipo.
"""

import argparse
import json
import sys


def _ms(v):
    return round(v) if isinstance(v, (int, float)) else v


def _linea(e: dict):
    """Una línea de conversación para el evento `e`, o None si no se muestra."""
    t = e.get('tipo')
    deg = ' ⚠️ degradado' if e.get('degradado') else ''
    if t == 'eleccion':
        return f'_(elige **{e.get("objeto")}** por {e.get("metodo")}{deg})_'
    if t == 'pista_dicha':
        return f'🤖 **Pista {e.get("k")}:** {e.get("texto")}'
    if t == 'turno':
        extra = ' (sin registro)' if e.get('sin_registro') else ''
        return f'_turno: puesto {e.get("seat")}{extra}_'
    if t == 'intento':
        return f'🧑 **Puesto {e.get("seat")}:** «{e.get("texto")}»  _(STT {_ms(e.get("stt_ms"))} ms)_'
    if t == 'veredicto':
        rev = ', en revisión' if e.get('revision') else ''
        return (f'_→ {e.get("resultado")} (objeto: {e.get("objeto")}, vía {e.get("via")}'
                f'{rev}{deg}, juez {_ms(e.get("ms_juez"))} ms)_')
    if t == 'muletilla':
        return f'🤖 _(muletilla)_ {e.get("texto")}'
    if t == 'reaccion':
        fuente = e.get('fuente')
        filt = f', filtrada: {e.get("motivo_filtro")}' if e.get('filtrada') else ''
        return f'🤖 {e.get("texto")}  _({e.get("momento")}, {fuente}{filt}{deg})_'
    if t == 'latencia':
        ms = _ms(e.get('ms_mute_a_voz'))
        marca = ' 🔴' if isinstance(ms, (int, float)) and ms > 3000 else ''
        return f'_⏱ mute → voz: {ms} ms{marca}_'
    if t == 'revelar':
        res = 'acertaron' if e.get('acierto') else f'no acertaron ({e.get("motivo")})'
        return f'🤖 **Revela:** {e.get("objeto")}, {res}; {e.get("intentos")} intentos, {e.get("pistas")} pistas'
    if t == 'ronda_saltada':
        return f'_(ronda saltada: {e.get("objeto")})_'
    if t == 'control':
        return f'_🎛 {e.get("quien")}: {e.get("cmd")}_'
    if t == 'alerta':
        return f'_⚠️ alerta: {e.get("mensaje")}_'
    if t == 'fin_sesion':
        return '_— fin de sesión —_'
    return None


def transcribir(lineas, ronda=None, desde=None) -> str:
    out, actual = [], object()
    for crudo in lineas:
        try:
            e = json.loads(crudo)
        except ValueError:
            continue
        if desde and str(e.get('ts', '')) < desde:
            continue
        if ronda is not None and e.get('ronda') != ronda:
            continue
        clave = (e.get('sesion'), e.get('ronda'))
        if clave != actual:
            actual = clave
            out.append(f'\n## {e.get("sesion")} · ronda {e.get("ronda")}  _({e.get("ts", "")[:16]})_\n')
        texto = _linea(e)
        if texto:
            out.append(f'- {texto}')
    return '\n'.join(out).strip() + '\n'


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('registro', help='logs/<sesion>.jsonl')
    ap.add_argument('--ronda', type=int, help='solo esta ronda')
    ap.add_argument('--desde', help='solo eventos con ts >= este prefijo ISO (p. ej. 2026-11-28T11:00)')
    a = ap.parse_args(argv)
    with open(a.registro, encoding='utf-8') as f:
        sys.stdout.write(transcribir(f, a.ronda, a.desde))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
