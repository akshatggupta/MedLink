"""P1.4 / P1.5 / P1.6 / P1.13 — evaluate the classifiers on the held-out test split.

Metrics (test split only): accuracy for DT, RF, XGBoost; macro precision / recall / F1 with
``labels`` = the classes present in the test split and ``zero_division=0`` (classes with a single
row after de-duplication are train-only, risk R2); top-5 accuracy (the app shows five candidates
— a different metric from the paper's "accuracy", never labelled as it).

XGBoost is evaluated from the EXPORTED artefact (xgb_model.json): the file is loaded (timed),
the test split predicted, and single-vector predict latency measured. DT/RF predictions come
from ``train_classifiers.py`` (the RF is streamed and not saved).

Writes (route A, ``--corpus public``): ml/reports/table_iv.json, ml/reports/table_iv.md,
ml/reports/fig4_accuracy.png, ml/artifacts/model_card.json (+ copy in ml/reports).
Route B (``--corpus generated``): ml/reports/table_iv_generated.json and regenerates table_iv.md
with both routes. ``--sensitivity`` writes ml/reports/generator_sensitivity.md from whatever
variant runs exist (every pre-registered cell is listed; missing ones say "not run").

Usage: python ml/eval/eval_classifier.py [--corpus public|generated] [--corpus-dir DIR]
"""

from __future__ import annotations

import argparse
import json
import shutil
import statistics
import time
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import accuracy_score, precision_recall_fscore_support

REPO = Path(__file__).resolve().parents[2]
ARTIFACTS = REPO / "ml/artifacts"
PROCESSED = REPO / "ml/data/processed"
REPORTS = REPO / "ml/reports"
RAW_CSV = REPO / "ml/data/raw/diseases_symptoms.csv"

# Paper Table IV (ICISCS 2026, Paper 319). Reference column only — never written as measured.
PAPER = {
    "dt": {"accuracy": 0.9184, "precision_macro": None, "recall_macro": None, "f1_macro": None},
    "rf": {"accuracy": 0.9567, "precision_macro": None, "recall_macro": None, "f1_macro": None},
    "xgb": {"accuracy": 0.9743, "precision_macro": 0.9681, "recall_macro": 0.9625, "f1_macro": 0.9653},
}
NAMES = {"dt": "Decision Tree", "rf": "Random Forest", "xgb": "XGBoost",
         "xgb_tuned": "XGBoost (tuned)"}
# "xgb" = the paper-default settings; "xgb_tuned" = settings chosen on the validation slice only
# (ml/src/tune_xgb.py), trained with train_classifiers.py --xgb-label tuned. Route A only.
XGB_FILES = {"xgb": "xgb_model.json", "xgb_tuned": "xgb_model_tuned.json"}
METRICS = ["accuracy", "precision_macro", "recall_macro", "f1_macro", "top5_accuracy"]


def corpus_dirs(corpus: str, corpus_dir: Path | None) -> tuple[Path, Path, Path]:
    """(processed dir, model dir, dataset summary path)."""
    if corpus == "public":
        d = corpus_dir or PROCESSED
        return d, ARTIFACTS, REPORTS / "dataset_summary.json"
    d = corpus_dir or (PROCESSED / "generated")
    return d, d, d / "dataset_summary.json"


def load_test(data_dir: Path) -> tuple[np.ndarray, np.ndarray]:
    df = pd.read_parquet(data_dir / "test.parquet")
    cols = [c for c in df.columns if c not in ("label", "disease")]
    symptoms = json.loads((ARTIFACTS / "symptoms.json").read_text(encoding="utf-8"))
    assert cols == symptoms
    return df[cols].to_numpy(dtype=np.uint8), df["label"].to_numpy(dtype=np.int64)


def metrics_from_top(y: np.ndarray, top_idx: np.ndarray) -> dict:
    present = np.unique(y)
    pred = top_idx[:, 0].astype(np.int64)
    p, r, f, _ = precision_recall_fscore_support(
        y, pred, labels=present, average="macro", zero_division=0
    )
    return {
        "accuracy": float(accuracy_score(y, pred)),
        "precision_macro": float(p),
        "recall_macro": float(r),
        "f1_macro": float(f),
        "top5_accuracy": float((top_idx[:, :5] == y[:, None]).any(axis=1).mean()),
        "top3_accuracy": float((top_idx[:, :3] == y[:, None]).any(axis=1).mean()),
        "test_rows": len(y),
        "classes_in_macro_average": len(present),
    }


