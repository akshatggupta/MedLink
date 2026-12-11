"""P1.2 — turn a symptom/disease corpus into de-duplicated, stratified train/test splits.

Route A (default, ``--corpus public``): the public CSV ``ml/data/raw/diseases_symptoms.csv``.
Route B (``--corpus generated``): ``ml/data/processed/generated/corpus.parquet`` written by
``generate_corpus.py``. Both go through exactly the same steps:

1. load (symptom columns as uint8), normalise names with ``vocab.normalise``; feature order is
   ``ml/artifacts/symptoms.json`` (CSV column order), label index = position in
   ``ml/artifacts/diseases.json``;
2. remove exact duplicate (x, y) rows (first occurrence kept);
3. stratified 80/20 split, ``random_state=42``; classes with < 2 rows after de-duplication go to
   train only (risk R2);
4. assert no (x, y) pair is in both splits; save ``train.parquet`` / ``test.parquet``;
5. P(s | d) estimated on train (773 x 377) -> ``symptom_given_disease.npy``;
6. ``dataset_summary.json`` (the measured Table II).

Usage: python ml/src/prepare_data.py [--corpus public|generated] [--corpus-dir DIR]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.model_selection import train_test_split

sys.path.insert(0, str(Path(__file__).resolve().parent))
from vocab import N_DISEASES, N_SYMPTOMS, build_vocab, normalise

REPO = Path(__file__).resolve().parents[2]
RAW_CSV = REPO / "ml/data/raw/diseases_symptoms.csv"
ARTIFACTS = REPO / "ml/artifacts"
REPORTS = REPO / "ml/reports"
PROCESSED = REPO / "ml/data/processed"
SEED = 42
TEST_SIZE = 0.2


def load_vocab(artifacts: Path = ARTIFACTS) -> tuple[list[str], list[str]]:
    symptoms = json.loads((artifacts / "symptoms.json").read_text(encoding="utf-8"))
    diseases = json.loads((artifacts / "diseases.json").read_text(encoding="utf-8"))
    assert len(symptoms) == N_SYMPTOMS and len(diseases) == N_DISEASES
    return symptoms, diseases


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_frame(path: Path, symptoms: list[str]) -> tuple[np.ndarray, list[str]]:
    """Return (X uint8 [n, 377] in symptoms.json order, raw disease names per row)."""
    if path.suffix == ".parquet":
        df = pd.read_parquet(path)
        disease_col = "disease"
    else:
        header = pd.read_csv(path, nrows=0).columns.tolist()
        disease_col = header[0]
        dtypes = {c: np.uint8 for c in header[1:]}
        dtypes[disease_col] = str
        df = pd.read_csv(path, dtype=dtypes, engine="c")
    cols = [c for c in df.columns if c != disease_col]
    norm_cols = [normalise(c) for c in cols]
    assert len(norm_cols) == N_SYMPTOMS, f"expected {N_SYMPTOMS} symptom columns, got {len(norm_cols)}"
    assert norm_cols == symptoms, "symptom columns do not match ml/artifacts/symptoms.json order"
    X = df[cols].to_numpy(dtype=np.uint8, copy=True)
    assert set(np.unique(X).tolist()) <= {0, 1}, "symptom columns must be 0/1"
    names = df[disease_col].astype(str).tolist()
    return X, names


def row_keys(X: np.ndarray, y: np.ndarray | None = None) -> np.ndarray:
    """Hashable fixed-width key per row: packed bits (+ label as 2 bytes)."""
    packed = np.packbits(X, axis=1)
    if y is not None:
        lab = y.astype("<u2").view(np.uint8).reshape(-1, 2)
        packed = np.concatenate([packed, lab], axis=1)
    packed = np.ascontiguousarray(packed)
    return packed.view(np.dtype((np.void, packed.shape[1]))).ravel()


def dedup(X: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Indices of first occurrences of each distinct (x, y) pair, in file order."""
    _, first = np.unique(row_keys(X, y), return_index=True)
    return np.sort(first)


