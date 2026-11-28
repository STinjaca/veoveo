"""Preparación del texto para el TTS de NAO (ALTextToSpeech, voz en español).

El TTS de NAO lee mal ciertos finales, así que todo texto pasa por aquí justo antes
del `say`, venga del banco, del guion o del LLM. Medido en Orion (nov. 2026):

- Sin signo de apertura, "qué es?" sale en 0,9 s y se corta; "¿Qué es?" entona y
  dura 2,3 s. Por eso se agregan "¿" y "¡" donde falten.
- "qué es?." (punto después del cierre) también recorta: se quita ese punto.
- Con la velocidad un poco más baja (`\\rspd=85\\`) la pregunta se entiende
  completa. El valor va en `config/renderer.yaml` › `habla.velocidad`.

- Cada cierre de oración deja una pausa de ~1,5 s (más con "!"): "¡Excelente, qué buen
  ojo! ¡Sí, era la botella!" duraba 9,0 s y unida en una sola oración, 6,9 s, sin
  diferencia audible. Por eso las oraciones cortas seguidas se unen con comas
  (`habla.unir_oraciones` y `habla.unir_max_palabras`). `\\style=joyful\\` se probó y no
  gustó.

Las etiquetas (`\\rspd=NN\\`, `\\pau=ms\\`) son de ALTextToSpeech: el motor no
las pronuncia. Si el texto ya trae una etiqueta `\\rspd`, no se agrega otra.
"""

import re

# Una oración: todo hasta su cierre (. ! ? …) o el final del texto.
_ORACION = re.compile(r'[^.!?…]*[.!?…]*')
# Punto(s) pegados después de un cierre de pregunta o exclamación: "?." → "?".
_PUNTO_TRAS_CIERRE = re.compile(r'([?!])\s*\.+')


def _con_apertura(oracion: str, cierre: str, apertura: str, tras_coma: bool) -> str:
    """Pone `apertura` donde empieza la pregunta (o exclamación) de la oración.

    Si ya la tiene, no la toca. Con `tras_coma` (preguntas), empieza después de la
    última coma ("Puesto 3, qué es?" → "Puesto 3, ¿qué es?"); las exclamaciones
    abren con la oración ("Sí, era el termo!" → "¡Sí, era el termo!").
    """
    if cierre not in oracion or apertura in oracion:
        return oracion
    cuerpo = oracion.rstrip()
    coma = cuerpo.rfind(',') if tras_coma else -1
    inicio = coma + 1 if coma >= 0 else 0
    # Saltar espacios y etiquetas del TTS al principio del tramo.
    m = re.match(r'(\s*(?:\\[a-z]+=?\d*\\\s*)*)', cuerpo[inicio:])
    inicio += len(m.group(1)) if m else 0
    return oracion[:inicio] + apertura + oracion[inicio:]


_CIERRES = '.!…'


def _minuscula(s: str) -> str:
    return s[:1].lower() + s[1:]


def unir(texto: str, max_palabras: int = 16) -> str:
    """Une oraciones cortas seguidas en una sola, con comas, para quitar las pausas de
    cierre del TTS. Solo si el total tiene hasta `max_palabras` y ninguna oración, salvo
    la última, es una pregunta. Si alguna era exclamación, toda queda exclamación.
    "¡Excelente, qué buen ojo! ¡Sí, era la botella!" → "¡Excelente, qué buen ojo, sí,
    era la botella!"; "No es eso. Puesto 3, ¿qué es?" → "No es eso, puesto 3, ¿qué es?";
    "Esa no es. ¡Ánimo!" → "Esa no es, ¡ánimo!". Con una exclamación a mitad de frase y
    otras que no lo son ("¡Casi! Sigan intentando."), no se une.
    """
    oraciones = [o.strip() for o in _ORACION.findall(texto) if o.strip()]
    if len(oraciones) < 2 or len(texto.split()) > max_palabras:
        return texto
    if any('?' in o for o in oraciones[:-1]):
        return texto
    exclamaciones = [o.endswith('!') for o in oraciones]
    todas = all(exclamaciones)
    if any(exclamaciones[:-1]) and not todas:
        return texto                 # exclamación a mitad de frase: unirla la cambia
    partes = []
    for i, o in enumerate(oraciones):
        ultima = i == len(oraciones) - 1
        if todas or not ultima:
            o = o.lstrip('¡')
            o = o.rstrip(_CIERRES).rstrip() if (not ultima or todas) else o
        if i:
            o = _minuscula(o) if not o.startswith('¡') else '¡' + _minuscula(o[1:])
        partes.append(o)
    t = ', '.join(partes)
    if todas:
        t = '¡' + t + '!'
    return t


def preparar(texto: str, velocidad: int = 100, aperturas: bool = True,
             unir_oraciones: bool = False, unir_max_palabras: int = 16) -> str:
    """Texto listo para ALTextToSpeech.say (ver la explicación del módulo)."""
    t = str(texto or '').strip()
    if not t:
        return t
    t = _PUNTO_TRAS_CIERRE.sub(r'\1', t)
    if unir_oraciones:
        t = unir(t, unir_max_palabras)
    if aperturas:
        partes = []
        for oracion in _ORACION.findall(t):
            if not oracion:
                continue
            oracion = _con_apertura(oracion, '?', '¿', tras_coma=True)
            oracion = _con_apertura(oracion, '!', '¡', tras_coma=False)
            partes.append(oracion)
        t = ''.join(partes)
    velocidad = int(velocidad)
    if velocidad != 100 and '\\rspd=' not in t:
        t = f'\\rspd={velocidad}\\' + t
    return t
