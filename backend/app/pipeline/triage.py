"""Urgency and red flags (P2.8–P2.10).

Order of operations in the orchestrator (03-target-architecture.md §4):

1. ``RedFlagRules.check(message, [])`` runs on the raw message BEFORE any model. It is plain
   regex over the text plus a lookup over canonical symptom names — deterministic, no model.
   It is run again once the matcher has produced canonical symptoms, and the two results are
   combined (red flags only ever add up).
2. ``triage_urgency(red, top1_row)`` = max(red-flag level, table urgency of the top-1 disease)
   on the order self_care < routine < urgent < emergency. A red flag can never be lowered.
3. ``self_care_allowed(urgency, row)`` gates the self-care paragraph (P2.10).

Self-care text policy (P2.10): when ``self_care_allowed`` is true the reply MAY include general
measures (rest, fluids, and the like) and that text must be drawn ONLY from the retrieved
passages — never drug names, never doses, never invented advice. This module only decides
whether self care may be mentioned; the generator (backend/app/pipeline/generator.py, owned by
the generator stage) writes and checks the text itself.

User text is never logged here; ``RedFlag.reasons`` carries rule ids only.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from app.pipeline.contracts import RedFlag, SpecialtyRow, Urgency, max_urgency

log = logging.getLogger(__name__)

REPO = Path(__file__).resolve().parents[3]
DEFAULT_RULES_PATH = REPO / "ml/data/tables/red_flags.yaml"

NO_RED_FLAG = RedFlag(level=None, kind=None)

_WORD = re.compile(r"[a-z0-9']+")
_PUNCT_TERMINATORS = ".;:!?,\n()"
_QUOTES = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "`": "'"})


def normalise_text(text: str) -> str:
    """Lower-case, fold curly quotes, collapse whitespace (keeps punctuation for clauses)."""
    return re.sub(r"[ \t\r\f\v]+", " ", text.translate(_QUOTES).lower()).strip()


@dataclass(frozen=True)
class _Negation:
    cues: tuple[tuple[str, ...], ...]  # each cue as a word tuple ("free", "of")
    fillers: frozenset[str]
    terminators: frozenset[str]
    window: int
    post_cues: frozenset[str]
    post_window: int

    def _clause_words_before(self, text: str, pos: int) -> list[str]:
        start = max(text.rfind(ch, 0, pos) for ch in _PUNCT_TERMINATORS) + 1
        words = _WORD.findall(text[start:pos])
        for i in range(len(words) - 1, -1, -1):  # cut at the last terminator word
            if words[i] in self.terminators:
                return words[i + 1 :]
        return words

    def negated(self, text: str, start: int, end: int) -> bool:
        """True if a cue ends within the last ``window`` content words before ``start`` (same
        clause; filler words are not counted), or a post-cue follows within ``post_window``."""
        before = self._clause_words_before(text, start)
        scope_start, content = len(before), 0
        while scope_start > 0 and content < self.window:
            scope_start -= 1
            if before[scope_start] not in self.fillers:
                content += 1
        for cue in self.cues:
            n = len(cue)
            # the cue's last word must lie inside the scope; earlier words may precede it
            for last in range(max(scope_start, n - 1), len(before)):
                if tuple(before[last - n + 1 : last + 1]) == cue:
                    return True
        after = _WORD.findall(text[end : end + 40])[: self.post_window]
        return any(w in self.post_cues for w in after)


@dataclass(frozen=True)
class _Rule:
    id: str
    kind: Literal["hospital", "self_harm"]
    patterns: tuple[re.Pattern[str], ...]
    symptoms: frozenset[str]
    symptoms_all: tuple[frozenset[str], ...]
    negatable: bool = True


@dataclass
class RedFlagRules:
    """Deterministic red-flag checker loaded from ``ml/data/tables/red_flags.yaml``."""

    rules: list[_Rule]
    negation: _Negation
    level: Urgency = "emergency"
    symptom_names: frozenset[str] = field(default_factory=frozenset)

    @classmethod
    def load(cls, path: str | Path = DEFAULT_RULES_PATH) -> RedFlagRules:
        import yaml  # pyyaml; imported lazily so importing this module stays cheap

        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        neg = data["negation"]
        negation = _Negation(
            cues=tuple(tuple(_WORD.findall(c.lower())) for c in neg["cues"]),
            fillers=frozenset(neg.get("fillers", [])),
            terminators=frozenset(neg.get("terminators", [])),
            window=int(neg.get("window", 3)),
            post_cues=frozenset(neg.get("post_cues", [])),
            post_window=int(neg.get("post_window", 2)),
        )
        rules: list[_Rule] = []
        seen: set[str] = set()
        for r in data["rules"]:
            if r["id"] in seen:
                raise ValueError(f"duplicate red-flag rule id {r['id']!r}")
            seen.add(r["id"])
            if r["kind"] not in ("hospital", "self_harm"):
                raise ValueError(f"rule {r['id']!r}: bad kind {r['kind']!r}")
            rules.append(
                _Rule(
                    id=r["id"],
                    kind=r["kind"],
                    patterns=tuple(re.compile(p, re.IGNORECASE) for p in r.get("patterns") or []),
                    symptoms=frozenset(r.get("symptoms") or []),
                    symptoms_all=tuple(frozenset(g) for g in r.get("symptoms_all") or []),
                    negatable=bool(r.get("negatable", True)),
                )
            )
        names = frozenset().union(*(r.symptoms.union(*r.symptoms_all) for r in rules))
        return cls(rules=rules, negation=negation, symptom_names=names)

    # ------------------------------------------------------------------ matching
    def _text_fires(self, rule: _Rule, text: str) -> bool:
        for pat in rule.patterns:
            for m in pat.finditer(text):
                if not rule.negatable:
                    return True
                core = "core" if "core" in pat.groupindex and m.group("core") else 0
                if not self.negation.negated(text, m.start(core), m.end(core)):
                    return True
        return False

    @staticmethod
    def _symptoms_fire(rule: _Rule, matched: frozenset[str]) -> bool:
        if rule.symptoms & matched:
            return True
        return any(group <= matched for group in rule.symptoms_all)

    def fired(self, text: str, matched_symptoms: list[str] | tuple[str, ...] = ()) -> list[str]:
        """Rule ids that fire, in file order."""
        norm = normalise_text(text or "")
        matched = frozenset(s.strip().lower() for s in matched_symptoms or ())
        return [
            r.id
            for r in self.rules
            if (norm and self._text_fires(r, norm)) or self._symptoms_fire(r, matched)
        ]

    def check(self, text: str, matched_symptoms: list[str] | None = None) -> RedFlag:
        """Red flag for a raw message plus (optionally) the matcher's canonical symptoms.

        ``kind`` is ``"self_harm"`` when any self-harm rule fired (crisis-line text, P7.4), else
        ``"hospital"``; ``reasons`` lists every rule id that fired, so a caller can still show
        the hospital message alongside the crisis line.
        """
        ids = self.fired(text, matched_symptoms or [])
        if not ids:
            return NO_RED_FLAG
        kinds = {r.kind for r in self.rules if r.id in ids}
        kind: Literal["hospital", "self_harm"] = "self_harm" if "self_harm" in kinds else "hospital"
        log.info("red_flag_fired", extra={"rules": ids, "kind": kind})
        return RedFlag(level=self.level, kind=kind, reasons=tuple(ids))


def triage_urgency(red: RedFlag, top1: SpecialtyRow | None) -> Urgency:
    """urgency = max(red-flag level, h-table urgency of top-1) — a red flag is never lowered.

    With no red flag and no top-1 row the result is ``max_urgency``'s default, ``routine``.
    """
    return max_urgency(red.level, top1.urgency if top1 is not None else None)


def self_care_allowed(urgency: Urgency, row: SpecialtyRow | None) -> bool:
    """True only when the final urgency is ``self_care`` AND the table marks the top-1 disease
    ``self_care_ok``. The self-care text itself must come from retrieved passages only — never
    drug names or doses (enforced by the generator, not here)."""
    return urgency == "self_care" and row is not None and row.self_care_ok
