import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "eval"))
sys.path.insert(0, str(ROOT / "src"))
import eval_e2e_synthetic as e

SYMPTOMS = json.loads((ROOT / "artifacts/symptoms.json").read_text("utf-8"))


def test_templates_differ_from_finetune_templates():
    import make_finetune_data as ft

    ours = set(e.TEMPLATES_MULTI) | set(e.TEMPLATES_ONE)
    theirs = set(ft.NOUN_TEMPLATES) | set(ft.NEGATION_TEMPLATES) | set(ft.CLAUSE_JOINERS)
    assert not ours & theirs


def test_render_is_deterministic_and_never_uses_alias_verbatim():
    aliases = e.load_alias_set()
    names = ["back pain", "knee pain", "cough", "fever", "sharp chest pain"]
    a = [e.render(names, np.random.default_rng(42), aliases) for _ in range(2)]
    assert a[0] == a[1]
    rng = np.random.default_rng(0)
    for _ in range(300):
        for s in SYMPTOMS[:60]:
            assert e._norm(e.paraphrase(s, rng, aliases)) not in aliases or e._norm(s) in aliases


def test_render_mentions_every_symptom():
    rng = np.random.default_rng(3)
    names = ["cough", "headache", "nausea"]
    text = e.render(names, rng, set())
    for n in names:
        assert n in text


def test_prf_and_topk():
    m = e.prf([{"a", "b"}, {"c"}], [{"a"}, {"c", "d"}])
    assert m["micro"]["tp"] == 2 and m["micro"]["fp"] == 1 and m["micro"]["fn"] == 1
    assert m["micro"]["precision"] == round(2 / 3, 4)
    acc = e.topk_acc(["x", "y"], [["x", "z"], ["z", "q", "y"]])
    assert acc == {"top1": 0.5, "top5": 1.0}
    assert e.topk_acc(["x"], [[]]) == {"top1": 0.0, "top5": 0.0}
