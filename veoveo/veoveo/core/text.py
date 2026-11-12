"""Normalización de texto y similitud de cadenas, sin dependencias externas."""

import re
import unicodedata

# Muletillas de docs/diseno.md § Juez de intentos. Se quitan del intento y de los
# términos del catálogo, así las dos partes se comparan igual.
DEFAULT_MULETILLAS = ('creo que', 'es', 'el', 'la', 'un', 'una')

_PUNCT = re.compile(r'[^\w\s]')


def strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize('NFD', text)
    return ''.join(c for c in decomposed if not unicodedata.combining(c))


# [lp:normalize]
def normalize(text: str, muletillas=DEFAULT_MULETILLAS) -> str:
    """Minúsculas, sin tildes, sin puntuación y sin muletillas."""
    text = strip_accents(text.lower())
    text = _PUNCT.sub(' ', text).replace('_', ' ')
    tokens = text.split()
    phrases = sorted(
        (strip_accents(m.lower()).split() for m in muletillas),
        key=len, reverse=True,
    )
    out = []
    i = 0
    while i < len(tokens):
        for phrase in phrases:
            if phrase and tokens[i:i + len(phrase)] == phrase:
                i += len(phrase)
                break
        else:
            out.append(tokens[i])
            i += 1
    return ' '.join(out)
# [/lp]


# [lp:lema]
def lema(valor: str) -> str:
    """Forma neutra de un atributo para comparar entre objetos: "roja" = "rojo",
    "redonda" = "redondo". Normaliza y cambia la -a final de cada palabra por -o."""
    return ' '.join(w[:-1] + 'o' if w.endswith('a') else w
                    for w in normalize(valor, muletillas=()).split())
# [/lp]


# [lp:levenshtein]
def levenshtein(a: str, b: str) -> int:
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def similarity(a: str, b: str) -> float:
    """Levenshtein normalizado: 1.0 iguales, 0.0 totalmente distintos."""
    if not a and not b:
        return 1.0
    return 1.0 - levenshtein(a, b) / max(len(a), len(b))
# [/lp]
