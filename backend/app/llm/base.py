"""LLM provider interface and the pieces every provider shares (P4a.1).

The protocol itself lives in ``app.pipeline.contracts`` (shared contract); it is re-exported
here so provider code can ``from app.llm.base import LLMProvider``.

Design rule (paper §III-C, plan README rule 2): a provider only turns text into symptom
phrases and writes explanation text. It never chooses, ranks or re-ranks diseases; the
candidate list it receives comes from XGBoost and nothing it returns is parsed for diseases.
"""

from __future__ import annotations

import re

from app.pipeline.contracts import LLMProvider
from app.safety_text import DISCLAIMER

__all__ = [
    "EXPLAIN_SYSTEM_PROMPT",
    "EXTRACT_SYSTEM_PROMPT",
    "MAX_PHRASES",
    "MAX_PHRASE_CHARS",
    "LLMError",
    "LLMProvider",
    "LLMText",
    "UnavailableProvider",
    "format_candidates",
    "format_passages",
    "parse_phrase_lines",
    "parse_phrase_list",
]

MAX_PHRASES = 30
MAX_PHRASE_CHARS = 80


class LLMError(RuntimeError):
    """Any provider failure: network, HTTP status, timeout, empty or unparseable output."""


class LLMText(str):
    """A ``str`` that can carry metadata from a provider to the generator.

    ``trimmed`` is True when a BioMedLM prompt had to be cut to fit 1024 tokens (P4a.5); the
    generator reads it with ``getattr(text, "trimmed", False)``. Being a plain ``str`` subclass it
    passes unchanged through the router and is safe under concurrency (no shared state).
    """

    trimmed: bool

    def __new__(cls, value: str, trimmed: bool = False) -> LLMText:  # noqa: PYI034
        obj = super().__new__(cls, value)
        obj.trimmed = trimmed
        return obj


class UnavailableProvider:
    """Stand-in for a provider that is configured but cannot run (missing key, URL or GPU).

    Every call raises ``LLMError`` at once, so the router moves on to the next provider and the
    application still starts.
    """

    def __init__(self, name: str, reason: str) -> None:
        self.name = name
        self.reason = reason
        self.timeout = 1.0
        self.available = False  # the router skips it up front (never awaited)

    async def extract_symptom_phrases(self, complaint: str) -> list[str]:
        raise LLMError(f"{self.name} unavailable: {self.reason}")

    async def explain(
        self, complaint: str, candidates: list[tuple[str, float]], passages: list[str]
    ) -> str:
        raise LLMError(f"{self.name} unavailable: {self.reason}")


# ---------------------------------------------------------------- prompts (hosted chat models)
# P4a.3. Rules 3-6 restate the system prompt of the old Groq route (app/api/chat/route.ts):
# short (3-5 sentences), simple language, never diagnose or prescribe, end with the consult line.
EXTRACT_SYSTEM_PROMPT = (
    "List the symptoms the patient reports, as short phrases, one per line. "
    "Report only what is stated. Do not name diseases. "
    "Leave out anything the patient says they do not have. "
    "If the message reports no symptoms, reply with the single word: none"
)

EXPLAIN_SYSTEM_PROMPT = f"""You are a careful medical information assistant inside a triage-support prototype.
Follow these rules strictly:
1. Use only the numbered passages you are given. If they do not cover something, say so.
2. Describe the candidate conditions as possibilities to discuss with a doctor, not conclusions.
   Never write "you have" a condition. Do not mention any condition that is not in the candidate list.
3. Keep the answer SHORT: 3-5 sentences.
4. Use simple, clear language.
5. Never diagnose, never prescribe or name specific medications, never give doses.
6. Always end with exactly: "{DISCLAIMER}\""""


def explain_user_message(
    complaint: str, candidates: list[tuple[str, float]], passages: list[str]
) -> str:
    return (
        f"Patient's complaint: {complaint.strip()}\n\n"
        f"Candidate conditions from the symptom classifier (probabilities):\n"
        f"{format_candidates(candidates, sep=chr(10))}\n\n"
        f"Passages:\n{format_passages(passages, sep=chr(10))}\n\n"
        "Explain in plain language what these possibilities mean for the patient, using only the "
        "passages; if they do not cover it, say so; describe the candidates as possibilities, "
        "not conclusions."
    )


# ---------------------------------------------------------------- formatting / parsing helpers
_BULLET = re.compile(r"^\s*(?:[-*•‣◦⁃∙]+|\d+[.)]|[a-z][.)])\s*", re.IGNORECASE)
_NONE_WORDS = {"none", "no symptoms", "n/a", "na", "nothing", "-", ""}


def _clean_phrase(p: str) -> str:
    p = _BULLET.sub("", p).strip().strip("\"'`*_").strip()
    p = re.sub(r"\s+", " ", p).rstrip(".;,:").strip()
    return p


def _dedupe_cap(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for p in items:
        if not p or p.lower() in _NONE_WORDS or len(p) > MAX_PHRASE_CHARS:
            continue
        key = p.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
        if len(out) >= MAX_PHRASES:
            break
    return out


def parse_phrase_lines(text: str) -> list[str]:
    """Parse a one-phrase-per-line answer: strip bullets/numbers, drop 'none', dedupe."""
    return _dedupe_cap([_clean_phrase(line) for line in (text or "").splitlines()])


def parse_phrase_list(text: str) -> list[str]:
    """Parse BioMedLM's ``a; b; c`` extraction format (also tolerates newlines)."""
    parts = re.split(r"[;\n]", text or "")
    return _dedupe_cap([_clean_phrase(p) for p in parts])


def _pair(c: object) -> tuple[str, float]:
    if isinstance(c, tuple | list):
        return str(c[0]), float(c[1])
    return str(c.disease), float(c.probability)  # type: ignore[attr-defined]


def format_candidates(candidates: list, sep: str = "; ") -> str:
    """``d1 (0.42); d2 (0.20)`` - accepts (name, prob) tuples or Prediction objects."""
    return sep.join(f"{d} ({p:.2f})" for d, p in (_pair(c) for c in candidates))


def format_passages(passages: list[str], sep: str = " ") -> str:
    return sep.join(f"[{i}] {p.strip()}" for i, p in enumerate(passages, 1))
