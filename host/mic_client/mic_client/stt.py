"""Voz a texto con Whisper, en el Mac (docs/diseno.md § mic_client).

Origen: la conversión del audio y la llamada a Whisper (`a_float` y
`TranscriptorOpenAI.transcribir`) están adaptadas de la función `transcribe` de
Juan Pablo Peña Jaime, "Implementación de un modelo afectivo para el robot NAO V6 en
interacciones sociales" (Uniandes), https://github.com/juanppjaime/ArquitecturaEmocionalNAO,
commit bdcebb7, src/speech_2_text/speech_2_text/speech_2_text_node.py (sin cabecera
de créditos en el original; licencia académica: citar el proyecto y conservar los
créditos). Cambios hechos aquí: la conversión de int16 a float es una función aparte,
compartida por varios backends (openai-whisper, faster-whisper y mlx-whisper); se
agrega el initial_prompt con los nombres del catálogo; el error se propaga en lugar
de devolver "" en silencio, para que el mic_client lo registre.
"""

import time
from pathlib import Path

import numpy as np

TASA = 16000
BACKENDS = ('faster', 'mlx', 'openai')


# [lp:a-float]
def a_float(bloques) -> np.ndarray:
    """Bloques int16 a un solo array float32 en [-1, 1], como pide Whisper."""
    if not len(bloques):
        return np.zeros(0, dtype=np.float32)
    audio = np.concatenate([np.asarray(b, dtype=np.int16).reshape(-1) for b in bloques])
    return audio.astype(np.float32) / 32768.0
# [/lp]


# [lp:prompt-catalogo]
def prompt_catalogo(catalogo: dict) -> str:
    """initial_prompt para sesgar a Whisper hacia el vocabulario del juego: nombres y
    sinónimos de todos los objetos (también los de práctica y reserva, que también
    se juegan) y las frases para rendirse."""
    palabras = []
    for o in catalogo.get('objects', []):
        palabras.append(str(o.get('nombre', o.get('id', ''))).replace('_', ' '))
        palabras += [str(s) for s in o.get('sinonimos') or []]
    rendirse = (catalogo.get('comandos') or {}).get('rendirse') or []
    texto = 'Veo veo. ' + ', '.join(dict.fromkeys(p for p in palabras if p)) + '.'
    if rendirse:
        texto += ' ' + ', '.join(rendirse) + '.'
    return texto
# [/lp]


def cargar_catalogo(path: Path) -> dict:
    import yaml
    with open(path, encoding='utf-8') as f:
        return yaml.safe_load(f) or {}


class Transcriptor:
    """Carga el modelo una sola vez (al crearlo) y transcribe en español."""
    nombre = 'base'

    def transcribir(self, audio: np.ndarray, prompt: str = '') -> str:
        raise NotImplementedError


class TranscriptorFaster(Transcriptor):
    """faster-whisper (CTranslate2) en CPU con int8: corre igual en el Mac y en Ubuntu."""

    def __init__(self, modelo: str = 'base'):
        import warnings
        from faster_whisper import WhisperModel
        # Su extractor de espectrograma avisa de desbordes inofensivos con numpy 2.
        warnings.filterwarnings('ignore', category=RuntimeWarning, module='faster_whisper')
        self.nombre = f'faster-{modelo}'
        self.modelo = WhisperModel(modelo, device='cpu', compute_type='int8')

    def transcribir(self, audio, prompt=''):
        segmentos, _ = self.modelo.transcribe(audio, language='es', initial_prompt=prompt or None,
                                              beam_size=1, condition_on_previous_text=False)
        return ' '.join(s.text.strip() for s in segmentos).strip()


class TranscriptorMLX(Transcriptor):
    """mlx-whisper: usa la GPU de Apple Silicon. Solo en el Mac."""

    def __init__(self, modelo: str = 'base'):
        import mlx_whisper
        self.mlx = mlx_whisper
        self.nombre = f'mlx-{modelo}'
        self.repo = f'mlx-community/whisper-{modelo}-mlx'
        self.mlx.transcribe(np.zeros(TASA, dtype=np.float32), path_or_hf_repo=self.repo,
                            language='es')          # carga y compila una vez

    def transcribir(self, audio, prompt=''):
        r = self.mlx.transcribe(audio, path_or_hf_repo=self.repo, language='es',
                                initial_prompt=prompt or None, condition_on_previous_text=False)
        return (r.get('text', '') or '').strip()


# [lp:transcriptor-openai]
class TranscriptorOpenAI(Transcriptor):
    """openai-whisper, como en Peña. Es el más lento en CPU; queda como referencia."""

    def __init__(self, modelo: str = 'base'):
        import whisper
        self.nombre = f'openai-{modelo}'
        self.modelo = whisper.load_model(modelo)

    def transcribir(self, audio, prompt=''):
        result = self.modelo.transcribe(audio, language='es', initial_prompt=prompt or None)
        return (result.get('text', '') or '').strip()
# [/lp]


class TranscriptorFijo(Transcriptor):
    """Para pruebas: devuelve textos en orden, sin modelo."""

    def __init__(self, textos, demora_s: float = 0.0):
        self.nombre = 'fijo'
        self.textos = list(textos)
        self.demora_s = demora_s

    def transcribir(self, audio, prompt=''):
        if self.demora_s:
            time.sleep(self.demora_s)
        return self.textos.pop(0) if self.textos else ''


# [lp:elegir-backend]
# Modelo por defecto de cada backend, según `make medir-stt` con voz sintética: en
# Apple Silicon, mlx-small reconoce el objeto casi tan bien como faster-small y tarda
# unos 100 ms; en CPU, faster-small tarda alrededor de 1 s, demasiado para el
# presupuesto de 3 s de RNF1 sumado al juez, así que faster usa base.
MODELO_POR_DEFECTO = {'mlx': 'small', 'faster': 'base', 'openai': 'base'}


def elegir_backend(sistema: str, maquina: str) -> str:
    """'auto': mlx en Apple Silicon; faster en lo demás (el portátil Ubuntu, RNF6)."""
    return 'mlx' if sistema == 'Darwin' and maquina == 'arm64' else 'faster'
# [/lp]


# [lp:stt-config]
def desde_config(valor: str, sistema: str, maquina: str) -> tuple:
    """(backend, modelo) a partir de `modelos.stt` de session.yaml, como `mlx-small`.
    mlx solo corre en Apple Silicon: en otra máquina se usa el backend automático con
    su modelo por defecto (faster-base en el portátil Ubuntu), sin cambiar la config."""
    backend, _, modelo = str(valor or '').partition('-')
    if backend not in BACKENDS or not modelo:
        raise ValueError(f'modelos.stt debe ser <backend>-<modelo> con backend en {BACKENDS}, '
                         f'como mlx-small; no {valor!r}')
    if backend == 'mlx' and elegir_backend(sistema, maquina) != 'mlx':
        backend = elegir_backend(sistema, maquina)
        return backend, MODELO_POR_DEFECTO[backend]
    return backend, modelo
# [/lp]


def crear(backend: str = 'auto', modelo=None) -> Transcriptor:
    import platform
    if backend == 'auto':
        backend = elegir_backend(platform.system(), platform.machine())
    clases = {'faster': TranscriptorFaster, 'mlx': TranscriptorMLX, 'openai': TranscriptorOpenAI}
    if backend not in clases:
        raise ValueError(f'backend debe ser auto o uno de {BACKENDS}, no {backend!r}')
    return clases[backend](modelo or MODELO_POR_DEFECTO[backend])
