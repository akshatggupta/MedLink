import json
import sys
from pathlib import Path

import numpy as np
import pytest

ML = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ML / "src"))
from prepare_data import (
    ceiling_stats,
    dedup,
    row_keys,
    stratified_split,
    symptom_given_disease,
)

REPO = ML.parent


def toy():
    X = np.array([[1, 0, 1], [1, 0, 1], [1, 0, 1], [0, 1, 0], [0, 1, 1], [0, 0, 1]], dtype=np.uint8)
    y = np.array([0, 0, 1, 1, 2, 2])
    return X, y


def test_dedup_removes_exact_pairs_only():
    X, y = toy()
    keep = dedup(X, y)
    assert keep.tolist() == [0, 2, 3, 4, 5]  # row 1 is an exact copy of row 0; row 2 conflicts, kept


def test_ceiling_counts_conflicting_vectors():
    X, y = toy()
    keep = dedup(X, y)
    c = ceiling_stats(X[keep], y[keep])
    assert c["unique_x"] == 4 and c["x_with_conflicting_labels"] == 1
    assert c["accuracy_ceiling"] == pytest.approx(4 / 5)


def test_split_rare_classes_train_only_and_disjoint():
    rng = np.random.default_rng(0)
    y = np.r_[np.repeat(np.arange(20), 10), [20, 21]]  # classes 20, 21 have one row
    X = rng.integers(0, 2, size=(len(y), 30)).astype(np.uint8)
    tr, te, n_single = stratified_split(y)
    assert n_single == 2
    assert set(np.flatnonzero(y >= 20)) <= set(tr)
    assert not set(tr) & set(te) and len(tr) + len(te) == len(y)
    assert set(np.unique(y[te])) == set(range(20))
    assert not np.intersect1d(row_keys(X[tr], y[tr]), row_keys(X[te], y[te])).size


def test_symptom_given_disease():
    X, y = toy()
    p = symptom_given_disease(X, y, 3)
    assert p.shape == (3, 3)
    np.testing.assert_allclose(p[1], [0.5, 0.5, 0.5])
    np.testing.assert_allclose(p[2], [0.0, 0.5, 1.0])


@pytest.mark.skipif(not (REPO / "ml/reports/dataset_summary.json").exists(), reason="run prepare_data.py first")
def test_public_summary_matches_planning_count():
    s = json.loads((REPO / "ml/reports/dataset_summary.json").read_text())
    assert s["rows_raw"] == 246945 and s["rows_after_dedup"] == 189647
    assert s["features"] == 377 and s["classes"] == 773
    assert s["class_sizes_after_dedup"]["lt2"] == 46
    assert s["split"]["xy_pairs_in_both_splits"] == 0
    assert s["ceiling_after_dedup"]["accuracy_ceiling_numerator"] == 169888


@pytest.mark.skipif(not (REPO / "ml/artifacts/symptom_given_disease.npy").exists(), reason="run prepare_data.py first")
def test_symptom_given_disease_artifact_shape():
    p = np.load(REPO / "ml/artifacts/symptom_given_disease.npy")
    assert p.shape == (773, 377) and p.min() >= 0 and p.max() <= 1
    assert (p.sum(axis=1) > 0).all()
