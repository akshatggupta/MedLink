"""Semantic scope guardrail (P3.8, §IV-D, §VI).

Replaces the prototype's 55-keyword substring filter (kept for comparison in
``ml/eval/legacy_keyword_guardrail.py``). A message is out of scope only when Eq. 1 matched no
symptom AND retrieval found no passage with similarity >= RAG_MIN_SIM (0.40). The orchestrator
then replies with ``safety_text.OUT_OF_SCOPE``.
"""

from __future__ import annotations

from typing import Literal

from app.pipeline.contracts import Hits

Scope = Literal["in_scope", "out_of_scope"]


def semantic_scope(n_symptoms: int, hits: Hits) -> Scope:
    """'out_of_scope' iff no symptoms were matched and the retrieved evidence is insufficient."""
    if n_symptoms <= 0 and not hits.sufficient:
        return "out_of_scope"
    return "in_scope"
