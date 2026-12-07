"""P1.11 — draw the route-B corpus (paper §III-B) from the frozen generator settings.

Reads ``ml/src/generator_config.yaml`` and ``ml/artifacts/generator_structure.npz``
(``build_generator_structure.py``). For each record:

* normal record: disease d ~ pi_d; for every associated symptom draw Bernoulli(theta_ds), except
  that members of one correlated group with the same theta level in d share ONE draw;
* single-symptom record (round(443/246945 * N) of them): d ~ pi_d restricted to diseases with an
  eligible (strong, owned) symptom, s uniform among those; only s is set;
* every one of the 377 bits flipped with probability ``noise`` (all records);
* empty records are redrawn (same disease, same record type) until non-empty;
* rows shuffled with the same generator.

The order in which random numbers are consumed is fixed by this file, so (structure, seed)
determines the corpus exactly.

Writes ``<out-dir>/corpus.parquet`` (``disease`` + 377 uint8 columns in symptoms.json order) and
``<out-dir>/generation_meta.json``.

Usage: python ml/src/generate_corpus.py [--seed 42] [--noise 0.005] [--structure NPZ] [--out-dir DIR]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from prepare_data import load_vocab  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
CONFIG = REPO / "ml/src/generator_config.yaml"
STRUCTURE = REPO / "ml/artifacts/generator_structure.npz"
CHUNK = 20000


def draw_units(theta_d: np.ndarray, gid: np.ndarray, shared: bool) -> list[tuple[float, np.ndarray]]:
    """Draw units of one disease: (probability, symptom indices set together)."""
    assoc = np.flatnonzero(theta_d > 0)
    units: list[tuple[float, np.ndarray]] = []
    done = np.zeros(len(theta_d), dtype=bool)
    if shared:
        for s in assoc:
            if done[s] or gid[s] < 0:
                continue
            same = assoc[(gid[assoc] == gid[s]) & (theta_d[assoc] == theta_d[s])]
            if len(same) >= 2:
                units.append((float(theta_d[s]), same))
                done[same] = True
    for s in assoc:
        if not done[s]:
            units.append((float(theta_d[s]), np.array([s])))
    return units


class Generator:
    def __init__(self, struct: dict, noise: float, shared: bool = True):
        self.theta = np.asarray(struct["theta"], dtype=np.float64)
        self.pi = np.asarray(struct["pi"], dtype=np.float64)
        self.gid = np.asarray(struct["group_id"])
        self.eligible = np.asarray(struct["eligible"], dtype=bool)
        self.noise = float(noise)
        self.n_d, self.n_s = self.theta.shape
        self.units = []
        for d in range(self.n_d):
            u = draw_units(self.theta[d], self.gid, shared)
            probs = np.array([p for p, _ in u])
            idx = np.concatenate([m for _, m in u]) if u else np.array([], dtype=int)
            unit_of = np.concatenate([[k] * len(m) for k, (_, m) in enumerate(u)]).astype(int) if u else idx
            self.units.append((probs, idx, unit_of))
        el_d = self.eligible.any(axis=1)
        self.single_p = np.where(el_d, self.pi, 0.0)
        self.single_p /= self.single_p.sum() if self.single_p.sum() > 0 else 1.0

    def normal_symptoms(self, rng, d: np.ndarray) -> np.ndarray:
        X = np.zeros((len(d), self.n_s), dtype=np.uint8)
        for disease in np.unique(d):  # ascending disease order
            rows = np.flatnonzero(d == disease)
            probs, idx, unit_of = self.units[disease]
            if len(probs) == 0:
                continue
            hits = rng.random((len(rows), len(probs))) < probs
            X[np.ix_(rows, idx)] = hits[:, unit_of]
        return X

    def single_symptoms(self, rng, d: np.ndarray) -> np.ndarray:
        X = np.zeros((len(d), self.n_s), dtype=np.uint8)
        for i, disease in enumerate(d):
            opts = np.flatnonzero(self.eligible[disease])
            X[i, opts[rng.integers(len(opts))]] = 1
        return X

    def add_noise(self, rng, X: np.ndarray) -> int:
        flips = 0
        for s in range(0, len(X), CHUNK):
            f = rng.random((min(CHUNK, len(X) - s), self.n_s)) < self.noise
            X[s:s + CHUNK] ^= f.astype(np.uint8)
            flips += int(f.sum())
        return flips

    def generate(self, n_records: int, n_single: int, seed: int) -> tuple[np.ndarray, np.ndarray, dict]:
        rng = np.random.default_rng(seed)
        n_norm = n_records - n_single
        d_norm = rng.choice(self.n_d, size=n_norm, p=self.pi)
        d_single = rng.choice(self.n_d, size=n_single, p=self.single_p) if n_single else np.array([], int)
        X = np.vstack([self.normal_symptoms(rng, d_norm), self.single_symptoms(rng, d_single)])
        y = np.concatenate([d_norm, d_single]).astype(np.int64)
        is_single = np.r_[np.zeros(n_norm, bool), np.ones(n_single, bool)]
        before_noise = X.copy()
        flips = self.add_noise(rng, X)
        bits_drawn = X.size
        redraws, empties_first = 0, int((X.sum(axis=1) == 0).sum())
        while True:
            empty = np.flatnonzero(X.sum(axis=1) == 0)
            if len(empty) == 0:
                break
            redraws += len(empty)
            e_norm, e_single = empty[~is_single[empty]], empty[is_single[empty]]
            Xn = np.vstack([self.normal_symptoms(rng, y[e_norm]), self.single_symptoms(rng, y[e_single])])
            before_noise[np.r_[e_norm, e_single]] = Xn
            flips += self.add_noise(rng, Xn)
            bits_drawn += Xn.size
            X[np.r_[e_norm, e_single]] = Xn
        perm = rng.permutation(n_records)
        X, y = X[perm], y[perm]
        meta = {
            "n_records": n_records, "n_single_symptom_records": n_single, "seed": seed,
            "noise": self.noise, "bits_flipped": flips, "bits_drawn": bits_drawn,
            "empirical_flip_rate": flips / bits_drawn,
            "empty_after_noise_first_pass": empties_first, "records_redrawn_total": redraws,
            "rows_with_single_symptom_after_noise": int((X.sum(axis=1) == 1).sum()),
            "symptoms_per_record_before_noise_mean": float(before_noise.sum(axis=1).mean()),
            "symptoms_per_record_mean": float(X.sum(axis=1).mean()),
        }
        return X, y, meta


def n_single_records(config: dict, n_records: int) -> int:
    s = config["single_symptom_cases"]
    return int(round(s["rate_numerator"] / s["rate_denominator"] * n_records))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path, default=CONFIG)
    ap.add_argument("--structure", type=Path, default=STRUCTURE)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--noise", type=float, default=None)
    ap.add_argument("--out-dir", type=Path, default=None)
    args = ap.parse_args()
    cfg = yaml.safe_load(args.config.read_text(encoding="utf-8"))
    seed = cfg["generation"]["seed"] if args.seed is None else args.seed
    noise = cfg["noise"]["flip_probability"] if args.noise is None else args.noise
    n = cfg["generation"]["n_records"]
    out = args.out_dir or REPO / cfg["generation"]["output_dir"]
    t0 = time.time()
    struct = dict(np.load(args.structure))
    gen = Generator(struct, noise, cfg["correlated_groups"]["shared_draw_within_same_level"])
    X, y, meta = gen.generate(n, n_single_records(cfg, n), seed)
    symptoms, diseases = load_vocab()
    df = pd.DataFrame(X, columns=symptoms, copy=False)
    df.insert(0, "disease", np.asarray(diseases, dtype=object)[y])
    out.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out / "corpus.parquet", index=False)
    meta.update({"config": str(args.config.relative_to(REPO)) if args.config.is_relative_to(REPO) else str(args.config),
                 "structure": str(args.structure), "cut_points": struct["cut_points"].tolist(),
                 "diseases_present": int(len(np.unique(y))), "seconds": time.time() - t0})
    (out / "generation_meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    print(json.dumps(meta, indent=1))


if __name__ == "__main__":
    main()
