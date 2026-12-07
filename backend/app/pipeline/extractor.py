"""Stage 1a — symptom-phrase extraction (P5.11, 03 §4 step 2).

The LLM router turns the complaint into short phrases; on any failure or unparseable output
(``None`` or an exception) the deterministic fallback splits the message into clauses and
1–4-word n-grams (``app.pipeline.fallback_extract``, P2). The phrases then go to Eq. 1 —
the LLM never sees the symptom vocabulary and never names a disease.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Extraction:
    phrases: list[str]
    provider: str  # which provider produced the phrases, or "fallback"
    fell_back: bool


def _fallback(text: str) -> list[str]:
    try:
        from app.pipeline.fallback_extract import fallback_phrases
    except ImportError:  # P2 module not present: minimal clause splitter so chat still works
        log.warning("fallback_extract_module_missing")
        parts = re.split(r"[,.;!?]|\band\b|\bbut\b|\bwith\b", text.lower())
        return [p.strip() for p in parts if p.strip()]
    return list(fallback_phrases(text))


async def extract_phrases(router: Any | None, complaint: str) -> Extraction:
    if router is not None:
        try:
            phrases, provider = await router.extract(complaint)
        except Exception as exc:  # the router should not raise; be defensive anyway
            log.warning("extract_router_error", extra={"exc_type": type(exc).__name__})
            phrases, provider = None, "fallback"
        if phrases is not None:
            clean = [p.strip() for p in phrases if isinstance(p, str) and p.strip()]
            return Extraction(phrases=clean, provider=str(provider), fell_back=False)
    return Extraction(phrases=_fallback(complaint), provider="fallback", fell_back=True)
