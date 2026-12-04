"""Modo web del mic_client (Cambios aprobados, punto 6): la app del micrófono en un
celular. Sin Whisper ni rosbridge: transcriptor fijo y transporte falso. El servidor
HTTPS se prueba de punta a punta con un certificado autofirmado temporal."""

import json
import shutil
import ssl
import threading
import urllib.request
from pathlib import Path

import numpy as np
import pytest

from mic_client.certificado import crear, nombres
from mic_client.cliente import CONSOLA, MicClient
from mic_client.stt import TranscriptorFijo
from mic_client.turnos import ASR, MIC_EVENT
from test_mic_client import TransporteFalso


def cliente_web(textos=('la taza',)):
    t = TransporteFalso()
    c = MicClient(t, None, None, TranscriptorFijo(list(textos)), web=True)
    c.iniciar()
    return c, t


def abrir_turno(t, turn_id='r1-t1', seat=3):
    t.recibir('/veoveo/turn', {'turn_id': turn_id, 'seat': seat, 'hints': []})


def pcm(s=1.0, amp=3000):
    n = int(16000 * s)
    return (np.sin(np.arange(n) / 8) * amp).astype('<i2').tobytes()


def temas(t, topic):
    return [d for tp, d in t.salida if tp == topic]


# ------------------------------------------------------------- flujo del turno

def test_presionar_y_soltar_publican_unmute_mute_y_asr():
    c, t = cliente_web(['creo que es la taza'])
    abrir_turno(t)
    assert c.presionar('r1-t1') == {'ok': True, 'turn_id': 'r1-t1'}
    assert c.estado_web()['grabando']
    r = c.soltar('r1-t1', lambda: pcm(1.0))
    assert r == {'ok': True, 'muestras': 16000}
    t.esperar(lambda s: any(tp == ASR for tp, _ in s))
    assert [d['evento'] for d in temas(t, MIC_EVENT)] == ['unmute', 'mute']
    asr, = temas(t, ASR)
    assert (asr['turn_id'], asr['seat'], asr['text']) == ('r1-t1', 3, 'creo que es la taza')
    assert asr['t_unmute'] <= asr['t_mute'] and asr['stt_ms'] >= 0
    c.detener()


def test_el_mute_sale_antes_de_leer_el_audio():
    c, t = cliente_web()
    abrir_turno(t)
    c.presionar('r1-t1')
    visto = {}

    def leer():
        visto['eventos'] = [d['evento'] for d in temas(t, MIC_EVENT)]
        return pcm(0.5)

    c.soltar('r1-t1', leer)
    assert visto['eventos'] == ['unmute', 'mute']
    c.detener()


def test_sin_turno_o_de_otro_turno_no_graba():
    c, t = cliente_web()
    assert not c.presionar('r1-t1')['ok']
    abrir_turno(t, 'r1-t2')
    assert not c.presionar('r1-t1')['ok']
    assert temas(t, MIC_EVENT) == []
    c.detener()


def test_un_solo_intento_por_turno():
    c, t = cliente_web()
    abrir_turno(t)
    c.presionar('r1-t1')
    c.soltar('r1-t1', lambda: pcm(0.3))
    r = c.presionar('r1-t1')
    assert not r['ok'] and 'ya tiene' in r['motivo']
    c.detener()


def test_turno_cerrado_mientras_graba_no_publica_mute_ni_asr():
    c, t = cliente_web()
    abrir_turno(t)
    c.presionar('r1-t1')
    t.recibir('/veoveo/turn', {'turn_id': 'r1-t1', 'cerrar': True})
    r = c.soltar('r1-t1', lambda: pcm(0.5))
    assert not r['ok']
    assert [d['evento'] for d in temas(t, MIC_EVENT)] == ['unmute']
    assert temas(t, ASR) == []
    c.detener()


def test_audio_ilegible_publica_asr_vacio_para_no_colgar_el_turno():
    c, t = cliente_web(['no debería usarse'])
    abrir_turno(t)
    c.presionar('r1-t1')

    def roto():
        raise ValueError('cuerpo de 999999999 bytes')

    c.soltar('r1-t1', roto)
    t.esperar(lambda s: any(tp == ASR for tp, _ in s))
    assert temas(t, ASR)[0]['text'] == ''
    c.detener()