def eval_xgb_artefact(model_path: Path, Xte: np.ndarray) -> tuple[np.ndarray, dict]:
    import xgboost as xgb

    t0 = time.perf_counter()
    booster = xgb.Booster()
    booster.load_model(model_path)
    load_s = time.perf_counter() - t0
    booster.set_param({"nthread": 6})
    proba = booster.predict(xgb.DMatrix(Xte))
    assert proba.shape[1] == 773
    one = Xte[:1].astype(np.float32)
    lat_dm, lat_inplace = [], []
    for i in range(50):
        x = Xte[i:i + 1].astype(np.float32)
        t = time.perf_counter()
        booster.predict(xgb.DMatrix(x))
        lat_dm.append(time.perf_counter() - t)
        t = time.perf_counter()
        booster.inplace_predict(x)
        lat_inplace.append(time.perf_counter() - t)
    del one
    timing = {
        "model_file_bytes": model_path.stat().st_size,
        "model_load_seconds": load_s,
        "single_vector_predict_ms_dmatrix": {
            "median": statistics.median(lat_dm) * 1000, "max": max(lat_dm) * 1000, "n": len(lat_dm)},
        "single_vector_predict_ms_inplace": {
            "median": statistics.median(lat_inplace) * 1000, "max": max(lat_inplace) * 1000,
            "n": len(lat_inplace)},
        "threads": 6,
    }
    return proba, timing


def evaluate(corpus: str, corpus_dir: Path | None) -> dict:
    data_dir, model_dir, summary_path = corpus_dirs(corpus, corpus_dir)
    Xte, yte = load_test(data_dir)
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    train_log_path = data_dir / "train_log.json"
    train_log = json.loads(train_log_path.read_text()) if train_log_path.exists() else {}
    out = {
        "corpus": corpus,
        "test_rows": len(yte),
        "classes_in_test": len(np.unique(yte)),
        "classes_total": 773,
        "macro_average_note": "macro precision/recall/F1 over the classes present in the test "
                              "split (labels=present, zero_division=0); single-row classes "
                              "after de-dup are train-only (R2)",
        "accuracy_ceiling_after_dedup": summary["ceiling_after_dedup"]["accuracy_ceiling"],
        "rows_after_dedup": summary["rows_after_dedup"],
        "models": {},
        "paper_table_iv": PAPER,
    }
    for m in ["dt", "rf", "xgb", "xgb_tuned"]:
        from_xgb_model = None
        pf = data_dir / f"preds_{m}.npz"
        if m in XGB_FILES and (model_dir / XGB_FILES[m]).exists():
            from sys import path as _p
            _p.insert(0, str(REPO / "ml/src"))
            from train_classifiers import topk

            proba, timing = eval_xgb_artefact(model_dir / XGB_FILES[m], Xte)
            top_idx, _ = topk(proba)
            if pf.exists():
                stored = np.load(pf)["top_idx"]
                agree = float((stored[:, 0] == top_idx[:, 0]).mean())
                timing["top1_agreement_with_training_time_predictions"] = agree
            from_xgb_model = timing
        elif pf.exists():
            top_idx = np.load(pf)["top_idx"]
        else:
            continue
        res = metrics_from_top(yte, top_idx)
        res["hyperparameters"] = {k: v for k, v in train_log.get(m, {}).items()
                                  if k not in ("full_config", "val_mlogloss_curve")}
        if from_xgb_model:
            res["artefact"] = from_xgb_model
        out["models"][m] = res
        print(f"[{m}] acc={res['accuracy']:.6f} P={res['precision_macro']:.6f} "
              f"R={res['recall_macro']:.6f} F1={res['f1_macro']:.6f} top5={res['top5_accuracy']:.6f}")
    out["libraries"] = train_log.get("libraries")
    return out


def pct(v) -> str:
    return "—" if v is None else f"{v * 100:.2f} %"


