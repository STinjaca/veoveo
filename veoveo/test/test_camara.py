"""Cámara en la consola del operador: mensajes, cajas, vista en vivo con apagado
automático, límite de frecuencia y permisos fuera de ronda (core/camara.py)."""

import base64
from pathlib import Path

import pytest
import yaml

from veoveo.core import camara as C
from veoveo.core.vision import Detection

CAL = {
    'zonas': {'izquierda': {'yaw': 0.6, 'pitch': 0.1},
              'centro': {'yaw': 0.0, 'pitch': 0.1},
              'derecha': {'yaw': -0.6, 'pitch': 0.1}},
    'clase': {'yaw': 0.0, 'pitch': -0.15},
}
SESSION = Path(__file__).resolve().parents[1] / 'config' / 'session.yaml'


class Reloj:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


# ------------------------------------------------------------------ configuración

def test_config_por_defecto_sin_seccion():
    cfg = C.ConfigCamara.from_session({})
    assert cfg.habilitada and cfg.vista_fps == 2.0 and cfg.vista_px == 320


def test_config_del_repo_tiene_la_camara_documentada():
    session = yaml.safe_load(SESSION.read_text(encoding='utf-8'))
    cfg = C.ConfigCamara.from_session(session)
    assert 'camara' in session['consola']
    assert 30 <= cfg.vista_renovar_s <= 60
    assert 320 <= cfg.miniatura_px <= 480


def test_config_apagada():
    assert not C.ConfigCamara.from_session({'consola': {'camara': False}}).habilitada


@pytest.mark.parametrize('campos', [{'vista_fps': 0}, {'vista_fps': 30}, {'calidad_jpeg': 0},
                                    {'vista_px': 8}, {'vista_renovar_s': 0}])
def test_config_invalida(campos):
    with pytest.raises(ValueError):
        C.ConfigCamara.from_session({'consola': campos})


# ------------------------------------------------------------------ mensajes y cajas

@pytest.mark.parametrize('ancho,alto,lado,esperado', [
    (640, 480, 480, (480, 360)),
    (480, 640, 320, (240, 320)),
    (200, 100, 480, (200, 100)),     # nunca agranda
])
def test_dimensiones_miniatura(ancho, alto, lado, esperado):
    assert C.dimensiones_miniatura(ancho, alto, lado) == esperado


@pytest.mark.parametrize('box,esperado', [
    ([100, 200, 300, 400], [100, 200, 300, 400]),
    ([-5, 10.4, 1200, 990.6], [0, 10, 1000, 991]),   # recorta al rango
    ([300, 200, 100, 400], None),                     # ymin >= ymax
    ([100, 400, 300, 400], None),                     # ancho cero
    ([1, 2, 3], None),
    (None, None),
    (['a', 2, 3, 4], None),
    ([True, 2, 3, 4], None),
])
def test_caja_valida(box, esperado):
    assert C.caja_valida(box) == esperado


def test_mensaje_barrido_solo_visibles_con_cajas():
    dets = [Detection('taza', True, [100, 200, 300, 400]),
            Detection('gorra', False, None),
            Detection('dado', True, None),
            {'id': 'olla', 'visible': True, 'box_2d': [10, 20, 30, 40]}]
    m = C.mensaje_barrido('izquierda', b'\xff\xd8jpeg', 480, 360, dets, 'T')
    assert m['zona'] == 'izquierda' and m['ts'] == 'T' and m['error'] is None
    assert base64.b64decode(m['jpeg_b64']) == b'\xff\xd8jpeg'
    assert (m['ancho'], m['alto']) == (480, 360)
    assert m['detecciones'] == [{'id': 'taza', 'box_2d': [100, 200, 300, 400]},
                                {'id': 'dado', 'box_2d': None},
                                {'id': 'olla', 'box_2d': [10, 20, 30, 40]}]


def test_mensaje_barrido_sin_frame():
    m = C.mensaje_barrido('centro', None, 640, 480, [Detection('taza', True, [1, 2, 3, 4])], 'T')
    assert m['jpeg_b64'] is None and m['ancho'] is None and m['alto'] is None
    assert m['detecciones'][0]['id'] == 'taza'


def test_mensaje_barrido_con_error():
    m = C.mensaje_barrido('centro', b'x', 320, 240, [], 'T', error='ConnectionError: caída')
    assert m['error'] == 'ConnectionError: caída' and m['detecciones'] == []


def test_mensaje_vista():
    m = C.mensaje_vista(b'x', 320, 240, 12.345, 'T')
    assert m['activa'] and m['restante_s'] == 12.3 and m['motivo'] is None
    assert C.mensaje_vista(None, 320, 240, 5, 'T')['motivo'] == 'sin_frame'
    assert C.mensaje_vista_apagada('sin_renovar', 'T') == {
        'activa': False, 'jpeg_b64': None, 'motivo': 'sin_renovar', 'ts': 'T'}


