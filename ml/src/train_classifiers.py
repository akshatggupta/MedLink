"""P1.3 — train Decision Tree, Random Forest and XGBoost on the train split only.

Reads ``train.parquet`` / ``test.parquet`` written by ``prepare_data.py``. Nothing here ever
looks at test labels: the test matrix is only passed through the fitted models to store their
predictions (top-10 classes + probabilities) for ``eval_classifier.py``.

* Decision Tree: sklearn defaults (fully grown, gini), random_state=42.
* Random Forest: the exact model ``RandomForestClassifier(n_estimators=100, random_state=42)``
  would build, but grown tree by tree. With 773 classes every node stores a 773-float64 value
  row, so 100 fully grown trees do not fit in this machine's RAM. Each tree is built exactly as
  sklearn's ``_parallel_build_trees`` builds it (same per-tree seed drawn from
  ``RandomState(42)``, same bootstrap indices, same estimator params), its predict_proba on
  test is added to a running sum, and the tree is discarded. The average over 100 trees is
  sklearn's forest predict_proba. ``tests/test_classifier.py`` checks the equivalence on a small
  problem. The forest itself is not saved (the app ships XGBoost).
* XGBoost: multi:softprob, num_class=773, hist, max_depth=6, eta=0.3, up to 200 rounds with
  early stopping (10 rounds, mlogloss) on a 10 % stratified validation slice cut from train.
  The exported model is truncated to the best iteration and saved in native JSON.

Usage:
  python ml/src/train_classifiers.py [--corpus public|generated] [--models dt,rf,xgb]
  python ml/src/train_classifiers.py --time-rounds 5      # time 5 XGBoost rounds and exit
"""

from __future__ import annotations

import argparse
import inspect
import json
import platform
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import sklearn
from sklearn.base import clone
from sklearn.ensemble import RandomForestClassifier
from sklearn.ensemble._forest import _generate_sample_indices
from sklearn.model_selection import train_test_split
from sklearn.tree import DecisionTreeClassifier

sys.path.insert(0, str(Path(__file__).resolve().parent))
from vocab import N_DISEASES

REPO = Path(__file__).resolve().parents[2]
ARTIFACTS = REPO / "ml/artifacts"
PROCESSED = REPO / "ml/data/processed"
SEED = 42
TOPK = 10
NTHREAD = 6

XGB_PARAMS = {
    "objective": "multi:softprob",
    "num_class": N_DISEASES,
    "tree_method": "hist",
    "max_depth": 6,
    "learning_rate": 0.3,
    "eval_metric": "mlogloss",
    "seed": SEED,
    "nthread": NTHREAD,
}
XGB_MAX_ROUNDS = 200
XGB_EARLY_STOP = 10
XGB_VAL_FRACTION = 0.10
RF_N_ESTIMATORS = 100


def corpus_dirs(corpus: str, corpus_dir: Path | None) -> tuple[Path, Path]:
    """(processed data dir, model output dir)."""
    if corpus == "public":
        return corpus_dir or PROCESSED, ARTIFACTS
    d = corpus_dir or (PROCESSED / "generated")
    return d, d


def load_split(data_dir: Path, name: str) -> tuple[np.ndarray, np.ndarray]:
    df = pd.read_parquet(data_dir / f"{name}.parquet")
    cols = [c for c in df.columns if c not in ("label", "disease")]
    symptoms = json.loads((ARTIFACTS / "symptoms.json").read_text(encoding="utf-8"))
    assert cols == symptoms, "parquet columns must follow symptoms.json order"
    X = df[cols].to_numpy(dtype=np.uint8)
    y = df["label"].to_numpy(dtype=np.int64)
    return X, y


def topk(proba: np.ndarray, k: int = TOPK) -> tuple[np.ndarray, np.ndarray]:
    """Top-k class indices (ties -> lower index first, so column 0 == argmax) and probs."""
    idx = np.argsort(-proba, axis=1, kind="stable")[:, :k]
    return idx.astype(np.int16), np.take_along_axis(proba, idx, axis=1).astype(np.float32)