def ceiling_stats(X: np.ndarray, y: np.ndarray) -> dict:
    """Distinct-vector counts and the in-sample accuracy ceiling for any f(x)."""
    xk = row_keys(X)
    _, inv, counts = np.unique(xk, return_inverse=True, return_counts=True)
    n_unique_x = len(counts)
    # count of most frequent label per distinct x
    pair = pd.DataFrame({"x": inv, "y": y})
    per = pair.groupby(["x", "y"]).size()
    best = per.groupby(level=0).max()
    n_labels = per.groupby(level=0).size()
    conflict = n_labels[n_labels > 1]
    return {
        "unique_x": n_unique_x,
        "x_with_conflicting_labels": len(conflict),
        "rows_in_conflicting_x": int(counts[conflict.index.to_numpy()].sum()),
        "accuracy_ceiling_numerator": int(best.sum()),
        "accuracy_ceiling_denominator": len(y),
        "accuracy_ceiling": float(best.sum() / len(y)),
    }


def class_size_stats(y: np.ndarray, n_classes: int) -> dict:
    sizes = np.bincount(y, minlength=n_classes)
    present = sizes[sizes > 0]
    return {
        "classes_present": int((sizes > 0).sum()),
        "min": int(present.min()),
        "median": float(np.median(present)),
        "max": int(present.max()),
        "lt2": int((present < 2).sum()),
        "lt5": int((present < 5).sum()),
        "lt10": int((present < 10).sum()),
        "lt50": int((present < 50).sum()),
    }


def stratified_split(y: np.ndarray, seed: int = SEED, test_size: float = TEST_SIZE):
    """80/20 stratified split; classes with < 2 rows go to train only (R2)."""
    counts = np.bincount(y)
    idx = np.arange(len(y))
    rare = counts[y] < 2
    tr, te = train_test_split(
        idx[~rare], test_size=test_size, random_state=seed, stratify=y[~rare]
    )
    train_idx = np.sort(np.concatenate([tr, idx[rare]]))
    test_idx = np.sort(te)
    return train_idx, test_idx, int((counts == 1).sum())


def symptom_given_disease(X: np.ndarray, y: np.ndarray, n_classes: int) -> np.ndarray:
    """P(s | d) = share of disease d's train rows that have symptom s (no smoothing)."""
    sums = np.zeros((n_classes, X.shape[1]), dtype=np.float64)
    np.add.at(sums, y, X.astype(np.float64))
    cnt = np.bincount(y, minlength=n_classes).astype(np.float64)
    assert (cnt > 0).all(), "every disease must have at least one train row"
    return (sums / cnt[:, None]).astype(np.float32)


def to_frame(X: np.ndarray, y: np.ndarray, symptoms: list[str], diseases: list[str]) -> pd.DataFrame:
    assert "label" not in symptoms and "disease" not in symptoms
    df = pd.DataFrame(X, columns=symptoms, copy=False)
    df.insert(0, "disease", pd.Categorical.from_codes(y, categories=diseases))
    df.insert(0, "label", y.astype(np.int16))
    return df


def corpus_paths(corpus: str, corpus_dir: Path | None) -> tuple[Path, Path, Path, Path]:
    """(input file, processed out dir, P(s|d) path, summary path) for a corpus."""
    if corpus == "public":
        out = corpus_dir or PROCESSED
        return RAW_CSV, out, ARTIFACTS / "symptom_given_disease.npy", REPORTS / "dataset_summary.json"
    out = corpus_dir or (PROCESSED / "generated")
    return out / "corpus.parquet", out, out / "symptom_given_disease.npy", out / "dataset_summary.json"


