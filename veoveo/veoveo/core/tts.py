"""Preparación del texto para el TTS de NAO (ALTextToSpeech, voz en español).

El TTS de NAO lee mal ciertos finales, así que todo texto pasa por aquí justo antes
del `say`, venga del banco, del guion o del LLM. Medido en Orion (nov. 2026):

- Sin signo de apertura, "qué es?" sale en 0,9 s y se corta; "¿Qué es?" entona y
  dura 2,3 s. Por eso se agregan "¿" y "¡" donde falten.
- "qué es?." (punto después del cierre) también recorta: se quita ese punto.
- Con la velocidad un poco más baja (`\\rspd=85\\`) la pregunta se entiende
  completa. El valor va en `config/renderer.yaml` › `habla.velocidad`.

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


def preparar(texto: str, velocidad: int = 100, aperturas: bool = True) -> str:
    """Texto listo para ALTextToSpeech.say (ver la explicación del módulo)."""
    t = str(texto or '').strip()
    if not t:
        return t
    t = _PUNTO_TRAS_CIERRE.sub(r'\1', t)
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
