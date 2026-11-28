#!/usr/bin/env python3
"""Prueba real de Gemini: llama a cada interfaz con los modelos de session.yaml.

    make probar-gemini                                  (en el contenedor, con .env)
    make probar-gemini ARGS="--repeticiones 10 --modelo juez=gemini-3.8-flash --razonamiento juez=low"

Interfaces: detección y pista 1 (con la imagen de prueba scripts/datos/objetos_prueba.png,
un dibujo sin personas), pista 2 y juez (solo texto). Para cada una reporta:

- llamadas ok y fallidas, y cuántos intentos dieron 429 (cuota), 503 o 504
  (saturación) o vencieron en el cliente (plazo). Así se distingue la saturación o
  la cuota de AI Studio de la lentitud del modelo;
- latencia de las llamadas ok (mediana y p95, con reintentos incluidos) y del intento
  que respondió (sin las esperas de los que fallaron);
- calidad: la detección encuentra los objetos dibujados, las pistas pasan el filtro
  de nombres y letras y su límite de palabras, y el juez acierta el objeto y su
  reacción pasa el filtro de reacciones.

Cada llamada usa el plazo juez.llm_timeout_s (o --timeout), con los mismos reintentos
que el juego. Imprime la primera respuesta de cada interfaz y deja la tabla en
logs/gemini/ (ignorado por git), con la respuesta cruda de cada intento del juez.
Nunca imprime la key.

Solo el juez, con un conjunto de casos y su resultado esperado:

    make probar-gemini ARGS="--juez-casos scripts/datos/juez_negaciones.yaml --pausa 4"
"""

import argparse
import copy
import datetime
import json
import statistics
import sys
import time
from pathlib import Path

import yaml

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / 'veoveo'))

from veoveo.core.catalog import load_catalog  # noqa: E402
from veoveo.core.genai_provider import Imagen  # noqa: E402
from veoveo.core.providers import INTERFACES, load_session, make_providers  # noqa: E402
from veoveo.core.reacciones import FiltroPistas, FiltroReacciones  # noqa: E402

sys.path.insert(0, str(RAIZ / 'scripts'))
from imagen_prueba import SALIDA as IMAGEN, VISIBLES  # noqa: E402

CONFIG = RAIZ / 'veoveo' / 'config'
OBJETIVO = 'taza'

# [lp:frases-juez]
# Intentos inventados para el juez: (texto, objeto esperado | 'ambiguo' | None).
FRASES_JUEZ = [
    ('creo que es el pocillo', 'taza'),
    ('la pelota', 'pelota'),
    ('no es la taza, es el balón', 'pelota'),
    ('el que sirve para tomar café', 'taza'),
    ('la taza o la manzana', 'ambiguo'),
    ('un plátano', 'banano'),
    ('no tengo ni idea', None),
    ('el reloj despertador', 'reloj_despertador'),
]
# [/lp]
INTENTOS_FALLIDOS = ['la manzana', 'la pelota', 'el dado']


def pares(valores, nombre):
    out = {}
    for v in valores or []:
        clave, _, valor = v.partition('=')
        if clave not in INTERFACES or not valor:
            sys.exit(f'--{nombre} {v!r}: usa interfaz=valor con interfaz en {INTERFACES}')
        out[clave] = valor
    return out


def leer_imagen(path: Path) -> Imagen:
    """JPEG como el que manda el vision_node (si hay OpenCV), si no el PNG tal cual."""
    datos = path.read_bytes()
    try:
        import cv2
        import numpy as np
        bgr = cv2.imdecode(np.frombuffer(datos, np.uint8), cv2.IMREAD_COLOR)
        ok, buf = cv2.imencode('.jpg', bgr, [cv2.IMWRITE_JPEG_QUALITY, 85])
        if ok:
            return Imagen(buf.tobytes(), 'image/jpeg')
    except ImportError:
        pass
    return Imagen(datos, 'image/png')


def percentil(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p * (len(xs) - 1))))] if xs else None


class Medidor:
    """Envuelve ClienteGemini.json para guardar los intentos de cada llamada."""

    def __init__(self, cliente):
        self.cliente = cliente
        self._json = cliente.json
        self.intentos = []
        cliente.json = self._medido

    def _medido(self, *a, **k):
        self.intentos, self.ms = [], None
        k['registro'] = self.intentos
        crudo, self.ms = self._json(*a, **k)
        return crudo, self.ms


