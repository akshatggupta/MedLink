"""LLM provider layer (P4): symptom-phrase extraction and explanation text only.

The LLM never predicts, chooses or re-ranks diseases (paper §III-C). See ``router.build_router``.
"""

from app.llm.base import LLMError, LLMProvider, LLMText, UnavailableProvider
from app.llm.router import LLMRouter, build_router

__all__ = ["LLMError", "LLMProvider", "LLMRouter", "LLMText", "UnavailableProvider", "build_router"]
