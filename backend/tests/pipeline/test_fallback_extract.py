"""Deterministic fallback extractor (03 §4 step 2) and the shared negation rule."""

from __future__ import annotations

import pytest

from app.pipeline.fallback_extract import (
    MAX_PHRASES,
    fallback_phrases,
    split_clauses,
    strip_negated,
)
from tests.pipeline.test_matcher import SYMPTOMS, get_matcher


def test_split_clauses_on_punctuation_and_conjunctions():
    assert split_clauses("Headache, fever and a cough; but no rash.") == [
        "headache",
        "fever",
        "a cough",
        "no rash",
    ]


@pytest.mark.parametrize(
    "text,expected",
    [
        ("no fever", ""),
        ("I don't have a fever", "i"),
        ("denies chest pain", ""),
        ("no vomiting or diarrhea", ""),
        ("my head hurts, no fever", "my head hurts"),
        ("my head hurts no fever", "my head hurts"),
        ("pain and swelling in my knee", "pain and swelling in my knee"),  # untouched
    ],
)
def test_strip_negated(text, expected):
    assert strip_negated(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "I have no appetite",
        "I'm not sleeping well",
        "no energy at all",
        "not able to breathe properly",
    ],
)
def test_negation_of_a_normal_function_is_a_complaint(text):
    assert strip_negated(text) != ""


def test_fallback_phrases_basic():
    out = fallback_phrases("My head hurts and I have a fever, but no cough.")
    assert out[0] == "my head hurts"
    assert "fever" in out and "head hurts" in out
    assert not any("cough" in p for p in out)
    assert len(out) == len(set(out))
    assert "my" not in out and "i have a" not in out


def test_vague_ngrams_are_not_emitted():
    out = fallback_phrases("my legs are swollen and my lower back is stiff")
    for vague in ("swollen", "legs", "lower back", "back", "stiff", "head"):
        assert vague not in out
    assert "my legs are swollen" in out and "lower back is stiff" in out


def test_fallback_cap():
    long = " ".join(f"word{i} pain{i}" for i in range(200))
    assert len(fallback_phrases(long)) <= MAX_PHRASES


def test_fallback_empty():
    assert fallback_phrases("") == [] and fallback_phrases("no, not really.") == []


@pytest.mark.parametrize(
    "text",
    [
        "how do I learn guitar",
        "draw a heart-shaped box",
        "what is the capital of France",
        "write a poem about the ocean",
        "book me a cab to the airport",
    ],
)
def test_fallback_off_topic_matches_nothing(text):
    res = get_matcher().match(fallback_phrases(text))
    assert res.x.sum() == 0, [(e.phrase, e.symptom, e.score) for e in res.evidence]


def test_fallback_through_matcher_finds_symptoms_and_respects_negation():
    res = get_matcher().match(fallback_phrases("My head hurts since morning, but no fever."))
    assert res.x[SYMPTOMS.index("headache")] == 1
    assert res.x[SYMPTOMS.index("fever")] == 0
