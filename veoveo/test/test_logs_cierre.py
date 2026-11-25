"""scripts/logs_cierre.vaciar: deja la carpeta de un cierre vacía sin borrar nada."""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))

from logs_cierre import vaciar  # noqa: E402


def test_vacia_los_archivos_en_su_lugar_y_conserva_las_carpetas(tmp_path):
    d = tmp_path / 'cierre-x'
    (d / 'certs').mkdir(parents=True)
    a = d / 'session.yaml'
    a.write_text('vieja')
    (d / 'certs' / 'mic.crt').write_text('cert')
    inodo = os.stat(a).st_ino
    vaciar(d)
    assert a.read_text() == '' and os.stat(a).st_ino == inodo     # el mismo archivo
    assert (d / 'certs').is_dir() and (d / 'certs' / 'mic.crt').stat().st_size == 0


def test_crea_la_carpeta_si_falta(tmp_path):
    assert vaciar(tmp_path / 'nueva' / 'cierre').is_dir()


def test_los_cierres_no_borran_su_carpeta_de_logs():
    raiz = Path(__file__).resolve().parents[2] / 'scripts'
    for nombre in ('cierre_fase5.py', 'cierre_fase5_ceros.py', 'cierre_fase6.mjs'):
        texto = (raiz / nombre).read_text(encoding='utf-8')
        assert 'vaciar(DIR_LOGS)' in texto, nombre
        assert 'rmSync(DIR_LOGS' not in texto and 'rmtree(f)' not in texto, nombre