def save_preds(out: Path, proba: np.ndarray) -> None:
    idx, p = topk(proba)
    np.savez_compressed(out, top_idx=idx, top_prob=p)


def tree_value_bytes(tree) -> int:
    return int(tree.tree_.value.nbytes)


# ----------------------------------------------------------------------------- Decision Tree
def train_dt(Xtr, ytr, Xte, out_dir: Path) -> dict:
    t0 = time.time()
    dt = DecisionTreeClassifier(random_state=SEED)
    dt.fit(Xtr.astype(np.float32), ytr)
    fit_s = time.time() - t0
    proba = np.vstack([dt.predict_proba(Xte[i:i + 8192].astype(np.float32))
                       for i in range(0, len(Xte), 8192)])
    save_preds(out_dir / "preds_dt.npz", proba)
    info = {
        "model": "DecisionTreeClassifier",
        "params": dt.get_params(),
        "fit_seconds": fit_s,
        "node_count": int(dt.tree_.node_count),
        "depth": int(dt.get_depth()),
        "leaves": int(dt.get_n_leaves()),
        "value_array_bytes": tree_value_bytes(dt),
        "saved_model": None,
    }
    print(f"[dt] fit {fit_s:.1f}s nodes={info['node_count']} depth={info['depth']} "
          f"value_bytes={info['value_array_bytes']/1e6:.1f}MB", flush=True)
    return info


# ----------------------------------------------------------------------------- Random Forest
def rf_tree_seeds(random_state: int, n: int) -> list[int]:
    """Per-tree seeds exactly as RandomForestClassifier(random_state=...) draws them on fit."""
    rs = np.random.RandomState(random_state)
    return [int(rs.randint(np.iinfo(np.int32).max)) for _ in range(n)]


def rf_make_tree(rf: RandomForestClassifier, seed: int) -> DecisionTreeClassifier:
    tree = clone(rf.estimator if rf.estimator is not None else DecisionTreeClassifier())
    tree.set_params(**{p: getattr(rf, p) for p in rf.estimator_params})
    tree.set_params(random_state=seed)
    return tree


def rf_fit_tree(tree, X32: np.ndarray, y: np.ndarray) -> DecisionTreeClassifier:
    """Bootstrap exactly as sklearn's _parallel_build_trees (no sample_weight, max_samples=None)."""
    n = X32.shape[0]
    # scikit-learn >= 1.8 added a required ``sample_weight`` argument (None = uniform bootstrap,
    # the same randint draw as before); older versions take three arguments.
    if "sample_weight" in inspect.signature(_generate_sample_indices).parameters:
        indices = _generate_sample_indices(tree.random_state, n, n, None)
    else:
        indices = _generate_sample_indices(tree.random_state, n, n)
    w = np.bincount(indices, minlength=n).astype(np.float64)
    tree.fit(X32, y, sample_weight=w)
    return tree


