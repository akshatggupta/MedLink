"""Eq. 1 matcher (P2.1-P2.4).

Uses the built index in ml/artifacts when it is up to date with symptom_aliases.csv;
otherwise builds it once into a temporary directory with the ONNX embedder.
"""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import shutil
import tempfile
from collections import Counter
from functools import lru_cache
from pathlib import Path

import numpy as np
import pytest

from app.pipeline.contracts import MatchResult
from app.pipeline.embedding import get_embedder
from app.pipeline.matcher import DEFAULT_MARGIN, SymptomMatcher

REPO = Path(__file__).resolve().parents[3]
ART = REPO / "ml/artifacts"
ALIASES = REPO / "ml/data/tables/symptom_aliases.csv"
SYMPTOMS = json.loads((ART / "symptoms.json").read_text(encoding="utf-8"))


def _index_is_fresh(art: Path) -> bool:
    idx = art / "alias_index.json"
    if not (
        idx.exists()
        and (art / "symptom_embeddings.npy").exists()
        and (art / "alias_embeddings.npy").exists()
    ):
        return False
    meta = json.loads(idx.read_text(encoding="utf-8"))
    return meta.get("aliases_csv_sha256") == hashlib.sha256(ALIASES.read_bytes()).hexdigest()


@lru_cache(maxsize=1)
def artifacts_dir() -> Path:
    if _index_is_fresh(ART):
        return ART
    spec = importlib.util.spec_from_file_location(
        "build_symptom_index", REPO / "ml/src/build_symptom_index.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    tmp = Path(tempfile.mkdtemp(prefix="symidx_"))
    shutil.copy(ART / "symptoms.json", tmp / "symptoms.json")
    mod.build_index(tmp, ALIASES, "onnx")
    return tmp


@lru_cache(maxsize=1)
def get_matcher() -> SymptomMatcher:
    return SymptomMatcher(artifacts_dir(), get_embedder("onnx"), tau=0.70)


# ---------- alias table ----------
def test_alias_rows_use_canonical_names_and_cover_every_symptom():
    with open(ALIASES, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert rows and set(rows[0]) == {"symptom", "alias"}
    known = set(SYMPTOMS)
    unknown = {r["symptom"] for r in rows} - known
    assert not unknown, f"alias rows for unknown symptoms: {sorted(unknown)[:5]}"
    counts = Counter(r["symptom"] for r in rows if r["alias"].strip())
    too_few = [s for s in SYMPTOMS if counts[s] < 2]
    assert not too_few, f"symptoms with < 2 aliases: {too_few[:5]}"
    assert max(counts.values()) <= 5


def test_matcher_cases_file_is_valid():
    with open(REPO / "ml/data/tables/matcher_cases.csv", encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) >= 80
    known = set(SYMPTOMS)
    for r in rows:
        exp = r["expected_symptom_or_none"]
        assert exp == "none" or exp in known, exp
    assert any(
        r["phrase"] == "my head hurts" and r["expected_symptom_or_none"] == "headache" for r in rows
    )


# ---------- index artefacts ----------
def test_index_shapes():
    art = artifacts_dir()
    names = np.load(art / "symptom_embeddings.npy")
    assert names.shape == (377, 384) and names.dtype == np.float32
    assert np.allclose(np.linalg.norm(names, axis=1), 1.0, atol=1e-5)
    idx = json.loads((art / "alias_index.json").read_text(encoding="utf-8"))
    assert np.load(art / "alias_embeddings.npy").shape == (len(idx["aliases"]), 384)


# ---------- Eq. 1 behaviour with the real embedder ----------
def test_paper_example_my_head_hurts():
    res = get_matcher().match(["my head hurts"])
    assert isinstance(res, MatchResult)
    assert res.x.shape == (377,) and res.x.dtype == np.uint8
    assert res.x[SYMPTOMS.index("headache")] == 1
    ev = {e.symptom: e for e in res.evidence}
    assert ev["headache"].score >= 0.70 and ev["headache"].phrase == "my head hurts"


def test_negation_does_not_set_fever():
    m = get_matcher()
    for p in ["no fever", "I don't have a fever", "denies fever", "without fever"]:
        assert m.match([p]).x[SYMPTOMS.index("fever")] == 0, p
    assert m.match(["fever"]).x[SYMPTOMS.index("fever")] == 1


def test_negation_keeps_the_positive_part():
    res = get_matcher().match(["my head hurts but no fever"])
    assert res.x[SYMPTOMS.index("headache")] == 1
    assert res.x[SYMPTOMS.index("fever")] == 0


@pytest.mark.parametrize(
    "text", ["how do I learn guitar", "draw a heart-shaped box", "what is the capital of France"]
)
def test_off_topic_matches_nothing(text):
    res = get_matcher().match([text])
    assert res.x.sum() == 0 and res.evidence == []


def test_empty_and_negated_only_input():
    m = get_matcher()
    for phrases in ([], [""], ["no fever", "not coughing"]):
        res = m.match(phrases)
        assert res.x.shape == (377,) and res.x.dtype == np.uint8 and res.x.sum() == 0


def test_tau_default_is_paper_value():
    import inspect

    assert inspect.signature(SymptomMatcher.__init__).parameters["tau"].default == 0.70


# ---------- per-phrase competition margin (refinement of Eq. 1) ----------
def test_sore_throat_does_not_set_throat_swelling():
    res = get_matcher().match(["a sore throat"])
    assert res.x[SYMPTOMS.index("sore throat")] == 1
    assert res.x[SYMPTOMS.index("throat swelling")] == 0


def test_margin_only_removes_bits():
    m = get_matcher()
    for phrases in (
        ["my stomach hurts"],
        ["a sore throat", "dry cough", "fever"],
        ["my legs are swollen"],
        ["my head hurts"],
    ):
        clean, per = m.scores(phrases)
        literal = m.decide(clean, per, margin=None).x
        refined = m.decide(clean, per).x
        assert np.all(refined <= literal) and refined.sum() >= 1
    clean, per = m.scores(["my stomach hurts"])
    assert m.decide(clean, per, margin=None).x.sum() > m.decide(clean, per).x.sum()


def test_default_margin_matches_report():
    report = REPO / "ml/reports/matcher.json"
    if not report.exists():
        pytest.skip("ml/reports/matcher.json not generated")
    sel = json.loads(report.read_text(encoding="utf-8"))["margin_selection"]
    assert sel["chosen_margin"] == DEFAULT_MARGIN


# ---------- Eq. 1 logic with a fake embedder (no model) ----------
class _FakeEmbedder:
    """Maps known strings to fixed unit vectors; one encode call per match()."""

    def __init__(self, table: dict[str, np.ndarray]):
        self.table = table
        self.calls = 0

    def encode(self, texts):
        self.calls += 1
        return np.stack([self.table[t] for t in texts]).astype(np.float32)


def test_eq1_threshold_and_single_batch(tmp_path):
    e = np.eye(4, dtype=np.float32)
    syms = ["a", "b", "c"]
    (tmp_path / "symptoms.json").write_text(json.dumps(syms))
    np.save(tmp_path / "symptom_embeddings.npy", e[:3])
    np.save(tmp_path / "alias_embeddings.npy", e[3:4])  # alias of "c" = axis 3
    (tmp_path / "alias_index.json").write_text(json.dumps({"aliases": [[2, "cee"]]}))
    v_hit = np.array([0.8, 0.6, 0, 0], dtype=np.float32)  # cos 0.8 with a, 0.6 with b
    v_alias = np.array([0, 0, 0, 1], dtype=np.float32)
    fake = _FakeEmbedder({"p1": v_hit, "p2": v_alias})
    res = SymptomMatcher(tmp_path, fake, tau=0.70).match(["p1", "p2", "no p3"])
    assert fake.calls == 1
    assert res.x.tolist() == [1, 0, 1]
    assert {(ev.phrase, ev.symptom) for ev in res.evidence} == {("p1", "a"), ("p2", "c")}


def test_margin_rule_with_fake_embedder(tmp_path):
    e = np.eye(3, dtype=np.float32)
    (tmp_path / "symptoms.json").write_text(json.dumps(["a", "b", "c"]))
    np.save(tmp_path / "symptom_embeddings.npy", e)
    np.save(tmp_path / "alias_embeddings.npy", np.zeros((0, 3), dtype=np.float32))
    (tmp_path / "alias_index.json").write_text(json.dumps({"aliases": []}))
    v = np.array([0.80, 0.74, 0.0], dtype=np.float32)  # a best, b within 0.06, both >= tau
    p2 = np.array([0.0, 0.75, 0.66], dtype=np.float32)  # b is p2's own best
    fake = _FakeEmbedder({"p1": v, "p2": p2})
    assert SymptomMatcher(tmp_path, fake, margin=None).match(["p1"]).x.tolist() == [1, 1, 0]
    assert SymptomMatcher(tmp_path, fake, margin=0.02).match(["p1"]).x.tolist() == [1, 0, 0]
    assert SymptomMatcher(tmp_path, fake, margin=0.08).match(["p1"]).x.tolist() == [1, 1, 0]
    # b loses on p1 but wins p2 outright -> kept
    assert SymptomMatcher(tmp_path, fake, margin=0.02).match(["p1", "p2"]).x.tolist() == [1, 1, 0]
