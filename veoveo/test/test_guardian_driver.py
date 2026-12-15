"""Guardián del driver de NAOqi (core/guardian_driver.py), sin ROS ni procesos reales."""

from pathlib import Path

import pytest
import yaml

from veoveo.core.guardian_driver import (PATRON_DRIVER, ConfigGuardian, Guardian,
                                         buscar_procesos, es_el_ejecutable)

CONFIG = Path(__file__).resolve().parents[1] / 'config'


class Reloj:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def guardian(**kw):
    reloj = Reloj()
    cfg = ConfigGuardian(**{'sin_datos_s': 8.0, 'gracia_s': 60.0, **kw})
    return Guardian(cfg, reloj), reloj


def test_no_juzga_durante_la_gracia_del_arranque():
    g, r = guardian()
    g.naoqi(True)
    r.t += 59                     # el driver tarda ~35 s en publicar: sin joint_states aún
    assert g.revisar() is None
    r.t += 2
    assert 'joint_states sin llegar hace 61 s' in g.revisar()


def test_con_joint_states_frescos_no_relanza():
    g, r = guardian(gracia_s=0)
    g.naoqi(True)
    for _ in range(20):
        r.t += 2
        g.joint_states()
        assert g.revisar() is None
    assert g.relanzamientos == 0


def test_driver_mudo_con_naoqi_respondiendo_relanza_una_vez_y_da_gracia():
    g, r = guardian(gracia_s=60)
    g.naoqi(True)
    r.t += 61
    g.joint_states()
    r.t += 9                      # corte: el driver deja de publicar
    assert g.revisar() is not None and g.relanzamientos == 1
    r.t += 30                     # el driver nuevo aún no publica: no lo vuelve a matar
    assert g.revisar() is None
    r.t += 31                     # pasó la gracia y sigue mudo: otro intento
    assert g.revisar() is not None and g.relanzamientos == 2


def test_sin_naoqi_espera_a_que_vuelva_la_red():
    g, r = guardian(gracia_s=0)
    g.naoqi(False)                # corte en curso: un driver nuevo tampoco conectaría
    r.t += 120
    assert g.revisar() is None
    g.naoqi(True)                 # volvió la red; el driver sigue mudo
    assert g.revisar() is not None


def test_inactivo_nunca_relanza():
    g, r = guardian(activo=False, gracia_s=0)
    g.naoqi(True)
    r.t += 500
    assert g.revisar() is None


def test_config_del_renderer_yaml_y_validacion():
    datos = yaml.safe_load((CONFIG / 'renderer.yaml').read_text(encoding='utf-8'))
    c = ConfigGuardian.desde_dict(datos['guardian'])
    assert c.activo and c.sin_datos_s == 8 and c.gracia_s == 60 and c.patron == PATRON_DRIVER
    assert ConfigGuardian.desde_dict(None) == ConfigGuardian()
    for malo in ({'periodo_s': 0}, {'sin_datos_s': -1}, {'gracia_s': -1}, {'patron': ' '},
                 {'parar_s': 0}, {'sonda_timeout_s': 0}):
        with pytest.raises(ValueError):
            ConfigGuardian.desde_dict(malo)


def test_buscar_procesos_en_un_proc_falso(tmp_path):
    def proc(pid, *argv):
        d = tmp_path / str(pid)
        d.mkdir()
        (d / 'cmdline').write_bytes(b'\0'.join(a.encode() for a in argv) + b'\0')

    proc(51, '/ws/install/naoqi_driver/lib/naoqi_driver/naoqi_driver_node', '--ros-args',
         '-r', '__ns:=/nao')
    proc(52, '/usr/bin/python3', '/ws/lib/naoqi_speech/naoqi_speech_node', '--ip', 'x')
    proc(7, '/usr/bin/python3', '/ws/lib/veoveo/guardian_driver')
    # Medido en Orion: un shell que menciona el driver no es el driver.
    proc(465, 'bash', '-c', 'P=$(pgrep -f "lib/naoqi_driver/naoqi_driver_node"); kill -STOP $P')
    (tmp_path / 'self').mkdir()                       # entradas que no son procesos
    (tmp_path / '99').mkdir()                         # proceso que terminó: sin cmdline
    encontrados = buscar_procesos(PATRON_DRIVER, str(tmp_path))
    assert encontrados == [(51, ['/ws/install/naoqi_driver/lib/naoqi_driver/naoqi_driver_node',
                                 '--ros-args', '-r', '__ns:=/nao'])]


def test_es_el_ejecutable_o_el_script_de_un_interprete():
    assert es_el_ejecutable(['/i/lib/naoqi_driver/naoqi_driver_node', '--ros-args'],
                            PATRON_DRIVER)
    assert es_el_ejecutable(['/usr/bin/python3', '/i/lib/veoveo/fake_joint_states'],
                            'lib/veoveo/fake_joint_states')
    assert not es_el_ejecutable(['bash', '-c', 'kill lib/naoqi_driver/naoqi_driver_node'],
                                PATRON_DRIVER)
    assert not es_el_ejecutable(['/usr/bin/python3', '/opt/ros/jazzy/bin/ros2', 'run', 'veoveo',
                                 'fake_joint_states'], 'lib/veoveo/fake_joint_states')
