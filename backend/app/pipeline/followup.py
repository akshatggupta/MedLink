"""Follow-up question policy (03 §4, P5.11).

Ask when ``x.sum() < 3`` or ``P(top1) < 0.5``, at most MAX_FOLLOWUPS (3) per session. The
question is about the unasked, absent symptom whose training-set frequency P(s | d) varies
most across the diseases in D_k (``ml/artifacts/symptom_given_disease.npy``, 773 × 377, from
the training split). Phrased from a fixed template. A "yes" to it sets that bit next turn.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from app.pipeline.contracts import Prediction

MIN_SYMPTOMS = 3
MIN_TOP1 = 0.5
QUESTION_TEMPLATE = "Do you also have {symptom}?"

_YES = re.compile(r"^\s*(yes|yeah|yep|yup|y|haan|han|ji|i do)\b", re.I)
_NO = re.compile(r"^\s*(no|nope|nah|n|nahi|nahin|i don'?t|not really)\b", re.I)


@dataclass(frozen=True)
class FollowUp:
    symptom: str
    question: str


def should_ask(x: np.ndarray, predictions: list[Prediction]) -> bool:
    if not predictions:
        return False
    return int(x.sum()) < MIN_SYMPTOMS or predictions[0].probability < MIN_TOP1


def parse_answer(message: str) -> bool | None:
    """True for an affirmative reply, False for a negative one, None otherwise."""
    if _NO.match(message):
        return False
    if _YES.match(message):
        return True
    return None


class FollowUpPolicy:
    def __init__(self, p_s_given_d: np.ndarray, symptoms: list[str], diseases: list[str]) -> None:
        if p_s_given_d.shape != (len(diseases), len(symptoms)):
            raise ValueError(
                f"symptom_given_disease has shape {p_s_given_d.shape}, "
                f"expected ({len(diseases)}, {len(symptoms)})"
            )
        self.p = p_s_given_d.astype(np.float32)
        self.symptoms = symptoms
        self.sym_index = {s: i for i, s in enumerate(symptoms)}
        self.dis_index = {d: i for i, d in enumerate(diseases)}

    @classmethod
    def load(cls, path: Path, symptoms: list[str], diseases: list[str]) -> FollowUpPolicy:
        if not Path(path).exists():
            raise FileNotFoundError(f"follow-up table not found: {path}")
        return cls(np.load(path), symptoms, diseases)

    def next_question(
        self, x: np.ndarray, predictions: list[Prediction], asked: list[str]
    ) -> FollowUp | None:
        rows = [self.dis_index[p.disease] for p in predictions if p.disease in self.dis_index]
        if len(rows) < 2:
            return None
        var = self.p[rows].var(axis=0)  # (377,) spread of P(s|d) across D_k
        blocked = np.asarray(x, dtype=bool).copy()
        for s in asked:
            j = self.sym_index.get(s)
            if j is not None:
                blocked[j] = True
        var = np.where(blocked, -1.0, var)
        j = int(np.argmax(var))  # ties -> lowest index (symptoms.json order): deterministic
        if var[j] <= 0:
            return None
        s = self.symptoms[j]
        return FollowUp(symptom=s, question=QUESTION_TEMPLATE.format(symptom=s))
