#!/usr/bin/env python3
"""Genera la documentación literate programming de veoveo.

El código fuente es la verdad: los capítulos no llevan código pegado a mano.
Cada línea de un capítulo que sea solo

    <<<ruta/relativa/a/la/raiz.py#nombre>>>

se reemplaza por el fragmento del archivo encerrado entre un comentario de
apertura `lp:nombre` y uno de cierre `/lp` (con corchetes, ver CLAUDE.md
§ Literate programming), con su ruta y las líneas reales.

Uso:
    python3 docs/lp/build_lp.py           # expande y genera build/veoveo-lp.pdf
    python3 docs/lp/build_lp.py --check   # solo expande y valida, sin pandoc

Falla (exit 1) si un archivo o marcador citado no existe, o si algún marcador
del repo está repetido o mal cerrado.
"""

import argparse
import datetime
import re
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

LP_DIR = Path(__file__).resolve().parent
ROOT = LP_DIR.parent.parent
BUILD = LP_DIR / 'build'

INCLUDE = re.compile(r'^<<<(?P<path>[^#<>]+)#(?P<name>[^<>]+)>>>\s*$')
OPEN = re.compile(r'^\s*(?:#|//)\s*\[lp:(?P<name>[A-Za-z0-9_.-]+)\]\s*$')
CLOSE = re.compile(r'^\s*(?:#|//)\s*\[/lp\]\s*$')

SCAN_SUFFIXES = {'.py', '.srv', '.msg', '.yaml', '.yml', '.sh', '.js', '.mjs', '.cmake', '.txt'}
SKIP_DIRS = {'.git', 'build', 'install', 'log', 'logs', '__pycache__', '.pytest_cache',
             'node_modules', 'vendor'}
LANGS = {'.py': 'python', '.yaml': 'yaml', '.yml': 'yaml', '.sh': 'bash',
         '.js': 'javascript', '.mjs': 'javascript', '.cmake': 'cmake', '.txt': 'cmake'}

TITLE = 'Veo veo con NAO V6: documentación del código'

# BasicTeX no trae fvextra: las líneas largas de código no se parten,
# así que se usa una letra algo más pequeña en los bloques.
HEADER_TEX = r"""
\usepackage{fancyvrb}
\makeatletter
\@ifundefined{Highlighting}{}{\RecustomVerbatimEnvironment{Highlighting}{Verbatim}{commandchars=\\\{\},fontsize=\small}}
\makeatother
\fvset{fontsize=\small}
"""


class LPError(Exception):
    pass


def parse_markers(path: Path) -> dict:
    """{nombre: (linea_inicio, linea_fin, [lineas])} con líneas 1-based del código."""
    markers, current = {}, None
    rel = path.relative_to(ROOT)
    for no, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
        m = OPEN.match(line)
        if m:
            if current:
                raise LPError(f'{rel}:{no}: [lp:{m["name"]}] abre dentro de [lp:{current[0]}]')
            if m['name'] in markers:
                raise LPError(f'{rel}:{no}: marcador [lp:{m["name"]}] repetido')
            current = (m['name'], no, [])
        elif CLOSE.match(line):
            if not current:
                raise LPError(f'{rel}:{no}: [/lp] sin apertura')
            name, start, lines = current
            if not lines:
                raise LPError(f'{rel}:{start}: marcador [lp:{name}] vacío')
            markers[name] = (start + 1, no - 1, lines)
            current = None
        elif current:
            current[2].append(line)
    if current:
        raise LPError(f'{rel}:{current[1]}: [lp:{current[0]}] sin [/lp]')
    return markers


def scan_repo() -> dict:
    """Valida todos los marcadores del repo. {ruta_relativa: markers}."""
    found = {}
    for path in sorted(ROOT.rglob('*')):
        rel = path.relative_to(ROOT)
        if any(part in SKIP_DIRS for part in rel.parts) or not path.is_file():
            continue
        if path.suffix not in SCAN_SUFFIXES and path.name != 'CMakeLists.txt':
            continue
        markers = parse_markers(path)
        if markers:
            found[str(rel)] = markers
    return found