def test_el_audio_se_recorta_a_max_s():
    c, t = cliente_web()
    abrir_turno(t)
    c.presionar('r1-t1')
    assert c.soltar('r1-t1', lambda: pcm(20.0))['ok']
    c.detener()


def test_estado_para_la_pagina():
    c, t = cliente_web()
    e = c.estado_web()
    assert e == {'conectado': True, 'pausado': False, 'juego': None, 'ultima': None,
                 'turno': None, 'siguiente': None, 'grabando': False, 'pensando': False}
    abrir_turno(t, seat=5)
    assert c.estado_web()['turno'] == {'turn_id': 'r1-t1', 'seat': 5, 'usado': False}
    c.presionar('r1-t1')
    c.soltar('r1-t1', lambda: pcm(0.2))
    e = c.estado_web()
    assert e['pensando'] and not e['grabando']
    t.recibir('/veoveo/state', {'estado': 'espera_intento', 'pausado': True})
    assert c.estado_web()['pausado']
    t.recibir('/veoveo/state', {'estado': 'revelar', 'pausado': False})
    assert not c.estado_web()['pensando']          # la ronda terminó: ya no espera juicio
    c.detener()


def test_la_pagina_ve_el_estado_del_juego_y_la_ultima_frase():
    c, t = cliente_web(['es la taza', 'la pelota'])
    t.recibir('/veoveo/state', {'estado': 'coro', 'pausado': False})
    assert c.estado_web()['juego'] == 'coro'
    abrir_turno(t, seat=4)
    c.presionar('r1-t1')
    c.soltar('r1-t1', lambda: pcm(0.2))
    t.esperar(lambda s: any(tp == ASR for tp, _ in s))
    assert c.estado_web()['ultima'] == {'seat': 4, 'texto': 'es la taza'}
    # Un puesto sin registro: se sabe que habló, pero su frase no aparece en la pantalla.
    t.recibir('/veoveo/turn', {'turn_id': 'r1-t2', 'seat': 7, 'hints': [], 'sin_registro': True})
    c.presionar('r1-t2')
    c.soltar('r1-t2', lambda: pcm(0.2))
    t.esperar(lambda s: len([1 for tp, _ in s if tp == ASR]) == 2)
    assert c.estado_web()['ultima'] == {'seat': 7, 'texto': None}
    c.detener()



def test_modo_nombres_la_pagina_sabe_a_quien_pasarle_el_celular():
    """Nombres inventados. Llegan por /veoveo/state (quién sigue) y /veoveo/turn (el turno)."""
    c, t = cliente_web(['es la taza'])
    t.recibir('/veoveo/state', {'estado': 'espera_intento', 'pausado': False,
                                'turnos': 'nombres', 'seat': 2, 'nombre': 'Gumersindo'})
    assert c.estado_web()['siguiente'] == {'seat': 2, 'nombre': 'Gumersindo'}
    t.recibir('/veoveo/turn', {'turn_id': 'r1-t1', 'seat': 2, 'hints': [],
                               'nombre': 'Gumersindo'})
    assert c.estado_web()['turno'] == {'turn_id': 'r1-t1', 'seat': 2, 'usado': False,
                                       'nombre': 'Gumersindo'}
    c.presionar('r1-t1')
    c.soltar('r1-t1', lambda: pcm(0.2))
    t.esperar(lambda s: any(tp == ASR for tp, _ in s))
    assert c.estado_web()['ultima'] == {'seat': 2, 'texto': 'es la taza', 'nombre': 'Gumersindo'}
    # El asr que va al juego no lleva el nombre.
    asr, = [d for tp, d in t.salida if tp == ASR]
    assert 'nombre' not in asr
    t.recibir('/veoveo/state', {'estado': 'juicio', 'turnos': 'nombres', 'seat': 2,
                                'nombre': 'Gumersindo'})
    assert c.estado_web()['siguiente'] is None
    t.recibir('/veoveo/state', {'estado': 'espera_intento', 'seat': 3})   # modo puestos
    assert c.estado_web()['siguiente'] is None
    c.detener()


