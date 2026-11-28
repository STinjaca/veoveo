"""Tests del mic_client sin micrófono, sin Whisper y sin rosbridge."""

import threading
import time
from pathlib import Path

import numpy as np
import pytest

from mic_client.cliente import MicClient
from mic_client.detector import DetectorCeros, DetectorManual
from mic_client.fuentes import TASA, FuenteSimulada, remuestrear
from mic_client.stt import (MODELO_POR_DEFECTO, TranscriptorFijo, a_float, cargar_catalogo,
                            crear, desde_config, elegir_backend, prompt_catalogo)
from mic_client.turnos import ASR, MIC_EVENT, GestorTurnos, Publicar, Transcribir

CATALOGO = Path(__file__).resolve().parents[3] / 'veoveo' / 'config' / 'catalog.yaml'


def voz(ms, amp=2000):
    n = int(TASA * ms / 1000)
    return (amp * np.sin(np.arange(n) / 8)).astype(np.int16)


def ceros(ms):
    return np.zeros(int(TASA * ms / 1000), dtype=np.int16)


def publicados(efectos, topic=None):
    return [e.datos for e in efectos if isinstance(e, Publicar) and (topic is None or e.topic == topic)]


# --- GestorTurnos ---------------------------------------------------------------

def test_turno_completo_publica_unmute_mute_y_asr():
    g = GestorTurnos()
    g.mensaje_turno({'turn_id': 'r1-t1', 'seat': 3, 'hints': []})
    assert publicados(g.unmute(10.0)) == [{'turn_id': 'r1-t1', 'evento': 'unmute'}]
    g.bloque(voz(100), 10.1)
    efectos = g.mute(11.0)
    assert publicados(efectos) == [{'turn_id': 'r1-t1', 'evento': 'mute'}]
    trabajo, = [e for e in efectos if isinstance(e, Transcribir)]
    assert (trabajo.turn_id, trabajo.seat, trabajo.t_unmute, trabajo.t_mute) == ('r1-t1', 3, 10.0, 11.0)
    assert sum(len(b) for b in trabajo.bloques) == len(voz(100))
    asr, = publicados(g.transcripcion_lista(trabajo, 'es la taza', 240), ASR)
    assert asr == {'turn_id': 'r1-t1', 'seat': 3, 'text': 'es la taza', 't_unmute': 10.0,
                   't_mute': 11.0, 'stt_ms': 240}


def test_sin_turno_abierto_no_graba():
    g = GestorTurnos()
    assert g.unmute(1.0) == [] and g.mute(2.0) == []
    assert g.ignorados == 1


def test_un_solo_intento_por_turno():
    g = GestorTurnos()
    g.mensaje_turno({'turn_id': 't1', 'seat': 1})
    g.unmute(1.0)
    g.mute(2.0)
    assert g.unmute(3.0) == []          # segundo unmute en el mismo turno: se ignora


def test_cerrar_mientras_graba_descarta_sin_mute_ni_asr():
    g = GestorTurnos()
    g.mensaje_turno({'turn_id': 't1', 'seat': 1})
    g.unmute(1.0)
    g.bloque(voz(50), 1.1)
    g.mensaje_turno({'turn_id': 't1', 'cerrar': True})
    assert not g.grabando
    assert g.mute(2.0) == [] and g.bloque(voz(50), 2.1) == []


def test_cerrar_durante_la_transcripcion_descarta_el_asr():
    g = GestorTurnos()
    g.mensaje_turno({'turn_id': 't1', 'seat': 1})
    g.unmute(1.0)
    trabajo = [e for e in g.mute(2.0) if isinstance(e, Transcribir)][0]
    g.mensaje_turno({'turn_id': 't1', 'cerrar': True})
    assert g.transcripcion_lista(trabajo, 'la gorra', 300) == []


def test_cerrar_otro_turno_no_afecta_al_abierto():
    g = GestorTurnos()
    g.mensaje_turno({'turn_id': 't2', 'seat': 2})
    g.mensaje_turno({'turn_id': 't1', 'cerrar': True})
    assert publicados(g.unmute(1.0), MIC_EVENT)


