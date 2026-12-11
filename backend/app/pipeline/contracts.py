"""Shared data contracts between pipeline stages (Fig. 3).

Written by the coordinator before the stages were built in parallel. Each stage module
implements one piece; the orchestrator (P5.11) wires them together using only these types.
Change a contract only with a note in plan/PROGRESS.md, because several modules depend on it.

Package layout: run everything from ``backend/`` so this package imports as ``app``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol

import numpy as np

# Urgency levels, ordered (P2.9): self_care < routine < urgent < emergency
Urgency = Literal["self_care", "routine", "urgent", "emergency"]
URGENCY_ORDER: tuple[Urgency, ...] = ("self_care", "routine", "urgent", "emergency")

ChatStatus = Literal["ok", "out_of_scope", "insufficient_evidence"]


# ---------- Stage 1b: symptom matching, Eq. 1 (backend/app/pipeline/matcher.py) ----------
@dataclass(frozen=True)
class Evidence:
    phrase: str  # the user's phrase (or the alias-matched text)
    symptom: str  # canonical name from ml/artifacts/symptoms.json
    score: float  # max cosine similarity, >= tau


@dataclass
class MatchResult:
    x: np.ndarray  # shape (377,), dtype uint8, values in {0, 1}; order = symptoms.json
    evidence: list[Evidence] = field(default_factory=list)


class Matcher(Protocol):
    tau: float

    def match(self, phrases: list[str]) -> MatchResult: ...


# ---------- Stage 2: classifier, Eq. 2 (backend/app/pipeline/classifier.py) ----------
@dataclass(frozen=True)
class Prediction:
    disease: str  # canonical name from ml/artifacts/diseases.json
    probability: float


class Classifier(Protocol):
    def predict_proba(self, x: np.ndarray) -> np.ndarray: ...  # (377,) 0/1 -> (773,)

    def top_k(self, x: np.ndarray, k: int = 5) -> list[Prediction]: ...


# ---------- Stage 3: retrieval (backend/app/pipeline/retriever.py) ----------
@dataclass(frozen=True)
class Source:
    title: str
    url: str
    similarity: float


@dataclass
class Hits:
    passages: list[str]  # up to m chunks, best first
    sources: list[Source]  # parallel to passages
    best: float  # highest similarity (1 - cosine distance); 0.0 when empty
    sufficient: bool  # best >= RAG_MIN_SIM (0.40)


class Retriever(Protocol):
    min_sim: float

    def search(self, text: str, m: int = 3) -> Hits: ...


# ---------- Triage (backend/app/pipeline/triage.py) ----------
@dataclass(frozen=True)
class RedFlag:
    level: Urgency | None  # "emergency" when a red flag fired, else None
    kind: Literal["hospital", "self_harm"] | None  # self_harm -> crisis-line text (P7.4)
    reasons: tuple[str, ...] = ()  # rule ids that fired; no user text


@dataclass(frozen=True)
class SpecialtyRow:
    disease: str
    specialty: str
    urgency: Urgency
    self_care_ok: bool


def max_urgency(*levels: Urgency | None) -> Urgency:
    """Highest of the given levels; None entries are ignored; default 'routine'."""
    present = [lv for lv in levels if lv is not None]
    if not present:
        return "routine"
    return max(present, key=URGENCY_ORDER.index)


# ---------- Stage 1a / 4: language model (backend/app/llm/) ----------
class LLMProvider(Protocol):
    """03-target-architecture.md §3. The LLM never chooses or ranks diseases."""

    name: str  # "biomedlm_remote" | "biomedlm_local" | "groq" | "mock"

    async def extract_symptom_phrases(self, complaint: str) -> list[str]: ...

    async def explain(
        self, complaint: str, candidates: list[tuple[str, float]], passages: list[str]
    ) -> str: ...
