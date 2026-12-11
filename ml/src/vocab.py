"""Canonical symptom and disease vocabularies (P1.2).

The order of ``symptoms.json`` IS the layout of the 377-bit vector x in Eq. 1 / Eq. 2.
Never re-sort it. Every other script (prepare_data, matcher, specialty table, backend)
must read these files rather than re-deriving the lists.

Usage: python ml/src/vocab.py [--csv PATH] [--out DIR]
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DEFAULT_CSV = REPO / "ml/data/raw/diseases_symptoms.csv"
DEFAULT_OUT = REPO / "ml/artifacts"
N_SYMPTOMS = 377
N_DISEASES = 773


def normalise(name: str) -> str:
    """Strip, lower-case, collapse internal whitespace."""
    return re.sub(r"\s+", " ", name.strip().lower())


def build_vocab(csv_path: Path) -> tuple[list[str], list[str]]:
    """Return (symptoms in CSV column order, diseases sorted alphabetically)."""
    with open(csv_path, encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        header = next(reader)
        diseases = {normalise(row[0]) for row in reader if row}
    symptoms = [normalise(h) for h in header[1:]]
    assert len(symptoms) == N_SYMPTOMS, f"expected {N_SYMPTOMS} symptoms, got {len(symptoms)}"
    assert len(set(symptoms)) == N_SYMPTOMS, "duplicate symptom names after normalisation"
    assert len(diseases) == N_DISEASES, f"expected {N_DISEASES} diseases, got {len(diseases)}"
    return symptoms, sorted(diseases)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args()
    symptoms, diseases = build_vocab(args.csv)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "symptoms.json").write_text(json.dumps(symptoms, indent=1), encoding="utf-8")
    (args.out / "diseases.json").write_text(json.dumps(diseases, indent=1), encoding="utf-8")
    print(f"wrote {len(symptoms)} symptoms and {len(diseases)} diseases to {args.out}")


if __name__ == "__main__":
    main()
