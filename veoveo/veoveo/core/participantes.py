"""Participantes de la sesión: turnos por puesto o por nombre (Python puro, sin ROS).

Dos modos de turnos, que el operador elige antes de `start`:

- `puestos` (por defecto): el robot llama por número de puesto, en orden 1..n_puestos.
  La rotación la lleva la máquina de estados (`_seat_idx`), como siempre.
- `nombres`: el operador escribe la lista de participantes. Cada uno recibe un **id
  estable** (1, 2, 3…; nunca se reutiliza, ni al quitar a alguien), y el robot lo llama
  por su nombre o por su pronunciación (lo que dice el TTS).

Privacidad (regla dura): los nombres y las pronunciaciones viven solo en memoria. Este
módulo nunca los pone en un evento ni en una alerta: los eventos y los motivos de
rechazo hablan de ids y de posiciones en la lista. `seat` sigue siendo un número en todo
el registro: en modo nombres es el id del participante.

Orden en modo nombres: en cada **vuelta** cada participante presente tiene un turno. El
siguiente se elige al azar entre los que todavía no participaron en la vuelta, con un
generador con semilla (reproducible). Cuando todos participaron, empieza una vuelta
nueva; si hay más de uno, quien cerró la vuelta no abre la siguiente. La vuelta cruza
las rondas (también la de práctica): nadie repite antes de que todos hayan pasado.
"""

import random
import unicodedata
from dataclasses import dataclass
from typing import Optional

TURNOS_PUESTOS = 'puestos'
TURNOS_NOMBRES = 'nombres'
TURNOS = (TURNOS_PUESTOS, TURNOS_NOMBRES)

MAX_PARTICIPANTES = 60
MAX_NOMBRE = 40
MAX_PRONUNCIACION = 60

ACCIONES = ('agregar', 'editar', 'quitar')


class ParticipantesError(ValueError):
    """Motivo de rechazo, visible para el operador. Nunca contiene un nombre."""


@dataclass
class Participante:
    id: int
    nombre: str
    pronunciacion: str = ''
    sin_registro: bool = False
    ausente: bool = False

    @property
    def voz(self) -> str:
        """Lo que dice el TTS: la pronunciación si la hay, si no el nombre escrito."""
        return self.pronunciacion or self.nombre


def _texto(valor, campo: str, donde: str, maximo: int, obligatorio: bool) -> str:
    if valor is None:
        valor = ''
    if not isinstance(valor, str):
        raise ParticipantesError(f'{donde}: {campo} debe ser texto')
    limpio = ' '.join(valor.split())
    if any(unicodedata.category(c).startswith('C') for c in limpio):
        raise ParticipantesError(f'{donde}: {campo} tiene caracteres no permitidos')
    if obligatorio and not limpio:
        raise ParticipantesError(f'{donde}: falta el nombre')
    if len(limpio) > maximo:
        raise ParticipantesError(f'{donde}: {campo} pasa de {maximo} caracteres')
    if '{' in limpio or '}' in limpio:
        raise ParticipantesError(f'{donde}: {campo} no puede tener llaves')
    return limpio


def _bool(valor, campo: str, donde: str) -> bool:
    if valor is None:
        return False
    if not isinstance(valor, bool):
        raise ParticipantesError(f'{donde}: {campo} debe ser true o false')
    return valor


def _id(valor) -> int:
    if isinstance(valor, bool) or not isinstance(valor, (int, float, str)):
        raise ParticipantesError('falta el id del participante')
    try:
        n = int(valor)
    except ValueError:
        raise ParticipantesError('el id del participante debe ser un número') from None
    if n != float(valor):
        raise ParticipantesError('el id del participante debe ser un número entero')
    return n