class Resultado:

    def __init__(self, nombre, modelo, razonamiento):
        self.nombre, self.modelo, self.razonamiento = nombre, modelo, razonamiento
        self.ok_ms, self.intento_ms, self.codigos = [], [], []
        self.fallidas, self.bien, self.notas, self.primera = 0, 0, [], None

    def registrar(self, intentos, ok, ms=None, bien=False, nota=None, respuesta=None):
        self.codigos += [i['codigo'] for i in intentos if i['codigo'] is not None]
        if ok:
            self.ok_ms.append(ms)
            self.intento_ms.append(intentos[-1]['ms'])
            self.bien += bool(bien)
            if self.primera is None:
                self.primera = respuesta
        else:
            self.fallidas += 1
        if nota:
            self.notas.append(nota)

    def fila(self):
        c = self.codigos
        otros = len([x for x in c if x not in (429, 503, 504, 'timeout')])
        ok = len(self.ok_ms)
        fmt = (lambda x: '—' if x is None else f'{x:.0f}')
        return [self.nombre, self.modelo, self.razonamiento or '—', f'{ok}/{ok + self.fallidas}',
                str(c.count(429)), str(c.count(503)), str(c.count(504)), str(c.count('timeout')),
                str(otros),
                fmt(statistics.median(self.ok_ms) if self.ok_ms else None),
                fmt(percentil(self.ok_ms, 0.95)),
                fmt(statistics.median(self.intento_ms) if self.intento_ms else None),
                f'{self.bien}/{ok}' if ok else '—']


COLUMNAS = ['Interfaz', 'Modelo', 'Razonamiento', 'Ok', '429', '503', '504', 'Timeout', 'Otros',
            'Mediana (ms)', 'p95 (ms)', 'Intento ok (ms)', 'Bien']


def _celda(x) -> str:
    return str(x if x is not None else 'null').replace('|', '\\|').replace('\n', ' ')


def tabla_juez(intentos: list) -> str:
    """Cada intento del juez con lo esperado, lo obtenido y la respuesta cruda."""
    bien = sum(1 for i in intentos if i['bien'])
    out = [f'\n## juez: cada intento ({bien}/{len(intentos)} como se esperaba)\n\n',
           '| # | Intento | Esperado | Obtenido | Bien | ms | Códigos | Reacción filtrada | Respuesta cruda o error |\n',
           '|---|---|---|---|---|---|---|---|---|\n']
    for n, i in enumerate(intentos, 1):
        ms = '—' if i['ms'] is None else f"{i['ms']:.0f}"
        out.append(f"| {n} | {_celda(i['texto'])} | {_celda(i['esperado'])} | {_celda(i['obtenido'])} "
                   f"| {'sí' if i['bien'] else 'no'} | {ms} | {_celda(','.join(map(str, i['codigos'])) or '—')} "
                   f"| {_celda(i['filtrada'] or '—')} | {_celda(i['crudo'])} |\n")
    return ''.join(out)


def es_acierto_falso(i: dict) -> bool:
    """El juez dio el objeto escondido cuando no correspondía: lo peor que puede pasar."""
    return i.get('obtenido') == i.get('objetivo') and i.get('esperado') != i.get('objetivo')