def test_un_turno_nuevo_reemplaza_al_anterior():
    g = GestorTurnos()
    g.mensaje_turno({'turn_id': 't1', 'seat': 1})
    g.unmute(1.0)
    trabajo = [e for e in g.mute(2.0) if isinstance(e, Transcribir)][0]
    g.mensaje_turno({'turn_id': 't2', 'seat': 2})
    assert g.transcripcion_lista(trabajo, 'x', 1) == []     # t1 ya no es el turno


def test_reabrir_un_turn_id_cerrado_es_un_turno_nuevo():
    # Al reiniciar el game_manager los turn_id vuelven a empezar: r1-t1 se cerró en la
    # sesión anterior y se abre otra vez. Su intento nuevo sí se publica.
    g = GestorTurnos()
    g.mensaje_turno({'turn_id': 'r1-t1', 'seat': 1})
    g.mensaje_turno({'turn_id': 'r1-t1', 'cerrar': True})
    g.mensaje_turno({'turn_id': 'r1-t1', 'seat': 2})
    assert 'r1-t1' not in g.cerrados
    assert publicados(g.unmute(1.0), MIC_EVENT)
    trabajo = [e for e in g.mute(2.0) if isinstance(e, Transcribir)][0]
    assert g.descarte(trabajo) is None
    asr, = publicados(g.transcripcion_lista(trabajo, 'la taza', 100), ASR)
    assert asr['turn_id'] == 'r1-t1' and asr['seat'] == 2


def test_trabajo_de_una_apertura_cerrada_se_descarta_aunque_se_reabra():
    g = GestorTurnos()
    g.mensaje_turno({'turn_id': 'r1-t1', 'seat': 1})
    g.unmute(1.0)
    viejo = [e for e in g.mute(2.0) if isinstance(e, Transcribir)][0]
    g.mensaje_turno({'turn_id': 'r1-t1', 'cerrar': True})
    assert g.descarte(viejo) == 'el turno se cerró'
    g.mensaje_turno({'turn_id': 'r1-t1', 'seat': 1})     # se reabre el mismo id
    assert g.transcripcion_lista(viejo, 'x', 1) == []    # el trabajo viejo sigue fuera


def test_intento_demasiado_largo_se_cierra_solo():
    g = GestorTurnos(max_s=0.5)
    g.mensaje_turno({'turn_id': 't1', 'seat': 1})
    g.unmute(1.0)
    assert g.bloque(voz(300), 1.3) == []
    efectos = g.bloque(voz(300), 1.6)
    assert publicados(efectos) == [{'turn_id': 't1', 'evento': 'mute'}]


# --- Detectores -----------------------------------------------------------------

def bloques(audio, ms=20):
    n = int(TASA * ms / 1000)
    return [audio[i:i + n] for i in range(0, len(audio), n)]


def cambios(det, audio):
    return [c for b in bloques(audio) for c in [det.bloque(b)] if c]


def test_ceros_detecta_unmute_y_mute():
    det = DetectorCeros(ms_unmute=60, ms_mute=200)
    audio = np.concatenate([ceros(300), voz(800), ceros(400)])
    assert cambios(det, audio) == ['unmute', 'mute']


def test_ceros_ignora_cortes_cortos():
    det = DetectorCeros(ms_unmute=60, ms_mute=200)
    # Un hueco de 100 ms de ceros dentro de la frase no cierra el intento,
    # y un pico de 20 ms con el micrófono silenciado no lo abre.
    audio = np.concatenate([ceros(200), voz(20), ceros(200), voz(500), ceros(100), voz(500), ceros(300)])
    assert cambios(det, audio) == ['unmute', 'mute']


def test_ceros_ruido_de_fondo_cuenta_como_activo():
    det = DetectorCeros()
    ruido = np.random.default_rng(0).integers(-30, 31, TASA).astype(np.int16)
    assert cambios(det, np.concatenate([ceros(200), ruido])) == ['unmute']


def test_umbral_de_ceros():
    det = DetectorCeros(umbral=2)
    casi = np.ones(int(TASA * 0.5), dtype=np.int16) * 2
    assert cambios(det, casi) == []


