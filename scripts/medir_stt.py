#!/usr/bin/env python3
"""Mide Whisper para el mic_client: latencia, errores de palabra y objeto reconocido.

    make medir-stt                                    (frases sintetizadas con `say`)
    host/mic_client/.venv/bin/python scripts/medir_stt.py --modelos tiny,base,small

Las frases son inventadas y se sintetizan con las voces en español de macOS, con
ruido de fondo. No usa voz de participantes ni guarda audio. Para cada backend y
modelo reporta:

- carga: segundos para cargar el modelo (una vez por sesión);
- latencia: mediana y p95 de transcribir un intento (el stt_ms de /veoveo/asr);
- WER: tasa de error de palabra (*word error rate*) contra el texto dicho;
- objeto: porcentaje de frases en que el juez determinista, con la transcripción,
  encuentra el objeto que se dijo (o el comando de rendirse). Es lo que importa al
  juego: una transcripción con errores sirve si el objeto sale bien.

La voz sintética es más limpia que un estudiante en un salón: estos números son una
cota optimista. La medición con el micrófono real queda para la fase 5 en el salón.
"""

import argparse
import statistics
import sys
import time
from pathlib import Path

import numpy as np

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / 'veoveo'))
sys.path.insert(0, str(RAIZ / 'host' / 'mic_client'))

from mic_client.fuentes import sintetizar  # noqa: E402
from mic_client.stt import a_float, cargar_catalogo, crear, prompt_catalogo  # noqa: E402
from veoveo.core.catalog import load_catalog  # noqa: E402
from veoveo.core.determinista import JuezDeterminista  # noqa: E402
from veoveo.core.text import strip_accents  # noqa: E402

RENDIRSE = 'rendirse'

# [lp:frases-stt]
# Frases inventadas, como las diría un estudiante: (texto, objeto esperado).
FRASES = [
    ('creo que es la taza', 'taza'),
    ('es el pocillo', 'taza'),
    ('la pelota', 'pelota'),
    ('mmm, ¿el balón?', 'pelota'),
    ('el reloj despertador', 'reloj_despertador'),
    ('yo digo que es el despertador', 'reloj_despertador'),
    ('la cuchara de palo', 'cuchara_de_palo'),
    ('es una cuchara', 'cuchara_de_palo'),
    ('el banano', 'banano'),
    ('un plátano', 'banano'),
    ('la manzana roja', 'manzana'),
    ('el dado', 'dado'),
    ('la esponja amarilla', 'esponja'),
    ('la gorra', 'gorra'),
    ('es la cachucha', 'gorra'),
    ('el zapato', 'zapato'),
    ('los tenis', 'zapato'),
    ('nos rendimos', RENDIRSE),
    ('ya no sé', RENDIRSE),
    ('no tengo ni idea', None),
]
# [/lp]

VOCES = ['Eddy (Spanish (Mexico))', 'Flo (Spanish (Spain))']


def palabras(texto: str) -> list:
    t = strip_accents(texto.lower())
    return ''.join(c if c.isalnum() or c.isspace() else ' ' for c in t).split()


def wer(ref: str, hip: str) -> tuple:
    """(errores, palabras de la referencia) por distancia de edición entre palabras."""
    r, h = palabras(ref), palabras(hip)
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
            prev, d[j] = d[j], cur
    return d[len(h)], len(r)


def con_ruido(audio: np.ndarray, amp: int, rng) -> np.ndarray:
    pad = np.zeros(int(0.3 * 16000), dtype=np.int16)
    a = np.concatenate([pad, audio, pad]).astype(np.int32)
    a += rng.integers(-amp, amp + 1, len(a))
    return np.clip(a, -32768, 32767).astype(np.int16)


def acierta(juez: JuezDeterminista, texto: str, esperado) -> bool:
    norm = juez.norm(texto)
    if esperado == RENDIRSE:
        return juez.es_comando(norm)
    return juez.decidir(norm).objeto == esperado


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    p.add_argument('--backends', default='faster,mlx')
    p.add_argument('--modelos', default='tiny,base,small')
    p.add_argument('--ruido', type=int, default=300, help='amplitud del ruido de fondo (int16)')
    p.add_argument('--sin-prompt', action='store_true', help='sin initial_prompt del catálogo')
    p.add_argument('--salida', type=Path, default=RAIZ / 'logs' / 'stt' / 'medicion.md')
    a = p.parse_args(argv)

    cfg = RAIZ / 'veoveo' / 'config' / 'catalog.yaml'
    juez = JuezDeterminista(load_catalog(cfg))
    prompt = '' if a.sin_prompt else prompt_catalogo(cargar_catalogo(cfg))
    rng = np.random.default_rng(0)
    clips = [(texto, esperado, voz, con_ruido(sintetizar(texto, voz), a.ruido, rng))
             for voz in VOCES for texto, esperado in FRASES]
    print(f'{len(clips)} frases ({len(FRASES)} × {len(VOCES)} voces), ruido {a.ruido}', flush=True)

    filas = []
    for backend in a.backends.split(','):
        for modelo in a.modelos.split(','):
            t0 = time.monotonic()
            try:
                tr = crear(backend, modelo)
            except Exception as e:  # noqa: BLE001
                print(f'{backend}-{modelo}: no se pudo cargar ({e})', flush=True)
                continue
            carga = time.monotonic() - t0
            tr.transcribir(a_float([clips[0][3]]), prompt)        # calentamiento
            ms, err, n, ok, fallos = [], 0, 0, 0, []
            for texto, esperado, voz, audio in clips:
                t1 = time.monotonic()
                hip = tr.transcribir(a_float([audio]), prompt)
                ms.append((time.monotonic() - t1) * 1000)
                e, k = wer(texto, hip)
                err, n = err + e, n + k
                if acierta(juez, hip, esperado):
                    ok += 1
                else:
                    fallos.append(f'{texto!r} → {hip!r}')
            fila = (f'{backend}-{modelo}', carga, statistics.median(ms),
                    sorted(ms)[int(0.95 * (len(ms) - 1))], 100 * err / n, 100 * ok / len(clips))
            filas.append((fila, fallos))
            print('  {:<14} carga {:5.1f} s  mediana {:6.0f} ms  p95 {:6.0f} ms  '
                  'WER {:5.1f} %  objeto {:5.1f} %'.format(*fila), flush=True)

    a.salida.parent.mkdir(parents=True, exist_ok=True)
    with open(a.salida, 'w', encoding='utf-8') as f:
        f.write(f'# Medición de Whisper ({len(clips)} frases sintetizadas, ruido {a.ruido}, '
                f'prompt {"no" if a.sin_prompt else "sí"})\n\n')
        f.write('| Modelo | Carga (s) | Mediana (ms) | p95 (ms) | WER (%) | Objeto (%) |\n')
        f.write('|---|---|---|---|---|---|\n')
        for fila, _ in filas:
            f.write('| {} | {:.1f} | {:.0f} | {:.0f} | {:.1f} | {:.1f} |\n'.format(*fila))
        for fila, fallos in filas:
            if fallos:
                f.write(f'\n## {fila[0]}: frases sin el objeto correcto\n\n')
                f.writelines(f'- {x}\n' for x in fallos)
    print(f'Tabla en {a.salida.relative_to(RAIZ)}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
