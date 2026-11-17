"""Guion inteligente (docs/diseno.md § game_manager › Guion inteligente): el respaldo de
la pista 2 en modo llm y la fuente de todas las frases en modo guion.

Reglas deterministas sobre el catálogo, sin red:

- Reacción a un fallo: si el objeto nombrado comparte color, forma o material con el
  elegido, "{El} {intento} también es {atributo}, pero no es.", con el valor de la
  ficha del objeto nombrado (ya concordado con su nombre). Si no comparte nada, la
  frase fija del guion. Nunca menciona un atributo del elegido que no comparta.
- Pista 2: entre forma, material y uso del elegido, el atributo que descarta más
  objetos de los que la clase ya dijo; los empates se resuelven por ese orden.
"""

from dataclasses import dataclass, field
from typing import Optional

from veoveo.core.catalog import Catalog, CatalogObject
from veoveo.core.text import lema

ORDEN_REACCION = ('color', 'forma', 'material')
ORDEN_PISTA2 = ('forma', 'material', 'uso')
PLANTILLA_FALLO = '{articulo} {intento} también es {atributo}, pero no es.'


def articulo(obj: CatalogObject) -> str:
    """`articulo` del catálogo, o el y la según la terminación de la primera palabra."""
    if obj.articulo:
        return obj.articulo
    return 'la' if obj.nombre.split()[0].lower().endswith('a') else 'el'


def comparten(a: CatalogObject, b: CatalogObject, atributo: str) -> bool:
    """Los dos tienen el atributo y es el mismo, sin importar el género."""
    va, vb = getattr(a, atributo), getattr(b, atributo)
    return bool(va and vb) and lema(va) == lema(vb)


@dataclass
class Pista2Regla:
    tipo: str                    # forma | material | uso
    valor: str                   # el de la ficha del elegido
    descartados: list = field(default_factory=list)   # ids de los dichos que descarta


class GuionInteligente:

    def __init__(self, catalog: Catalog):
        self.catalog = catalog

    # [lp:guion-fallo]
    def reaccion_fallo(self, intento_id: Optional[str], elegido_id: str) -> tuple:
        """(texto, atributo) si el objeto nombrado comparte algo con el elegido;
        (None, None) si no nombró un objeto o no comparten nada."""
        if not intento_id or intento_id == elegido_id or intento_id not in self.catalog:
            return None, None
        intento = self.catalog.get(intento_id)
        elegido = self.catalog.get(elegido_id)
        for atributo in ORDEN_REACCION:
            if comparten(intento, elegido, atributo):
                texto = PLANTILLA_FALLO.format(articulo=articulo(intento).capitalize(),
                                               intento=intento.nombre,
                                               atributo=getattr(intento, atributo))
                return texto, atributo
        return None, None
    # [/lp]

    # [lp:guion-pista2]
    def pista2(self, elegido_id: str, dichos: list) -> Pista2Regla:
        """`dichos`: ids de los objetos que la clase nombró sin acertar. Un atributo
        descarta a un objeto dicho si ese objeto no lo comparte con el elegido."""
        elegido = self.catalog.get(elegido_id)
        vistos = [d for d in dict.fromkeys(dichos) if d != elegido_id and d in self.catalog]
        mejor = None
        for atributo in ORDEN_PISTA2:           # en empate gana el primero
            if not getattr(elegido, atributo):
                continue
            descartados = [d for d in vistos
                           if not comparten(self.catalog.get(d), elegido, atributo)]
            if mejor is None or len(descartados) > len(mejor.descartados):
                mejor = Pista2Regla(atributo, getattr(elegido, atributo), descartados)
        return mejor
    # [/lp]
