"""E3 — end-to-end pipeline on synthetic held-out complaints (+ E9 matcher-margin ablation).

1,000 rows (seed 42) of the route-A test split (ml/data/processed/test.parquet). Each row's active
symptoms are rendered into a first-person complaint with templates written for this script —
different from the fine-tuning templates in ml/src/make_finetune_data.py — using the canonical
symptom names plus a few light paraphrase rules; a paraphrase that would equal an alias in
ml/data/tables/symptom_aliases.csv verbatim is replaced by the canonical name. The complaints are
machine-made, not patient-written.

The full text pipeline (real artefacts) runs in template mode: no generative model runs locally
and no Groq key is set, so symptom extraction is the deterministic fallback (clauses + n-grams ->
Eq. 1) and the explanation is the template. The LLM is not involved in any number here.

Reported: extraction P/R/F1 vs the true active set (micro and macro), top-1/top-5 disease accuracy
from text, the classifier's top-1/top-5 from the TRUE vector on the same rows (the gap = cost of
stage 1), specialty accuracy (h(predicted top-1) vs h(true disease)), urgency/status distribution,
median/p95 latency per chat. The ablation reruns the same complaints with the matcher margin
delta in {None (Eq. 1 as written), 0.02 (shipped default), 0.05}; shipped defaults are unchanged.

Usage: nice -n 15 python ml/eval/eval_e2e_synthetic.py [--n 1000] [--seed 42]
       [--out ml/reports/e2e_synthetic.json] [--ablation-out ml/reports/ablation.json] [--no-ablation]
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import re
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))

TEST = REPO / "ml/data/processed/test.parquet"
ALIASES = REPO / "ml/data/tables/symptom_aliases.csv"
SPECIALTY = REPO / "ml/data/tables/disease_specialty.csv"

# ------------------------------------------------------------------ rendering (own templates)
TEMPLATES_MULTI = [
    "Over the last few days I've noticed {items}.",
    "Things started with {first}, and now there is also {rest}.",
    "Right now my main problems are {items}.",
    "It's been rough lately: {items}.",
    "My complaints today: {items}.",
    "I came in because of {items}.",
    "What bothers me most is {first}; besides that, {rest}.",
    "This week it has been {items}, on and off.",
]
TEMPLATES_ONE = [
    "Over the last few days I've noticed {items}.",
    "Right now my main problem is {items}.",
    "I came in because of {items}.",
    "It's been rough lately: {items}.",
]
LAST_JOINERS = [" and ", ", and also ", " as well as "]
BODY_PARTS = {"back", "knee", "ankle", "hip", "neck", "shoulder", "wrist", "foot", "hand",
              "elbow", "arm", "leg", "eye", "ear", "jaw", "toe", "finger"}
QUALIFIERS = ["mild ", "constant ", "noticeable "]
P_PARAPHRASE = 0.35


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.strip().lower())


def load_alias_set(path: Path = ALIASES) -> set[str]:
    with open(path, encoding="utf-8") as f:
        rows = list(csv.reader(f))
    return {_norm(c) for r in rows[1:] for c in r[1:] if c.strip()}


def paraphrase(name: str, rng: np.random.Generator, aliases: set[str]) -> str:
    """Light rule-based paraphrase of a canonical name; canonical if the result is an alias."""
    if rng.random() >= P_PARAPHRASE:
        return name
    words = name.split()
    out = name
    if len(words) == 2 and words[0] in BODY_PARTS and words[1] in ("pain", "swelling", "stiffness"):
        out = f"{words[1]} in my {words[0]}"
    elif len(words) <= 2:
        out = QUALIFIERS[int(rng.integers(len(QUALIFIERS)))] + name
    return name if _norm(out) in aliases else out


def join_items(items: list[str], rng: np.random.Generator) -> str:
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + LAST_JOINERS[int(rng.integers(len(LAST_JOINERS)))] + items[-1]


def render(names: list[str], rng: np.random.Generator, aliases: set[str]) -> str:
    items = [paraphrase(n, rng, aliases) for n in names]
    items = [items[i] for i in rng.permutation(len(items))]
    if len(items) == 1:
        return TEMPLATES_ONE[int(rng.integers(len(TEMPLATES_ONE)))].format(items=items[0])
    t = TEMPLATES_MULTI[int(rng.integers(len(TEMPLATES_MULTI)))]
    return t.format(items=join_items(items, rng), first=items[0], rest=join_items(items[1:], rng))


# ------------------------------------------------------------------ metrics
def prf(true_sets: list[set], pred_sets: list[set]) -> dict:
    tp = sum(len(t & p) for t, p in zip(true_sets, pred_sets))
    fp = sum(len(p - t) for t, p in zip(true_sets, pred_sets))
    fn = sum(len(t - p) for t, p in zip(true_sets, pred_sets))
    P = tp / (tp + fp) if tp + fp else 0.0
    R = tp / (tp + fn) if tp + fn else 0.0
    per = []
    for t, p in zip(true_sets, pred_sets):
        pp = len(t & p) / len(p) if p else 0.0
        rr = len(t & p) / len(t) if t else 0.0
        per.append((pp, rr, 2 * pp * rr / (pp + rr) if pp + rr else 0.0))
    return {
        "micro": {"precision": round(P, 4), "recall": round(R, 4),
                  "f1": round(2 * P * R / (P + R), 4) if P + R else 0.0,
                  "tp": tp, "fp": fp, "fn": fn},
        "macro": {k: round(float(np.mean([x[i] for x in per])), 4)
                  for i, k in enumerate(("precision", "recall", "f1"))},
        "exact_set_match": round(float(np.mean([t == p for t, p in zip(true_sets, pred_sets)])), 4),
    }


def topk_acc(true: list[str], preds: list[list[str]]) -> dict:
    n = len(true)
    return {"top1": round(sum(bool(p) and p[0] == t for t, p in zip(true, preds)) / n, 4),
            "top5": round(sum(t in p[:5] for t, p in zip(true, preds)) / n, 4)}


def _get(o, k):
    return o[k] if isinstance(o, dict) else getattr(o, k)


def load_specialty(path: Path = SPECIALTY) -> dict[str, str]:
    with open(path, encoding="utf-8") as f:
        return {r["disease"]: r["specialty"] for r in csv.DictReader(f)}


# ------------------------------------------------------------------ run
async def run_texts(orch, texts: list[str]) -> list[dict]:
    out = []
    for t in texts:
        t0 = time.perf_counter()
        res = await orch.handle_chat(t)
        dt = time.perf_counter() - t0
        out.append({
            "symptoms": set(res.all_symptoms_in_session or []),
            "preds": [_get(p, "disease") for p in (res.predictions or [])],
            "status": res.status, "urgency": res.urgency, "specialty": res.specialty,
            "provider": res.llm_provider, "latency": dt,
        })
    return out


def summarise(rows: list[dict], true_sets, true_dis) -> dict:
    return {
        "extraction": prf(true_sets, [r["symptoms"] for r in rows]),
        "disease_from_text": topk_acc(true_dis, [r["preds"] for r in rows]),
    }


async def main_async(args) -> None:
    import fakeredis
    import pandas as pd
    from app.config import Settings
    from app.pipeline.orchestrator import Orchestrator, load_components
    from app.pipeline.session import SessionStore

    df = pd.read_parquet(args.test)
    s = Settings(_env_file=None, environment="test", llm_provider="groq", groq_api_key="")
    comps = load_components(s)
    if not comps.ready or comps.retriever is None:
        raise SystemExit(f"pipeline not ready: {comps.status()}")
    if comps.llm is not None:
        raise SystemExit("expected template mode (no LLM); got " + comps.llm_detail)
    symptoms = comps.symptoms
    cols = [c for c in df.columns if c not in ("label", "disease")]
    if cols != symptoms:
        raise SystemExit("test.parquet symptom columns differ from ml/artifacts/symptoms.json")

    sample = df.sample(n=args.n, random_state=args.seed)
    X = sample[cols].to_numpy(dtype=np.uint8)
    true_dis = [str(d) for d in sample["disease"]]
    true_sets = [{symptoms[j] for j in np.flatnonzero(x)} for x in X]
    rng = np.random.default_rng(args.seed)
    aliases = load_alias_set()
    texts = [render([symptoms[j] for j in np.flatnonzero(x)], rng, aliases) for x in X]

    def orch():
        return Orchestrator(comps, SessionStore(fakeredis.aioredis.FakeRedis(), 1800, len(symptoms)))

    default_margin = comps.matcher.margin
    rows = await run_texts(orch(), texts)

    # classifier from the TRUE vector, same rows
    vec_preds = [[p.disease for p in comps.classifier.top_k(x, k=5)] for x in X]
    spec = load_specialty()
    text_top1 = [r["preds"][0] if r["preds"] else None for r in rows]
    n = len(rows)
    lat = sorted(r["latency"] for r in rows)
    n_sym = [len(t) for t in true_sets]
    report = {
        "experiment": "E3 end-to-end pipeline on synthetic held-out complaints",
        "date": time.strftime("%Y-%m-%d"),
        "data": {"source": str(args.test.relative_to(REPO)), "split": "route A test",
                 "n_rows": n, "seed": args.seed,
                 "active_symptoms_per_row": {"mean": round(float(np.mean(n_sym)), 3),
                                             "min": int(min(n_sym)), "max": int(max(n_sym))}},
        "settings": {"tau": s.tau, "match_margin": default_margin, "top_k": s.top_k,
                     "top_m": s.top_m, "rag_min_sim": s.rag_min_sim},
        "llm_provider": "template",
        "notes": [
            ("Complaints are machine-rendered from the test rows with templates written for this "
            "script (not the fine-tuning templates; no verbatim alias phrasings)."),
            ("No generative model runs locally and no Groq key is set: extraction is the "
            "deterministic fallback (clauses + n-grams -> Eq. 1) and the explanation is the "
            "template. The LLM is not involved in any number in this report. No per-provider "
            "LLM comparison exists yet."),
            ("Specialty accuracy compares h(predicted top-1) with h(true disease) from "
            "disease_specialty.csv (an AI-drafted table); 'specialty_shown' is the specialty the "
            "app actually displayed, which red flags override with Emergency Medicine."),
            ("Latency: wall time of Orchestrator.handle_chat in-process (fakeredis, no DB, no "
            "HTTP), on a shared laptop under load from other jobs."),
        ],
        "example_complaints": texts[:5],
        "extraction": prf(true_sets, [r["symptoms"] for r in rows]),
        "disease_from_text": topk_acc(true_dis, [r["preds"] for r in rows]),
        "classifier_from_true_vector": topk_acc(true_dis, vec_preds),
        "specialty": {
            "accuracy_predicted_top1": round(sum(
                p is not None and spec.get(p) == spec.get(t) for p, t in zip(text_top1, true_dis)) / n, 4),
            "accuracy_true_vector_top1": round(sum(
                spec.get(p[0]) == spec.get(t) for p, t in zip(vec_preds, true_dis)) / n, 4),
            "specialty_shown_equals_true": round(sum(
                r["specialty"] == spec.get(t) for r, t in zip(rows, true_dis)) / n, 4),
            "true_disease_missing_from_table": sum(t not in spec for t in true_dis),
        },
        "status_distribution": dict(Counter(r["status"] for r in rows)),
        "urgency_distribution": dict(Counter(str(r["urgency"]) for r in rows)),
        "explanation_provider": dict(Counter(r["provider"] for r in rows)),
        "latency_ms": {"median": round(statistics.median(lat) * 1000, 1),
                       "p95": round(lat[int(0.95 * (n - 1))] * 1000, 1),
                       "max": round(lat[-1] * 1000, 1)},
    }
    gap = {k: round(report["classifier_from_true_vector"][k] - report["disease_from_text"][k], 4)
           for k in ("top1", "top5")}
    report["stage1_cost"] = gap
    args.out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("extraction", "disease_from_text",
                      "classifier_from_true_vector", "stage1_cost", "specialty",
                      "urgency_distribution", "latency_ms")}, indent=1))

    if args.no_ablation:
        return
    abl = {"experiment": "E9 ablation: matcher margin delta (docs only)",
           "date": time.strftime("%Y-%m-%d"),
           "data": "same 1,000 synthetic complaints as ml/reports/e2e_synthetic.json "
                   f"(seed {args.seed})",
           "llm_provider": "template",
           "notes": [f"Shipped default is unchanged (delta = {default_margin}); this only reports.",
                     "delta = None is Eq. 1 as written (no per-phrase margin).",
                     (f"tau = {s.tau} for every run. tau/m grid and MiniLM-vs-ClinicalBERT from the plan's "
                     "E9 are not run here.")],
           "runs": {}}
    for m in (None, 0.02, 0.05):
        if m == default_margin:
            rr = rows
        else:
            comps.matcher.margin = m
            rr = await run_texts(orch(), texts)
        abl["runs"][str(m)] = summarise(rr, true_sets, true_dis)
        abl["runs"][str(m)]["status_distribution"] = dict(Counter(r["status"] for r in rr))
    comps.matcher.margin = default_margin
    args.ablation_out.write_text(json.dumps(abl, indent=1), encoding="utf-8")
    for m, d in abl["runs"].items():
        e = d["extraction"]["micro"]
        print(f"delta={m:5} P {e['precision']:.4f} R {e['recall']:.4f} F1 {e['f1']:.4f}  "
              f"top1 {d['disease_from_text']['top1']:.4f} top5 {d['disease_from_text']['top5']:.4f}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--test", type=Path, default=TEST)
    ap.add_argument("--n", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", type=Path, default=REPO / "ml/reports/e2e_synthetic.json")
    ap.add_argument("--ablation-out", type=Path, default=REPO / "ml/reports/ablation.json")
    ap.add_argument("--no-ablation", action="store_true")
    asyncio.run(main_async(ap.parse_args()))


if __name__ == "__main__":
    main()
