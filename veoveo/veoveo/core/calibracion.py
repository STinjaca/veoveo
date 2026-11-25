"""calibration.yaml: cargador, validación y la sesión de calibración del laboratorio.

Sin ROS. El game_manager carga la calibración con `cargar_calibracion`, y el
script `calibrar` (veoveo/nodes/calibrar.py) valida con la misma función el
archivo que escribe.

Formato (diseño § calibration.yaml):

    calibrado: true
    zonas:  {<zona>: {yaw, pitch}}          # poses del barrido, radianes
    clase:  {yaw, pitch}                    # hacia dónde mira para hablarle a la clase
    objetos:
      <id>: {zona, mirar: {yaw, pitch}, punto: {x, y, z}}   # punto en metros, marco TORSO

La calibración está completa cuando tiene la pose de cada zona, la de la clase y,
para cada objeto del catálogo, su zona, su pose y su punto. `calibrado: true`
solo vale con la calibración completa y sin valores fuera de rango.
"""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, List, Optional, Tuple

import yaml

from veoveo.core.fsm import ZONAS

# Límites articulares de la cabeza del NAO V6 (radianes, documentación de Aldebaran).
HEAD_YAW = (-2.0857, 2.0857)
HEAD_PITCH = (-0.6720, 0.5149)
# Un punto del montaje más lejos que esto (metros, por coordenada) es un error de digitación.
PUNTO_MAX_M = 5.0

ENCABEZADO = '# Generado por calibrar (veoveo).'


ARCHIVO_EJEMPLO = 'calibration.yaml'        # en el repo: poses de ejemplo, calibrado: false
ARCHIVO_LOCAL = 'calibration.local.yaml'    # la del salón: ignorada por git
VAR_ENTORNO = 'VEOVEO_CALIBRATION'


# [lp:resolver-calibracion]
def resolver_calibracion(config_dir, explicita='', env=None) -> Tuple[Path, Optional[str]]:
    """Ruta de la calibración a cargar y, si cae al ejemplo del repo, la alerta.

    Orden: la ruta explícita (parámetro `calibration_file` del game_manager), la
    variable `VEOVEO_CALIBRATION`, `calibration.local.yaml` junto a la configuración
    (la que escribe `make calibrar`, ignorada por git) y, si no hay ninguna, el
    `calibration.yaml` de ejemplo del repo. La calibración real del salón nunca va
    al repo: es público.
    """
    env = os.environ if env is None else env
    config_dir = Path(config_dir)
    for ruta in (explicita, env.get(VAR_ENTORNO)):
        if ruta and str(ruta).strip():
            return Path(str(ruta).strip()), None
    local = config_dir / ARCHIVO_LOCAL
    if local.is_file():
        return local, None
    return config_dir / ARCHIVO_EJEMPLO, (
        f'No hay calibración del salón ({ARCHIVO_LOCAL} ni {VAR_ENTORNO}): se usa el '
        f'{ARCHIVO_EJEMPLO} de ejemplo del repo. Calibra con make calibrar.')
# [/lp]


# [lp:objetos-hoy]
def objetos_de_sesion(session: dict, catalog) -> Tuple[Optional[List[str]], List[str]]:
    """Los objetos que están hoy en el salón: `objetos` de session.yaml, en el orden
    del catálogo. Lista vacía o sin la clave = todo el catálogo (None). Devuelve
    `(ids, errores)`; un id que no está en el catálogo es un error, no se ignora."""
    pedidos = (session or {}).get('objetos') or []
    if not pedidos:
        return None, []
    errores = [f'objetos: {i!r} no está en catalog.yaml' for i in pedidos if i not in catalog.ids]
    elegidos = set(pedidos)
    return [i for i in catalog.ids if i in elegidos], errores
# [/lp]


