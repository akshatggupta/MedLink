"""Stage 2 wrapper: native XGBoost JSON, 377-bit input only, top-k ordering."""

import numpy as np
import pytest

from app.pipeline.classifier import InvalidVector, XGBClassifier, top_k_from_probs, validate_x
from tests.fakes import DISEASES, N, train_tiny_xgb


@pytest.fixture(scope="module")
def clf(tmp_path_factory):
    path = train_tiny_xgb(tmp_path_factory.mktemp("xgb") / "xgb_model.json")
    return XGBClassifier(path, DISEASES, N)


def test_predict_proba_shape_and_sum(clf):
    x = np.zeros(N, dtype=np.uint8)
    x[:3] = 1
    p = clf.predict_proba(x)
    assert p.shape == (len(DISEASES),)
    assert abs(p.sum() - 1.0) < 1e-5


def test_top_k_sorted_and_named(clf):
    x = np.zeros(N, dtype=np.uint8)
    x[3:6] = 1  # informative block of class 1
    top = clf.top_k(x, k=5)
    assert len(top) == 5
    assert [t.probability for t in top] == sorted((t.probability for t in top), reverse=True)
    assert top[0].disease == DISEASES[1]
    assert sum(t.probability for t in top) <= 1.0 + 1e-6


@pytest.mark.parametrize("bad", [
    np.zeros(N - 1, dtype=np.uint8),
    np.zeros((1, N), dtype=np.uint8),
    np.full(N, 2, dtype=np.uint8),
    np.full(N, 0.5),
    [0] * N,
    "fever and cough",
])
def test_rejects_anything_but_a_377_bit_vector(clf, bad):
    with pytest.raises(InvalidVector):
        clf.predict_proba(bad)


def test_validate_accepts_bool_and_int():
    validate_x(np.zeros(N, dtype=bool), N)
    validate_x(np.ones(N, dtype=np.int64), N)


def test_wrong_class_count_is_detected(tmp_path):
    path = train_tiny_xgb(tmp_path / "m.json")
    with pytest.raises(ValueError, match="classes"):
        XGBClassifier(path, DISEASES + ["extra"], N)


def test_missing_model_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        XGBClassifier(tmp_path / "nope.json", DISEASES, N)


def test_tie_break_is_stable():
    probs = np.array([0.2, 0.4, 0.2, 0.2])
    top = top_k_from_probs(probs, ["a", "b", "c", "d"], 3)
    assert [t.disease for t in top] == ["b", "a", "c"]