# ------------------------------------------------------------------ vista en vivo

def vista(reloj, fps=2.0, renovar=45.0, maximo=300.0):
    return C.VistaEnVivo(fps, renovar, maximo, reloj)


def test_vista_apagada_no_publica():
    r = Reloj()
    v = vista(r)
    assert not v.activa and v.tick() is None


def test_vista_respeta_la_frecuencia():
    r = Reloj()
    v = vista(r, fps=2.0)
    v.encender()
    cuadros = 0
    for _ in range(100):            # 10 s en pasos de 0,1 s
        res = v.tick()
        if res and res[0] == 'frame':
            cuadros += 1
        r.t += 0.1
    assert cuadros == 20


def test_vista_se_apaga_sin_renovar():
    r = Reloj()
    v = vista(r, renovar=45.0)
    v.encender()
    r.t += 44.9
    assert v.tick()[0] == 'frame'
    r.t += 0.2
    assert v.tick() == ('apagar', 'sin_renovar')
    assert not v.activa
    assert v.tick() is None          # el aviso de apagado sale una sola vez


def test_vista_renovada_sigue_hasta_el_maximo():
    r = Reloj()
    v = vista(r, renovar=45.0, maximo=120.0)
    v.encender()
    for _ in range(11):              # renueva cada 10 s
        r.t += 10
        v.encender()
        assert v.tick()[0] == 'frame'
    assert v.restante_s() == pytest.approx(10.0)
    r.t += 10
    v.encender()
    assert v.tick() == ('apagar', 'maximo')


def test_vista_apagada_por_la_consola_avisa():
    r = Reloj()
    v = vista(r)
    v.encender()
    v.tick()
    v.apagar()
    assert v.tick() == ('apagar', 'apagada')
    v.apagar()                        # ya estaba apagada: no avisa otra vez
    assert v.tick() is None


def test_vista_reencendida_reinicia_el_maximo():
    r = Reloj()
    v = vista(r, maximo=60.0)
    v.encender()
    r.t += 50
    v.apagar()
    v.tick()
    v.encender()
    r.t += 30
    v.encender()
    assert v.tick()[0] == 'frame'


# ------------------------------------------------------------------ límite de frecuencia

def test_limite_frecuencia():
    r = Reloj()
    lim = C.LimiteFrecuencia(10.0, r)
    assert lim.intentar()
    r.t += 4
    assert not lim.intentar()
    assert lim.espera_s() == pytest.approx(6.0)
    r.t += 6
    assert lim.intentar()


# ------------------------------------------------------------------ permisos

@pytest.mark.parametrize('estado,pausado,ok', [
    ('inicio', False, True),
    ('fin_sesion', False, True),
    ('pista', True, True),
    ('espera_intento', True, True),
    ('retiro', True, True),
    ('pista', False, False),
    ('espera_intento', False, False),
    ('retiro', False, False),
    ('coro', False, False),
    ('barrido', False, False),
    ('barrido', True, False),
    ('eleccion', True, False),
])
def test_permiso_mirar(estado, pausado, ok):
    permitido, motivo = C.permiso(C.CMD_MIRAR, estado, pausado)
    assert permitido is ok
    assert (motivo is None) is ok


@pytest.mark.parametrize('estado,pausado,ok', [
    ('inicio', False, True),
    ('fin_sesion', False, True),
    ('retiro', True, True),
    ('retiro', False, False),
    ('pista', True, False),            # RNF2: sin visión con una pista en juego
    ('espera_intento', True, False),
    ('juicio', True, False),
    ('barrido', True, False),
])
def test_permiso_probar(estado, pausado, ok):
    assert C.permiso(C.CMD_PROBAR, estado, pausado)[0] is ok


# ------------------------------------------------------------------ control en el game_manager

def control(r=None, **cfg):
    return C.ControlCamara(C.ConfigCamara(**cfg), CAL, r or Reloj())


def test_mirar_arma_plan_solo_de_cabeza():
    cc = control()
    d = cc.pedir(C.CMD_MIRAR, 'izquierda', 'inicio', False, quien='operador')
    assert d.ok and d.pose == CAL['zonas']['izquierda']
    plan = C.plan_camara(d.pedido, d.pose)
    assert [a['type'] for a in plan['actions']] == ['look_at']
    assert plan['meta']['plan_id'] == d.pedido.plan_id
    assert cc.plan_terminado('otro') is None
    assert cc.plan_terminado(d.pedido.plan_id) is d.pedido
    assert cc.pendiente is None


def test_mirar_clase():
    d = control().pedir(C.CMD_MIRAR, 'clase', 'fin_sesion', False)
    assert d.ok and d.pose == CAL['clase']


