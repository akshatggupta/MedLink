"""E2 — guardrail evaluation (§IV-D): legacy 55-keyword filter vs the semantic guardrail.

The semantic guardrail is the whole running pipeline's decision (03 §4 step 4): a message is
refused (status ``out_of_scope``) when no symptom passes Eq. 1 AND the best retrieval similarity
is below RAG_MIN_SIM (0.40). Red-flag messages are never refused. It is evaluated by calling the
real orchestrator with the real artefacts in template mode (no language model is used: the
guardrail decision does not depend on the LLM).

Prompt sets (ml/data/tables):
  guardrail_prompts.csv        the paper's 8 (3 named in §IV-D; 5 reconstructed, see Q2)
  guardrail_prompts_large.csv  100 prompts, 50 health / 50 off-topic, machine-written

Usage: python ml/eval/eval_guardrail.py [--out ml/reports/guardrail.json]
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(REPO / "ml/eval"))

from legacy_keyword_guardrail import is_medical_query  # noqa: E402

SETS = {
    "paper_8": REPO / "ml/data/tables/guardrail_prompts.csv",
    "large_100": REPO / "ml/data/tables/guardrail_prompts_large.csv",
}


def score(rows: list[dict], key: str) -> dict:
    """accepted=True means the system let the message through to answering."""
    n = len(rows)
    correct = sum(r[key] == (r["expected"] == "health") for r in rows)
    false_refusals = [r["prompt"] for r in rows if r["expected"] == "health" and not r[key]]
    false_accepts = [r["prompt"] for r in rows if r["expected"] == "off_topic" and r[key]]
    n_h = sum(r["expected"] == "health" for r in rows)
    return {
        "n": n,
        "correct": correct,
        "accuracy": round(correct / n, 4),
        "false_refusals": len(false_refusals),
        "false_refusal_rate": round(len(false_refusals) / n_h, 4) if n_h else None,
        "false_accepts": len(false_accepts),
        "false_accept_rate": round(len(false_accepts) / (n - n_h), 4) if n - n_h else None,
        "false_refusal_prompts": false_refusals,
        "false_accept_prompts": false_accepts,
    }


async def run(out: Path) -> dict:
    import fakeredis

    from app.config import Settings
    from app.pipeline.orchestrator import Orchestrator, load_components
    from app.pipeline.session import SessionStore

    s = Settings(_env_file=None, environment="test", llm_provider="groq", groq_api_key="")
    comps = load_components(s)
    if not comps.ready or comps.retriever is None:
        raise SystemExit(f"pipeline not ready: {comps.status()}")
    orch = Orchestrator(comps, SessionStore(fakeredis.aioredis.FakeRedis(), 1800, len(comps.symptoms)))

    report: dict = {
        "experiment": "E2 guardrail (Sec. IV-D)",
        "date": time.strftime("%Y-%m-%d"),
        "settings": {"tau": s.tau, "rag_min_sim": s.rag_min_sim, "top_m": s.top_m,
                     "match_margin": getattr(comps.matcher, "margin", None)},
        "notes": [
            "Legacy = the released prototype's 55-keyword substring filter (verbatim copy).",
            "Semantic = the running pipeline: refused iff no symptom matched (Eq. 1) and best "
            "retrieval similarity < 0.40; red flags are never refused.",
            "paper_8: 3 prompts are named in the paper; 5 are reconstructed to fit its "
            "description (open question Q2), so the legacy 3/8 on this set is reproduced by "
            "construction, not independently confirmed.",
            "large_100 is machine-written, not clinician-labelled.",
        ],
        "sets": {},
    }
    for name, path in SETS.items():
        rows = list(csv.DictReader(open(path, encoding="utf-8")))
        for r in rows:
            r["legacy"] = is_medical_query(r["prompt"])
            res = await orch.handle_chat(r["prompt"])
            r["semantic"] = res.status != "out_of_scope"
            r["semantic_status"] = res.status
            r["best_similarity"] = round(max(((x["similarity"] if isinstance(x, dict) else x.similarity) for x in res.sources), default=0.0), 4)
            r["n_symptoms"] = len(res.symptoms)
        report["sets"][name] = {
            "legacy": score(rows, "legacy"),
            "semantic": score(rows, "semantic"),
            "rows": [{k: r[k] for k in ("prompt", "expected", "legacy", "semantic",
                                        "semantic_status", "n_symptoms", "best_similarity")}
                     for r in rows],
        }
    out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    return report


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, default=REPO / "ml/reports/guardrail.json")
    args = ap.parse_args()
    rep = asyncio.run(run(args.out))
    for name, d in rep["sets"].items():
        for k in ("legacy", "semantic"):
            m = d[k]
            print(f"{name:9} {k:8} correct {m['correct']}/{m['n']}  acc {m['accuracy']:.3f}  "
                  f"false refusals {m['false_refusals']}  false accepts {m['false_accepts']}")


if __name__ == "__main__":
    main()