def rf_streamed_proba(Xtr, ytr, Xte, n_estimators: int = RF_N_ESTIMATORS,
                      random_state: int = SEED, n_parallel: int = 2, log=print) -> tuple[np.ndarray, dict]:
    """Mean predict_proba over the n_estimators trees of RandomForestClassifier(random_state)."""
    rf = RandomForestClassifier(n_estimators=n_estimators, random_state=random_state)
    seeds = rf_tree_seeds(random_state, n_estimators)
    X32 = np.ascontiguousarray(Xtr, dtype=np.float32)
    Xte32 = np.ascontiguousarray(Xte, dtype=np.float32)
    n_classes = len(np.unique(ytr))
    acc = np.zeros((len(Xte), n_classes), dtype=np.float64)
    lock = threading.Lock()
    stats = {"nodes": [], "value_bytes": [], "fit_seconds": []}

    def one(i: int) -> None:
        t0 = time.time()
        tree = rf_fit_tree(rf_make_tree(rf, seeds[i]), X32, ytr)
        fs = time.time() - t0
        assert len(tree.classes_) == n_classes
        for s in range(0, len(Xte32), 4096):
            p = tree.predict_proba(Xte32[s:s + 4096])
            with lock:
                acc[s:s + 4096] += p
        with lock:
            stats["nodes"].append(int(tree.tree_.node_count))
            stats["value_bytes"].append(tree_value_bytes(tree))
            stats["fit_seconds"].append(fs)
            done = len(stats["nodes"])
        log(f"[rf] tree {i} done ({done}/{n_estimators}) fit {fs:.1f}s "
            f"nodes={tree.tree_.node_count} value={tree_value_bytes(tree)/1e6:.0f}MB")
        del tree

    with ThreadPoolExecutor(max_workers=n_parallel) as ex:
        list(ex.map(one, range(n_estimators)))
    acc /= n_estimators
    info = {
        "model": "RandomForestClassifier (streamed, exact sklearn construction)",
        "params": rf.get_params(),
        "tree_seeds_first5": seeds[:5],
        "trees_built_in_parallel": n_parallel,
        "node_count": {"min": min(stats["nodes"]), "mean": float(np.mean(stats["nodes"])),
                       "max": max(stats["nodes"])},
        "value_array_bytes_per_tree": {"mean": float(np.mean(stats["value_bytes"])),
                                       "max": max(stats["value_bytes"])},
        "estimated_bytes_all_trees": int(np.sum(stats["value_bytes"])),
        "fit_seconds_per_tree_mean": float(np.mean(stats["fit_seconds"])),
        "saved_model": None,
        "note": "100-tree forest too large for RAM (see estimated_bytes_all_trees); trees grown "
                "one at a time with sklearn's own seeds and bootstrap, test predict_proba "
                "accumulated, trees discarded. Model not saved (app ships XGBoost).",
    }
    return acc, info


def train_rf(Xtr, ytr, Xte, out_dir: Path, n_parallel: int) -> dict:
    t0 = time.time()
    proba, info = rf_streamed_proba(Xtr, ytr, Xte, n_parallel=n_parallel,
                                    log=lambda m: print(m, flush=True))
    info["fit_seconds"] = time.time() - t0
    save_preds(out_dir / "preds_rf.npz", proba)
    return info


# ----------------------------------------------------------------------------- XGBoost
def val_split(y: np.ndarray, seed: int = SEED, frac: float = XGB_VAL_FRACTION):
    """10 % stratified validation slice cut from train; classes with < 2 train rows stay in fit."""
    idx = np.arange(len(y))
    rare = np.bincount(y)[y] < 2
    fit, val = train_test_split(idx[~rare], test_size=frac, random_state=seed, stratify=y[~rare])
    return np.sort(np.concatenate([fit, idx[rare]])), np.sort(val)