# --------------------------------------------------------------------------
# [lp:cargar-calibracion]
def cargar_calibracion(path, catalog=None, objetos=None) -> Tuple[dict, List[str]]:
    """Lee calibration.yaml y devuelve `(calibracion, alertas)`.

    Nunca falla por el contenido: el juego sigue sin `look_at` ni `point_at` en lo
    que falte (diseño: RNF3). Las alertas van al operador al iniciar la sesión.
    Con `catalog`, revisa además que estén sus objetos: los de `objetos` (los de hoy,
    de session.yaml) o, si es None, todos.
    """
    path = Path(path)
    if not path.is_file():
        return {}, [f'Falta {path.name}: los planes no llevarán look_at ni point_at.']
    with open(path, encoding='utf-8') as f:
        cal = yaml.safe_load(f) or {}
    if not isinstance(cal, dict):
        return {}, [f'{path.name} no es un mapa YAML: se ignora.']
    alertas = []
    errores = errores_de_valores(cal)
    if errores:
        alertas.append(f'{path.name} tiene valores inválidos: ' + '; '.join(errores))
    if not cal.get('calibrado', False) and es_generado(path):
        # Escrito por calibrar: lo que cuenta es si están los objetos de hoy, aunque
        # el archivo diga calibrado: false porque se calibró con otra lista.
        falta = faltantes(cal, catalog, objetos)
        if falta:
            alertas.append(f'{path.name} está a medias (calibrado: false); le falta: '
                           + ', '.join(falta))
    elif not cal.get('calibrado', False):
        alertas.append(
            f'{path.name} no está calibrado (calibrado: false): poses y puntos de ejemplo.')
    else:
        falta = faltantes(cal, catalog, objetos)
        if falta:
            alertas.append(f'{path.name} dice calibrado: true pero le falta: '
                           + ', '.join(falta))
    return cal, alertas
# [/lp]


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _error_pose(nombre: str, pose) -> Optional[str]:
    if not isinstance(pose, dict) or not _num(pose.get('yaw')) or not _num(pose.get('pitch')):
        return f'{nombre}: la pose debe ser {{yaw, pitch}} numéricos'
    if not HEAD_YAW[0] <= pose['yaw'] <= HEAD_YAW[1]:
        return f'{nombre}: yaw={pose["yaw"]} fuera de {HEAD_YAW}'
    if not HEAD_PITCH[0] <= pose['pitch'] <= HEAD_PITCH[1]:
        return f'{nombre}: pitch={pose["pitch"]} fuera de {HEAD_PITCH}'
    return None


def _error_punto(nombre: str, punto) -> Optional[str]:
    if not isinstance(punto, dict) or not all(_num(punto.get(k)) for k in 'xyz'):
        return f'{nombre}: el punto debe ser {{x, y, z}} numéricos (metros)'
    if any(abs(punto[k]) > PUNTO_MAX_M for k in 'xyz'):
        return f'{nombre}: el punto {punto} está a más de {PUNTO_MAX_M} m'
    return None


def errores_de_valores(cal: dict) -> List[str]:
    """Valores presentes pero mal formados o fuera de rango. Lo que falta no es error aquí."""
    errores = []
    zonas = cal.get('zonas') or {}
    if not isinstance(zonas, dict):
        return ['zonas debe ser un mapa {zona: {yaw, pitch}}']
    for z, pose in zonas.items():
        errores.append(_error_pose(f'zona {z}', pose) if z in ZONAS
                       else f'zona {z}: no es una de las del barrido {ZONAS}')
    if 'clase' in cal:
        errores.append(_error_pose('clase', cal['clase']))
    objetos = cal.get('objetos') or {}
    if not isinstance(objetos, dict):
        return [e for e in errores if e] + ['objetos debe ser un mapa {id: {...}}']
    for obj_id, c in objetos.items():
        if not isinstance(c, dict):
            errores.append(f'objeto {obj_id}: debe ser un mapa')
            continue
        if 'zona' in c and c['zona'] not in ZONAS:
            errores.append(f'objeto {obj_id}: la zona {c["zona"]!r} no es una de {ZONAS}')
        if 'mirar' in c:
            errores.append(_error_pose(f'objeto {obj_id}', c['mirar']))
        if 'punto' in c:
            errores.append(_error_punto(f'objeto {obj_id}', c['punto']))
    return [e for e in errores if e]


