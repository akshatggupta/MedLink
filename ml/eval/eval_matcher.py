"""Evaluate the Eq. 1 symptom matcher at the paper's fixed τ = 0.70 (P2.4).

Reads ``ml/data/tables/matcher_cases.csv`` (``phrase,expected_symptom_or_none``) and runs every
case through ``backend/app/pipeline/matcher.SymptomMatcher`` in two ways:

  phrase    the case text is passed as ONE phrase, as if the language model had extracted it;
  fallback  the case text goes through ``fallback_extract.fallback_phrases`` first (the no-LLM
            path of 03 §4 step 2: clauses + 1-4-grams), then through the matcher.

Metrics per path (micro-averaged over symptom bits, strict: every extra bit is a false positive):
precision, recall, F1; plus case accuracy (expected bit set and nothing else / nothing set for
"none" cases), top-1 accuracy on positive cases, and the clean rate on negation and off-topic
cases. A second "merged" view treats the dataset's duplicated columns as one symptom
("regurgitation" = "regurgitation.1", "gum pain" = "pain in gums"); strict is the headline.

τ is NOT a parameter: the paper fixes it at 0.70. If recall is poor, improve the aliases.

Usage: python ml/eval/eval_matcher.py [--cases CSV] [--artifacts DIR] [--out JSON] [--check-st]
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))

TAU = 0.70  # Eq. 1, fixed by the paper
SEED = 0
DUPLICATES = {"regurgitation.1": "regurgitation", "pain in gums": "gum pain"}
NEGATION_HINTS = ("no ", "not ", "don't", "do not", "denies", "without", "never")


def load_cases(path: Path) -> list[tuple[str, str | None]]:
    with open(path, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    out = []
    for r in rows:
        exp = r["expected_symptom_or_none"].strip().lower()
        out.append((r["phrase"].strip(), None if exp == "none" else exp))
    return out


def kind_of(text: str, expected: str | None) -> str:
    if expected is not None:
        return "positive"
    low = f" {text.lower()} "
    return "negation" if any(h in low for h in NEGATION_HINTS) else "off_topic"


def score_path(cases, predict, merge: bool) -> dict:
    canon = (lambda s: DUPLICATES.get(s, s)) if merge else (lambda s: s)
    tp = fp = fn = 0
    exact = 0
    top1_hits = 0
    n_pos = 0
    clean = {"negation": [0, 0], "off_topic": [0, 0]}
    failures = []
    for text, expected in cases:
        ev = predict(text)  # list[Evidence], best first
        pred = []
        for e in ev:
            c = canon(e.symptom)
            if c not in pred:
                pred.append(c)
        exp = {canon(expected)} if expected else set()
        p = set(pred)
        tp += len(p & exp)
        fp += len(p - exp)
        fn += len(exp - p)
        ok = p == exp
        exact += ok
        k = kind_of(text, expected)
        if expected:
            n_pos += 1
            top1_hits += bool(pred) and pred[0] == canon(expected)
        else:
            clean[k][0] += ok
            clean[k][1] += 1
        if not ok:
            failures.append({
                "text": text, "expected": expected,
                "predicted": [[e.symptom, round(e.score, 4)] for e in ev[:6]],
            })
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "precision": round(precision, 4), "recall": round(recall, 4), "f1": round(f1, 4),
        "tp": tp, "fp": fp, "fn": fn,
        "case_accuracy": round(exact / len(cases), 4),
        "top1_accuracy_positive": round(top1_hits / n_pos, 4) if n_pos else None,
        "negation_clean": f"{clean['negation'][0]}/{clean['negation'][1]}",
        "off_topic_clean": f"{clean['off_topic'][0]}/{clean['off_topic'][1]}",
        "failures": failures,
    }


def st_agreement(artifacts: Path, aliases_csv: Path) -> dict:
    """Cosine between the ONNX (runtime) and sentence-transformers embeddings of every
    reference string; documents that τ means the same thing under both back ends."""
    from app.pipeline.embedding import get_embedder

    sys.path.insert(0, str(REPO / "ml/src"))
    from build_symptom_index import embed_text_for, load_aliases

    symptoms = json.loads((artifacts / "symptoms.json").read_text(encoding="utf-8"))
    texts = [embed_text_for(s) for s in symptoms] + [a for _, a in load_aliases(aliases_csv, symptoms)]
    a = get_embedder("onnx").encode(texts)
    b = get_embedder("st").encode(texts)
    cos = np.sum(a * b, axis=1)
    return {"n_strings": len(texts), "min_cosine": round(float(cos.min()), 6),
            "mean_cosine": round(float(cos.mean()), 6)}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--cases", type=Path, default=REPO / "ml/data/tables/matcher_cases.csv")
    ap.add_argument("--aliases", type=Path, default=REPO / "ml/data/tables/symptom_aliases.csv")
    ap.add_argument("--artifacts", type=Path, default=REPO / "ml/artifacts")
    ap.add_argument("--out", type=Path, default=REPO / "ml/reports/matcher.json")
    ap.add_argument("--check-st", action="store_true",
                    help="also compare ONNX vs sentence-transformers embeddings (loads torch)")
    args = ap.parse_args()
    np.random.seed(SEED)

    from app.pipeline.embedding import get_embedder
    from app.pipeline.fallback_extract import fallback_phrases
    from app.pipeline.matcher import SymptomMatcher

    matcher = SymptomMatcher(args.artifacts, get_embedder("onnx"), tau=TAU)
    cases = load_cases(args.cases)
    paths = {
        "phrase": lambda t: matcher.match([t]).evidence,
        "fallback": lambda t: matcher.match(fallback_phrases(t)).evidence,
    }
    kinds = [kind_of(t, e) for t, e in cases]
    report = {
        "tau": TAU,
        "embedder": "onnx all-MiniLM-L6-v2 (backend/app/pipeline/embedding.py)",
        "index": matcher.index_meta,
        "cases_file": str(args.cases.relative_to(REPO)) if args.cases.is_relative_to(REPO)
        else str(args.cases),
        "n_cases": len(cases),
        "n_by_kind": {k: kinds.count(k) for k in ("positive", "negation", "off_topic")},
        "metric_definition": "micro P/R/F1 over symptom bits; strict = every extra bit is a FP",
        "strict": {name: score_path(cases, fn, merge=False) for name, fn in paths.items()},
        "merged_duplicate_columns": {
            name: {k: v for k, v in score_path(cases, fn, merge=True).items() if k != "failures"}
            for name, fn in paths.items()
        },
    }
    if args.check_st:
        report["onnx_vs_sentence_transformers"] = st_agreement(args.artifacts, args.aliases)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    for name in paths:
        r = report["strict"][name]
        print(f"{name:9s} P={r['precision']:.4f} R={r['recall']:.4f} F1={r['f1']:.4f} "
              f"case_acc={r['case_accuracy']:.4f} neg={r['negation_clean']} "
              f"off={r['off_topic_clean']} failures={len(r['failures'])}")
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
