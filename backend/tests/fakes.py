"""Test doubles for the pipeline stages, plus a tiny XGBoost trained on random data.

The fakes implement the shared contracts (app/pipeline/contracts.py) so the orchestrator can
be tested without the real artefacts (which other phases build). Real-stage integration is
covered in tests/test_integration_real_pipeline.py when the artefacts exist.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from app.config import REPO_ROOT, Settings
from app.pipeline.classifier import validate_x
from app.pipeline.contracts import Evidence, Hits, MatchResult, Prediction, RedFlag, Source, SpecialtyRow
from app.pipeline.orchestrator import Components

SYMPTOMS: list[str] = json.loads((REPO_ROOT / "ml/artifacts/symptoms.json").read_text("utf-8"))
ALL_DISEASES: list[str] = json.loads((REPO_ROOT / "ml/artifacts/diseases.json").read_text("utf-8"))
N = len(SYMPTOMS)

# A handful of real disease names for the tiny model (label index = position in this list).
DISEASES = [d for d in ("common cold", "flu", "migraine", "acute bronchitis", "gastritis",
                        "panic disorder", "strep throat", "pneumonia") if d in ALL_DISEASES]
assert len(DISEASES) >= 6, DISEASES


class FakeMatcher:
    """Eq. 1 stand-in: a phrase matches symptom j when the symptom name occurs in it."""

    tau = 0.70

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def match(self, phrases: list[str]) -> MatchResult:
        self.calls.append(list(phrases))
        x = np.zeros(N, dtype=np.uint8)
        ev = []
        for p in phrases:
            low = p.lower()
            for j, s in enumerate(SYMPTOMS):
                if len(s) > 3 and s in low and not x[j]:
                    x[j] = 1
                    ev.append(Evidence(phrase=p, symptom=s, score=0.9))
        return MatchResult(x=x, evidence=ev)


class SpyClassifier:
    """Wraps a real classifier and records every x it receives."""

    def __init__(self, inner) -> None:
        self.inner = inner
        self.seen: list[np.ndarray] = []

    def predict_proba(self, x):
        self.seen.append(np.array(x, copy=True))
        validate_x(x, N)
        return self.inner.predict_proba(x)

    def top_k(self, x, k=5):
        self.seen.append(np.array(x, copy=True))
        validate_x(x, N)
        return self.inner.top_k(x, k)


class FakeRetriever:
    min_sim = 0.40

    def __init__(self, best: float = 0.62) -> None:
        self.best = best
        self.queries: list[str] = []

    def search(self, text: str, m: int = 3) -> Hits:
        self.queries.append(text)
        if self.best <= 0:
            return Hits(passages=[], sources=[], best=0.0, sufficient=False)
        passages = [f"Passage {i + 1}: rest and fluids help many minor illnesses." for i in range(m)]
        sources = [Source(title=f"Topic {i + 1}", url=f"https://medlineplus.gov/t{i + 1}.html",
                          similarity=self.best - 0.01 * i) for i in range(m)]
        return Hits(passages=passages, sources=sources, best=self.best,
                    sufficient=self.best >= self.min_sim)


class FakeRedFlags:
    def check(self, text: str, matched_symptoms: list[str]) -> RedFlag:
        t = text.lower()
        if "kill myself" in t or "end my life" in t:
            return RedFlag(level="emergency", kind="self_harm", reasons=("self_harm",))
        if ("chest pain" in t or "can't breathe" in t or "sharp chest pain" in matched_symptoms
                or "shortness of breath" in matched_symptoms):
            return RedFlag(level="emergency", kind="hospital", reasons=("chest_or_breath",))
        return RedFlag(level=None, kind=None)


class FakeSpecialty:
    def lookup(self, disease: str) -> SpecialtyRow:
        spec = {"migraine": "Neurology", "gastritis": "Gastroenterology",
                "panic disorder": "Psychiatry", "pneumonia": "Pulmonology"}.get(disease, "General Physician")
        urg = "urgent" if disease == "pneumonia" else ("self_care" if disease == "common cold" else "routine")
        return SpecialtyRow(disease=disease, specialty=spec, urgency=urg, self_care_ok=urg == "self_care")


class FakeRouter:
    """LLM router double. ``explain_text`` is what the 'model' says; None = provider failure."""

    def __init__(self, phrases: list[str] | None = None, explain_text: str | None = "",
                 extract_fails: bool = False, raise_on_explain: bool = False) -> None:
        self.phrases = phrases
        self.explain_text = explain_text
        self.extract_fails = extract_fails
        self.raise_on_explain = raise_on_explain
        self.extract_calls = 0
        self.explain_calls = 0

    async def extract(self, complaint: str):
        self.extract_calls += 1
        if self.extract_fails:
            return None, "none"
        if self.phrases is not None:
            return list(self.phrases), "mock"
        return [p.strip() for p in complaint.replace(" and ", ",").split(",") if p.strip()], "mock"

    async def explain(self, complaint, candidates, passages):
        self.explain_calls += 1
        if self.raise_on_explain:
            raise RuntimeError("provider down")
        if self.explain_text is None:
            return None, "none"
        text = self.explain_text or (
            "These are possibilities to discuss with a doctor, based on the passages provided.")
        return text, "mock"


class FakeFollowUp:
    def __init__(self) -> None:
        from app.pipeline.followup import FollowUpPolicy

        rng = np.random.default_rng(0)
        p = (rng.random((len(DISEASES), N)) < 0.1).astype(np.float32)
        self.inner = FollowUpPolicy(p, SYMPTOMS, DISEASES)

    def next_question(self, x, preds, asked):
        return self.inner.next_question(x, preds, asked)


def train_tiny_xgb(path: Path, n_rows: int = 400, seed: int = 0) -> Path:
    """multi:softprob over len(DISEASES) classes and 377 binary features, random data."""
    import xgboost as xgb

    rng = np.random.default_rng(seed)
    y = np.arange(n_rows) % len(DISEASES)
    x = (rng.random((n_rows, N)) < 0.03).astype(np.float32)
    # make a few features informative so top-1 is stable
    for c in range(len(DISEASES)):
        x[y == c, c * 3: c * 3 + 3] = 1
    d = xgb.DMatrix(x, label=y)
    booster = xgb.train({"objective": "multi:softprob", "num_class": len(DISEASES), "max_depth": 3,
                         "eta": 0.5, "nthread": 2, "verbosity": 0}, d, num_boost_round=8)
    booster.save_model(str(path))
    return path


def make_components(settings: Settings, model_path: Path, *, router=None, retriever=None,
                    followup=True) -> Components:
    from app.pipeline.classifier import XGBClassifier

    clf = SpyClassifier(XGBClassifier(model_path, DISEASES, N))
    return Components(
        settings=settings, symptoms=SYMPTOMS, diseases=DISEASES, red_flags=FakeRedFlags(),
        matcher=FakeMatcher(), classifier=clf,
        retriever=retriever if retriever is not None else FakeRetriever(),
        specialty_table=FakeSpecialty(), llm=router if router is not None else FakeRouter(),
        followup=FakeFollowUp() if followup else None,
    )


def predictions_for(clf, x) -> list[Prediction]:
    return clf.inner.top_k(x, 5)
