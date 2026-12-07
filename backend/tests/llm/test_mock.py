from app.llm.base import parse_phrase_lines, parse_phrase_list
from app.llm.mock import MockProvider, mock_extract
from app.safety_text import DISCLAIMER

SAMPLES = [
    "I have a headache, fever and a sore throat.",
    "My chest hurts and I feel dizzy",
    "Since yesterday I've been having stomach pain; no fever.",
    "itchy rash on my arms, also some swelling",
    "hello there",
]


def test_mock_extract_is_deterministic_and_drops_negations():
    assert mock_extract(SAMPLES[0]) == ["headache", "fever", "sore throat"]
    assert "fever" not in mock_extract(SAMPLES[2])
    assert "stomach pain" in mock_extract(SAMPLES[2])
    assert mock_extract(SAMPLES[0]) == mock_extract(SAMPLES[0])


async def test_mock_both_methods_for_five_samples():
    p = MockProvider()
    for s in SAMPLES:
        phrases = await p.extract_symptom_phrases(s)
        assert isinstance(phrases, list) and all(isinstance(x, str) and x for x in phrases)
        text = await p.explain(s, [("migraine", 0.4), ("tension headache", 0.2)], ["Passage."])
        assert "migraine" in text and text.endswith(DISCLAIMER)
        assert "you have" not in text.lower()


def test_parse_phrase_lines_strips_bullets_and_none():
    raw = "- headache\n* Fever.\n1. sore throat\n2) headache\n\nnone\n• runny nose"
    assert parse_phrase_lines(raw) == ["headache", "Fever", "sore throat", "runny nose"]
    assert parse_phrase_lines("none") == []


def test_parse_phrase_list():
    assert parse_phrase_list(" headache; fever ;; nausea") == ["headache", "fever", "nausea"]
    assert parse_phrase_list("") == []
