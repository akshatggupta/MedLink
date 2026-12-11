"""Build the reference embeddings for Eq. 1 (P2.1, P2.2).

Embeds the 377 canonical symptom names (order of ``ml/artifacts/symptoms.json``) and every
lay alias in ``ml/data/tables/symptom_aliases.csv`` with the SAME embedder the API uses at
runtime (``backend/app/pipeline/embedding.py``, ONNX all-MiniLM-L6-v2, L2-normalised), and
writes, into the artefacts directory (git-ignored):

  symptom_embeddings.npy   (377, 384) float32
  alias_embeddings.npy     (A, 384)   float32
  alias_index.json         {"model", "backend", "aliases": [[symptom_idx, alias], ...], ...}

Names that are dataset artefacts of a duplicated CSV column ("regurgitation.1") are embedded
without the ".1" suffix; the vector position is unchanged.

Usage: python ml/src/build_symptom_index.py [--artifacts DIR] [--aliases CSV] [--backend onnx]
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(REPO / "ml/src"))

from vocab import normalise

DEFAULT_ARTIFACTS = REPO / "ml/artifacts"
DEFAULT_ALIASES = REPO / "ml/data/tables/symptom_aliases.csv"
SEED = 0


def embed_text_for(name: str) -> str:
    """Text embedded for a canonical name: drops a pandas duplicate-column suffix (".1")."""
    return re.sub(r"\.\d+$", "", name)


def load_aliases(path: Path, symptoms: list[str]) -> list[tuple[int, str]]:
    """[(symptom_idx, alias)] in file order; raises on unknown symptom names."""
    pos = {s: i for i, s in enumerate(symptoms)}
    rows: list[tuple[int, str]] = []
    with open(path, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            name = normalise(r["symptom"])
            if name not in pos:
                raise ValueError(f"alias row for unknown symptom {r['symptom']!r}")
            alias = r["alias"].strip()
            if alias:
                rows.append((pos[name], alias))
    return rows


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_index(artifacts: Path, aliases_csv: Path, backend: str = "onnx") -> dict:
    from app.pipeline.embedding import MODEL_NAME, get_embedder

    np.random.seed(SEED)
    symptoms = json.loads((artifacts / "symptoms.json").read_text(encoding="utf-8"))
    alias_rows = load_aliases(aliases_csv, symptoms)
    emb = get_embedder(backend)
    names = emb.encode([embed_text_for(s) for s in symptoms]).astype(np.float32)
    aliases = emb.encode([a for _, a in alias_rows]).astype(np.float32)
    artifacts.mkdir(parents=True, exist_ok=True)
    np.save(artifacts / "symptom_embeddings.npy", names)
    np.save(artifacts / "alias_embeddings.npy", aliases)
    meta = {
        "model": MODEL_NAME,
        "backend": backend,
        "dim": int(names.shape[1]),
        "n_symptoms": len(symptoms),
        "n_aliases": len(alias_rows),
        "aliases_csv_sha256": sha256(aliases_csv),
        "symptoms_json_sha256": sha256(artifacts / "symptoms.json"),
    }
    index = {**meta, "aliases": [[j, a] for j, a in alias_rows]}
    (artifacts / "alias_index.json").write_text(
        json.dumps(index, indent=0), encoding="utf-8"
    )
    return meta


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    ap.add_argument("--artifacts", type=Path, default=DEFAULT_ARTIFACTS)
    ap.add_argument("--aliases", type=Path, default=DEFAULT_ALIASES)
    ap.add_argument("--backend", default="onnx", choices=["onnx", "st"])
    args = ap.parse_args()
    meta = build_index(args.artifacts, args.aliases, args.backend)
    print(json.dumps(meta, indent=1))


if __name__ == "__main__":
    main()
