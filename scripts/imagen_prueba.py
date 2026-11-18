#!/usr/bin/env python3
"""Genera scripts/datos/objetos_prueba.png, la imagen de prueba de make probar-gemini.

Es un dibujo sintético (sin fotos del salón ni de personas) con cinco objetos del
catálogo sobre una mesa: manzana, dado, esponja, banano y taza. Es determinista:
correrlo otra vez produce la misma imagen.

    python3 scripts/imagen_prueba.py
"""

from pathlib import Path

from PIL import Image, ImageDraw

SALIDA = Path(__file__).resolve().parent / 'datos' / 'objetos_prueba.png'
# Lo que la imagen muestra, para comparar con la detección.
VISIBLES = ['manzana', 'dado', 'esponja', 'banano', 'taza']


def dibujar() -> Image.Image:
    img = Image.new('RGB', (1024, 640), (205, 225, 240))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 380, 1024, 640], fill=(150, 105, 65))            # mesa
    d.line([0, 380, 1024, 380], fill=(110, 75, 45), width=6)
    # manzana roja con tallo y hoja
    d.ellipse([60, 300, 200, 430], fill=(200, 25, 30), outline=(120, 10, 15), width=3)
    d.line([130, 300, 138, 270], fill=(90, 60, 30), width=7)
    d.ellipse([140, 262, 180, 284], fill=(60, 150, 50))
    # dado blanco con puntos (cara de cinco)
    d.rounded_rectangle([250, 300, 380, 430], radius=16, fill=(245, 245, 245),
                        outline=(80, 80, 80), width=3)
    for cx, cy in [(280, 330), (350, 330), (315, 365), (280, 400), (350, 400)]:
        d.ellipse([cx - 11, cy - 11, cx + 11, cy + 11], fill=(20, 20, 20))
    # esponja amarilla con poros y franja verde
    d.rectangle([430, 340, 590, 425], fill=(245, 215, 40), outline=(170, 140, 20), width=3)
    d.rectangle([430, 325, 590, 345], fill=(40, 140, 60))
    for cx, cy in [(455, 370), (500, 395), (545, 365), (570, 405), (475, 410), (525, 380)]:
        d.ellipse([cx - 6, cy - 5, cx + 6, cy + 5], fill=(200, 170, 25))
    # banano amarillo
    d.arc([620, 190, 820, 420], start=25, end=155, fill=(150, 120, 20), width=40)
    d.arc([624, 194, 816, 414], start=27, end=153, fill=(250, 220, 60), width=32)
    d.line([801, 362, 814, 350], fill=(80, 60, 25), width=9)
    d.ellipse([632, 352, 642, 362], fill=(80, 60, 25))
    # taza roja con asa
    d.rectangle([860, 290, 960, 420], fill=(210, 30, 40), outline=(120, 10, 15), width=3)
    d.ellipse([860, 280, 960, 300], fill=(150, 20, 30), outline=(120, 10, 15), width=3)
    d.arc([935, 315, 1000, 385], start=-90, end=90, fill=(210, 30, 40), width=12)
    return img


if __name__ == '__main__':
    SALIDA.parent.mkdir(parents=True, exist_ok=True)
    dibujar().save(SALIDA, optimize=True)
    print(f'{SALIDA.name}: {", ".join(VISIBLES)}')
