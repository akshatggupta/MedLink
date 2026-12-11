"""Stage 2 — XGBoost over the 377-bit vector, Eq. 2 (P5.11).

P(d | x) = f_XGB(x)_d for d = 1..773; D_k = top-k. The model is the native XGBoost JSON
written by P1 (multi:softprob; class index = position in diseases.json). The classifier
only ever receives a 0/1 vector of length 377 — never text (the paper's hard separation);
``validate_x`` enforces that on every call.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from app.pipeline.contracts import Prediction


class InvalidVector(ValueError):
    pass


def validate_x(x: object, n_features: int) -> np.ndarray:
    if not isinstance(x, np.ndarray):
        raise InvalidVector("x must be a numpy array")
    if x.shape != (n_features,):
        raise InvalidVector(f"x must have shape ({n_features},), got {x.shape}")
    if not np.isin(x, (0, 1)).all():
        raise InvalidVector("x must contain only 0 and 1")
    return x.astype(np.float32)


class XGBClassifier:
    """Wraps an ``xgboost.Booster``; thread count kept small (shared machine, one request)."""

    def __init__(self, model_path: Path, diseases: list[str], n_features: int, nthread: int = 2):
        import xgboost as xgb

        if not Path(model_path).exists():
            raise FileNotFoundError(f"XGBoost model not found: {model_path}")
        self.booster = xgb.Booster()
        self.booster.load_model(str(model_path))
        self.booster.set_param({"nthread": nthread})
        self.diseases = diseases
        self.n_features = n_features
        n_feat_model = self.booster.num_features()
        if n_feat_model != n_features:
            raise ValueError(f"model expects {n_feat_model} features, vocabulary has {n_features}")
        # class count check: predict on zeros once
        probe = self._raw(np.zeros(n_features, dtype=np.float32))
        if probe.shape[0] != len(diseases):
            raise ValueError(f"model has {probe.shape[0]} classes, diseases.json has {len(diseases)}")

    def _raw(self, xf: np.ndarray) -> np.ndarray:
        out = self.booster.inplace_predict(xf.reshape(1, -1))
        return np.asarray(out, dtype=np.float64).reshape(-1)

    def predict_proba(self, x: np.ndarray) -> np.ndarray:
        return self._raw(validate_x(x, self.n_features))

    def top_k(self, x: np.ndarray, k: int = 5) -> list[Prediction]:
        probs = self.predict_proba(x)
        return top_k_from_probs(probs, self.diseases, k)


def top_k_from_probs(probs: np.ndarray, diseases: list[str], k: int) -> list[Prediction]:
    # stable: ties broken by disease index (diseases.json order)
    order = np.argsort(-probs, kind="stable")[:k]
    return [Prediction(disease=diseases[i], probability=float(probs[i])) for i in order]