def write_md(a: dict | None, b: dict | None) -> None:
    lines = ["# Table IV — paper vs. measured", "",
             "Generated by `ml/eval/eval_classifier.py`; do not edit by hand. Measured values are "
             "printed to two decimals from the unrounded numbers in `table_iv.json` / "
             "`table_iv_generated.json`.", "",
             "- **Route A** — the public file (`ml/data/raw/diseases_symptoms.csv`), exact (x, y) "
             "duplicates removed, stratified 80/20, seed 42.",
             "- **Route B** — the corpus generated as paper §III-B describes, settings pre-registered "
             "in `ml/src/generator_config.yaml` (committed before any training on it), same pipeline "
             "and model settings.", "",
             "| Model | Metric | Paper | Route A measured | Route B measured |",
             "|---|---|---|---|---|"]
    for m in ["dt", "rf", "xgb"]:
        for k in METRICS:
            if k != "accuracy" and m != "xgb" and k != "top5_accuracy":
                if not any(r and m in r["models"] for r in (a, b)):
                    continue
            paper = PAPER[m].get(k)
            va = a["models"][m][k] if a and m in a["models"] else None
            vb = b["models"][m][k] if b and m in b["models"] else None
            ma = pct(va) if a else "not run"
            mb = pct(vb) if b else "not run"
            label = {"accuracy": "Accuracy", "precision_macro": "Precision (macro)",
                     "recall_macro": "Recall (macro)", "f1_macro": "F1 (macro)",
                     "top5_accuracy": "Top-5 accuracy (not in paper)"}[k]
            lines.append(f"| {NAMES[m]} | {label} | {pct(paper)} | {ma} | {mb} |")
    t = a["models"].get("xgb_tuned") if a else None
    if t:
        x0, h = a["models"]["xgb"], t["hyperparameters"]
        lines += ["", "## XGBoost with tuned settings (route A) — not the paper's configuration", "",
                  "The rows above use the paper-default settings. This run changes only the settings "
                  f"listed here: `{json.dumps(h.get('overrides_vs_paper_defaults'))}`, up to "
                  f"{h.get('max_rounds')} rounds, early stopping {h.get('early_stopping_rounds')}. "
                  "They were chosen on the 10 % validation slice cut from train "
                  "(`ml/src/tune_xgb.py`, trials in `ml/reports/xgb_trials.json`); the test split was not used "
                  "for any choice and was scored once, after training.", "",
                  "| Metric | Paper | Paper-default run | Tuned run |", "|---|---|---|---|"]
        for k, label in [("accuracy", "Accuracy"), ("precision_macro", "Precision (macro)"),
                         ("recall_macro", "Recall (macro)"), ("f1_macro", "F1 (macro)"),
                         ("top5_accuracy", "Top-5 accuracy (not in paper)")]:
            lines.append(f"| {label} | {pct(PAPER['xgb'].get(k))} | {pct(x0[k])} | {pct(t[k])} |")
        lines += ["", f"- Validation mlogloss: paper-default {x0['hyperparameters']['best_val_mlogloss']:.5f}, "
                      f"tuned {h['best_val_mlogloss']:.5f} (best iteration {h['best_iteration']} of "
                      f"{h['rounds_run']} rounds run).",
                  f"- Accuracy ceiling for any classifier on this split: "
                  f"{pct(a['accuracy_ceiling_after_dedup'])}."]
    lines += ["", "## Accuracy ceilings (any classifier of the symptom vector, after de-duplication)", "",
              "| | Route A | Route B |", "|---|---|---|"]
    lines.append(f"| Ceiling | {pct(a['accuracy_ceiling_after_dedup']) if a else 'not run'} | "
                 f"{pct(b['accuracy_ceiling_after_dedup']) if b else 'not run'} |")
    lines.append(f"| Rows after de-dup | {a['rows_after_dedup'] if a else '—'} | "
                 f"{b['rows_after_dedup'] if b else '—'} |")
    lines.append(f"| Test rows | {a['test_rows'] if a else '—'} | {b['test_rows'] if b else '—'} |")
    lines.append(f"| Classes in test (macro average over these) | {a['classes_in_test'] if a else '—'} | "
                 f"{b['classes_in_test'] if b else '—'} |")
    lines += ["", "## Notes", "",
              "- Macro precision / recall / F1 are averaged over the classes **present in the test "
              "split** (`labels=` present classes, `zero_division=0`). Classes with a single row after "
              "de-duplication cannot be in both splits and are train-only (risk R2), so route A's macro "
              "average covers fewer than 773 classes.",
              "- The ceiling is the share of de-duplicated rows whose symptom vector is unique to one "
              "label: identical vectors with different diseases can be classified right at most once. "
              "It bounds any classifier on that corpus.",
              "- Where a measured value differs from the paper's by more than 0.5 points, both are shown "
              "and nothing was adjusted to close the gap (risk R1). The route-A model is the one shipped "
              "in the app.",
              "- Top-5 accuracy is a different metric from the paper's accuracy and is never labelled as it.",
              "- Random Forest: 100 trees built exactly as `RandomForestClassifier(n_estimators=100, "
              "random_state=42)` builds them but one at a time (trees too large for RAM with 773 classes); "
              "predict_proba averaged over the 100 trees, trees discarded. See `table_iv.json` → "
              "hyperparameters.",
              "- XGBoost metrics come from the exported `xgb_model.json`; early stopping used a 10 % "
              "validation slice cut from train, never the test split."]
    for name, r in (("Route A", a), ("Route B", b)):
        h = r["models"].get("xgb", {}).get("hyperparameters", {}) if r else {}
        if "best_iteration" in h:
            lines.append(f"- {name} XGBoost early stopping: best iteration {h['best_iteration']} "
                         f"(validation mlogloss {h['best_val_mlogloss']:.5f}) of {h['rounds_run']} rounds "
                         f"run; the exported model keeps rounds 0..{h['best_iteration']}.")
    b_curve = None
    if b:
        tl = PROCESSED / "generated" / "train_log.json"
        if tl.exists():
            b_curve = json.loads(tl.read_text()).get("xgb", {}).get("val_mlogloss_curve")
    if b_curve and max(b_curve) > 2 * min(b_curve):
        lines.append("- **Route B XGBoost diverged**: validation mlogloss per round was "
                     + ", ".join(f"{v:.3f}" for v in b_curve)
                     + ". With the shared settings (eta 0.3, max_depth 6, no max_delta_step) the loss "
                     "rose after round 1, so early stopping kept two rounds and the route-B XGBoost "
                     "figures reflect a barely trained model. Nothing was changed for route B (no "
                     "route-specific settings, run once); a variant with other settings would be a "
                     "separate, labelled run.")
        diag = {}
        for nm, dd in (("A", PROCESSED), ("B", PROCESSED / "generated")):
            f = dd / "xgb_diagnostic.json"
            if f.exists():
                diag[nm] = json.loads(f.read_text())["rounds"]
        if "B" in diag:
            def fmt(rows):
                return "; ".join(f"r{x['round']}: fit {x['fit_mlogloss']}, val {x['val_mlogloss']}, "
                                 f"max |leaf| {x['max_abs_leaf']}, p99 |leaf| {x['p99_abs_leaf']}" for x in rows)
            lines.append("- Divergence check (`train_classifiers.py --diagnose-rounds 4`, same settings, no "
                         "model kept): route B — " + fmt(diag["B"])
                         + (". Route A — " + fmt(diag["A"]) if "A" in diag else "")
                         + ". On route B the loss on the **training** slice rises too, so this is the "
                         "Newton step overshooting (softmax hessians are tiny at p ≈ 1/773, giving leaf "
                         "values in the tens of logits), not overfitting. Checked and ruled out as causes: "
                         "label mapping (train/test labels match diseases.json, all 773 classes in train), "
                         "model file (the route-B model has 2 × 773 trees; the evaluated predictions agree "
                         "100 % with the training-time ones), validation slice (same function and seed as "
                         "route A), feature order (symptoms.json, asserted).")
    gaps = []
    for name, r in (("Route A", a), ("Route B", b)):
        if not r:
            continue
        for m, d in r["models"].items():
            for k in ["accuracy", "precision_macro", "recall_macro", "f1_macro"]:
                if m in PAPER and PAPER[m].get(k) is not None and abs(d[k] - PAPER[m][k]) > 0.005:
                    gaps.append(f"  - {name} {NAMES[m]} {k}: measured {pct(d[k])} vs paper "
                                f"{pct(PAPER[m][k])} (difference {(d[k] - PAPER[m][k]) * 100:+.2f} pt)")
    if gaps:
        lines += ["", "## Differences from Table IV larger than 0.5 points (R1)", ""] + gaps
    (REPORTS / "table_iv.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_fig4(a: dict, b: dict | None) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    cats = [("dt", "accuracy", "DT\naccuracy"), ("rf", "accuracy", "RF\naccuracy"),
            ("xgb", "accuracy", "XGBoost\naccuracy"), ("xgb", "precision_macro", "XGBoost\nprecision"),
            ("xgb", "recall_macro", "XGBoost\nrecall"), ("xgb", "f1_macro", "XGBoost\nF1")]
    cats = [c for c in cats if c[0] in a["models"]]
    series = [("Paper (Table IV)", None, "#b3b3b3"), ("Measured, route A (public file)", a, "#257de0")]
    if b:
        series.append(("Measured, route B (generated, §III-B)", b, "#f47230"))
    n = len(series)
    w = 0.8 / n
    fig, ax = plt.subplots(figsize=(10, 4.8), dpi=150)
    x = np.arange(len(cats))
    for j, (label, res, color) in enumerate(series):
        vals = []
        for m, k, _ in cats:
            v = PAPER[m][k] if res is None else (res["models"][m][k] if m in res["models"] else None)
            vals.append(np.nan if v is None else v * 100)
        pos = x - 0.4 + w * (j + 0.5)
        bars = ax.bar(pos, vals, width=w * 0.92, color=color, label=label, zorder=2)
        for rect, v in zip(bars, vals):
            if not np.isnan(v):
                ax.text(rect.get_x() + rect.get_width() / 2, v + 0.4, f"{v:.2f}", ha="center",
                        va="bottom", fontsize=7, color="#191919")
    ax.axhline(a["accuracy_ceiling_after_dedup"] * 100, color="#257de0", ls="--", lw=1, zorder=1,
               label=f"Route A accuracy ceiling ({a['accuracy_ceiling_after_dedup'] * 100:.2f} %)")
    ax.set_ylim(0, 105)  # bars start at zero
    ax.set_xticks(x, [c[2] for c in cats], fontsize=8)
    ax.set_ylabel("% on held-out test split", fontsize=8, color="#666666")
    ax.set_title("Fig. 4 — classifier performance: paper vs. measured (macro P/R/F1)", fontsize=10)
    ax.grid(axis="y", color="#e5e5e5", lw=0.6, zorder=0)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    ax.legend(fontsize=7, frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.14), ncol=4)
    fig.tight_layout()
    fig.savefig(REPORTS / "fig4_accuracy.png")
    plt.close(fig)


