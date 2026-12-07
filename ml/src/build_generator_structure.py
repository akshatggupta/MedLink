"""P1.10 — derive the route-B generator structure from the raw public CSV.

Implements the settings frozen in ``ml/src/generator_config.yaml`` (07 §6.2):
f_ds -> theta levels (with promotion of the most frequent symptom), prevalence thirds -> pi_d,
correlated symptom groups (Jaccard >= 0.50, <= 4 per group, greedy single linkage), symptom
owners and the eligible (disease, strong symptom) pairs for single-symptom records.

Writes ``ml/artifacts/generator_structure.npz`` and ``ml/reports/generator_structure.json``.
``--cut-points a b c`` (sensitivity cells only) writes to ``--out-npz`` without touching the
headline outputs unless they are given explicitly.

Usage: python ml/src/build_generator_structure.py [--config PATH] [--cut-points 0.55 0.20 0.025 --out-npz P]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import yaml
from scipy import sparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
from prepare_data import load_frame, load_vocab, sha256_of  # noqa: E402
from vocab import normalise  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
CONFIG = REPO / "ml/src/generator_config.yaml"
OUT_NPZ = REPO / "ml/artifacts/generator_structure.npz"
OUT_JSON = REPO / "ml/reports/generator_structure.json"


def disease_symptom_counts(X: np.ndarray, y: np.ndarray, n_classes: int) -> tuple[np.ndarray, np.ndarray]:
    """n_d (rows per disease) and n_ds (rows of d with symptom s), exact integer counts."""
    n_ds = np.zeros((n_classes, X.shape[1]), dtype=np.int64)
    for s in range(0, len(y), 20000):
        yc = y[s:s + 20000]
        onehot = sparse.csr_matrix((np.ones(len(yc), dtype=np.float32), (yc, np.arange(len(yc)))),
                                   shape=(n_classes, len(yc)))
        n_ds += np.rint(onehot @ X[s:s + 20000].astype(np.float32)).astype(np.int64)
    return np.bincount(y, minlength=n_classes), n_ds


def jaccard_matrix(X: np.ndarray) -> np.ndarray:
    co = np.zeros((X.shape[1], X.shape[1]), dtype=np.int64)
    for s in range(0, len(X), 20000):
        xc = X[s:s + 20000].astype(np.float32)
        co += np.rint(xc.T @ xc).astype(np.int64)
    c = np.diag(co)
    union = c[:, None] + c[None, :] - co
    with np.errstate(divide="ignore", invalid="ignore"):
        jac = np.where(union > 0, co / union, 0.0)
    np.fill_diagonal(jac, 0.0)
    return jac


def theta_from_f(f: np.ndarray, cut_points, levels, promote: bool) -> tuple[np.ndarray, np.ndarray]:
    hi, mid, lo = cut_points
    l_hi, l_mid, l_lo = levels
    theta = np.zeros_like(f, dtype=np.float64)
    theta[f >= lo] = l_lo
    theta[f >= mid] = l_mid
    theta[f >= hi] = l_hi
    promoted = np.zeros(len(f), dtype=bool)
    if promote:
        for d in range(len(f)):
            if not (theta[d] == l_hi).any():
                s = int(np.argmax(f[d]))  # ties -> lowest column index
                theta[d, s] = l_hi
                promoted[d] = True
    return theta, promoted


def prevalence(n_d: np.ndarray, weights: dict) -> tuple[np.ndarray, np.ndarray]:
    order = np.lexsort((np.arange(len(n_d)), -n_d))  # count desc, ties -> label index
    tier = np.empty(len(n_d), dtype=np.int8)
    w = np.empty(len(n_d), dtype=np.float64)
    for t, (part, key) in enumerate(zip(np.array_split(order, 3), ["common", "occasional", "rare"])):
        tier[part] = t
        w[part] = weights[key]
    return w / w.sum(), tier


def greedy_groups(jac: np.ndarray, threshold: float, max_size: int) -> np.ndarray:
    """Group id per symptom (-1 = no group). Greedy single linkage with a size cap."""
    n = jac.shape[0]
    iu, ju = np.triu_indices(n, k=1)
    v = jac[iu, ju]
    keep = v >= threshold
    iu, ju, v = iu[keep], ju[keep], v[keep]
    order = np.lexsort((ju, iu, -v))  # Jaccard desc, ties -> (i, j) asc
    members = {i: [i] for i in range(n)}
    root = list(range(n))
    for k in order:
        a, b = root[iu[k]], root[ju[k]]
        if a == b or len(members[a]) + len(members[b]) > max_size:
            continue
        keep_r, drop_r = min(a, b), max(a, b)
        for m in members[drop_r]:
            root[m] = keep_r
        members[keep_r] += members.pop(drop_r)
    gid = np.full(n, -1, dtype=np.int32)
    g = 0
    for r in sorted(members):
        if len(members[r]) >= 2:
            gid[sorted(members[r])] = g
            g += 1
    return gid


def build(config: dict, cut_points=None, csv_path: Path | None = None) -> tuple[dict, dict]:
    symptoms, diseases = load_vocab()
    csv_path = csv_path or REPO / config["vocabulary"]["source_csv"]
    X, names = load_frame(csv_path, symptoms)
    index = {d: i for i, d in enumerate(diseases)}
    y = np.array([index[normalise(n)] for n in names], dtype=np.int64)
    a = config["association"]
    cut_points = list(cut_points or a["cut_points"])
    n_d, n_ds = disease_symptom_counts(X, y, len(diseases))
    f = n_ds / n_d[:, None]
    theta, promoted = theta_from_f(f, cut_points, a["theta_levels"], a["promote_most_frequent_to_strong"])
    pi, tier = prevalence(n_d, config["prevalence"]["weights"])
    cg = config["correlated_groups"]
    jac = jaccard_matrix(X)
    gid = greedy_groups(jac, cg["jaccard_threshold"], cg["max_size"])
    owner = np.argmax(n_ds, axis=0).astype(np.int32)  # ties -> lowest label index
    owner[n_ds.sum(axis=0) == 0] = -1
    strong = config["single_symptom_cases"]["eligible_theta"]
    eligible = np.zeros_like(theta, dtype=bool)
    for s in range(len(symptoms)):
        d = owner[s]
        if d >= 0 and theta[d, s] == strong:
            eligible[d, s] = True
    struct = {
        "theta": theta.astype(np.float64), "pi": pi, "tier": tier, "group_id": gid,
        "owner": owner, "eligible": eligible, "f_ds": f.astype(np.float32), "n_d": n_d,
        "promoted": promoted, "cut_points": np.array(cut_points),
        "theta_levels": np.array(a["theta_levels"], dtype=np.float64),
    }

    def per_disease(level):
        c = (theta == level).sum(axis=1)
        return {"min": int(c.min()), "median": float(np.median(c)), "max": int(c.max()),
                "diseases_with_none": int((c == 0).sum())}

    levels = a["theta_levels"]
    groups = [[symptoms[i] for i in np.flatnonzero(gid == g)] for g in range(gid.max() + 1)]
    summary = {
        "config": "ml/src/generator_config.yaml",
        "source_csv_sha256": sha256_of(csv_path),
        "cut_points": cut_points,
        "theta_levels": levels,
        "symptoms_per_disease": {"strong_0.80": per_disease(levels[0]),
                                 "moderate_0.40": per_disease(levels[1]),
                                 "weak_0.10": per_disease(levels[2])},
        "diseases_with_promoted_strong_symptom": int(promoted.sum()),
        "prevalence_tiers": {"sizes": [int((tier == t).sum()) for t in range(3)],
                             "weights": config["prevalence"]["weights"],
                             "pi_min": float(pi.min()), "pi_max": float(pi.max())},
        "correlated_groups": {"count": len(groups),
                              "sizes": {str(k): sum(len(g) == k for g in groups) for k in (2, 3, 4)},
                              "symptoms_in_groups": int((gid >= 0).sum()), "groups": groups},
        "symptoms_never_active_in_raw_file": int((owner < 0).sum()),
        "single_symptom_eligible": {"pairs": int(eligible.sum()),
                                    "diseases": int(eligible.any(axis=1).sum())},
        "expected_symptoms_per_record_before_noise": float((pi[:, None] * theta).sum()),
    }
    return struct, summary


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path, default=CONFIG)
    ap.add_argument("--cut-points", type=float, nargs=3, default=None)
    ap.add_argument("--out-npz", type=Path, default=None)
    ap.add_argument("--out-json", type=Path, default=None)
    args = ap.parse_args()
    if args.cut_points is not None and args.out_npz is None:
        raise SystemExit("--cut-points needs --out-npz (headline structure is never overwritten by a variant)")
    config = yaml.safe_load(args.config.read_text(encoding="utf-8"))
    struct, summary = build(config, args.cut_points)
    out_npz = args.out_npz or OUT_NPZ
    out_json = args.out_json or (OUT_JSON if args.cut_points is None else out_npz.with_suffix(".json"))
    out_npz.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out_npz, **struct)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "correlated_groups"}, indent=1))
    print(f"groups: {summary['correlated_groups']['count']}; wrote {out_npz} and {out_json}")


if __name__ == "__main__":
    main()