def test_esperar_cambio_avisa_cuando_cambia_el_turno():
    c, t = cliente_web()
    version, estado = c.esperar_cambio(None, 0.1)
    assert estado is not None
    assert c.esperar_cambio(version, 0.05) == (version, None)
    threading.Timer(0.05, lambda: abrir_turno(t, seat=9)).start()
    _, estado = c.esperar_cambio(version, 2.0)
    assert estado['turno']['seat'] == 9
    c.detener()


# ------------------------------------------------------------ HTTPS de punta a punta

@pytest.fixture
def servidor(tmp_path):
    if not shutil.which('openssl'):
        pytest.skip('sin openssl')
    from mic_client.web import ServidorMic
    cert, clave = crear(tmp_path, ['127.0.0.1'], usar_mkcert=False)
    c, t = cliente_web(['la pelota'])
    s = ServidorMic(c, CONSOLA, cert, clave, host='127.0.0.1', puerto=0)
    s.iniciar()
    ctx = ssl.create_default_context(cafile=str(cert))   # confía solo en este certificado
    yield c, t, f'https://localhost:{s.puerto}', ctx
    s.detener()
    c.detener()


def pedir(url, ctx, datos=None, tipo='application/json'):
    req = urllib.request.Request(url, data=datos, headers={'Content-Type': tipo} if datos else {})
    with urllib.request.urlopen(req, context=ctx, timeout=5) as r:
        return r.status, r.headers.get('Content-Type'), r.read()


def test_https_sirve_la_pagina_junto_a_la_consola(servidor):
    _, _, base, ctx = servidor
    st, tipo, cuerpo = pedir(f'{base}/mic.html', ctx)
    assert st == 200 and tipo.startswith('text/html') and 'Mantén presionado' in cuerpo.decode()
    for archivo in ('mic.js', 'mic-logica.js', 'mic-grabador.js', 'mic.css', 'index.html'):
        assert pedir(f'{base}/{archivo}', ctx)[0] == 200
    with pytest.raises(urllib.error.HTTPError):
        pedir(f'{base}/../mic_client/cliente.py', ctx)


def test_https_flujo_completo_por_la_api(servidor):
    c, t, base, ctx = servidor
    abrir_turno(t, 'r2-t4', seat=4)
    _, _, cuerpo = pedir(f'{base}/api/estado', ctx)
    assert json.loads(cuerpo)['turno']['seat'] == 4
    _, _, cuerpo = pedir(f'{base}/api/presionar', ctx, json.dumps({'turn_id': 'r2-t4'}).encode())
    assert json.loads(cuerpo)['ok']
    _, _, cuerpo = pedir(f'{base}/api/soltar?turn_id=r2-t4', ctx, pcm(0.5),
                         'application/octet-stream')
    assert json.loads(cuerpo) == {'ok': True, 'muestras': 8000}
    t.esperar(lambda s: any(tp == ASR for tp, _ in s))
    assert temas(t, ASR)[0]['text'] == 'la pelota'


def test_https_eventos_manda_el_estado_al_cambiar(servidor):
    _, t, base, ctx = servidor
    with urllib.request.urlopen(f'{base}/api/eventos', context=ctx, timeout=5) as r:
        primero = r.readline()
        r.readline()
        assert primero.startswith(b'data: ') and json.loads(primero[6:])['turno'] is None
        abrir_turno(t, seat=2)
        linea = r.readline()
        assert json.loads(linea[6:])['turno']['seat'] == 2


def test_certificado_cubre_localhost_y_la_ip(tmp_path):
    if not shutil.which('openssl'):
        pytest.skip('sin openssl')
    assert {'localhost', '127.0.0.1', '192.168.0.10'} <= set(nombres(['192.168.0.10']))
    cert, clave = crear(tmp_path, ['192.168.0.10'], usar_mkcert=False)
    assert cert.read_text().startswith('-----BEGIN CERTIFICATE-----')
    assert oct(clave.stat().st_mode & 0o777) == '0o600'
    assert crear(tmp_path, ['10.0.0.1'], usar_mkcert=False) == (cert, clave)   # no rehace
    with pytest.raises(ValueError):
        nombres(['no-es-ip'])
