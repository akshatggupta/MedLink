"""Deterministic mock provider for unit tests and CI (P4a.2). No network, no randomness.

``MockProvider()`` behaves like a well-mannered model:
- extraction: split the complaint on commas, sentence punctuation and "and", strip lead-in words
  ("I have", "my", ...), drop negated clauses ("no fever"); returns lower-case phrases;
- explanation: a fixed template naming only the given candidates and citing passage [1].

For router/generator tests it can be scripted: ``explain_text=`` / ``extract_result=`` force an
answer, ``fail=`` raises (``LLMError`` by default, or the given exception), ``delay=`` sleeps first
(to exercise timeouts).
"""

from __future__ import annotations

import asyncio
import re

from app.llm.base import LLMError, _dedupe_cap
from app.safety_text import DISCLAIMER

_SPLIT = re.compile(r"[,.;!?\n]+|\band\b|\bbut\b|\balso\b|\bplus\b|\bwith\b", re.IGNORECASE)
_LEAD = re.compile(
    r"^(?:(?:i|i'm|i am|i've|i have|ive|im)\s+(?:been\s+)?(?:got\s+|having\s+|getting\s+|"
    r"feeling\s+|experiencing\s+|suffering from\s+|noticed\s+)?|have\s+|having\s+|got\s+|"
    r"feel(?:ing)?\s+|there is\s+|there's\s+|my\s+|a\s+|an\s+|some\s+|really\s+|very\s+|"
    r"bad\s+|since\s+\w+\s+|for\s+\w+\s+days?\s+)+",
    re.IGNORECASE,
)
_NEGATED = re.compile(
    r"^(?:no|not|never|without|don't|dont|do not|haven't|no longer)\b", re.IGNORECASE
)


def mock_extract(complaint: str) -> list[str]:
    phrases: list[str] = []
    for piece in _SPLIT.split(complaint or ""):
        p = re.sub(r"\s+", " ", piece).strip().lower()
        if not p or _NEGATED.match(p):
            continue
        p = _LEAD.sub("", p).strip()
        if p and not _NEGATED.match(p):
            phrases.append(p)
    return _dedupe_cap(phrases)


def mock_explain(candidates: list[tuple[str, float]], passages: list[str]) -> str:
    names = [d for d, _ in candidates[:3]]
    if not names:
        lead = "The symptom checker could not suggest any possibilities for these symptoms."
    elif len(names) == 1:
        lead = f"Your symptoms may be related to {names[0]}, among other possibilities."
    else:
        lead = (
            "Your symptoms may be related to several possibilities, such as "
            f"{', '.join(names[:-1])} or {names[-1]}."
        )
    evidence = (
        "The retrieved information [1] describes how such conditions usually present."
        if passages
        else "No reference passages were available to explain these possibilities."
    )
    return (
        f"{lead} These are possibilities to discuss with a doctor, not conclusions. "
        f"{evidence} A doctor can examine you and decide what tests, if any, are needed. "
        f"{DISCLAIMER}"
    )


class MockProvider:
    def __init__(
        self,
        name: str = "mock",
        *,
        extract_result: list[str] | None = None,
        explain_text: str | None = None,
        fail: bool | BaseException = False,
        delay: float = 0.0,
        timeout: float = 5.0,
    ) -> None:
        self.name = name
        self.extract_result = extract_result
        self.explain_text = explain_text
        self.fail = fail
        self.delay = delay
        self.timeout = timeout
        self.calls: list[str] = []

    async def _maybe_fail(self) -> None:
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.fail:
            raise self.fail if isinstance(self.fail, BaseException) else LLMError("mock failure")

    async def extract_symptom_phrases(self, complaint: str) -> list[str]:
        self.calls.append("extract")
        await self._maybe_fail()
        if self.extract_result is not None:
            return list(self.extract_result)
        return mock_extract(complaint)

    async def explain(
        self, complaint: str, candidates: list[tuple[str, float]], passages: list[str]
    ) -> str:
        self.calls.append("explain")
        await self._maybe_fail()
        if self.explain_text is not None:
            return self.explain_text
        return mock_explain(candidates, passages)
