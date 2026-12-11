"""Specialty lookup h of Eq. 3: s* = h(argmax_d P(d | x))  (P2.6, P2.9).

The table ``ml/data/tables/disease_specialty.csv`` maps each of the 773 canonical diseases to
one specialty of the closed taxonomy in ``ml/data/tables/specialties.csv``, a typical-presentation
urgency and a ``self_care_ok`` flag. It was machine-drafted by an AI agent and second-passed by
the same agent (column ``reviewed``); it is not clinician-made.
"""

from __future__ import annotations

import csv
import logging
from dataclasses import dataclass
from pathlib import Path

from app.pipeline.contracts import URGENCY_ORDER, SpecialtyRow, Urgency

log = logging.getLogger(__name__)

REPO = Path(__file__).resolve().parents[3]
DEFAULT_TABLE_PATH = REPO / "ml/data/tables/disease_specialty.csv"
DEFAULT_TAXONOMY_PATH = REPO / "ml/data/tables/specialties.csv"

FALLBACK_SPECIALTY = "General Physician"
FALLBACK_URGENCY: Urgency = "routine"


def _norm(name: str) -> str:
    """Same rule as ml/src/vocab.py normalise(): strip, lower-case, collapse whitespace."""
    return " ".join(name.strip().lower().split())


@dataclass
class SpecialtyTable:
    rows: dict[str, SpecialtyRow]
    taxonomy: list[str]
    icons: dict[str, str]

    @classmethod
    def load(
        cls, path: str | Path = DEFAULT_TABLE_PATH, taxonomy_path: str | Path | None = None
    ) -> SpecialtyTable:
        path = Path(path)
        tax_path = Path(taxonomy_path) if taxonomy_path else path.with_name("specialties.csv")
        with open(tax_path, encoding="utf-8", newline="") as f:
            tax_rows = list(csv.DictReader(f))
        taxonomy = [r["name"].strip() for r in tax_rows]
        icons = {r["name"].strip(): r["icon"].strip() for r in tax_rows}
        allowed = set(taxonomy)
        rows: dict[str, SpecialtyRow] = {}
        with open(path, encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                disease = _norm(r["disease"])
                spec, urg = r["specialty"].strip(), r["urgency"].strip()
                if spec not in allowed:
                    raise ValueError(f"{disease!r}: specialty {spec!r} not in taxonomy")
                if urg not in URGENCY_ORDER:
                    raise ValueError(f"{disease!r}: bad urgency {urg!r}")
                if disease in rows:
                    raise ValueError(f"duplicate disease row {disease!r}")
                rows[disease] = SpecialtyRow(
                    disease=disease,
                    specialty=spec,
                    urgency=urg,  # type: ignore[arg-type]  # validated above
                    self_care_ok=r["self_care_ok"].strip().lower() == "true",
                )
        if FALLBACK_SPECIALTY not in allowed:
            raise ValueError(f"taxonomy must contain the fallback {FALLBACK_SPECIALTY!r}")
        return cls(rows=rows, taxonomy=taxonomy, icons=icons)

    def lookup(self, disease: str) -> SpecialtyRow:
        """h(disease). Unknown names never raise: they fall back to General Physician / routine
        (logged without user text — disease names come from the classifier vocabulary)."""
        row = self.rows.get(_norm(disease))
        if row is not None:
            return row
        log.warning("specialty_lookup_fallback", extra={"disease": disease})
        return SpecialtyRow(
            disease=_norm(disease),
            specialty=FALLBACK_SPECIALTY,
            urgency=FALLBACK_URGENCY,
            self_care_ok=False,
        )

    def specialties(self) -> list[str]:
        """The closed taxonomy, in file order."""
        return list(self.taxonomy)

    def icon(self, specialty: str) -> str | None:
        """lucide-react icon name for a specialty, if known."""
        return self.icons.get(specialty)

    def __len__(self) -> int:
        return len(self.rows)

    def __contains__(self, disease: object) -> bool:
        return isinstance(disease, str) and _norm(disease) in self.rows