def test_manual():
    det = DetectorManual()
    det.pulsar('fin')                       # fin sin inicio: nada
    assert det.bloque(ceros(20)) is None
    det.pulsar('inicio')
    assert det.bloque(ceros(20)) == 'unmute'
    det.pulsar('inicio')                    # doble inicio: nada
    assert det.bloque(ceros(20)) is None
    det.pulsar('fin')
    assert det.bloque(ceros(20)) == 'mute'


# --- Audio y prompt ---------------------------------------------------------------

def test_a_float():
    f = a_float([np.array([0, 16384], dtype=np.int16), np.array([-32768], dtype=np.int16)])
    assert f.dtype == np.float32
    assert f.tolist() == [0.0, 0.5, -1.0]
    assert len(a_float([])) == 0


def test_remuestrear_a_16k():
    assert len(remuestrear(np.zeros(48000, dtype=np.int16), 48000)) == TASA


def test_prompt_con_los_nombres_del_catalogo_real():
    prompt = prompt_catalogo(cargar_catalogo(CATALOGO))
    for palabra in ('taza', 'reloj despertador', 'cuchara de palo', 'nos rendimos',
                    'jarra', 'olla'):                  # también reserva y práctica
        assert palabra in prompt


# --- MicClient de punta a punta, con transporte falso ---------------------------

class TransporteFalso:
    def __init__(self):
        self.subs = {}
        self.salida = []
        self.cambio = threading.Condition()

    def suscribir(self, topic, cb):
        self.subs[topic] = cb

    def publicar(self, topic, datos):
        with self.cambio:
            self.salida.append((topic, datos))
            self.cambio.notify_all()

    def recibir(self, topic, datos):
        self.subs[topic](datos)

    def esperar(self, pred, s=5.0):
        fin = time.monotonic() + s
        with self.cambio:
            while not pred(self.salida):
                restante = fin - time.monotonic()
                assert restante > 0, f'timeout; salida={self.salida}'
                self.cambio.wait(restante)


@pytest.fixture
def cliente():
    creados = []

    def crear(textos, demora=0.0, detector=None):
        t = TransporteFalso()
        fuente = FuenteSimulada(velocidad=8.0)
        c = MicClient(t, fuente, detector or DetectorCeros(), TranscriptorFijo(textos, demora))
        c.iniciar()
        creados.append(c)
        return c, t, fuente
    yield crear
    for c in creados:
        c.detener()


def test_cliente_publica_en_orden_unmute_mute_asr(cliente):
    c, t, fuente = cliente(['creo que es la taza'])
    t.recibir('/veoveo/turn', {'turn_id': 'r1-t1', 'seat': 4, 'hints': []})
    fuente.decir(voz(400))
    t.esperar(lambda s: any(tp == ASR for tp, _ in s))
    assert [(tp, d.get('evento')) for tp, d in t.salida] == [
        (MIC_EVENT, 'unmute'), (MIC_EVENT, 'mute'), (ASR, None)]
    asr = t.salida[-1][1]
    assert asr['text'] == 'creo que es la taza' and asr['seat'] == 4
    assert asr['t_unmute'] < asr['t_mute'] and asr['stt_ms'] >= 0


def test_cliente_respeta_cerrar_durante_la_transcripcion(cliente):
    c, t, fuente = cliente(['la gorra'], demora=0.5)
    t.recibir('/veoveo/turn', {'turn_id': 'r1-t1', 'seat': 1})
    fuente.decir(voz(300))
    t.esperar(lambda s: any(d.get('evento') == 'mute' for _, d in s))
    t.recibir('/veoveo/turn', {'turn_id': 'r1-t1', 'cerrar': True})
    time.sleep(0.8)
    assert not any(tp == ASR for tp, _ in t.salida)


