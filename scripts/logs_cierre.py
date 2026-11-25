"""Vaciar la carpeta logs/cierre-* de una prueba de cierre sin borrar nada.

Los cierres escriben ahí archivos que también abre el contenedor (session.yaml, el
JSONL del event_logger, launch.log). Con Docker Desktop, borrar un archivo y volver
a crearlo con el mismo nombre puede dejar al contenedor viéndolo como inexistente
(pasó después de una suspensión del Mac: FileNotFoundError en session.yaml y en el
JSONL). Por eso se vacía cada archivo en su lugar (mismo archivo, tamaño 0) y se
conservan las carpetas; nada se borra ni se recrea.
"""

from pathlib import Path


def vaciar(carpeta) -> Path:
    """Crea `carpeta` si falta y deja cada archivo dentro (también en subcarpetas)
    con tamaño 0. Devuelve la carpeta."""
    carpeta = Path(carpeta)
    carpeta.mkdir(parents=True, exist_ok=True)
    for p in carpeta.rglob('*'):
        if p.is_file() and not p.is_symlink():
            with open(p, 'r+b') as f:
                f.truncate(0)
    return carpeta
