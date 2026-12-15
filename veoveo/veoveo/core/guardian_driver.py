"""Guardián del driver de NAOqi, sin ROS: decide cuándo relanzar `naoqi_driver`.

Medido en Orion (cortes de red de 30 s y de 2 min): tras un corte, la voz y los LEDs
vuelven solos, pero `naoqi_driver` no ("NOT going to re-register the converters"). El
proceso sigue vivo, deja de publicar `/nao/joint_states` y la cabeza no obedece a
`/nao/joint_trajectory`. Relanzar solo ese proceso lo arregla en unos 35 s, sin tocar
el resto del bringup ni el juego.

El guardián corre dentro del bringup (`launch/bringup.launch.py`, nodo
`guardian_driver`). Relanza el driver cuando `joint_states` lleva más de
`sin_datos_s` sin llegar **y** NAOqi responde: sin NAOqi, un driver nuevo tampoco
conectaría, así que espera a que la red vuelva. Después de relanzar (y al arrancar)
deja `gracia_s` para que el driver inicie antes de juzgarlo otra vez.

Configuración: `renderer.yaml › guardian`.
"""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

PATRON_DRIVER = 'lib/naoqi_driver/naoqi_driver_node'


@dataclass
class ConfigGuardian:
    activo: bool = True
    periodo_s: float = 2.0        # cada cuánto revisa
    sin_datos_s: float = 8.0      # joint_states sin llegar: el driver está mudo
    gracia_s: float = 60.0        # tras arrancar o relanzar, sin juzgar (el driver tarda ~35 s)
    parar_s: float = 5.0          # SIGINT al driver viejo; si no termina, SIGKILL
    sonda_timeout_s: float = 3.0  # get_volume sin respuesta en este plazo: NAOqi no responde
    patron: str = PATRON_DRIVER   # cómo se reconoce el proceso del driver en su línea de comando

    @classmethod
    def desde_dict(cls, d: Optional[dict]) -> 'ConfigGuardian':
        d = d or {}
        b = cls()
        cfg = cls(activo=bool(d.get('activo', b.activo)),
                  periodo_s=float(d.get('periodo_s', b.periodo_s)),
                  sin_datos_s=float(d.get('sin_datos_s', b.sin_datos_s)),
                  gracia_s=float(d.get('gracia_s', b.gracia_s)),
                  parar_s=float(d.get('parar_s', b.parar_s)),
                  sonda_timeout_s=float(d.get('sonda_timeout_s', b.sonda_timeout_s)),
                  patron=str(d.get('patron', b.patron)))
        cfg.validar()
        return cfg

    def validar(self) -> None:
        for nombre in ('periodo_s', 'sin_datos_s', 'parar_s', 'sonda_timeout_s'):
            if getattr(self, nombre) <= 0:
                raise ValueError(f'guardian.{nombre} debe ser > 0')
        if self.gracia_s < 0:
            raise ValueError('guardian.gracia_s debe ser >= 0')
        if not self.patron.strip():
            raise ValueError('guardian.patron no puede estar vacío')


# [lp:guardian-driver]
class Guardian:
    """Decide; no toca procesos. El nodo le cuenta cada `joint_states` y el resultado de
    la sonda de NAOqi, y llama a `revisar` en cada periodo."""

    def __init__(self, cfg: ConfigGuardian, clock):
        self.cfg = cfg
        self.clock = clock
        ahora = clock()
        self.ultimo_js = ahora
        self.naoqi_ok = False
        self.relanzamientos = 0
        self._gracia_hasta = ahora + cfg.gracia_s

    def joint_states(self) -> None:
        self.ultimo_js = self.clock()

    def naoqi(self, ok: bool) -> None:
        self.naoqi_ok = bool(ok)

    def revisar(self) -> Optional[str]:
        """El motivo para relanzar el driver ahora, o None."""
        ahora = self.clock()
        if not self.cfg.activo or ahora < self._gracia_hasta:
            return None
        hace = ahora - self.ultimo_js
        if hace <= self.cfg.sin_datos_s or not self.naoqi_ok:
            return None
        self._gracia_hasta = ahora + self.cfg.gracia_s
        self.relanzamientos += 1
        return f'joint_states sin llegar hace {hace:.0f} s con NAOqi respondiendo'
# [/lp]


def es_el_ejecutable(argv: list, patron: str) -> bool:
    """True si `patron` está en el ejecutable (argv[0]) o, si es un intérprete, en el script
    (argv[1]). No basta con que aparezca en cualquier argumento: medido en Orion, un
    `bash -c '... pgrep -f naoqi_driver_node ...'` lo contiene y no es el driver."""
    return any(patron in a for a in argv[:2] if not a.startswith('-'))


def buscar_procesos(patron: str, proc_dir: str = '/proc') -> list:
    """[(pid, argv)] de los procesos cuyo ejecutable contiene `patron` (Linux: lee
    /proc/<pid>/cmdline; ver `es_el_ejecutable`). Omite el proceso actual."""
    propios = {os.getpid()}
    encontrados = []
    for d in Path(proc_dir).iterdir():
        if not d.name.isdigit() or int(d.name) in propios:
            continue
        try:
            crudo = (d / 'cmdline').read_bytes()
        except OSError:
            continue
        argv = [a.decode('utf-8', 'replace') for a in crudo.split(b'\0') if a]
        if argv and es_el_ejecutable(argv, patron):
            encontrados.append((int(d.name), argv))
    return sorted(encontrados)
