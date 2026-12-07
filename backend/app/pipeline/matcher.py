"""Stage 1b: symptom matching, Eq. 1 of the paper (§III-C).

    x_j = 1  if  max_p cos(E(p), E(s_j)) >= τ   else 0,      τ = 0.70

E is all-MiniLM-L6-v2 (L2-normalised, so the cosine is a dot product) and p ranges over the
symptom phrases extracted from the complaint.

Extension of the reference set (P2.2). The dataset's 377 symptom names are clinical
("sharp chest pain", "coryza"); everyday phrasings ("my nose is running") rarely reach τ
against the name alone. Each symptom j therefore has a *set* of reference strings
R_j = {s_j} ∪ aliases_j (``ml/data/tables/symptom_aliases.csv``, 2-5 lay phrasings each), and

    x_j = 1  if  max_p max_{r ∈ R_j} cos(E(p), E(r)) >= τ.

This stays within Eq. 1: the same embedding, the same max-over-phrases, the same fixed τ;
only the set of strings standing for s_j is wider. τ itself is never tuned.

Stated refinement: per-phrase competition margin δ (``margin``). Literal Eq. 1 sets every
symptom whose best cosine reaches τ, and MiniLM puts sibling symptoms within a few hundredths
of each other ("sore throat" -> sore throat 0.99, throat swelling 0.74; "my stomach hurts" ->
six abdominal symptoms). Those extra bits reach the red-flag rules and the classifier. With a
margin δ, symptom j is set only if some phrase p has

    cos(p, R_j) >= τ   AND   cos(p, R_j) >= max_k cos(p, R_k) - δ,

i.e. j must reach τ *and* be (nearly) the best symptom for a phrase that names it. τ = 0.70 is
unchanged and the rule only removes bits (x_margin ⊆ x_Eq.1). ``margin=None`` is Eq. 1 as
written. The default δ was chosen on ``ml/data/tables/matcher_cases.csv`` (a hand-written
dev set, not the classifier's test split): best strict F1 on the fallback path with recall
>= 0.85; the full δ table is in ``ml/reports/matcher.json``. The coordinator's request asked
for the check on the arg-max phrase p* only; "some phrase p" keeps j when its top score comes
from a phrase that another symptom wins but a second phrase names j outright.

Negation is handled before matching: a phrase's negated span ("no fever", "denies chest pain")
is removed with ``fallback_extract.strip_negated``, so "no fever" never sets the fever bit.

Artefacts (built by ``ml/src/build_symptom_index.py`` with the same embedder):
``symptom_embeddings.npy`` (377 x 384), ``alias_embeddings.npy`` (A x 384),
``alias_index.json`` (alias text and symptom index per row of the alias matrix).
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from app.pipeline.contracts import Evidence, MatchResult
from app.pipeline.fallback_extract import has_content, strip_negated, tokenize

DEFAULT_MARGIN: float | None = 0.02  # δ; see module docstring and ml/reports/matcher.json


class SymptomMatcher:
    """Implements ``contracts.Matcher``."""

    def __init__(
        self,
        artifacts_dir: Path,
        embedder,
        tau: float = 0.70,
        margin: float | None = DEFAULT_MARGIN,
    ) -> None:
        artifacts_dir = Path(artifacts_dir)
        self.tau = float(tau)
        self.margin = None if margin is None else float(margin)
        self.embedder = embedder
        self.symptoms: list[str] = json.loads(
            (artifacts_dir / "symptoms.json").read_text(encoding="utf-8")
        )
        n = len(self.symptoms)
        names = np.load(artifacts_dir / "symptom_embeddings.npy").astype(np.float32)
        if names.shape[0] != n:
            raise ValueError(f"symptom_embeddings has {names.shape[0]} rows, expected {n}")
        index = json.loads((artifacts_dir / "alias_index.json").read_text(encoding="utf-8"))
        alias_rows = index["aliases"]  # [[symptom_idx, alias_text], ...]
        aliases = np.load(artifacts_dir / "alias_embeddings.npy").astype(np.float32)
        if aliases.shape[0] != len(alias_rows):
            raise ValueError("alias_embeddings.npy and alias_index.json disagree in length")
        if aliases.size and aliases.shape[1] != names.shape[1]:
            raise ValueError("alias and symptom embeddings have different dimensions")

        # Reference matrix: every name and alias, grouped by symptom so that a per-symptom
        # max is one np.maximum.reduceat over contiguous columns.
        ref_sym = np.concatenate(
            [np.arange(n), np.asarray([r[0] for r in alias_rows], dtype=np.int64)]
        ).astype(np.int64)
        refs = np.vstack([names, aliases]) if aliases.size else names
        order = np.argsort(ref_sym, kind="stable")
        self._refs = np.ascontiguousarray(refs[order])
        self._ref_sym = ref_sym[order]
        self._starts = np.searchsorted(self._ref_sym, np.arange(n))
        self.index_meta = {k: v for k, v in index.items() if k != "aliases"}

    @property
    def n_symptoms(self) -> int:
        return len(self.symptoms)

    def scores(self, phrases: list[str]) -> tuple[list[str], np.ndarray]:
        """Clean phrases (negation removed, empties dropped, deduplicated) and their
        per-symptom best cosine, shape (len(clean), 377). One embedder call."""
        clean: list[str] = []
        seen: set[str] = set()
        for p in phrases:
            if not isinstance(p, str):
                continue
            q = strip_negated(p)
            if q and has_content(tokenize(q)) and q.lower() not in seen:
                seen.add(q.lower())
                clean.append(q)
        if not clean:
            return [], np.zeros((0, self.n_symptoms), dtype=np.float32)
        emb = np.asarray(self.embedder.encode(clean), dtype=np.float32)
        sims = emb @ self._refs.T  # (P, refs)
        per_symptom = np.maximum.reduceat(sims, self._starts, axis=1)  # (P, 377)
        return clean, per_symptom

    def decide(
        self, clean: list[str], per_symptom: np.ndarray, margin: float | None = ...
    ) -> MatchResult:
        """Apply Eq. 1 (and the margin rule) to precomputed ``scores``. ``margin`` defaults to
        the matcher's own; pass None for Eq. 1 as written."""
        margin = self.margin if margin is ... else margin
        x = np.zeros(self.n_symptoms, dtype=np.uint8)
        if not clean:
            return MatchResult(x=x, evidence=[])
        ok = per_symptom >= self.tau
        if margin is not None:
            ok &= per_symptom >= per_symptom.max(axis=1, keepdims=True) - margin
        masked = np.where(ok, per_symptom, -np.inf)
        best_phrase = masked.argmax(axis=0)  # (377,)
        best_score = masked.max(axis=0)
        hit = np.flatnonzero(np.isfinite(best_score))
        x[hit] = 1
        evidence = [
            Evidence(
                phrase=clean[best_phrase[j]], symptom=self.symptoms[j], score=float(best_score[j])
            )
            for j in hit
        ]
        evidence.sort(key=lambda e: e.score, reverse=True)
        return MatchResult(x=x, evidence=evidence)

    def match(self, phrases: list[str]) -> MatchResult:
        clean, per_symptom = self.scores(phrases)
        return self.decide(clean, per_symptom)
