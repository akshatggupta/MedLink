"""Follow-up rule of 03 §4: when to ask, which symptom, answer parsing."""

import numpy as np

from app.pipeline.contracts import Prediction
from app.pipeline.followup import FollowUpPolicy, parse_answer, should_ask

SYMS = ["fever", "cough", "headache", "nausea", "rash"]
DIS = ["a", "b", "c"]


def test_should_ask_rule():
    hi = [Prediction("a", 0.9)]
    lo = [Prediction("a", 0.3)]
    three = np.array([1, 1, 1, 0, 0], dtype=np.uint8)
    one = np.array([1, 0, 0, 0, 0], dtype=np.uint8)
    assert should_ask(one, hi)  # fewer than 3 symptoms
    assert should_ask(three, lo)  # low confidence
    assert not should_ask(three, hi)
    assert not should_ask(one, [])


def test_picks_most_discriminating_unasked_symptom():
    p = np.array([
        # fever cough headache nausea rash
        [0.9, 0.5, 0.1, 0.5, 0.0],
        [0.9, 0.5, 0.9, 0.5, 0.2],
        [0.9, 0.5, 0.5, 0.5, 0.1],
    ])
    pol = FollowUpPolicy(p, SYMS, DIS)
    preds = [Prediction(d, 0.3) for d in DIS]
    x = np.array([1, 0, 0, 0, 0], dtype=np.uint8)
    q = pol.next_question(x, preds, asked=[])
    assert q.symptom == "headache"
    assert q.question == "Do you also have headache?"
    q2 = pol.next_question(x, preds, asked=["headache"])
    assert q2.symptom == "rash"
    # nothing left that varies -> no question
    assert pol.next_question(x, preds, asked=["headache", "rash"]) is None


def test_shape_check():
    import pytest

    with pytest.raises(ValueError):
        FollowUpPolicy(np.zeros((2, 5)), SYMS, DIS)


def test_parse_answer():
    assert parse_answer("yes") is True
    assert parse_answer("Yeah, a bit") is True
    assert parse_answer("haan") is True
    assert parse_answer("no") is False
    assert parse_answer("Nope") is False
    assert parse_answer("my right arm hurts") is None
    assert parse_answer("noisy breathing") is None
