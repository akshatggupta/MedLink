"""Manufacture BioMedLM fine-tuning pairs (P4b.1-P4b.3, risk R7). All data is synthetic.

Extraction pairs (P4b.1) - from TRAIN rows only:
  for each sampled row take its active symptoms (capped), sometimes drop one (partial reports:
  dropped from text AND target), render a first-person complaint from templates, using an
  everyday alias from ``symptom_aliases.csv`` for some symptoms; sometimes add a negated symptom
  that is not active ("no fever") which the target omits; add ~10 % negatives (chit-chat,
  off-topic) with an empty target. Targets are canonical names from ``symptoms.json``.
  Optional: hosted-LLM paraphrases for a fraction of rows (``--paraphrase-frac``, needs
  GROQ_API_KEY). Without a key the set is built from templates + aliases only and the report
  says so.

Explanation pairs (P4b.2) - behind ``--with-explanations`` (needs GROQ_API_KEY for the teacher
  model and the stage-2/3 artifacts): XGBoost top-5 + retrieval for sampled rows, then a stronger
  hosted model writes the target under the P4a.3 rules; targets failing the P4a.4 checks are
  discarded. Skipped (and reported as skipped) when no key is set.

Formats come from ``backend/app/pipeline/generator.py`` (the same code the inference server uses),
so the training prompts and the serving prompts cannot drift apart.

Usage:
  python ml/src/make_finetune_data.py [--train PATH] [--aliases PATH] [--n-extract 20000]
      [--with-explanations] [--paraphrase-frac 0.33] [--kaggle-bundle DIR]
Outputs: ml/data/processed/finetune/{extract,explain}_{train,val}.jsonl and
         ml/reports/finetune_data.json
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import json
import os
import random
import shutil
import sys
from collections import defaultdict
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.pipeline.generator import (
    build_biomedlm_prompt,
    check_output,
    explain_completion,
    extract_completion,
    format_extract_prompt,
)
from vocab import normalise

DEFAULT_TRAIN = REPO / "ml/data/processed/train.parquet"
DEFAULT_ALIASES = REPO / "ml/data/tables/symptom_aliases.csv"
DEFAULT_SYMPTOMS = REPO / "ml/artifacts/symptoms.json"
DEFAULT_DISEASES = REPO / "ml/artifacts/diseases.json"
DEFAULT_OUT = REPO / "ml/data/processed/finetune"
DEFAULT_REPORT = REPO / "ml/reports/finetune_data.json"
TEACHER_MODEL = "openai/gpt-oss-120b"

MAX_SYMPTOMS_PER_COMPLAINT = 8

# ------------------------------------------------------------------ templates
# {items}: noun phrases joined ("a, b and c"); {dur}/{when}: time expressions.
NOUN_TEMPLATES = [
    "I have {items}.",
    "I've been having {items} for {dur}.",
    "For the past {dur} I've had {items}.",
    "I have had {items} since {when}.",
    "My symptoms are {items}.",
    "Doctor, I'm experiencing {items}.",
    "I'm suffering from {items}.",
    "{Items} - it started {when}.",
    "Since {when} I have {items}.",
    "hi, i have {items}",
    "I noticed {items} {when}.",
    "Lately I keep getting {items}.",
    "Can you help? I've got {items}.",
    "So I've got {items} and it's been {dur} now.",
    "{Items}. What could this be?",
    "I am worried because I have {items}.",
]
CLAUSE_JOINERS = ["Also, {c}.", "And {c}.", "{C}.", "On top of that, {c}.", "Plus {c}."]
NEGATION_TEMPLATES = [
    "No {s}.",
    "I don't have {s}.",
    "There is no {s}.",
    "No {s} though.",
    "I haven't had any {s}.",
    "but no {s}",
    "Not {s}, thankfully.",
]
DURATIONS = [
    "two days",
    "a week",
    "3 days",
    "a few hours",
    "about a month",
    "since last night",
    "five days",
    "a couple of weeks",
    "24 hours",
    "ten days",
]
WHENS = [
    "yesterday",
    "this morning",
    "last week",
    "two days ago",
    "last night",
    "on Monday",
    "a few days ago",
    "after lunch",
    "this week",
]
NEGATIVES = [
    "hello",
    "hi there",
    "good morning!",
    "how are you?",
    "thanks a lot",
    "ok bye",
    "what's the weather like today?",
    "tell me a joke",
    "who won the cricket match yesterday?",
    "can you write a poem about the sea?",
    "how do I reset my password?",
    "book me a table for two tonight",
    "what is the capital of France?",
    "help me with my python homework",
    "recommend a good movie",
    "what time is it?",
    "translate 'good night' into Hindi",
    "I want to learn the guitar",
    "how do I make pasta?",
    "is it going to rain tomorrow?",
    "my laptop won't turn on",
    "what's 15 times 12?",
    "draw me a heart-shaped box",
    "I love this app",
    "test",
    "asdf",
    "can I change my appointment time?",
    "where is your office?",
    "who are you?",
    "what is the price of gold today?",
]
NEGATIVE_PREFIXES = ["", "", "", "Hey. ", "Quick question: ", "Um, ", "Hello! "]


def _join(items: list[str]) -> str:
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + " and " + items[-1]


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def _is_clause(alias: str) -> bool:
    """Aliases like "my head hurts" / "can't breathe properly" read as clauses, not nouns."""
    first = alias.split()[0].lower() if alias.split() else ""
    return first in {
        "my",
        "i",
        "i'm",
        "i've",
        "can't",
        "cannot",
        "it",
        "it's",
        "feel",
        "feeling",
        "keep",
        "everything",
        "there's",
        "there",
        "can",
        "hardly",
        "get",
    } or (
        " hurts" in alias
        or " hurt" in alias
        or " is " in f" {alias} "
        or " are " in f" {alias} "
        or " feels " in f" {alias} "
    )


def _clause_sentence(alias: str) -> str:
    a = alias.strip().rstrip(".")
    first = a.split()[0].lower()
    if first in {"can't", "cannot", "can", "feel", "feeling", "keep", "hardly", "get"}:
        a = "I " + a if first not in {"feeling"} else "I'm " + a
    return a


# ------------------------------------------------------------------ inputs
def load_symptoms(path: Path = DEFAULT_SYMPTOMS) -> list[str]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_aliases(path: Path, symptoms: list[str]) -> dict[str, list[str]]:
    """``symptom,alias`` CSV -> {canonical symptom: [aliases]}. Unknown symptoms are ignored."""
    known = set(symptoms)
    out: dict[str, list[str]] = defaultdict(list)
    if not Path(path).exists():
        return {}
    with open(path, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            s, a = normalise(row.get("symptom", "")), (row.get("alias") or "").strip()
            if s in known and a and a.lower() != s:
                out[s].append(a)
    return dict(out)


def load_train_rows(path: Path, symptoms: list[str]) -> list[dict[str, Any]]:
    """Read train.parquet -> [{"row_id", "disease", "symptoms": [active canonical names]}].

    Symptom columns are matched to symptoms.json after ``normalise``; the label column is
    ``disease`` (or the single non-symptom column)."""
    import pandas as pd

    df = pd.read_parquet(path)
    colmap = {c: normalise(str(c)) for c in df.columns}
    sym_cols = [c for c in df.columns if colmap[c] in set(symptoms)]
    others = [c for c in df.columns if c not in sym_cols]
    label = next(
        (c for c in others if colmap[c] in {"disease", "diseases", "label"}), None
    )
    if label is None and len(others) == 1:
        label = others[0]
    if label is None or len(sym_cols) != len(symptoms):
        raise ValueError(
            f"unexpected train schema: {len(sym_cols)} symptom cols, label={label}"
        )
    names = [colmap[c] for c in sym_cols]
    mat = df[sym_cols].to_numpy()
    rows = []
    for i, (lab, vec) in enumerate(zip(df[label].tolist(), mat, strict=True)):
        active = [names[j] for j in vec.nonzero()[0]]
        if active:
            rows.append(
                {"row_id": i, "disease": normalise(str(lab)), "symptoms": active}
            )
    return rows


# ------------------------------------------------------------------ extraction pairs
def render_complaint(
    symptoms: list[str],
    aliases: dict[str, list[str]],
    rng: random.Random,
    alias_prob: float = 0.6,
    negated: list[str] | None = None,
) -> tuple[str, list[str]]:
    """Render a complaint mentioning every symptom in ``symptoms`` (in a shuffled order).

    Returns (text, target) where target lists the canonical names in order of mention."""
    order = symptoms[:]
    rng.shuffle(order)
    nouns, clauses, noun_syms, clause_syms = [], [], [], []
    for s in order:
        al = aliases.get(s)
        use_alias = bool(al) and rng.random() < alias_prob
        surface = rng.choice(al) if use_alias else s
        if use_alias and _is_clause(surface):
            clauses.append(_clause_sentence(surface))
            clause_syms.append(s)
        else:
            nouns.append(surface)
            noun_syms.append(s)
    parts: list[str] = []
    if nouns:
        t = rng.choice(NOUN_TEMPLATES)
        items = _join(nouns)
        parts.append(
            t.format(
                items=items,
                Items=_cap(items),
                dur=rng.choice(DURATIONS),
                when=rng.choice(WHENS),
            )
        )
    for i, c in enumerate(clauses):
        if not parts and i == 0:
            parts.append(_cap(c) + ".")
        else:
            j = rng.choice(CLAUSE_JOINERS)
            parts.append(j.format(c=c, C=_cap(c)))
    for n in negated or []:
        parts.append(rng.choice(NEGATION_TEMPLATES).format(s=n))
    text = " ".join(parts)
    if rng.random() < 0.15:
        text = text.lower()
    return text, noun_syms + clause_syms


def make_extraction_pairs(
    rows: list[dict[str, Any]],
    symptoms: list[str],
    aliases: dict[str, list[str]],
    n: int,
    seed: int = 42,
    neg_frac: float = 0.10,
    drop_frac: float = 0.25,
    negation_frac: float = 0.15,
    alias_prob: float = 0.6,
) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    n_neg = round(n * neg_frac)
    n_pos = n - n_neg
    chosen = (
        rng.sample(rows, n_pos)
        if n_pos <= len(rows)
        else [rng.choice(rows) for _ in range(n_pos)]
    )
    pairs: list[dict[str, Any]] = []
    for r in chosen:
        syms = r["symptoms"][:]
        rng.shuffle(syms)
        syms = syms[:MAX_SYMPTOMS_PER_COMPLAINT]
        dropped = None
        if len(syms) >= 2 and rng.random() < drop_frac:
            dropped = syms.pop(rng.randrange(len(syms)))
        negated: list[str] = []
        if rng.random() < negation_frac:
            pool = [s for s in symptoms if s not in r["symptoms"]]
            negated = [rng.choice(pool)]
        text, target = render_complaint(syms, aliases, rng, alias_prob, negated)
        pairs.append(
            {
                "task": "extract",
                "kind": "positive",
                "row_id": r["row_id"],
                "complaint": text,
                "symptoms": target,
                "negated": negated,
                "dropped": dropped,
                "source": "template",
                "prompt": format_extract_prompt(text),
                "completion": extract_completion(target),
            }
        )
    for _ in range(n_neg):
        text = rng.choice(NEGATIVE_PREFIXES) + rng.choice(NEGATIVES)
        pairs.append(
            {
                "task": "extract",
                "kind": "negative",
                "row_id": None,
                "complaint": text,
                "symptoms": [],
                "negated": [],
                "dropped": None,
                "source": "template",
                "prompt": format_extract_prompt(text),
                "completion": extract_completion([]),
            }
        )
    rng.shuffle(pairs)
    return pairs


PARAPHRASE_PROMPT = (
    "Rewrite the patient's message in different everyday words, first person, one to three "
    "sentences. Keep every symptom that is mentioned, keep every symptom that is denied as "
    "denied, add no new symptoms, do not name diseases. Reply with the rewritten message only."
)


async def paraphrase_pairs(
    pairs: list[dict], frac: float, api_key: str, seed: int
) -> int:
    """Replace the complaint of ``frac`` of the positive pairs with a hosted-LLM paraphrase.
    The target is unchanged. Returns the number paraphrased."""
    from app.llm.groq import GroqProvider

    rng = random.Random(seed + 1)
    prov = GroqProvider(api_key, TEACHER_MODEL, temperature=0.8)
    todo = [p for p in pairs if p["kind"] == "positive" and rng.random() < frac]
    done = 0
    sem = asyncio.Semaphore(4)

    async def one(p: dict) -> None:
        nonlocal done
        async with sem:
            try:
                new = (await prov._chat(PARAPHRASE_PROMPT, p["complaint"])).strip()
            except Exception:  # noqa: BLE001 - keep the template text
                return
        if new:
            p.update(
                complaint=new,
                source="llm_paraphrase",
                prompt=format_extract_prompt(new),
            )
            done += 1

    await asyncio.gather(*(one(p) for p in todo))
    return done


# ------------------------------------------------------------------ explanation pairs
PipelineFn = Callable[[list[str], str], tuple[list[tuple[str, float]], list[str]]]
TeacherFn = Callable[[str, list[tuple[str, float]], list[str]], Any]


def make_explanation_pairs(
    rows: list[dict[str, Any]],
    aliases: dict[str, list[str]],
    n: int,
    pipeline: PipelineFn,
    teacher: TeacherFn,
    disease_names: set[str],
    seed: int = 42,
    tokenizer: Any = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Run stages 2-3 (``pipeline``) and the teacher model; keep targets passing check_output."""
    rng = random.Random(seed + 2)
    chosen = rng.sample(rows, min(n, len(rows)))
    kept, stats = [], {"attempted": 0, "teacher_failed": 0, "failed_checks": 0}

    async def run() -> None:
        for r in chosen:
            syms = r["symptoms"][:MAX_SYMPTOMS_PER_COMPLAINT]
            text, _ = render_complaint(syms, aliases, rng)
            cands, passages = pipeline(syms, text)
            stats["attempted"] += 1
            try:
                out = teacher(text, cands, passages)
                target = await out if asyncio.iscoroutine(out) else out
            except Exception:  # noqa: BLE001
                stats["teacher_failed"] += 1
                continue
            if not target or check_output(target, cands, disease_names, complaint=text):
                stats["failed_checks"] += 1
                continue
            completion = explain_completion(target)
            gen_cap = max(
                110, (len(completion) // 3) + 8
            )  # chars/3 over-estimates tokens
            prompt, trimmed = build_biomedlm_prompt(
                text, cands, passages, tokenizer, 1024, gen_cap
            )
            kept.append(
                {
                    "task": "explain",
                    "row_id": r["row_id"],
                    "complaint": text,
                    "candidates": cands,
                    "passages": passages,
                    "trimmed": trimmed,
                    "source": "teacher",
                    "prompt": prompt,
                    "completion": completion,
                }
            )

    asyncio.run(run())
    stats["kept"] = len(kept)
    return kept, stats


def default_pipeline() -> PipelineFn:  # pragma: no cover - needs P1/P3 artifacts
    """XGBoost top-5 + retrieval using the backend stage modules (built by P1/P3/P5 owners)."""
    import numpy as np
    from app.pipeline import classifier as clf_mod  # type: ignore
    from app.pipeline import retriever as ret_mod

    symptoms = load_symptoms()
    index = {s: i for i, s in enumerate(symptoms)}
    clf = (
        clf_mod.load_classifier()
        if hasattr(clf_mod, "load_classifier")
        else clf_mod.Classifier()
    )
    ret = (
        ret_mod.load_retriever()
        if hasattr(ret_mod, "load_retriever")
        else ret_mod.Retriever()
    )

    def run(syms: list[str], text: str) -> tuple[list[tuple[str, float]], list[str]]:
        x = np.zeros(len(symptoms), dtype=np.uint8)
        x[[index[s] for s in syms]] = 1
        dk = clf.top_k(x, 5)
        hits = ret.search(text + " " + ", ".join(p.disease for p in dk), 3)
        return [(p.disease, p.probability) for p in dk], hits.passages

    return run


def groq_teacher(api_key: str, model: str = TEACHER_MODEL) -> TeacherFn:
    from app.llm.groq import GroqProvider

    prov = GroqProvider(api_key, model, max_tokens=400)
    return prov.explain


# ------------------------------------------------------------------ split / write / report
def split_holdout(
    pairs: list[dict], val_frac: float, seed: int
) -> tuple[list[dict], list[dict]]:
    rng = random.Random(seed + 3)
    idx = list(range(len(pairs)))
    rng.shuffle(idx)
    n_val = max(1, round(len(pairs) * val_frac)) if pairs else 0
    val_ids = set(idx[:n_val])
    return (
        [p for i, p in enumerate(pairs) if i not in val_ids],
        [p for i, p in enumerate(pairs) if i in val_ids],
    )


def write_jsonl(path: Path, items: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.writelines(json.dumps(it, ensure_ascii=False) + "\n" for it in items)


def sha256(path: Path) -> str | None:
    if not Path(path).exists():
        return None
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


BUNDLE_BACKEND_FILES = [
    "app/__init__.py",
    "app/safety_text.py",
    "app/pipeline/__init__.py",
    "app/pipeline/contracts.py",
    "app/pipeline/generator.py",
    "app/llm/__init__.py",
    "app/llm/base.py",
    "app/llm/router.py",
    "app/llm/groq.py",
    "app/llm/biomedlm_local.py",
]


def make_kaggle_bundle(
    bundle: Path, out_dir: Path, aliases_path: Path, user: str
) -> None:
    """Folder for ``kaggle datasets create -p <bundle>``: JSONL + vocab + the shared backend code
    the notebook imports (prompt format, output checks)."""
    bundle.mkdir(parents=True, exist_ok=True)
    for f in out_dir.glob("*.jsonl"):
        shutil.copy2(f, bundle / f.name)
    for f in [DEFAULT_SYMPTOMS, DEFAULT_DISEASES, aliases_path]:
        if Path(f).exists():
            shutil.copy2(f, bundle / Path(f).name)
    for rel in BUNDLE_BACKEND_FILES:
        dst = bundle / "backend" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / "backend" / rel, dst)
    meta = {
        "title": "medlink-finetune",
        "id": f"{user}/medlink-finetune",
        "licenses": [{"name": "other"}],
        "isPrivate": True,
    }
    (bundle / "dataset-metadata.json").write_text(
        json.dumps(meta, indent=2), encoding="utf-8"
    )


def main(argv: list[str] | None = None) -> dict:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    ap.add_argument("--train", type=Path, default=DEFAULT_TRAIN)
    ap.add_argument("--aliases", type=Path, default=DEFAULT_ALIASES)
    ap.add_argument("--symptoms", type=Path, default=DEFAULT_SYMPTOMS)
    ap.add_argument("--diseases", type=Path, default=DEFAULT_DISEASES)
    ap.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    ap.add_argument("--n-extract", type=int, default=20000)
    ap.add_argument("--n-explain", type=int, default=3000)
    ap.add_argument("--val-frac", type=float, default=0.05)
    ap.add_argument("--neg-frac", type=float, default=0.10)
    ap.add_argument("--drop-frac", type=float, default=0.25)
    ap.add_argument("--negation-frac", type=float, default=0.15)
    ap.add_argument("--alias-prob", type=float, default=0.6)
    ap.add_argument(
        "--paraphrase-frac",
        type=float,
        default=0.33,
        help="share of positive extraction pairs paraphrased by the hosted LLM "
        "(only when GROQ_API_KEY is set)",
    )
    ap.add_argument(
        "--with-explanations",
        action="store_true",
        help="also build explanation pairs (needs GROQ_API_KEY + stage 2/3 artifacts)",
    )
    ap.add_argument("--kaggle-bundle", type=Path, default=None)
    ap.add_argument("--kaggle-user", default="<kaggle-username>")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args(argv)

    key = os.environ.get("GROQ_API_KEY") or None
    symptoms = load_symptoms(args.symptoms)
    aliases = load_aliases(args.aliases, symptoms)
    rows = load_train_rows(args.train, symptoms)

    ex = make_extraction_pairs(
        rows,
        symptoms,
        aliases,
        args.n_extract,
        args.seed,
        args.neg_frac,
        args.drop_frac,
        args.negation_frac,
        args.alias_prob,
    )
    n_para = 0
    if key and args.paraphrase_frac > 0:
        n_para = asyncio.run(paraphrase_pairs(ex, args.paraphrase_frac, key, args.seed))
    ex_tr, ex_va = split_holdout(ex, args.val_frac, args.seed)
    write_jsonl(args.out_dir / "extract_train.jsonl", ex_tr)
    write_jsonl(args.out_dir / "extract_val.jsonl", ex_va)

    explain_info: dict[str, Any]
    if args.with_explanations and key:
        diseases = set(json.loads(Path(args.diseases).read_text(encoding="utf-8")))
        exp, stats = make_explanation_pairs(
            rows,
            aliases,
            args.n_explain,
            default_pipeline(),
            groq_teacher(key),
            diseases,
            args.seed,
        )
        exp_tr, exp_va = split_holdout(exp, args.val_frac, args.seed)
        write_jsonl(args.out_dir / "explain_train.jsonl", exp_tr)
        write_jsonl(args.out_dir / "explain_val.jsonl", exp_va)
        explain_info = {
            "status": "built",
            "teacher_model": TEACHER_MODEL,
            **stats,
            "train": len(exp_tr),
            "val": len(exp_va),
            "trimmed": sum(1 for e in exp if e["trimmed"]),
        }
    else:
        why = (
            "flag --with-explanations not given"
            if not args.with_explanations
            else "GROQ_API_KEY not set (teacher model unavailable)"
        )
        explain_info = {"status": "skipped", "reason": why, "train": 0, "val": 0}

    kinds = defaultdict(int)
    for p in ex:
        kinds[p["kind"]] += 1
    report = {
        "date": date.today().isoformat(),
        "synthetic": True,
        "note": "All fine-tuning pairs are machine-generated (risk R7). Extraction pairs come from "
        "TRAIN rows only; no test row is used.",
        "inputs": {
            "train": str(args.train.relative_to(REPO))
            if args.train.is_relative_to(REPO)
            else str(args.train),
            "train_sha256": sha256(args.train),
            "train_rows_with_symptoms": len(rows),
            "aliases": str(args.aliases.relative_to(REPO))
            if args.aliases.is_relative_to(REPO)
            else str(args.aliases),
            "aliases_sha256": sha256(args.aliases),
            "symptoms_with_aliases": len(aliases),
            "alias_count": sum(map(len, aliases.values())),
        },
        "extraction": {
            "total": len(ex),
            "train": len(ex_tr),
            "val": len(ex_va),
            "positives": kinds["positive"],
            "negatives": kinds["negative"],
            "with_negation": sum(1 for p in ex if p["negated"]),
            "partial_reports_dropped_one": sum(1 for p in ex if p["dropped"]),
            "llm_paraphrases": n_para,
            "llm_paraphrases_used": n_para > 0,
            "paraphrase_note": None
            if n_para
            else "No LLM paraphrases were used: built from templates + aliases only "
            "(no GROQ_API_KEY). Regenerate with a key for more lexical variety.",
            "mean_symptoms_per_positive": round(
                sum(len(p["symptoms"]) for p in ex if p["kind"] == "positive")
                / max(1, kinds["positive"]),
                3,
            ),
        },
        "explanation": explain_info,
        "recipe": {
            "seed": args.seed,
            "val_frac": args.val_frac,
            "neg_frac": args.neg_frac,
            "drop_frac": args.drop_frac,
            "negation_frac": args.negation_frac,
            "alias_prob": args.alias_prob,
            "max_symptoms_per_complaint": MAX_SYMPTOMS_PER_COMPLAINT,
            "noun_templates": len(NOUN_TEMPLATES),
            "negation_templates": len(NEGATION_TEMPLATES),
            "negative_messages": len(NEGATIVES),
            "target": "canonical symptom names (symptoms.json), '; '-separated, in order of mention",
            "format": "backend/app/pipeline/generator.py format_extract_prompt / extract_completion",
        },
        "outputs": {
            "dir": str(args.out_dir.relative_to(REPO))
            if args.out_dir.is_relative_to(REPO)
            else str(args.out_dir)
        },
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    if args.kaggle_bundle:
        make_kaggle_bundle(
            args.kaggle_bundle, args.out_dir, args.aliases, args.kaggle_user
        )
    print(json.dumps({k: report[k] for k in ("extraction", "explanation")}, indent=2))
    return report


if __name__ == "__main__":
    main()
