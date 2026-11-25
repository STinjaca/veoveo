"""FuenteMicrofono: si el micrófono no admite 16 kHz, avisa y usa el respaldo."""

import logging
import sys
import types

from mic_client.fuentes import TASA, FuenteMicrofono


def sounddevice_falso(admite_16k: bool):
    sd = types.ModuleType('sounddevice')
    sd.query_devices = lambda dispositivo, tipo: {'name': 'Mic de prueba',
                                                  'default_samplerate': 48000.0}

    def check_input_settings(**kw):
        if not admite_16k:
            raise ValueError('Invalid sample rate')
    sd.check_input_settings = check_input_settings
    return sd


def test_sin_16k_avisa_y_graba_a_la_tasa_del_dispositivo(monkeypatch, caplog):
    monkeypatch.setitem(sys.modules, 'sounddevice', sounddevice_falso(False))
    with caplog.at_level(logging.WARNING, logger='mic_client.fuentes'):
        f = FuenteMicrofono()
    assert f.tasa_disp == 48000 and f.nombre == 'Mic de prueba'
    [r] = caplog.records
    assert r.levelno == logging.WARNING
    assert 'Mic de prueba' in r.getMessage() and 'Invalid sample rate' in r.getMessage()
    assert '48000' in r.getMessage() and 'remuestrea' in r.getMessage()


def test_con_16k_no_avisa(monkeypatch, caplog):
    monkeypatch.setitem(sys.modules, 'sounddevice', sounddevice_falso(True))
    with caplog.at_level(logging.WARNING, logger='mic_client.fuentes'):
        f = FuenteMicrofono()
    assert f.tasa_disp == TASA and caplog.records == []