def resumen_casos(intentos: list) -> str:
    """Una fila por caso con lo obtenido en cada pasada y sus aciertos falsos."""
    casos = {}
    for i in intentos:
        casos.setdefault(i['texto'], []).append(i)
    falsos = [t for t, xs in casos.items() if any(es_acierto_falso(x) for x in xs)]
    out = [f'\n## juez: resumen por caso ({len(falsos)} de {len(casos)} con algún acierto falso)\n\n',
           '| # | Intento | Esperado | Obtenido en cada pasada | Bien | Aciertos falsos |\n',
           '|---|---|---|---|---|---|\n']
    for n, (texto, xs) in enumerate(casos.items(), 1):
        bien = sum(1 for x in xs if x['bien'])
        falso = sum(1 for x in xs if es_acierto_falso(x))
        out.append(f"| {n} | {_celda(texto)} | {_celda(xs[0]['esperado'])} | "
                   f"{_celda(', '.join(str(x['obtenido']) for x in xs))} | {bien}/{len(xs)} | "
                   f"{falso if falso else '—'} |\n")
    return ''.join(out)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    p.add_argument('--sesion', type=Path, default=CONFIG / 'session.yaml')
    p.add_argument('--provider', default='genai', choices=('genai', 'openai'),
                   help='openai = backend OpenAI-compatible (Ollama, Docker Model Runner…)')
    p.add_argument('--base-url', help='endpoint del provider openai (p. ej. '
                   'http://host.docker.internal:11434/v1)')
    p.add_argument('--repeticiones', type=int, default=5)
    p.add_argument('--timeout', type=float, help='plazo por llamada (por defecto juez.llm_timeout_s)')
    p.add_argument('--modelo', action='append', help='interfaz=modelo, p. ej. juez=gemini-3.8-flash')
    p.add_argument('--razonamiento', action='append', help='interfaz=nivel (minimal, low, …)')
    p.add_argument('--imagen', type=Path, default=IMAGEN,
                   help='otra imagen de prueba (nunca del salón ni de personas)')
    p.add_argument('--pausa', type=float, default=0.0,
                   help='segundos entre llamadas, para no pasar la cuota por minuto de AI Studio')
    p.add_argument('--salida', type=Path)
    p.add_argument('--juez-casos', type=Path,
                   help='YAML {objetivo, casos: [{texto, esperado}]}: mide solo el juez con esos casos')
    a = p.parse_args(argv)
    if a.juez_casos and '--repeticiones' not in (argv or sys.argv):
        a.repeticiones = 1      # con casos, una pasada por defecto

    sesion = copy.deepcopy(load_session(a.sesion))
    modelos = sesion.setdefault('modelos', {})
    modelos['provider'] = a.provider
    if a.base_url:
        modelos['base_url'] = a.base_url
    modelos.update(pares(a.modelo, 'modelo'))
    razon = dict(modelos.get('razonamiento') or {})
    razon.update(pares(a.razonamiento, 'razonamiento'))
    modelos['razonamiento'] = razon
    if a.timeout:
        sesion.setdefault('juez', {})['llm_timeout_s'] = a.timeout
    timeout = float((sesion.get('juez') or {}).get('llm_timeout_s', 2.0))

    catalog = load_catalog(CONFIG / 'catalog.yaml')
    prov = make_providers(sesion, CONFIG)
    med = Medidor(prov.judge_llm.cliente)
    imagen = leer_imagen(a.imagen)
    f_pistas, f_reac = FiltroPistas(catalog), FiltroReacciones(catalog)
    v, juez, clue = prov.vision, prov.judge_llm, prov.clue_llm
    print(f'Backend {med.cliente.backend}, plazo {timeout} s por llamada, '
          f'{a.repeticiones} repeticiones, imagen {a.imagen.name} ({imagen.mime})', flush=True)

    res = {i: Resultado(i, m, r) for i, m, r in [
        ('vision', v.modelo_deteccion, v.razonamiento_deteccion),
        ('pista1', v.modelo, v.razonamiento_pista1),
        ('pista2', clue.modelo, clue.razonamiento),
        ('juez', juez.modelo, juez.razonamiento)]}

    def llamar(nombre, fn):
        time.sleep(a.pausa)
        try:
            out = fn()
            return True, out, med.ms
        except Exception as e:  # noqa: BLE001
            res[nombre].registrar(list(med.intentos), False, nota=str(e))
            return False, None, None

    juez_intentos = []      # cada intento del juez, con su respuesta cruda

    def probar_juez(texto, esperado, objetivo):
        ok, r, ms = llamar('juez', lambda: juez.resolve(texto, objetivo, catalog.terms()))
        fila = {'texto': texto, 'esperado': esperado, 'objetivo': objetivo, 'ok': ok, 'ms': ms,
                'codigos': [i['codigo'] for i in med.intentos if i['codigo'] is not None]}
        if not ok:
            fila.update(obtenido='—', bien=False, reaccion='', filtrada='',
                        crudo=res['juez'].notas[-1] if res['juez'].notas else 'error')
            juez_intentos.append(fila)
            return
        obtenido = 'ambiguo' if r.ambiguo else r.objeto
        reac_ok, motivo = f_reac.revisar(r.reaccion)
        nota = []
        if obtenido != esperado:
            nota.append(f'{texto!r} → {obtenido}, se esperaba {esperado}')
        if not reac_ok:
            nota.append(f'reacción {r.reaccion!r} filtrada ({motivo})')
        res['juez'].registrar(med.intentos, True, ms, not nota, '; '.join(nota) or None, r.crudo)
        fila.update(obtenido=obtenido, bien=obtenido == esperado, reaccion=r.reaccion,
                    filtrada='' if reac_ok else motivo, crudo=r.crudo)
        juez_intentos.append(fila)

    pista1, rasgos, caja = 'Es de color rojo.', ['roja', 'con asa', 'cilíndrica'], None
    if a.juez_casos:
        conjunto = yaml.safe_load(a.juez_casos.read_text(encoding='utf-8'))
        res = {'juez': res['juez']}
        for n in range(a.repeticiones):
            for i, c in enumerate(conjunto['casos'], 1):
                probar_juez(c['texto'], c.get('esperado'), conjunto['objetivo'])
                print(f'  caso {i}/{len(conjunto["casos"])} (pasada {n + 1})', flush=True)
    for n in range(0 if a.juez_casos else a.repeticiones):
        ok, dets, ms = llamar('vision', lambda: v.detect('centro', imagen, catalog))
        if ok:
            vistos = [d.id for d in dets if d.visible]
            caja = next((d.box_2d for d in dets if d.id == OBJETIVO and d.visible), caja)
            faltan = sorted(set(VISIBLES) - set(vistos))
            sobran = sorted(set(vistos) - set(VISIBLES))
            nota = f'faltan {faltan}, sobran {sobran}' if faltan or sobran else None
            res['vision'].registrar(med.intentos, True, ms, not nota, nota,
                                    [{'id': d.id, 'box_2d': d.box_2d} for d in dets if d.visible])

        ok, c, ms = llamar('pista1', lambda: v.clues(OBJETIVO, 'centro', imagen, caja, catalog))
        if ok:
            filtro, motivo = f_pistas.revisar(c['pista'])
            largo = len(c['pista'].split()) <= 8
            if filtro:
                pista1, rasgos = c['pista'], c['rasgos'] or rasgos
            nota = None if filtro and largo else f'{c["pista"]!r}: {motivo or "más de 8 palabras"}'
            res['pista1'].registrar(med.intentos, True, ms, filtro and largo, nota,
                                    {'rasgos': c['rasgos'], 'pista': c['pista']})

        ok, r, ms = llamar('pista2', lambda: clue.generar(OBJETIVO, rasgos, pista1, INTENTOS_FALLIDOS))
        if ok:
            filtro, motivo = f_pistas.revisar(r.pista)
            largo = len(r.pista.split()) <= 10
            nota = None if filtro and largo else f'{r.pista!r}: {motivo or "más de 10 palabras"}'
            res['pista2'].registrar(med.intentos, True, ms, filtro and largo, nota, r.crudo)

        texto, esperado = FRASES_JUEZ[n % len(FRASES_JUEZ)]
        probar_juez(texto, esperado, OBJETIVO)
        print(f'  repetición {n + 1}/{a.repeticiones}', flush=True)

    print()
    for r in res.values():
        primera = r.primera if isinstance(r.primera, str) else json.dumps(r.primera,
                                                                          ensure_ascii=False)
        print(f'{r.nombre} ({r.modelo}): {primera or "sin respuesta ok"}')
    print()
    anchos = [max(len(c), *(len(r.fila()[i]) for r in res.values())) for i, c in enumerate(COLUMNAS)]
    print('  '.join(c.ljust(w) for c, w in zip(COLUMNAS, anchos)))
    for r in res.values():
        print('  '.join(x.ljust(w) for x, w in zip(r.fila(), anchos)))
    for r in res.values():
        for nota in r.notas:
            print(f'  {r.nombre}: {nota}')

    ahora = datetime.datetime.now().strftime('%Y%m%d-%H%M')
    salida = a.salida or RAIZ / 'logs' / 'gemini' / f'medicion-{ahora}.md'
    salida.parent.mkdir(parents=True, exist_ok=True)
    with open(salida, 'w', encoding='utf-8') as f:
        f.write(f'# Prueba de Gemini ({med.cliente.backend}, plazo {timeout} s, '
                f'{a.repeticiones} repeticiones, {ahora})\n\n')
        f.write('| ' + ' | '.join(COLUMNAS) + ' |\n|' + '---|' * len(COLUMNAS) + '\n')
        for r in res.values():
            f.write('| ' + ' | '.join(r.fila()) + ' |\n')
        for r in res.values():
            if r.notas:
                f.write(f'\n## {r.nombre}\n\n' + ''.join(f'- {x}\n' for x in r.notas))
        if juez_intentos and a.juez_casos:
            f.write(resumen_casos(juez_intentos))
        if juez_intentos:
            f.write(tabla_juez(juez_intentos))
    print(f'\nTabla en {salida.relative_to(RAIZ)}')
    return 0 if all(r.ok_ms for r in res.values()) else 1


if __name__ == '__main__':
    sys.exit(main())
