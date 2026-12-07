import json
import sys
import time
from pathlib import Path

import numpy as np
import pytest
from sklearn.ensemble import RandomForestClassifier

ML = Path(__file__).resolve().parents[1]
REPO = ML.parent
sys.path.insert(0, str(ML / "src"))
from train_classifiers import rf_streamed_proba, topk  # noqa: E402

MODEL = REPO / "ml/artifacts/xgb_model.json"
SYMPTOMS = json.loads((REPO / "ml/artifacts/symptoms.json").read_text())


def test_streamed_rf_equals_sklearn_forest():
    rng = np.random.default_rng(1)
    y = rng.integers(0, 12, size=600)
    X = (rng.random((600, 25)) < 0.15 + 0.05 * (y[:, None] % 5 == np.arange(25) % 5)).astype(np.uint8)
    Xte = (rng.random((150, 25)) < 0.2).astype(np.uint8)
    ref = RandomForestClassifier(n_estimators=12, random_state=42).fit(X, y).predict_proba(Xte)
    got, _ = rf_streamed_proba(X, y, Xte, n_estimators=12, random_state=42, n_parallel=3, log=lambda m: None)
    np.testing.assert_allclose(got, ref, rtol=0, atol=1e-12)


def test_topk_column0_is_argmax_with_ties():
    p = np.array([[0.2, 0.4, 0.4, 0.0], [0.25, 0.25, 0.25, 0.25]])
    idx, _ = topk(p, 3)
    assert idx[:, 0].tolist() == np.argmax(p, axis=1).tolist() == [1, 0]


def vec(names):
    x = np.zeros((1, 377), dtype=np.float32)
    for n in names:
        x[0, SYMPTOMS.index(n)] = 1
    return x


@pytest.mark.skipif(not MODEL.exists(), reason="run train_classifiers.py first")
def test_xgb_artifact_inference():
    import pandas as pd
    import xgboost as xgb

    t0 = time.perf_counter()
    booster = xgb.Booster()
    booster.load_model(MODEL)
    assert time.perf_counter() - t0 < 10
    for names in (["cough", "sore throat", "nasal congestion"],
                  ["sharp chest pain", "shortness of breath", "palpitations"],
                  ["anxiety and nervousness", "depression", "insomnia"]):
        p = booster.predict(xgb.DMatrix(vec(names)))  # latency is measured by eval_classifier.py
        assert p.shape == (1, 773)
        assert abs(float(p.sum()) - 1.0) < 1e-4 and (p >= 0).all()
    # a train row whose vector carries a single label in train gets that label in the top 5
    train = pd.read_parquet(REPO / "ml/data/processed/train.parquet")
    X = train[SYMPTOMS].to_numpy(dtype=np.uint8)
    y = train["label"].to_numpy()
    keys = [r.tobytes() for r in np.packbits(X, axis=1)]
    labels: dict = {}
    for k, lab in zip(keys, y):
        labels.setdefault(k, set()).add(lab)
    i = next(j for j in range(len(y)) if len(labels[keys[j]]) == 1 and X[j].sum() >= 3)
    p = booster.predict(xgb.DMatrix(X[i:i + 1].astype(np.float32)))[0]
    assert y[i] in np.argsort(-p)[:5]
