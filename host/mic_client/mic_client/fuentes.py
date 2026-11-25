"""Fuentes de audio: el micrófono real o uno simulado para pruebas.

Las dos entregan bloques int16 mono a 16 kHz con su marca de tiempo (time.time()),
por el método `bloques()`, que es un generador que no termina hasta `detener()`.
"""

import logging
import queue
import subprocess
import tempfile
import threading
import time
import wave
from pathlib import Path

import numpy as np

log = logging.getLogger('mic_client.fuentes')

TASA = 16000
BLOQUE_MS = 20


class FuenteMicrofono:
    """Micrófono con sounddevice. Si el dispositivo no admite 16 kHz, graba a su tasa
    y remuestrea. El audio solo vive en memoria: nunca se escribe a disco."""

    def __init__(self, dispositivo=None):
        import sounddevice as sd
        self.sd = sd
        self.dispositivo = dispositivo
        info = sd.query_devices(dispositivo, 'input')
        self.nombre = info['name']
        self.tasa_disp = TASA
        try:
            sd.check_input_settings(device=dispositivo, samplerate=TASA, channels=1, dtype='int16')
        except Exception as e:  # noqa: BLE001 — sounddevice lanza tipos distintos según el host
            # Respaldo: grabar a la tasa del dispositivo y remuestrear a 16 kHz.
            self.tasa_disp = int(info['default_samplerate'])
            log.warning('El micrófono %r no admite %d Hz mono int16 (%s): se graba a %d Hz '
                        'y se remuestrea.', self.nombre, TASA, e, self.tasa_disp)
        self._cola = queue.Queue()
        self._parar = threading.Event()

    def _callback(self, datos, frames, t, status):
        self._cola.put((datos[:, 0].copy(), time.time()))

    def bloques(self):
        n = int(self.tasa_disp * BLOQUE_MS / 1000)
        with self.sd.InputStream(device=self.dispositivo, samplerate=self.tasa_disp, channels=1,
                                 dtype='int16', blocksize=n, callback=self._callback):
            while not self._parar.is_set():
                try:
                    audio, t = self._cola.get(timeout=0.2)
                except queue.Empty:
                    continue
                yield remuestrear(audio, self.tasa_disp), t

    def detener(self):
        self._parar.set()


def remuestrear(audio: np.ndarray, tasa: int) -> np.ndarray:
    if tasa == TASA:
        return audio
    n = int(round(len(audio) * TASA / tasa))
    x = np.linspace(0, len(audio) - 1, n)
    return np.interp(x, np.arange(len(audio)), audio).astype(np.int16)


# [lp:fuente-simulada]
class FuenteSimulada:
    """Micrófono de mano simulado, en tiempo real. Silenciado entrega ceros digitales;
    `decir(audio)` lo activa: ruido de fondo, la frase, más ruido, y vuelve a ceros.
    Así se prueba el detector de ceros y todo el mic_client sin nadie hablando."""

    def __init__(self, ruido: int = 30, semilla: int = 0, velocidad: float = 1.0):
        self.ruido = ruido
        self.velocidad = velocidad
        self.rng = np.random.default_rng(semilla)
        self._pendiente = np.zeros(0, dtype=np.int16)
        self._lock = threading.Lock()
        self._parar = threading.Event()
        self.hablando = threading.Event()

    def _ruido(self, ms: float) -> np.ndarray:
        n = int(TASA * ms / 1000)
        return self.rng.integers(-self.ruido, self.ruido + 1, n).astype(np.int16)

    def decir(self, audio: np.ndarray, antes_ms: float = 250, despues_ms: float = 350):
        """El ruido del salón se suma a toda la frase: con el micrófono activo nunca hay
        ceros exactos, ni siquiera en las pausas entre palabras."""
        n = int(TASA * antes_ms / 1000), int(TASA * despues_ms / 1000)
        frase = np.concatenate([np.zeros(n[0], np.int16), audio, np.zeros(n[1], np.int16)])
        ruido = self._ruido(len(frase) * 1000 / TASA)[:len(frase)]
        mezcla = np.clip(frase.astype(np.int32) + ruido, -32768, 32767).astype(np.int16)
        mezcla[mezcla == 0] = 1          # una suma que da cero exacto no es un mute
        with self._lock:
            self._pendiente = np.concatenate([self._pendiente, mezcla])
            self.hablando.set()

    def bloques(self):
        n = int(TASA * BLOQUE_MS / 1000)
        siguiente = time.monotonic()
        while not self._parar.is_set():
            with self._lock:
                if len(self._pendiente):
                    b, self._pendiente = self._pendiente[:n], self._pendiente[n:]
                    if len(b) < n:
                        b = np.concatenate([b, np.zeros(n - len(b), dtype=np.int16)])
                else:
                    b = np.zeros(n, dtype=np.int16)          # micrófono silenciado
                    self.hablando.clear()
            yield b, time.time()
            siguiente += BLOQUE_MS / 1000 / self.velocidad
            espera = siguiente - time.monotonic()
            if espera > 0:
                time.sleep(espera)

    def detener(self):
        self._parar.set()
# [/lp]


def leer_wav(path: Path) -> np.ndarray:
    with wave.open(str(path), 'rb') as w:
        if w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise ValueError(f'{path}: se espera WAV mono de 16 bits')
        audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        return remuestrear(audio, w.getframerate())


def sintetizar(texto: str, voz: str = 'Eddy (Spanish (Mexico))') -> np.ndarray:
    """Frase sintetizada con `say` de macOS, a 16 kHz. Solo para pruebas: son frases
    inventadas, nunca voz de participantes."""
    with tempfile.TemporaryDirectory() as d:
        destino = Path(d) / 'frase.wav'
        subprocess.run(['say', '-v', voz, '-o', str(destino), '--data-format=LEI16@16000', texto],
                       check=True, capture_output=True)
        return leer_wav(destino)
