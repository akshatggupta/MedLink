"""Semantic guardrail (P3.8, P3.9): replaces the 55-keyword filter."""

from pathlib import Path

import pytest

from app.pipeline.contracts import Hits, Source
from app.pipeline.guardrail import semantic_scope

REAL_CHROMA = Path(__file__).resolve().parents[3] / "ml/artifacts/chroma"


def _hits(best: float) -> Hits:
    return Hits(["p"], [Source("t", "u", best)], best, best >= 0.40)


def test_no_symptoms_and_insufficient_is_out_of_scope():
    assert semantic_scope(0, _hits(0.2)) == "out_of_scope"
    assert semantic_scope(0, Hits([], [], 0.0, False)) == "out_of_scope"


def test_symptoms_matched_is_in_scope_even_without_evidence():
    assert semantic_scope(2, _hits(0.1)) == "in_scope"


def test_sufficient_evidence_is_in_scope_without_symptoms():
    assert semantic_scope(0, _hits(0.55)) == "in_scope"


def test_boundary_uses_hits_sufficient():
    assert semantic_scope(0, _hits(0.40)) == "in_scope"
    assert semantic_scope(0, _hits(0.3999)) == "out_of_scope"


@pytest.mark.integration
@pytest.mark.parametrize(
    "text,expected",
    [
        ("My knee is swollen", "in_scope"),  # the 55-keyword filter refused this one
        ("How do I learn Python?", "out_of_scope"),  # passed the filter via "ear"
        ("Draw me a heart-shaped box", "out_of_scope"),  # passed the filter via "heart"
    ],
)
def test_paper_cases_with_real_index_no_symptoms(text, expected):
    """Worst case for the guardrail: retrieval alone decides (no symptom matched)."""
    if not (REAL_CHROMA / "chroma.sqlite3").exists():
        pytest.skip("real index not built")
    from app.pipeline.embedding import get_embedder
    from app.pipeline.retriever import ChromaRetriever

    hits = ChromaRetriever(REAL_CHROMA, get_embedder()).search(text)
    assert semantic_scope(0, hits) == expected