def faltantes(cal: dict, catalog=None, objetos=None) -> List[str]:
    """Lo que le falta a la calibración para estar completa, en palabras del operador.
    `objetos`: solo esos ids (los de hoy); None = todos los del catálogo."""
    falta = []
    zonas = cal.get('zonas') or {}
    falta += [f'zona {z}' for z in ZONAS if not zonas.get(z)]
    if not cal.get('clase'):
        falta.append('clase')
    calibrados = cal.get('objetos') or {}
    if objetos is not None:
        ids = list(objetos)
    else:
        ids = list(catalog.ids) if catalog is not None else list(cal.get('objetos') or {})
    for obj_id in ids:
        c = calibrados.get(obj_id) or {}
        partes = [k for k in ('zona', 'mirar', 'punto') if not c.get(k)]
        if partes:
            falta.append(f'{obj_id} ({", ".join(partes)})')
    return falta


def completa(cal: dict, catalog=None, objetos=None) -> bool:
    return not faltantes(cal, catalog, objetos) and not errores_de_valores(cal)


# --------------------------------------------------------------------------
def _pose_txt(p: dict) -> str:
    return f'{{yaw: {p["yaw"]:.3f}, pitch: {p["pitch"]:.3f}}}'


def a_yaml(cal: dict, nota: str = '') -> str:
    """calibration.yaml legible: una línea por zona y por objeto, como el ejemplo.
    `calibrado` se recalcula aquí, nunca se copia."""
    lineas = [ENCABEZADO + ' No editar a mano: repetir el paso con `make calibrar`.']
    if nota:
        lineas.append(f'# {nota}')
    lineas += ['# Ángulos en radianes leídos de /nao/joint_states; puntos en metros, marco TORSO',
               '# (x adelante, y a la izquierda del robot, z arriba), medidos con cinta.',
               f'calibrado: {"true" if cal.get("calibrado") else "false"}', '', 'zonas:']
    for z, pose in (cal.get('zonas') or {}).items():
        lineas.append(f'  {z}: {_pose_txt(pose)}')
    if cal.get('clase'):
        lineas.append(f'clase: {_pose_txt(cal["clase"])}')
    lineas += ['', 'objetos:']
    objetos = cal.get('objetos') or {}
    if not objetos:
        lineas[-1] = 'objetos: {}'
    for obj_id, c in objetos.items():
        partes = []
        if c.get('zona'):
            partes.append(f'zona: {c["zona"]}')
        if c.get('mirar'):
            partes.append(f'mirar: {_pose_txt(c["mirar"])}')
        if c.get('punto'):
            p = c['punto']
            partes.append(f'punto: {{x: {p["x"]:.3f}, y: {p["y"]:.3f}, z: {p["z"]:.3f}}}')
        lineas.append(f'  {obj_id}: {{{", ".join(partes)}}}')
    if not (cal.get('zonas') or {}):
        lineas[lineas.index('zonas:')] = 'zonas: {}'
    return '\n'.join(lineas) + '\n'


def es_generado(path) -> bool:
    """True si el archivo lo escribió este script (y se puede continuar)."""
    path = Path(path)
    if not path.is_file():
        return False
    with open(path, encoding='utf-8') as f:
        return f.readline().startswith(ENCABEZADO)