def test_cliente_publica_un_turn_id_repetido_tras_reiniciar_el_juego(cliente, caplog):
    c, t, fuente = cliente(['la taza', 'el dado'])
    t.recibir('/veoveo/turn', {'turn_id': 'r1-t1', 'seat': 1})
    fuente.decir(voz(300))
    t.esperar(lambda s: sum(tp == ASR for tp, _ in s) == 1)
    t.recibir('/veoveo/turn', {'turn_id': 'r1-t1', 'cerrar': True})
    # El game_manager se reinicia y vuelve a abrir r1-t1.
    t.recibir('/veoveo/turn', {'turn_id': 'r1-t1', 'seat': 3})
    fuente.decir(voz(300))
    t.esperar(lambda s: sum(tp == ASR for tp, _ in s) == 2)
    assert t.salida[-1][1]['turn_id'] == 'r1-t1' and t.salida[-1][1]['seat'] == 3


def test_cliente_loguea_la_transcripcion_descartada(cliente, caplog):
    c, t, fuente = cliente(['la gorra'], demora=0.5)
    t.recibir('/veoveo/turn', {'turn_id': 'r4-t2', 'seat': 1})
    fuente.decir(voz(300))
    t.esperar(lambda s: any(d.get('evento') == 'mute' for _, d in s))
    with caplog.at_level('WARNING', logger='mic_client'):
        t.recibir('/veoveo/turn', {'turn_id': 'r4-t2', 'cerrar': True})
        fin = time.monotonic() + 3
        while not caplog.records and time.monotonic() < fin:
            time.sleep(0.05)
    assert not any(tp == ASR for tp, _ in t.salida)
    msg = ' '.join(r.getMessage() for r in caplog.records)
    assert 'r4-t2' in msg and 'descartado' in msg and 'se cerró' in msg


def test_cliente_sin_turno_no_publica(cliente):
    c, t, fuente = cliente(['nada'])
    fuente.decir(voz(300))
    time.sleep(0.4)
    assert t.salida == []


def test_cliente_manual_desde_la_consola(cliente):
    det = DetectorManual()
    c, t, fuente = cliente(['el dado'], detector=det)
    t.recibir('/veoveo/turn', {'turn_id': 'r2-t1', 'seat': 2})
    t.recibir('/veoveo/mic_manual', {'turn_id': 'otro', 'accion': 'inicio'})    # otro turno: nada
    time.sleep(0.1)
    assert t.salida == []
    t.recibir('/veoveo/mic_manual', {'turn_id': 'r2-t1', 'accion': 'inicio'})
    t.esperar(lambda s: any(d.get('evento') == 'unmute' for _, d in s))
    t.recibir('/veoveo/mic_manual', {'turn_id': 'r2-t1', 'accion': 'fin'})
    t.esperar(lambda s: any(tp == ASR for tp, _ in s))
    assert t.salida[-1][1]['text'] == 'el dado'


def test_fuente_simulada_sin_ceros_mientras_habla():
    # Una frase con un silencio de ceros en medio (como las de `say`) no debe verse como
    # un mute: el micrófono activo siempre tiene ruido.
    f = FuenteSimulada()
    f.decir(np.concatenate([voz(200), ceros(400), voz(200)]))
    pendiente = f._pendiente
    assert len(pendiente) > 0 and not np.any(pendiente == 0)


def test_backend_auto_y_modelos_por_defecto():
    assert elegir_backend('Darwin', 'arm64') == 'mlx'
    assert elegir_backend('Linux', 'x86_64') == 'faster'
    assert elegir_backend('Darwin', 'x86_64') == 'faster'
    assert MODELO_POR_DEFECTO == {'mlx': 'small', 'faster': 'base', 'openai': 'base'}
    with pytest.raises(ValueError, match='backend'):
        crear('vosk')


def test_modelo_stt_desde_session_yaml():
    import yaml
    sesion = yaml.safe_load((CATALOGO.parent / 'session.yaml').read_text(encoding='utf-8'))
    assert sesion['modelos']['stt'] == 'mlx-small'
    assert desde_config('mlx-small', 'Darwin', 'arm64') == ('mlx', 'small')
    assert desde_config('mlx-small', 'Linux', 'x86_64') == ('faster', 'base')
    assert desde_config('faster-tiny', 'Darwin', 'arm64') == ('faster', 'tiny')
    for malo in ('whisper-local', 'mlx', '', None):
        with pytest.raises(ValueError, match='modelos.stt'):
            desde_config(malo, 'Darwin', 'arm64')