def validar_lista(datos) -> list:
    """La lista de `start` en modo nombres: [{nombre, pronunciacion?, sin_registro?}].
    Devuelve [(nombre, pronunciacion, sin_registro)] o lanza ParticipantesError."""
    if not isinstance(datos, list) or not datos:
        raise ParticipantesError('modo nombres: la lista de participantes está vacía')
    if len(datos) > MAX_PARTICIPANTES:
        raise ParticipantesError(f'modo nombres: más de {MAX_PARTICIPANTES} participantes')
    out = []
    for i, d in enumerate(datos, start=1):
        donde = f'fila {i}'
        if not isinstance(d, dict):
            raise ParticipantesError(f'{donde}: debe ser un objeto {{nombre, pronunciacion, '
                                     'sin_registro}')
        out.append((_texto(d.get('nombre'), 'el nombre', donde, MAX_NOMBRE, True),
                    _texto(d.get('pronunciacion'), 'la pronunciación', donde,
                           MAX_PRONUNCIACION, False),
                    _bool(d.get('sin_registro'), 'sin_registro', donde)))
    return out


# [lp:participantes]
class Participantes:
    """Lista de participantes del modo nombres y su rotación."""

    def __init__(self, rng: Optional[random.Random] = None):
        self.rng = rng or random.Random()
        self._lista: dict = {}          # id -> Participante, en orden de alta
        self._proximo_id = 1            # los ids nunca se reutilizan
        self.vuelta = 0                 # 0 hasta el primer turno
        self.participaron: set = set()  # ids que ya tuvieron turno en la vuelta
        self.ultimo: Optional[int] = None

    # ------------------------------------------------------------ lista

    def cargar(self, datos) -> list:
        """Lista inicial (start). Devuelve los ids asignados, en el orden de la lista."""
        filas = validar_lista(datos)
        return [self._alta(*f).id for f in filas]

    def _alta(self, nombre: str, pronunciacion: str, sin_registro: bool) -> Participante:
        if len(self._lista) >= MAX_PARTICIPANTES:
            raise ParticipantesError(f'ya hay {MAX_PARTICIPANTES} participantes')
        p = Participante(self._proximo_id, nombre, pronunciacion, sin_registro)
        self._proximo_id += 1
        self._lista[p.id] = p
        return p

    def get(self, pid) -> Optional[Participante]:
        try:
            return self._lista.get(int(pid))
        except (TypeError, ValueError):
            return None

    @property
    def todos(self) -> list:
        return list(self._lista.values())

    def presentes(self) -> list:
        return [p.id for p in self._lista.values() if not p.ausente]

    def sin_registro(self) -> list:
        return sorted(p.id for p in self._lista.values() if p.sin_registro)

    def voz(self, pid) -> Optional[str]:
        p = self.get(pid)
        return p.voz if p else None

    def nombre(self, pid) -> Optional[str]:
        p = self.get(pid)
        return p.nombre if p else None

    # ------------------------------------------------------------ edición en caliente

    def editar(self, args: dict) -> dict:
        """Aplica `{accion: agregar|editar|quitar, …}`. Devuelve los campos del evento
        `participantes` (sin nombres) o lanza ParticipantesError con el motivo."""
        accion = args.get('accion')
        if accion not in ACCIONES:
            raise ParticipantesError(f'acción desconocida; usa {", ".join(ACCIONES)}')
        if accion == 'agregar':
            fila, = validar_lista([{k: args.get(k)
                                    for k in ('nombre', 'pronunciacion', 'sin_registro')}])
            p = self._alta(*fila)
            return {'accion': accion, 'id': p.id, 'sin_registro': p.sin_registro,
                    'ausente': False}
        pid = _id(args.get('id'))
        p = self._lista.get(pid)
        donde = f'participante {pid}'
        if p is None:
            raise ParticipantesError(f'{donde}: no existe')
        if accion == 'quitar':
            if self.presentes() == [pid]:
                raise ParticipantesError(f'{donde}: es el único presente; no se puede quitar')
            del self._lista[pid]
            self.participaron.discard(pid)
            return {'accion': accion, 'id': pid}
        # editar: solo los campos que vienen
        nuevo = {}
        if 'nombre' in args:
            nuevo['nombre'] = _texto(args['nombre'], 'el nombre', donde, MAX_NOMBRE, True)
        if 'pronunciacion' in args:
            nuevo['pronunciacion'] = _texto(args['pronunciacion'], 'la pronunciación', donde,
                                            MAX_PRONUNCIACION, False)
        for campo in ('sin_registro', 'ausente'):
            if campo in args:
                nuevo[campo] = _bool(args[campo], campo, donde)
        if not nuevo:
            raise ParticipantesError(f'{donde}: no hay nada que editar')
        if nuevo.get('ausente') and not p.ausente and self.presentes() == [pid]:
            raise ParticipantesError(f'{donde}: es el único presente; no se puede marcar ausente')
        for k, v in nuevo.items():
            setattr(p, k, v)
        return {'accion': accion, 'id': pid, 'campos': sorted(nuevo),
                'sin_registro': p.sin_registro, 'ausente': p.ausente}

    def marcar_sin_registro(self, pid) -> bool:
        p = self.get(pid)
        if p is None:
            return False
        p.sin_registro = True
        return True

    # ------------------------------------------------------------ rotación

    def siguiente(self) -> Optional[int]:
        """Elige al siguiente al azar entre los presentes que no participaron en la vuelta
        y lo marca. None si no hay nadie presente."""
        presentes = self.presentes()
        if not presentes:
            return None
        pendientes = [i for i in presentes if i not in self.participaron]
        if not pendientes or self.vuelta == 0:
            self.vuelta += 1
            self.participaron = set()
            pendientes = list(presentes)
            if len(pendientes) > 1 and self.ultimo in pendientes:
                pendientes.remove(self.ultimo)     # nadie repite seguido entre vueltas
        elegido = self.rng.choice(sorted(pendientes))
        self.participaron.add(elegido)
        self.ultimo = elegido
        return elegido

    def rotacion(self) -> dict:
        """Copia del estado de la rotación, para deshacer un turno al corregir un veredicto."""
        return {'vuelta': self.vuelta, 'participaron': set(self.participaron),
                'ultimo': self.ultimo, 'rng': self.rng.getstate()}

    def restaurar(self, r: dict):
        self.vuelta = r['vuelta']
        self.participaron = {i for i in r['participaron'] if i in self._lista}
        self.ultimo = r['ultimo']
        self.rng.setstate(r['rng'])
    # [/lp]

    # ------------------------------------------------------------ consola

    def snapshot(self, actual: Optional[int] = None) -> list:
        """Para /veoveo/state (en memoria, nunca al registro): la lista completa."""
        return [{'id': p.id, 'nombre': p.nombre, 'pronunciacion': p.pronunciacion,
                 'sin_registro': p.sin_registro, 'ausente': p.ausente,
                 'participo': p.id in self.participaron, 'actual': p.id == actual}
                for p in self._lista.values()]


def leer_precarga(path) -> list:
    """Lista para precargar en la consola desde un archivo local ignorado por git
    (`config/participantes.local.yaml`). [] si no existe. Lanza ParticipantesError si
    está mal formada."""
    import yaml
    from pathlib import Path
    p = Path(path)
    if not p.is_file():
        return []
    try:
        with open(p, encoding='utf-8') as f:
            d = yaml.safe_load(f) or {}
    except yaml.YAMLError:
        # Sin el detalle del parser: citaría líneas del archivo, con nombres.
        raise ParticipantesError(f'{p.name} no es un YAML válido') from None
    datos = d.get('participantes') if isinstance(d, dict) else None
    if not datos:
        return []
    filas = validar_lista(datos)
    return [{'nombre': n, 'pronunciacion': pr, 'sin_registro': sr} for n, pr, sr in filas]