def test_rechazos_con_motivo():
    cc = control()
    assert 'Solo fuera de una ronda' in cc.pedir(C.CMD_MIRAR, 'centro', 'pista', False).motivo
    assert 'Zona inválida' in cc.pedir(C.CMD_MIRAR, 'arriba', 'inicio', False).motivo
    assert 'Zona inválida' in cc.pedir(C.CMD_PROBAR, 'clase', 'inicio', False).motivo
    assert 'desconocido' in cc.pedir('bailar', 'centro', 'inicio', False).motivo
    assert cc.pendiente is None


def test_apagada_por_config():
    d = control(habilitada=False).pedir(C.CMD_MIRAR, 'centro', 'inicio', False)
    assert not d.ok and 'consola.camara' in d.motivo


def test_zona_sin_pose():
    cc = C.ControlCamara(C.ConfigCamara(), {'zonas': {}}, Reloj())
    assert 'no tiene pose' in cc.pedir(C.CMD_MIRAR, 'derecha', 'inicio', False).motivo


def test_uno_a_la_vez_y_vencimiento():
    r = Reloj()
    cc = control(r, plan_timeout_s=15.0)
    assert cc.pedir(C.CMD_MIRAR, 'centro', 'inicio', False).ok
    assert 'en curso' in cc.pedir(C.CMD_MIRAR, 'derecha', 'inicio', False).motivo
    r.t += 14
    assert cc.vencido() is None
    r.t += 2
    assert cc.vencido().zona == 'centro'
    assert cc.pedir(C.CMD_MIRAR, 'derecha', 'inicio', False).ok


def test_prueba_sigue_hasta_el_detect_y_limita_frecuencia():
    r = Reloj()
    cc = control(r, prueba_intervalo_s=10.0)
    d = cc.pedir(C.CMD_PROBAR, 'derecha', 'inicio', False)
    assert d.ok
    assert [a['type'] for a in C.plan_camara(d.pedido, d.pose)['actions']] == ['breathing', 'look_at']
    assert cc.plan_terminado(d.pedido.plan_id) is d.pedido
    assert cc.pendiente is d.pedido            # espera la respuesta del Detect
    assert cc.deteccion_terminada() is d.pedido
    r.t += 3
    rechazo = cc.pedir(C.CMD_PROBAR, 'centro', 'inicio', False)
    assert not rechazo.ok and 'Espera 7 s' in rechazo.motivo and 'Gemini' in rechazo.motivo
    assert cc.pedir(C.CMD_MIRAR, 'centro', 'inicio', False).ok   # mirar no gasta cuota
    cc.plan_terminado(f'camara-{cc._seq}')
    r.t += 7
    assert cc.pedir(C.CMD_PROBAR, 'centro', 'inicio', False).ok


def test_rechazo_por_estado_no_gasta_la_cuota():
    cc = control()
    assert not cc.pedir(C.CMD_PROBAR, 'centro', 'pista', True).ok
    assert cc.pedir(C.CMD_PROBAR, 'centro', 'inicio', False).ok


def test_mover_en_pausa_vuelve_a_la_clase_al_reanudar():
    cc = control()
    assert cc.al_reanudar() is None
    d = cc.pedir(C.CMD_MIRAR, 'derecha', 'espera_intento', True)
    cc.plan_terminado(d.pedido.plan_id)
    assert cc.al_reanudar() == CAL['clase']
    assert cc.al_reanudar() is None
    plan = C.plan_volver('camara-volver', CAL['clase'])
    assert [a['type'] for a in plan['actions']] == ['look_at']


def test_mover_antes_de_iniciar_no_pide_volver():
    cc = control()
    d = cc.pedir(C.CMD_MIRAR, 'derecha', 'inicio', False)
    cc.plan_terminado(d.pedido.plan_id)
    assert cc.al_reanudar() is None


def test_respuesta():
    assert C.respuesta('mirar_zona', 'centro', False, 'no', 'T', ms=3) == {
        'cmd': 'mirar_zona', 'zona': 'centro', 'ok': False, 'motivo': 'no', 'ts': 'T', 'ms': 3}


def test_la_prueba_espera_a_que_la_cabeza_llegue_antes_de_la_foto():
    """En Orion la cabeza llega ~1,8 s después de la orden: sin la espera, la foto de
    'probar detección' salía de la zona anterior."""
    cc = control()
    d = cc.pedir(C.CMD_PROBAR, 'derecha', 'inicio', False)
    acciones = C.plan_camara(d.pedido, d.pose, asentar_s=1.5)['actions']
    assert [a['type'] for a in acciones] == ['breathing', 'look_at', 'wait']
    assert acciones[-1]['s'] == 1.5


def test_mirar_zona_no_espera():
    cc = control()
    d = cc.pedir(C.CMD_MIRAR, 'izquierda', 'inicio', False)
    assert [a['type'] for a in C.plan_camara(d.pedido, d.pose, asentar_s=1.5)['actions']] == ['look_at']
