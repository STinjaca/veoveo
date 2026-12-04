"""Registro de eventos en JSONL (docs/diseno.md § event_logger y § Registro de datos).

Python puro, sin ROS. Escribe una línea JSON por evento en `<logs_dir>/<sesion>.jsonl`:

- Un archivo por sesión, abierto en modo *append*: si el nodo se reinicia en
  plena sesión, sigue escribiendo en el mismo archivo y no pisa lo anterior.
- `flush` y `fsync` en cada línea, para no perder eventos si algo se cae.
- Nunca descarta un evento: si no trae los campos comunes o el `tipo` no está en
  el diseño, igual se escribe y se cuenta como advertencia. Lo que no es un
  objeto JSON va a `_invalidos.jsonl`, con la hora de recepción.
- Privacidad: en un `intento` con `sin_registro: true` se quita el `texto`
  aunque venga (el diseño exige que esos intentos se guarden sin texto).
"""

import datetime
import json
import os
import re
from pathlib import Path
from typing import Optional

COMUNES = ('ts', 'sesion', 'curso', 'ronda', 'modo', 'estado', 'tipo')

# Tipos de la tabla de docs/diseno.md § Registro de datos.
TIPOS = frozenset({
    'barrido_zona', 'eleccion', 'pista_generada', 'pista_dicha', 'pista_vetada', 'turno',
    'intento', 'veredicto', 'transcripcion_corregida', 'revelar', 'latencia', 'control',
    'ronda_saltada', 'alerta', 'juez_llm', 'reaccion', 'fin_sesion',
})
# Emitidos por el game_manager pero todavía no listados en la tabla del diseño.
TIPOS_EXTRA = frozenset({'preflight', 'temperatura', 'muletilla', 'participantes'})

INVALIDOS = '_invalidos'
_NOMBRE_SEGURO = re.compile(r'[^A-Za-z0-9_.-]+')


# [lp:nombre-archivo]
def nombre_archivo(sesion) -> str:
    """Nombre de archivo seguro para una sesión (sin rutas ni caracteres raros)."""
    limpio = _NOMBRE_SEGURO.sub('_', str(sesion)).strip('._')
    return limpio or 'sin_sesion'
# [/lp]


def ahora_iso() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec='milliseconds')


# [lp:estado-registro]
class EstadoRegistro:
    """Si el logger está escribiendo. Devuelve qué publicar en /veoveo/registro solo
    cuando cambia (falla o se recupera), con cuántos eventos se perdieron."""

    MAX_ERROR = 200

    def __init__(self):
        self.ok = True
        self.error = None
        self.perdidos = 0

    def como_dict(self) -> dict:
        return {'ok': self.ok, 'error': self.error, 'perdidos': self.perdidos}

    def fallo(self, error, perdido: bool = True):
        """Anota un evento perdido. Devuelve el estado si acaba de fallar; si no, None."""
        self.perdidos += int(perdido)
        self.error = str(error)[:self.MAX_ERROR]
        if not self.ok:
            return None
        self.ok = False
        return self.como_dict()

    def exito(self):
        """Devuelve el estado si acaba de recuperarse; si no, None."""
        if self.ok:
            return None
        self.ok = True
        return self.como_dict()


def alerta_registro(antes, nuevo):
    """Texto de la alerta al operador cuando el registro deja de escribirse o se
    recupera (`antes` y `nuevo` son estados de /veoveo/registro); None si no cambió."""
    if not nuevo:
        return None
    fallaba = bool(antes) and antes.get('ok') is False
    if nuevo.get('ok') is False and not fallaba:
        return (f'El registro de eventos no se está escribiendo ({nuevo.get("error")}): '
                'los eventos de esta sesión se pierden. Revisa logs/ y el disco.')
    if nuevo.get('ok') and fallaba:
        return (f'El registro de eventos volvió a escribirse; se perdieron '
                f'{nuevo.get("perdidos", 0)} eventos.')
    return None
# [/lp]


class EventLog:

    def __init__(self, logs_dir, fsync: bool = True):
        self.dir = Path(logs_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.fsync = fsync
        self._archivos = {}
        self.escritos = 0
        self.advertencias = []

    def ruta(self, sesion) -> Path:
        return self.dir / f'{nombre_archivo(sesion)}.jsonl'

    # [lp:abrir-append]
    def _archivo(self, nombre: str):
        f = self._archivos.get(nombre)
        if f is None:
            f = open(self.dir / f'{nombre}.jsonl', 'a', encoding='utf-8')
            self._archivos[nombre] = f
        return f
    # [/lp]

    # [lp:escribir-linea]
    def _escribir(self, nombre: str, obj: dict):
        f = self._archivo(nombre)
        f.write(json.dumps(obj, ensure_ascii=False) + '\n')
        f.flush()
        if self.fsync:
            os.fsync(f.fileno())
        self.escritos += 1
    # [/lp]

    # [lp:write]
    def write(self, evento: dict) -> list:
        """Escribe un evento. Devuelve las advertencias de ese evento (lista vacía si está bien)."""
        avisos = []
        faltan = [c for c in COMUNES if c not in evento]
        if faltan:
            avisos.append(f'faltan campos comunes {faltan}')
        tipo = evento.get('tipo')
        if tipo not in TIPOS and tipo not in TIPOS_EXTRA:
            avisos.append(f'tipo desconocido {tipo!r}')
        if tipo == 'intento' and evento.get('sin_registro') and evento.get('texto') is not None:
            evento = {**evento, 'texto': None}
            avisos.append('intento sin_registro traía texto: se descartó')
        self._escribir(nombre_archivo(evento.get('sesion', '')), evento)
        self.advertencias.extend(avisos)
        return avisos
    # [/lp]

    # [lp:write-raw]
    def write_raw(self, data: str) -> Optional[list]:
        """Escribe un mensaje crudo de /veoveo/events. Si no es un objeto JSON, va a _invalidos."""
        try:
            evento = json.loads(data)
        except ValueError:
            evento = None
        if not isinstance(evento, dict):
            self._escribir(INVALIDOS, {'ts_recepcion': ahora_iso(), 'raw': data})
            self.advertencias.append('mensaje que no es un objeto JSON')
            return ['mensaje que no es un objeto JSON']
        return self.write(evento)
    # [/lp]

    def close(self):
        for f in self._archivos.values():
            f.close()
        self._archivos = {}