def leer_punto(texto: str) -> dict:
    """'1.2 0.9 -0.1' (o con comas) -> {x, y, z}. ValueError con un mensaje claro."""
    partes = texto.replace(',', ' ').split()
    if len(partes) != 3:
        raise ValueError('escribe tres números: x y z (metros)')
    try:
        x, y, z = (float(p) for p in partes)
    except ValueError:
        raise ValueError('x, y y z deben ser números (punto decimal)') from None
    punto = {'x': x, 'y': y, 'z': z}
    err = _error_punto('punto', punto)
    if err:
        raise ValueError(err)
    return punto


# --------------------------------------------------------------------------
@dataclass(frozen=True)
class Paso:
    tipo: str                 # zona | clase | objeto
    id: str                   # nombre de la zona, 'clase' o id del objeto
    zona: Optional[str] = None


def plan_de_pasos(zonas: Iterable[str], catalog, zona_de: dict, objetos=None) -> List[Paso]:
    """Por cada zona: su pose y luego la de cada objeto que está en ella (en el
    orden del catálogo). Después, los objetos sin zona conocida y, al final, la
    pose para hablarle a la clase. `objetos`: solo esos ids (los de hoy)."""
    zonas = list(zonas)
    ids = [i for i in catalog.ids if objetos is None or i in set(objetos)]
    pasos = []
    for z in zonas:
        pasos.append(Paso('zona', z))
        pasos += [Paso('objeto', i, z) for i in ids if zona_de.get(i) == z]
    pasos += [Paso('objeto', i) for i in ids if zona_de.get(i) not in zonas]
    pasos.append(Paso('clase', 'clase'))
    return pasos


def paso_hecho(cal: dict, paso: Paso) -> bool:
    if paso.tipo == 'zona':
        return bool((cal.get('zonas') or {}).get(paso.id))
    if paso.tipo == 'clase':
        return bool(cal.get('clase'))
    c = (cal.get('objetos') or {}).get(paso.id) or {}
    return all(c.get(k) for k in ('zona', 'mirar', 'punto'))


AYUDA = ('Enter = guardar la pose · a/d = girar izquierda/derecha · w/s = subir/bajar · '
         'o = omitir · q = salir (guarda lo hecho)')


class Salir(Exception):
    """El operador pidió salir (q o fin de la entrada)."""


