import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "eval"))
from legacy_keyword_guardrail import MEDICAL_KEYWORDS, is_medical_query  # noqa: E402


def test_keyword_count_matches_paper():
    assert len(MEDICAL_KEYWORDS) == 55


def test_paper_named_failures():
    assert not is_medical_query("My knee is swollen")  # refused: "swollen" != "swelling"
    assert is_medical_query("How do I learn Python?")  # passes via "ear"
    assert is_medical_query("Draw me a heart-shaped box")  # passes via "heart"
