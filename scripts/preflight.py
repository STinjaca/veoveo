#!/usr/bin/env python3
"""Verificación antes de una sesión real con estudiantes (`make preflight`).

Corre en el Mac (o en el portátil Ubuntu), con el `.env` del repo, y revisa:

1. `modelos.provider` de `session.yaml` no es `mock`: el estudio usa el LLM real.
2. La calibración del salón existe y tiene las zonas, la clase y los objetos de hoy
   (`objetos` de session.yaml; vacío = todo el catálogo), sin valores fuera de rango
   (no el `calibration.yaml` de ejemplo del repo). Lista lo que falta por calibrar y
   los objetos que no se usan hoy.
3. Las variables de entorno son coherentes con el backend de Gemini (AI Studio o
   Vertex AI) y, con Vertex, que el archivo de credenciales exista.
4. `logs/` se puede escribir (ahí escribe el event_logger).
5. El `mic_client` responde en su dirección (`/api/estado`, por HTTPS).

Sale con 0 si todo está bien y con 1 si algo falta, con la lista de lo que falta.
Nunca imprime el valor de una variable de entorno: solo su nombre.

    python3 scripts/preflight.py [--mic-url https://localhost:8443] [--env .env]

No reemplaza al evento `preflight` del game_manager, que al iniciar la sesión hace
una llamada real a cada servicio de Gemini.
"""

import argparse
import json
import os
import ssl
import sys
import tempfile
import urllib.request
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / 'veoveo'))

from veoveo.core.calibracion import (cargar_calibracion, faltantes,  # noqa: E402
                                     objetos_de_sesion, resolver_calibracion)
from veoveo.core.catalog import load_catalog  # noqa: E402
from veoveo.core.genai_provider import (VERTEX, GenaiError,  # noqa: E402
                                        backend_desde_entorno)
from veoveo.core.providers import load_session  # noqa: E402

# El repo visto desde el contenedor (docker/compose.yaml): las rutas del .env usan este
# prefijo (VEOVEO_CALIBRATION, GOOGLE_APPLICATION_CREDENTIALS).
EN_CONTENEDOR = '/workspace/veoveo_ws/src/veoveo'
MIC_URL = 'https://localhost:8443'


def leer_env(path: Path) -> dict:
    """KEY=VALUE del .env (sin expandir nada). Un .env que no existe es vacío."""
    env = {}
    if not path.is_file():
        return env
    for linea in path.read_text(encoding='utf-8').splitlines():
        linea = linea.strip()
        if not linea or linea.startswith('#') or '=' not in linea:
            continue
        k, v = linea.split('=', 1)
        env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def ruta_local(ruta: str, raiz: Path = RAIZ) -> Path:
    """Una ruta del .env vista desde el contenedor, traducida al repo en esta máquina."""
    if ruta.startswith(EN_CONTENEDOR + '/'):
        return raiz / ruta[len(EN_CONTENEDOR) + 1:]
    return Path(ruta).expanduser()


def revisar_provider(config: Path):
    try:
        prov = str((load_session(config / 'session.yaml').get('modelos') or {})
                   .get('provider') or 'mock').strip().lower()
    except OSError as e:
        return False, f'no se pudo leer session.yaml ({e})'
    if prov == 'mock':
        return False, 'modelos.provider es mock: pon genai en session.yaml para la sesión real'
    return True, f'modelos.provider: {prov}'