def prepare(
    in_path: Path, out_dir: Path, psd_path: Path, summary_path: Path, corpus: str,
    seed: int = SEED, artifacts: Path = ARTIFACTS,
) -> dict:
    t0 = time.time()
    symptoms, diseases = load_vocab(artifacts)
    if corpus == "public":
        # the committed vocab must be what vocab.build_vocab derives from this CSV
        b_sym, b_dis = build_vocab(in_path)
        assert b_sym == symptoms and b_dis == diseases, "artifacts out of date: rerun ml/src/vocab.py"
    X, names = load_frame(in_path, symptoms)
    index = {d: i for i, d in enumerate(diseases)}
    norm = [normalise(n) for n in names]
    unknown = sorted(set(norm) - set(index))
    assert not unknown, f"diseases not in diseases.json: {unknown[:5]}"
    y = np.fromiter((index[n] for n in norm), dtype=np.int64, count=len(norm))
    n_raw = len(y)
    raw_classes = class_size_stats(y, N_DISEASES)
    assert raw_classes["classes_present"] == N_DISEASES, "expected 773 classes"
    raw_ceiling = ceiling_stats(X, y)
    never_raw = [symptoms[i] for i in np.flatnonzero(X.sum(axis=0) == 0)]
    per_row = X.sum(axis=1)

    keep = dedup(X, y)
    X, y = X[keep], y[keep]
    n_dedup = len(y)
    print(f"rows before de-duplication: {n_raw}")
    print(f"rows after removing exact (x, y) duplicates: {n_dedup}")
    dd_classes = class_size_stats(y, N_DISEASES)
    dd_ceiling = ceiling_stats(X, y)
    never_dd = [symptoms[i] for i in np.flatnonzero(X.sum(axis=0) == 0)]

    train_idx, test_idx, n_single = stratified_split(y, seed)
    Xtr, ytr, Xte, yte = X[train_idx], y[train_idx], X[test_idx], y[test_idx]
    overlap = np.intersect1d(row_keys(Xtr, ytr), row_keys(Xte, yte))
    assert len(overlap) == 0, "an (x, y) row appears in both splits"
    test_classes = np.unique(yte)
    train_classes = np.unique(ytr)
    assert len(train_classes) == N_DISEASES

    out_dir.mkdir(parents=True, exist_ok=True)
    to_frame(Xtr, ytr, symptoms, diseases).to_parquet(out_dir / "train.parquet", index=False)
    to_frame(Xte, yte, symptoms, diseases).to_parquet(out_dir / "test.parquet", index=False)
    psd = symptom_given_disease(Xtr, ytr, N_DISEASES)
    psd_path.parent.mkdir(parents=True, exist_ok=True)
    np.save(psd_path, psd)

    summary = {
        "corpus": corpus,
        "source_file": str(in_path.relative_to(REPO)) if in_path.is_relative_to(REPO) else str(in_path),
        "source_sha256": sha256_of(in_path),
        "seed": seed,
        "features": N_SYMPTOMS,
        "classes": N_DISEASES,
        "rows_raw": n_raw,
        "exact_duplicate_rows_removed": n_raw - n_dedup,
        "rows_after_dedup": n_dedup,
        "symptoms_per_row_raw": {
            "min": int(per_row.min()), "max": int(per_row.max()), "mean": float(per_row.mean()),
            "zero_rows": int((per_row == 0).sum()), "one_symptom_rows": int((per_row == 1).sum()),
        },
        "class_sizes_raw": raw_classes,
        "class_sizes_after_dedup": dd_classes,
        "ceiling_raw": raw_ceiling,
        "ceiling_after_dedup": dd_ceiling,
        "never_active_symptoms_raw": {"count": len(never_raw), "names": never_raw},
        "never_active_symptoms_after_dedup": {"count": len(never_dd), "names": never_dd},
        "split": {
            "method": "sklearn train_test_split, stratify=label, test_size=0.2, random_state=42, "
                      "after de-duplication; classes with < 2 rows go to train only (R2)",
            "train_rows": len(ytr),
            "test_rows": len(yte),
            "classes_train_only_single_row": n_single,
            "classes_in_train": len(train_classes),
            "classes_in_test": len(test_classes),
            "classes_absent_from_test": int(N_DISEASES - len(test_classes)),
            "xy_pairs_in_both_splits": len(overlap),
        },
        "outputs": {
            "train": str((out_dir / "train.parquet").relative_to(REPO)),
            "test": str((out_dir / "test.parquet").relative_to(REPO)),
            "symptom_given_disease": str(psd_path.relative_to(REPO)),
            "symptom_given_disease_note": "float32 [773 diseases x 377 symptoms], row d = share of "
                                          "disease d's TRAIN rows with symptom s, no smoothing; "
                                          "row order = diseases.json, column order = symptoms.json",
        },
        "seconds": time.time() - t0,
    }
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(f"single-row classes after de-dup (train only): {n_single}; classes in test: "
          f"{len(test_classes)}; train {len(ytr)} / test {len(yte)}")
    print(f"ceiling after de-dup: {dd_ceiling['accuracy_ceiling']:.6f}; wrote {summary_path}")
    return summary


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--corpus", choices=["public", "generated"], default="public")
    ap.add_argument("--corpus-dir", type=Path, default=None,
                    help="processed dir (generated: also holds corpus.parquet); for variants")
    ap.add_argument("--seed", type=int, default=SEED)
    args = ap.parse_args()
    if getattr(args, "corpus_dir", None) is not None:
        args.corpus_dir = args.corpus_dir.resolve()
    in_path, out_dir, psd_path, summary_path = corpus_paths(args.corpus, args.corpus_dir)
    prepare(in_path, out_dir, psd_path, summary_path, args.corpus, args.seed)


if __name__ == "__main__":
    main()