def train_xgb(Xtr, ytr, Xte, out_dir: Path, max_rounds: int = XGB_MAX_ROUNDS,
              time_rounds: int | None = None, overrides: dict | None = None,
              early_stop: int = XGB_EARLY_STOP, label: str | None = None) -> dict:
    """``overrides``/``label`` train a separately named variant (xgb_model_<label>.json); the
    settings for a variant are chosen on the validation slice only (ml/src/tune_xgb.py)."""
    import xgboost as xgb

    XGB_PARAMS = {**globals()["XGB_PARAMS"], **(overrides or {})}  # noqa: N806 - local copy
    XGB_EARLY_STOP = early_stop  # noqa: N806
    suffix = f"_{label}" if label else ""

    fit_idx, val_idx = val_split(ytr)
    dfit = xgb.QuantileDMatrix(Xtr[fit_idx], label=ytr[fit_idx])
    dval = xgb.QuantileDMatrix(Xtr[val_idx], label=ytr[val_idx], ref=dfit)
    if time_rounds:
        t0 = time.time()
        xgb.train(XGB_PARAMS, dfit, num_boost_round=time_rounds, evals=[(dval, "val")], verbose_eval=1)
        dt = time.time() - t0
        print(f"[xgb] {time_rounds} rounds: {dt:.1f}s -> {dt/time_rounds:.1f}s/round; "
              f"{max_rounds} rounds ~ {dt/time_rounds*max_rounds/3600:.2f}h", flush=True)
        return {"time_rounds": time_rounds, "seconds": dt}
    t0 = time.time()
    evals_result: dict = {}
    booster = xgb.train(
        XGB_PARAMS, dfit, num_boost_round=max_rounds, evals=[(dval, "val")],
        early_stopping_rounds=XGB_EARLY_STOP, evals_result=evals_result, verbose_eval=1,
    )
    fit_s = time.time() - t0
    best = int(booster.best_iteration)
    rounds_run = booster.num_boosted_rounds()
    final = booster[: best + 1]
    model_path = out_dir / f"xgb_model{suffix}.json"
    final.save_model(model_path)
    proba = final.predict(xgb.DMatrix(Xte))
    save_preds(out_dir / f"preds_xgb{suffix}.npz", proba)
    info = {
        "model": "xgboost.Booster",
        "params": XGB_PARAMS,
        "overrides_vs_paper_defaults": overrides or {},
        "max_rounds": max_rounds,
        "early_stopping_rounds": XGB_EARLY_STOP,
        "validation": "10 % stratified slice cut from train (random_state=42); "
                      "classes with < 2 train rows kept in the fit part",
        "fit_rows": len(fit_idx),
        "val_rows": len(val_idx),
        "rounds_run": int(rounds_run),
        "best_iteration": best,
        "trees_in_saved_model": int(final.num_boosted_rounds() * N_DISEASES),
        "best_val_mlogloss": float(evals_result["val"]["mlogloss"][best]),
        "val_mlogloss_curve": [float(v) for v in evals_result["val"]["mlogloss"]],
        "fit_seconds": fit_s,
        "seconds_per_round": fit_s / rounds_run,
        "saved_model": str(model_path.relative_to(REPO)),
        "saved_model_bytes": model_path.stat().st_size,
        "full_config": json.loads(final.save_config()),
        "note": "model trained on the 90 % fit part (not refit on full train), truncated to the "
                "best iteration before saving",
    }
    print(f"[xgb] fit {fit_s:.0f}s rounds_run={rounds_run} best={best} "
          f"val_mlogloss={info['best_val_mlogloss']:.5f}", flush=True)
    return info


def diagnose_xgb(Xtr, ytr, out_path: Path, rounds: int) -> dict:
    """Diagnostic only (no model saved): the shared XGB settings for ``rounds`` rounds, logging the
    fit-slice AND val-slice mlogloss and the size of the leaf values per round. Used to tell
    optimisation divergence (fit loss rises) from overfitting (only val loss rises)."""
    import xgboost as xgb

    fit_idx, val_idx = val_split(ytr)
    dfit = xgb.QuantileDMatrix(Xtr[fit_idx], label=ytr[fit_idx])
    dval = xgb.QuantileDMatrix(Xtr[val_idx], label=ytr[val_idx], ref=dfit)
    res: dict = {}
    b = xgb.train(XGB_PARAMS, dfit, num_boost_round=rounds, evals=[(dfit, "fit"), (dval, "val")],
                  evals_result=res, verbose_eval=1)
    dump = b.get_dump(dump_format="json")
    out = {"params": XGB_PARAMS, "rounds": []}
    for r in range(rounds):
        leaves: list[float] = []

        def walk(n):
            if "leaf" in n:
                leaves.append(n["leaf"])
            else:
                for c in n["children"]:
                    walk(c)

        for t in dump[r * N_DISEASES:(r + 1) * N_DISEASES]:
            walk(json.loads(t))
        a = np.abs(np.array(leaves))
        out["rounds"].append({"round": r, "fit_mlogloss": res["fit"]["mlogloss"][r],
                              "val_mlogloss": res["val"]["mlogloss"][r],
                              "max_abs_leaf": float(a.max()), "p99_abs_leaf": float(np.percentile(a, 99))})
        print(out["rounds"][-1], flush=True)
    out_path.write_text(json.dumps(out, indent=1), encoding="utf-8")
    return out


