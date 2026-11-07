"""Interfaz JudgeLLM (desempate del juez) y su implementación mock."""

from abc import ABC, abstractmethod
from typing import Optional


# [lp:judge-llm]
class JudgeLLM(ABC):

    @abstractmethod
    def resolve(self, text: str, candidates: dict) -> Optional[str]:
        """Devuelve el id del objeto nombrado en `text`, o None.

        `candidates` es {id: [nombre, *sinonimos]} de todo el catálogo; la
        respuesta debe ser uno de esos ids o None.
        """
# [/lp]


class MockJudgeLLM(JudgeLLM):
    """Modo sin red (RNF3): nunca decide."""

    def resolve(self, text, candidates):
        return None