def write_model_card(a: dict) -> None:
    import hashlib

    summary = json.loads((REPORTS / "dataset_summary.json").read_text())
    variant = min((m for m in XGB_FILES if m in a["models"]),
                  key=lambda m: a["models"][m]["hyperparameters"]["best_val_mlogloss"])
    x = a["models"][variant]
    model_path = ARTIFACTS / XGB_FILES[variant]
    card = {
        "model": "XGBoost multi:softprob, 773 diseases from a 377-bit symptom vector",
        "intended_use": "triage-support prototype (research); ranks candidate conditions for a "
                        "clinician-facing explanation, not a diagnosis",
        "artefact": f"ml/artifacts/{XGB_FILES[variant]} (XGBoost native JSON)",
        "variant": variant,
        "variant_selection": "lowest validation mlogloss among the trained XGBoost variants "
                             "(validation slice cut from train; the test split is not used to choose)",
        "validation_mlogloss_by_variant": {m: a["models"][m]["hyperparameters"]["best_val_mlogloss"]
                                           for m in XGB_FILES if m in a["models"]},
        "metrics_test_by_variant": {m: {k: a["models"][m][k] for k in METRICS}
                                    for m in XGB_FILES if m in a["models"]},
        "artefact_sha256": hashlib.sha256(model_path.read_bytes()).hexdigest(),
        "artefact_bytes": model_path.stat().st_size,
        "feature_order": "ml/artifacts/symptoms.json (377, CSV column order)",
        "label_order": "ml/artifacts/diseases.json (773, sorted; label index = position)",
        "training_date": x["hyperparameters"].get("started"),
        "data": {"file": summary["source_file"], "sha256": summary["source_sha256"],
                 "rows_raw": summary["rows_raw"], "rows_after_dedup": summary["rows_after_dedup"],
                 "train_rows": summary["split"]["train_rows"], "test_rows": summary["split"]["test_rows"]},
        "seed": 42,
        "hyperparameters": x["hyperparameters"],
        "metrics_test": {k: x[k] for k in METRICS + ["top3_accuracy", "classes_in_macro_average"]},
        "accuracy_ceiling_after_dedup": a["accuracy_ceiling_after_dedup"],
        "load_and_latency": x.get("artefact"),
        "libraries": a.get("libraries"),
        "paper_table_iv_xgboost": PAPER["xgb"],
    }
    txt = json.dumps(card, indent=1, default=str)
    (ARTIFACTS / "model_card.json").write_text(txt, encoding="utf-8")
    shutil.copyfile(ARTIFACTS / "model_card.json", REPORTS / "model_card.json")


