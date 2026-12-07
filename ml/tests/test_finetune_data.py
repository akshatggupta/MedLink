import json
import random
import sys
from pathlib import Path

import pytest

ML = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ML / "src"))
import make_finetune_data as mfd

SYMPTOMS = json.loads((ML / "artifacts/symptoms.json").read_text())
DISEASES = set(json.loads((ML / "artifacts/diseases.json").read_text()))
FIX_SYMS = [
    "headache",
    "fever",
    "cough",
    "sore throat",
    "nausea",
    "vomiting",
    "dizziness",
    "sharp chest pain",
    "shortness of breath",
    "diarrhea",
]


@pytest.fixture
def tiny(tmp_path):
    pd = pytest.importorskip("pandas")
    assert all(s in SYMPTOMS for s in FIX_SYMS)
    rng = random.Random(0)
    recs = []
    for i in range(60):
        row = {
            s.upper() if j % 2 else s: 0 for j, s in enumerate(SYMPTOMS)
        }  # raw-style casing
        for s in rng.sample(FIX_SYMS, rng.randint(1, 5)):
            key = s.upper() if SYMPTOMS.index(s) % 2 else s
            row[key] = 1
        recs.append({"diseases": "Migraine " if i % 2 else "common cold", **row})
    pd.DataFrame(recs).to_parquet(tmp_path / "train.parquet")
    (tmp_path / "aliases.csv").write_text(
        "symptom,alias\nheadache,my head hurts\nheadache,head pain\nfever,high temperature\n"
        "shortness of breath,can't breathe properly\nnot a symptom,whatever\n",
        encoding="utf-8",
    )
    return tmp_path


def test_load_rows_and_aliases(tiny):
    rows = mfd.load_train_rows(tiny / "train.parquet", SYMPTOMS)
    assert len(rows) == 60 and rows[0]["disease"] in {"migraine", "common cold"}
    assert all(set(r["symptoms"]) <= set(FIX_SYMS) for r in rows)
    al = mfd.load_aliases(tiny / "aliases.csv", SYMPTOMS)
    assert (
        al["headache"] == ["my head hurts", "head pain"] and "not a symptom" not in al
    )


def test_render_mentions_every_target_symptom():
    rng = random.Random(1)
    aliases = {"headache": ["my head hurts"], "fever": ["high temperature"]}
    for _ in range(50):
        syms = rng.sample(FIX_SYMS, 4)
        text, target = mfd.render_complaint(
            syms, aliases, rng, alias_prob=0.5, negated=["rash"]
        )
        assert sorted(target) == sorted(syms)
        low = text.lower()
        for s in syms:
            assert s in low or any(a in low for a in aliases.get(s, [])), (s, text)
        assert "rash" in low  # negated symptom in text, not in target
        assert "rash" not in target


def test_pairs_shape_negatives_negations_partials(tiny):
    rows = mfd.load_train_rows(tiny / "train.parquet", SYMPTOMS)
    al = mfd.load_aliases(tiny / "aliases.csv", SYMPTOMS)
    pairs = mfd.make_extraction_pairs(
        rows, SYMPTOMS, al, 200, seed=3, negation_frac=0.3
    )
    neg = [p for p in pairs if p["kind"] == "negative"]
    assert len(pairs) == 200 and len(neg) == 20
    assert all(p["completion"] == "<|endoftext|>" and p["symptoms"] == [] for p in neg)
    pos = [p for p in pairs if p["kind"] == "positive"]
    by_id = {r["row_id"]: r for r in rows}
    for p in pos:
        assert p["prompt"].startswith("### Task: extract symptoms\n### Complaint: ")
        assert p["prompt"].endswith("### Symptoms:")
        assert p["completion"] == " " + "; ".join(p["symptoms"]) + "<|endoftext|>"
        assert set(p["symptoms"]) <= set(
            by_id[p["row_id"]]["symptoms"]
        )  # train-row symptoms only
        assert not set(p["negated"]) & set(p["symptoms"])
        if p["dropped"]:
            assert p["dropped"] not in p["symptoms"]
    assert any(p["negated"] for p in pos) and any(p["dropped"] for p in pos)
    # deterministic
    again = mfd.make_extraction_pairs(
        rows, SYMPTOMS, al, 200, seed=3, negation_frac=0.3
    )
    assert [p["prompt"] for p in again] == [p["prompt"] for p in pairs]


def test_split_holdout():
    items = [{"i": i} for i in range(100)]
    tr, va = mfd.split_holdout(items, 0.05, 42)
    assert len(va) == 5 and len(tr) == 95
    assert not {d["i"] for d in tr} & {d["i"] for d in va}


def test_explanation_pairs_filter_with_checks():
    rows = [
        {"row_id": i, "disease": "migraine", "symptoms": ["headache", "nausea"]}
        for i in range(6)
    ]

    def pipeline(syms, text):
        return [("migraine", 0.6), ("tension headache", 0.2)], [
            "Migraine causes headaches."
        ] * 3

    answers = iter(
        [
            "Your headache may relate to migraine. See a doctor.",
            "It is probably pneumonia.",
            "Take 500 mg now.",
            "",
        ]
    )

    def teacher(text, cands, passages):
        a = next(answers, "Possibly tension headache, as the passages say.")
        if a == "":
            raise RuntimeError("teacher down")
        return a

    kept, stats = mfd.make_explanation_pairs(rows, {}, 6, pipeline, teacher, DISEASES)
    assert stats == {"attempted": 6, "teacher_failed": 1, "failed_checks": 2, "kept": 3}
    for k in kept:
        assert k["prompt"].startswith("### Task: explain\n") and k["prompt"].endswith(
            "### Explanation:"
        )
        assert k["completion"].endswith("<|endoftext|>")


def test_main_end_to_end_without_key(tiny, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    out, rep = tiny / "ft", tiny / "report.json"
    report = mfd.main(
        [
            "--train",
            str(tiny / "train.parquet"),
            "--aliases",
            str(tiny / "aliases.csv"),
            "--out-dir",
            str(out),
            "--report",
            str(rep),
            "--n-extract",
            "100",
            "--with-explanations",
            "--kaggle-bundle",
            str(tiny / "bundle"),
        ]
    )
    assert report["extraction"]["llm_paraphrases_used"] is False
    assert "templates + aliases only" in report["extraction"]["paraphrase_note"]
    assert report["explanation"]["status"] == "skipped"
    assert report["extraction"]["train"] + report["extraction"]["val"] == 100
    lines = (out / "extract_val.jsonl").read_text().splitlines()
    assert len(lines) == 5 and json.loads(lines[0])["task"] == "extract"
    assert json.loads(rep.read_text())["synthetic"] is True
    b = tiny / "bundle"
    assert (b / "backend/app/pipeline/generator.py").exists()
    assert json.loads((b / "dataset-metadata.json").read_text())["isPrivate"] is True
