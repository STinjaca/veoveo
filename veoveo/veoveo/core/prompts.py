"""Prompts versionados (config/prompts/*.yaml): detección, pista 1, pista 2 y juez.

Cada archivo trae `version`, `temperatura` y `plantilla`. La versión se registra en
cada llamada (barrido_zona, pista_generada y juez_llm), para que una sesión sea reproducible.
"""

from dataclasses import dataclass
from pathlib import Path

import yaml

PROMPTS = ('deteccion', 'pista1', 'pista2', 'juez')


@dataclass
class Prompt:
    version: str
    plantilla: str
    temperatura: float = 0.0

    def render(self, **campos) -> str:
        return self.plantilla.format(**campos)


def load_prompt(path) -> Prompt:
    with open(path, encoding='utf-8') as f:
        d = yaml.safe_load(f) or {}
    return Prompt(str(d['version']), str(d['plantilla']), float(d.get('temperatura', 0)))


def load_prompts(config_dir) -> dict:
    """{nombre: Prompt} de config/prompts/<nombre>.yaml."""
    return {n: load_prompt(Path(config_dir) / 'prompts' / f'{n}.yaml') for n in PROMPTS}


def objetos_para_prompt(candidatos: dict) -> str:
    """{id: [nombre, *sinónimos]} → "taza: taza, pocillo; pelota: ..." para el juez."""
    return '; '.join(f'{i}: {", ".join(t)}' for i, t in candidatos.items())


def objetos_para_deteccion(catalog) -> str:
    """Catálogo → "taza: taza roja de plástico con asa; ..." para el prompt de detección."""
    return '; '.join(f'{o.id}: {o.descripcion_vision or o.nombre}' for o in catalog.objects)