# ----------------------------------------------------------------------------- P1.14
def write_sensitivity() -> None:
    import yaml

    cfg = yaml.safe_load((REPO / "ml/src/generator_config.yaml").read_text())
    sens = cfg["sensitivity"]
    cells = [("headline (pre-registered)", "generated", "seed 42, noise 0.005, cut-points "
              f"{cfg['association']['cut_points']}")]
    cells += [(f"seed {s}", f"generated_seed{s}", f"seed {s}") for s in sens["seeds"]]
    cells += [(f"noise {n}", f"generated_noise{n}", f"flip probability {n}") for n in sens["noise"]]
    cells += [(f"cut-points {k}", f"generated_cut{k}", f"cut-points {v}") for k, v in sens["cut_points"].items()]
    lines = ["# Route B sensitivity (P1.14)", "",
             "Every cell of the grid pre-registered in `ml/src/generator_config.yaml` → `sensitivity`. "
             "Each cell changes one setting from the headline run. The headline is the pre-registered "
             "run, not the best cell. \"not run\" means that model was not trained for the cell: on this "
             "machine (RAM cap 2.5 GB per job, shared by several agents) one route-B Random Forest peaks "
             "at ~2.8 GB and one XGBoost run takes ~1 h at ~2.9 GB, so only the Decision Tree was run for "
             "the variant cells. The corpus size and ceiling are reported for every cell.", "",
             "How each cell was produced (corpus deleted afterwards; it is regenerable from the seed):",
             "`generate_corpus.py --out-dir ml/data/processed/<cell> [--seed S | --noise P | --structure "
             "<cell>/structure.npz]` (cut-point cells: `build_generator_structure.py --cut-points a b c "
             "--out-npz <cell>/structure.npz`) → `prepare_data.py --corpus generated --corpus-dir <cell>` → "
             "`train_classifiers.py --corpus generated --corpus-dir <cell> --models dt` → "
             "`eval_classifier.py --corpus generated --corpus-dir <cell>`; then "
             "`eval_classifier.py --sensitivity`.", "",
             "| Cell | Change | Rows after de-dup | Ceiling | DT acc | RF acc | XGB acc | XGB macro F1 | XGB top-5 |",
             "|---|---|---|---|---|---|---|---|---|"]
    for name, sub, change in cells:
        d = PROCESSED / sub
        prof = d / "dataset_summary.json"
        res = d / "eval.json"
        if prof.exists():
            s = json.loads(prof.read_text())
            rows, ceil = str(s["rows_after_dedup"]), pct(s["ceiling_after_dedup"]["accuracy_ceiling"])
        else:
            rows = ceil = "not generated"
        r = json.loads(res.read_text())["models"] if res.exists() else {}

        def g(m, k):
            return pct(r[m][k]) if m in r else "not run"
        lines.append(f"| {name} | {change} | {rows} | {ceil} | {g('dt', 'accuracy')} | "
                     f"{g('rf', 'accuracy')} | {g('xgb', 'accuracy')} | {g('xgb', 'f1_macro')} | "
                     f"{g('xgb', 'top5_accuracy')} |")
    (REPORTS / "generator_sensitivity.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {REPORTS / 'generator_sensitivity.md'}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--corpus", choices=["public", "generated"], default="public")
    ap.add_argument("--corpus-dir", type=Path, default=None,
                    help="variant dir (sensitivity cells): writes eval.json there only")
    ap.add_argument("--sensitivity", action="store_true")
    args = ap.parse_args()
    if getattr(args, "corpus_dir", None) is not None:
        args.corpus_dir = args.corpus_dir.resolve()
    REPORTS.mkdir(parents=True, exist_ok=True)
    if args.sensitivity:
        write_sensitivity()
        return
    res = evaluate(args.corpus, args.corpus_dir)
    data_dir = corpus_dirs(args.corpus, args.corpus_dir)[0]
    (data_dir / "eval.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    if args.corpus_dir is not None:
        return
    a_path, b_path = REPORTS / "table_iv.json", REPORTS / "table_iv_generated.json"
    if args.corpus == "public":
        a_path.write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
        if "xgb" in res["models"]:
            write_model_card(res)
    else:
        summary = json.loads((data_dir / "dataset_summary.json").read_text())
        res["dataset_summary"] = summary
        b_path.write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    a = json.loads(a_path.read_text()) if a_path.exists() else None
    b = json.loads(b_path.read_text()) if b_path.exists() else None
    write_md(a, b)
    if a:
        write_fig4(a, b)
    print(f"wrote {REPORTS / 'table_iv.md'}")


if __name__ == "__main__":
    main()