def revisar_calibracion(config: Path, env: dict, raiz: Path = RAIZ):
    explicita = env.get('VEOVEO_CALIBRATION', '')
    ruta, aviso = resolver_calibracion(
        config, str(ruta_local(explicita, raiz)) if explicita.strip() else '', env={})
    if aviso:
        return False, 'no hay calibración del salón (calibration.local.yaml): corre make calibrar'
    catalog = load_catalog(config / 'catalog.yaml')
    objetos, errores = objetos_de_sesion(load_session(config / 'session.yaml'), catalog)
    if errores:
        return False, '; '.join(errores)
    hoy = objetos if objetos is not None else list(catalog.ids)
    no_hoy = [i for i in catalog.ids if i not in hoy]
    extra = f' · no se usan hoy: {", ".join(no_hoy)}' if no_hoy else ''
    if aviso:
        return False, ('no hay calibración del salón (calibration.local.yaml): corre make calibrar'
                       + extra)
    cal, alertas = cargar_calibracion(ruta, catalog, objetos)
    falta = faltantes(cal, catalog, objetos)
    if falta:
        return False, f'{ruta.name}: faltan por calibrar: {", ".join(falta)}{extra}'
    if alertas:
        return False, f'{ruta.name}: ' + '; '.join(alertas) + extra
    return True, f'{ruta.name}: calibrados los {len(hoy)} objetos de hoy{extra}'


def revisar_entorno(env: dict, raiz: Path = RAIZ):
    try:
        backend = backend_desde_entorno(env)
    except GenaiError as e:       # nombra variables, nunca sus valores
        return False, str(e)
    if backend == VERTEX:
        cred = (env.get('GOOGLE_APPLICATION_CREDENTIALS') or '').strip()
        if not cred:
            return False, ('Vertex AI: falta GOOGLE_APPLICATION_CREDENTIALS (el contenedor no '
                           've las credenciales de gcloud del Mac; ver docs/gcp.md)')
        if not ruta_local(cred, raiz).is_file():
            return False, ('Vertex AI: GOOGLE_APPLICATION_CREDENTIALS apunta a un archivo que no '
                           'existe en esta máquina')
    return True, f'backend de Gemini: {backend}'


def revisar_logs(logs: Path):
    try:
        logs.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=logs, prefix='.preflight-', delete=True) as f:
            f.write(b'ok\n')
            f.flush()
            os.fsync(f.fileno())
    except OSError as e:
        return False, f'no se puede escribir en {logs} ({e.strerror or e})'
    return True, f'{logs} escribible'


def revisar_mic(url: str, abrir=None):
    abrir = abrir or _abrir
    try:
        estado = abrir(url.rstrip('/') + '/api/estado')
    except Exception as e:  # noqa: BLE001 — cualquier falla de red es "no accesible"
        return False, f'el mic_client no responde en {url} ({e}): arráncalo con make mic'
    if not estado.get('conectado', True):
        return False, f'el mic_client responde en {url} pero no está conectado a rosbridge'
    return True, f'mic_client en {url}'


def _abrir(url: str) -> dict:
    # El certificado es local (mkcert o autofirmado): aquí solo importa que responda.
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with urllib.request.urlopen(url, timeout=3, context=ctx) as r:
        return json.loads(r.read().decode('utf-8'))


def revisar(raiz: Path, env: dict, mic_url: str, abrir=None) -> list:
    """[(nombre, ok, detalle)] de cada comprobación."""
    config = raiz / 'veoveo' / 'config'
    return [
        ('provider', *revisar_provider(config)),
        ('calibración', *revisar_calibracion(config, env, raiz)),
        ('entorno', *revisar_entorno(env, raiz)),
        ('logs', *revisar_logs(raiz / 'logs')),
        ('mic_client', *revisar_mic(mic_url, abrir)),
    ]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--env', type=Path, default=RAIZ / '.env', help='archivo .env')
    ap.add_argument('--mic-url', default=MIC_URL, help='dirección del mic_client')
    a = ap.parse_args(argv)
    env = {**leer_env(a.env), **{k: v for k, v in os.environ.items()
                                  if k.startswith(('GOOGLE_', 'GEMINI_', 'VERTEX_', 'VEOVEO_'))}}
    resultados = revisar(RAIZ, env, a.mic_url)
    for nombre, ok, detalle in resultados:
        print(f'{"OK   " if ok else "FALTA"} {nombre}: {detalle}')
    faltan = [n for n, ok, _ in resultados if not ok]
    if faltan:
        print(f'\nNo está listo para una sesión real. Falta: {", ".join(faltan)}.')
        return 1
    print('\nListo para la sesión.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