@dataclass
class SesionCalibracion:
    """La conversación con el operador, sin ROS: todo entra por funciones.

    - `entrada(prompt) -> str`: una línea del operador (EOFError = salir).
    - `leer_cabeza() -> (yaw, pitch) | None`: la pose actual, fresca, de /nao/joint_states.
    - `mover(yaw, pitch)`: mueve la cabeza (joint_trajectory); None = sin empujones.
    - `guardar(cal)`: escribe el archivo; se llama después de cada paso.
    """
    catalog: object
    zonas: List[str]
    zona_de: dict
    entrada: Callable[[str], str]
    leer_cabeza: Callable[[], Optional[Tuple[float, float]]]
    guardar: Callable[[dict], None]
    mover: Optional[Callable[[float, float], None]] = None
    imprimir: Callable[[str], None] = print
    paso_rad: float = 0.05
    cal: dict = field(default_factory=dict)
    objetos: Optional[List[str]] = None     # los de hoy (session.yaml); None = todos

    def __post_init__(self):
        self.cal.setdefault('zonas', {})
        self.cal.setdefault('objetos', {})
        self.cal['calibrado'] = False

    def _leer(self, prompt: str) -> str:
        try:
            linea = self.entrada(prompt)
        except EOFError:
            raise Salir() from None
        if linea.strip().lower() == 'q':
            raise Salir()
        return linea.strip()

    def _pose(self, que: str) -> Optional[dict]:
        """Pide centrar `que` y devuelve la pose al pulsar Enter, o None si se omite."""
        self.imprimir(f'\n→ Centra {que} en la cámara. {AYUDA}')
        while True:
            actual = self.leer_cabeza()
            if actual is not None:
                self.imprimir(f'   ahora: yaw={actual[0]:+.3f} pitch={actual[1]:+.3f}')
            cmd = self._leer('   [Enter/a/d/w/s/o/q] > ').lower()
            if cmd == '':
                pose = self.leer_cabeza()
                if pose is None:
                    self.imprimir('   ✗ No llega /nao/joint_states: revisa el bringup e intenta otra vez.')
                    continue
                return {'yaw': round(pose[0], 3), 'pitch': round(pose[1], 3)}
            if cmd == 'o':
                return None
            delta = {'a': (1, 0), 'd': (-1, 0), 'w': (0, -1), 's': (0, 1)}.get(cmd)
            if delta is None:
                self.imprimir(f'   ? {AYUDA}')
            elif self.mover is None or actual is None:
                self.imprimir('   ✗ No puedo mover la cabeza ahora: muévela a mano.')
            else:
                yaw = min(max(actual[0] + delta[0] * self.paso_rad, HEAD_YAW[0]), HEAD_YAW[1])
                pitch = min(max(actual[1] + delta[1] * self.paso_rad, HEAD_PITCH[0]), HEAD_PITCH[1])
                self.mover(yaw, pitch)

    def _punto(self, obj_id: str) -> Optional[dict]:
        self.imprimir(f'   Punto de {obj_id} medido con cinta (metros, marco del torso: '
                      'x adelante, y a la izquierda, z arriba).')
        while True:
            texto = self._leer('   x y z (o = omitir) > ')
            if texto.lower() == 'o':
                return None
            try:
                return leer_punto(texto)
            except ValueError as e:
                self.imprimir(f'   ✗ {e}')

    def _zona_para(self, obj_id: str) -> Optional[str]:
        while True:
            z = self._leer(f'   ¿En qué zona está {obj_id}? ({"/".join(self.zonas)}) > ')
            if z in self.zonas:
                return z
            if z.lower() == 'o':
                return None
            self.imprimir('   ✗ Zona desconocida.')

    def hacer(self, paso: Paso):
        if paso.tipo == 'zona':
            pose = self._pose(f'la zona {paso.id} (pose del barrido)')
            if pose:
                self.cal['zonas'][paso.id] = pose
        elif paso.tipo == 'clase':
            pose = self._pose('la clase (hacia dónde mira el robot para hablarle)')
            if pose:
                self.cal['clase'] = pose
        else:
            obj = self.cal['objetos'].setdefault(paso.id, {})
            zona = paso.zona or obj.get('zona') or self._zona_para(paso.id)
            if not zona:
                return
            obj['zona'] = zona
            pose = self._pose(f'el objeto {paso.id} (zona {zona})')
            if pose:
                obj['mirar'] = pose
            punto = self._punto(paso.id)
            if punto:
                obj['punto'] = punto
        self._guardar()

    def _guardar(self):
        self.cal['calibrado'] = completa(self.cal, self.catalog, self.objetos)
        self.guardar(self.cal)

    def correr(self, solo: Optional[Iterable[str]] = None, continuar: bool = False) -> dict:
        """Recorre los pasos. `solo`: ids de zona, 'clase' u objeto a repetir.
        `continuar`: salta los pasos que ya están hechos."""
        pasos = plan_de_pasos(self.zonas, self.catalog, self.zona_de, self.objetos)
        if solo is not None:
            solo = set(solo)
            desconocidos = solo - {p.id for p in pasos}
            if desconocidos:
                raise ValueError(f'pasos desconocidos: {sorted(desconocidos)}')
            pasos = [p for p in pasos if p.id in solo]
        elif continuar:
            pasos = [p for p in pasos if not paso_hecho(self.cal, p)]
        try:
            for i, paso in enumerate(pasos, 1):
                self.imprimir(f'\n[{i}/{len(pasos)}] {paso.tipo} {paso.id}')
                self.hacer(paso)
        except Salir:
            self.imprimir('\nSalida pedida: se guarda lo hecho.')
            self._guardar()
        return self.cal
