"""Short XGBoost trials on the validation slice only (the test split is never loaded).

Each named configuration is trained for a fixed number of rounds on the same fit/validation
slice that train_classifiers.py uses (10 % stratified, seed 42). Per round it logs validation
mlogloss and validation error, so settings are compared without touching the test split.
Results are appended to <data_dir>/xgb_trials.json.

Usage: python ml/src/tune_xgb.py --configs base,mcw0 --rounds 12 [--corpus public|generated]
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

from train_classifiers import XGB_PARAMS, corpus_dirs, load_split, val_split

M0 = {"min_child_weight": 0}
CONFIGS: dict[str, dict] = {
    "base": {},
    # softmax hessians are ~1/773 per row, so the default min_child_weight=1 blocks splits on
    # small classes; shallower trees suit the near-additive structure of the symptom data
    "d6_m0": {**M0},
    "d4_m0": {**M0, "max_depth": 4},
    "d3_m0": {**M0, "max_depth": 3},
    "d2_m0": {**M0, "max_depth": 2},
    "d1_m0": {**M0, "max_depth": 1},
    "d1_m0_e6": {**M0, "max_depth": 1, "learning_rate": 0.6},
    "d1_m0_e10": {**M0, "max_depth": 1, "learning_rate": 1.0},
    "d1_m0_s3": {**M0, "max_depth": 1, "subsample": 0.3},
    "d1_m0_s5": {**M0, "max_depth": 1, "subsample": 0.5},
    "d3": {"max_depth": 3},
    "d2": {"max_depth": 2},
    "d3_m0_e1": {**M0, "max_depth": 3, "learning_rate": 0.1},
    "d2_m0_e1": {**M0, "max_depth": 2, "learning_rate": 0.1},
    "d3_m0_mds5": {**M0, "max_depth": 3, "max_delta_step": 5},
    "d3_m0_sub": {**M0, "max_depth": 3, "subsample": 0.8, "colsample_bynode": 0.5},
    "d2_m0_sub": {**M0, "max_depth": 2, "subsample": 0.8, "colsample_bynode": 0.5},
}


def main() -> None:
    import xgboost as xgb

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--corpus", choices=["public", "generated"], default="public")
    ap.add_argument("--corpus-dir", type=Path, default=None)
    ap.add_argument("--configs", required=True)
    ap.add_argument("--rounds", type=int, default=12)
    ap.add_argument("--early-stop", type=int, default=None, help="stop when val mlogloss stalls")
    ap.add_argument("--classes", type=int, default=None,
                    help="quick screen on a random subset of N classes (seed 42), relabelled")
    args = ap.parse_args()
    data_dir, _ = corpus_dirs(args.corpus, args.corpus_dir)
    Xtr, ytr = load_split(data_dir, "train")
    if args.classes:
        keep = np.sort(np.random.default_rng(42).choice(np.unique(ytr), args.classes, replace=False))
        rows = np.isin(ytr, keep)
        Xtr, ytr = Xtr[rows], np.searchsorted(keep, ytr[rows])
    fit_idx, val_idx = val_split(ytr)
    dfit = xgb.QuantileDMatrix(Xtr[fit_idx], label=ytr[fit_idx])
    dval = xgb.QuantileDMatrix(Xtr[val_idx], label=ytr[val_idx], ref=dfit)
    out_path = data_dir / "xgb_trials.json"
    out = json.loads(out_path.read_text()) if out_path.exists() else {}
    for name in [c.strip() for c in args.configs.split(",") if c.strip()]:
        params = {**XGB_PARAMS, **CONFIGS[name], "eval_metric": ["merror", "mlogloss"]}
        if args.classes:
            params["num_class"] = args.classes
        res: dict = {}
        t0 = time.time()
        xgb.train(params, dfit, num_boost_round=args.rounds, evals=[(dval, "val")],
                  early_stopping_rounds=args.early_stop, evals_result=res, verbose_eval=False)
        ll, err = res["val"]["mlogloss"], res["val"]["merror"]
        n = len(ll)
        dt = time.time() - t0
        best = int(np.argmin(ll))
        print(f"[{name}] {dt / n:.1f}s/round rounds={n} best_round={best} "
              f"val_mlogloss={ll[best]:.4f} val_acc_at_best={1 - err[best]:.4f} "
              f"max_val_acc={1 - min(err):.4f}", flush=True)
        key = f"{name}@{args.rounds}" + (f"/classes{args.classes}" if args.classes else "")
        out[key] = {"overrides": CONFIGS[name], "rounds": n, "best_round": best,
                                        "seconds_per_round": dt / n,
                                        "val_mlogloss": ll, "val_accuracy": [1 - e for e in err]}
        out_path.write_text(json.dumps(out, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