def render_fragment(rel: str, name: str, cache: dict) -> str:
    path = (ROOT / rel).resolve()
    if ROOT not in path.parents or not path.is_file():
        raise LPError(f'no existe el archivo {rel}')
    if rel not in cache:
        cache[rel] = parse_markers(path)
    if name not in cache[rel]:
        raise LPError(f'no existe el marcador [lp:{name}] en {rel}')
    start, end, lines = cache[rel][name]
    code = textwrap.dedent('\n'.join(lines)).rstrip()
    lang = LANGS.get(path.suffix, '')
    lines_txt = f'línea {start}' if start == end else f'líneas {start}–{end}'
    return f'*`{rel}`, {lines_txt}*\n\n```{lang}\n{code}\n```'


def expand(chapter: Path, cache: dict, used: set) -> str:
    out = []
    in_fence = False
    for no, line in enumerate(chapter.read_text(encoding='utf-8').splitlines(), 1):
        if line.lstrip().startswith('```'):
            in_fence = not in_fence
        m = None if in_fence else INCLUDE.match(line)
        if m:
            rel, name = m['path'].strip(), m['name'].strip()
            try:
                out.append(render_fragment(rel, name, cache))
            except LPError as e:
                raise LPError(f'{chapter.relative_to(ROOT)}:{no}: {e}') from None
            used.add((rel, name))
        else:
            out.append(line)
    return '\n'.join(out) + '\n'


def chapters() -> list:
    found = sorted(p for p in LP_DIR.glob('*.md'))
    if not found:
        raise LPError(f'no hay capítulos en {LP_DIR.relative_to(ROOT)}')
    return found


def build_markdown() -> tuple:
    repo_markers = scan_repo()
    cache, used, parts = {}, set(), []
    for chapter in chapters():
        parts.append(expand(chapter, cache, used))
    unused = sorted(
        f'{rel}#{name}' for rel, ms in repo_markers.items() for name in ms
        if (rel, name) not in used
    )
    return '\n\n'.join(parts), unused


def run_pandoc(md_path: Path, pdf_path: Path):
    header = BUILD / 'header.tex'
    header.write_text(HEADER_TEX, encoding='utf-8')
    cmd = [
        'pandoc', str(md_path),
        '--from=markdown', '--pdf-engine=xelatex',
        '--toc', '--number-sections',
        '--syntax-highlighting=tango',
        '-H', str(header),
        '-M', f'title={TITLE}',
        '-M', f'date={datetime.date.today().isoformat()}',
        '-V', 'lang=es', '-V', 'geometry:margin=2.5cm', '-V', 'documentclass=article',
        '-V', 'colorlinks=true', '-V', 'linkcolor=blue',
        '-o', str(pdf_path),
    ]
    result = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    if result.stderr.strip():
        print(result.stderr.strip(), file=sys.stderr)
    if result.returncode != 0:
        raise LPError(f'pandoc terminó con código {result.returncode}')


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--check', action='store_true', help='solo expandir y validar, sin pandoc')
    args = ap.parse_args(argv)
    try:
        md, unused = build_markdown()
        BUILD.mkdir(exist_ok=True)
        md_path = BUILD / 'veoveo-lp.md'
        md_path.write_text(md, encoding='utf-8')
        if unused:
            print('Marcadores sin citar (aún):', ', '.join(unused))
        if args.check:
            print(f'OK: {md_path.relative_to(ROOT)}')
            return 0
        for tool in ('pandoc', 'xelatex'):
            if not shutil.which(tool):
                raise LPError(f'falta {tool}; corre `make lp` para ver cómo instalarlo')
        pdf_path = BUILD / 'veoveo-lp.pdf'
        run_pandoc(md_path, pdf_path)
        print(f'OK: {pdf_path.relative_to(ROOT)}')
        return 0
    except LPError as e:
        print(f'build_lp: error: {e}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