def library_versions() -> dict:
    import xgboost

    return {"python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__,
            "scikit-learn": sklearn.__version__, "xgboost": xgboost.__version__}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--corpus", choices=["public", "generated"], default="public")
    ap.add_argument("--corpus-dir", type=Path, default=None)
    ap.add_argument("--models", default="xgb,dt,rf")
    ap.add_argument("--rf-parallel", type=int, default=2, help="RF trees grown at once (RAM bound)")
    ap.add_argument("--xgb-max-rounds", type=int, default=XGB_MAX_ROUNDS)
    ap.add_argument("--time-rounds", type=int, default=None)
    ap.add_argument("--xgb-set", nargs="*", default=[], metavar="KEY=VALUE",
                    help="override XGBoost settings for a labelled variant, e.g. max_depth=3")
    ap.add_argument("--xgb-early-stop", type=int, default=XGB_EARLY_STOP)
    ap.add_argument("--xgb-label", default=None,
                    help="variant name: writes xgb_model_<label>.json / preds_xgb_<label>.npz")
    ap.add_argument("--diagnose-rounds", type=int, default=None,
                    help="log fit/val mlogloss + leaf sizes for N rounds to xgb_diagnostic.json; no model")
    args = ap.parse_args()
    if getattr(args, "corpus_dir", None) is not None:
        args.corpus_dir = args.corpus_dir.resolve()
    np.random.seed(SEED)

    data_dir, out_dir = corpus_dirs(args.corpus, args.corpus_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    Xtr, ytr = load_split(data_dir, "train")
    assert len(np.unique(ytr)) == N_DISEASES
    if args.diagnose_rounds:
        diagnose_xgb(Xtr, ytr, data_dir / "xgb_diagnostic.json", args.diagnose_rounds)
        return
    if args.time_rounds:
        train_xgb(Xtr, ytr, None, out_dir, args.xgb_max_rounds, args.time_rounds)
        return
    Xte, _ = load_split(data_dir, "test")  # labels deliberately discarded here

    log_path = data_dir / "train_log.json"
    log = json.loads(log_path.read_text()) if log_path.exists() else {}
    log.update({"corpus": args.corpus, "seed": SEED, "train_rows": len(ytr),
                "libraries": library_versions(), "machine": platform.platform()})
    for m in [s.strip() for s in args.models.split(",") if s.strip()]:
        started = time.strftime("%Y-%m-%dT%H:%M:%S")
        if m == "dt":
            info = train_dt(Xtr, ytr, Xte, data_dir)
        elif m == "rf":
            info = train_rf(Xtr, ytr, Xte, data_dir, args.rf_parallel)
        elif m == "xgb":
            if args.xgb_set and not args.xgb_label:
                raise SystemExit("--xgb-set needs --xgb-label (the default-settings model is kept)")
            overrides = {k: json.loads(v) for k, v in (kv.split("=", 1) for kv in args.xgb_set)}
            info = train_xgb(Xtr, ytr, Xte, out_dir, args.xgb_max_rounds, overrides=overrides,
                             early_stop=args.xgb_early_stop, label=args.xgb_label)
            pname = f"preds_xgb_{args.xgb_label}.npz" if args.xgb_label else "preds_xgb.npz"
            if out_dir != data_dir:  # keep all predictions beside the split
                (out_dir / pname).replace(data_dir / pname)
            if args.xgb_label:
                m = f"xgb_{args.xgb_label}"
        else:
            raise SystemExit(f"unknown model {m}")
        info["started"] = started
        log[m] = info
        log_path.write_text(json.dumps(log, indent=1, default=str), encoding="utf-8")
    print(f"wrote {log_path}")


if __name__ == "__main__":
    main()
