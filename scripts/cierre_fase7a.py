#!/usr/bin/env python3
"""Prueba de cierre de la fase 7a: el event_logger guarda la sesión completa en JSONL.

Corre dentro del contenedor aislado (`make cierre-fase7a`). Juega la misma
sesión que la prueba de la fase 4 (scripts/cierre_fase4.py), con el
event_logger escribiendo en un directorio nuevo, y verifica el archivo
`<logs_dir>/<sesion>.jsonl` que dejó el logger:

- Cada línea es un objeto JSON y no hubo mensajes inválidos.
- Trae exactamente los mismos eventos, en el mismo orden, que recibió el
  arnés de la prueba (no se pierde ni se duplica nada).
- Pasa todas las verificaciones de la fase 4 (ahora sobre el archivo del logger).
- Están todos los tipos de evento del diseño que el juego emite hoy. `latencia`
  todavía no lo emite nadie (fase 5): se informa como pendiente.
- Flush por línea: tras retirar cada objeto, la ronda ya está en el archivo,
  con la sesión todavía en curso.
"""

import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cierre_fase4 import correr_sesion, resumen, verificar  # noqa: E402

from veoveo.core.event_log import TIPOS, TIPOS_EXTRA  # noqa: E402

PENDIENTES = {'latencia'}      # no los emite nadie todavía


def leer_jsonl(path: Path) -> tuple:
    eventos, malas = [], []
    if not path.is_file():
        return eventos, [f'no existe {path}']
    with open(path, encoding='utf-8') as f:
        for n, line in enumerate(f, 1):
            try:
                e = json.loads(line)
                if not isinstance(e, dict):
                    raise ValueError('no es un objeto')
                eventos.append(e)
            except ValueError as err:
                malas.append(f'línea {n}: {err}')
    return eventos, malas


def main() -> int:
    out = Path('logs/cierre-fase7a-arnes.jsonl')
    out.parent.mkdir(parents=True, exist_ok=True)
    logs_dir = Path(tempfile.mkdtemp(prefix='veoveo-cierre7a-'))
    fallos = []
    flush_ok = []

    # [lp:flush-check]
    def al_retirar(ronda):
        # La sesión sigue en curso: la ronda recién retirada ya debe estar en disco.
        # Margen de 2 s porque el logger es otro proceso.
        fin = time.monotonic() + 2.0
        while time.monotonic() < fin:
            eventos, _ = leer_jsonl(logs_dir / 'S1.jsonl')
            if any(e.get('ronda') == ronda and e['tipo'] in ('revelar', 'ronda_saltada')
                   for e in eventos):
                flush_ok.append(ronda)
                return
            time.sleep(0.05)
        fallos.append(f'ronda {ronda}: no estaba en el archivo del logger al retirar (¿flush?)')
    # [/lp]

    arnes, fallos_sesion, dur, session = correr_sesion(out, 4, str(logs_dir), al_retirar)
    fallos += [f'sesión: {f}' for f in fallos_sesion]

    archivo = logs_dir / f'{session["sesion"]}.jsonl'
    logger, malas = leer_jsonl(archivo)
    fallos += [f'{archivo}: {m}' for m in malas]
    if (logs_dir / '_invalidos.jsonl').exists():
        fallos.append('el logger recibió mensajes inválidos')

    if logger != arnes:
        fallos.append(f'el archivo del logger ({len(logger)} eventos) no coincide con lo publicado '
                      f'({len(arnes)} eventos)')
    fallos += [f'logger: {f}' for f in verificar(logger, session.get('condiciones', []),
                                                  session.get('sin_registro', []))]

    tipos = {e['tipo'] for e in logger}
    faltan = (TIPOS - PENDIENTES) - tipos
    if faltan:
        fallos.append(f'tipos de evento ausentes: {sorted(faltan)}')
    extra = tipos - TIPOS - TIPOS_EXTRA
    if extra:
        fallos.append(f'tipos no declarados: {sorted(extra)}')
    if len(flush_ok) != 9:
        fallos.append(f'flush verificado en {len(flush_ok)} de 9 retiros')

    print(f'\n{resumen(logger, archivo)}\n({dur:.1f} s)')
    print(f'Tipos en el archivo: {len(tipos)} → {", ".join(sorted(tipos))}')
    print(f'Pendientes (nadie los emite aún): {", ".join(sorted(PENDIENTES))}')
    print(f'Flush verificado al retirar las rondas: {flush_ok}')
    if fallos:
        print('\nFALLÓ:')
        for f_ in fallos:
            print(f'  - {f_}')
        return 1
    print('\nOK: prueba de cierre de la fase 7a superada.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
