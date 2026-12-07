import sys
from pathlib import Path

import numpy as np

ML = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ML / "src"))
from build_generator_structure import greedy_groups, prevalence, theta_from_f  # noqa: E402
from generate_corpus import Generator  # noqa: E402


def tiny_struct():
    # 3 diseases x 8 symptoms; symptoms 4 and 5 form a correlated group
    theta = np.array([
        [0.8, 0.4, 0.1, 0.0, 0.4, 0.4, 0.0, 0.0],
        [0.0, 0.8, 0.0, 0.4, 0.0, 0.0, 0.1, 0.0],
        [0.1, 0.0, 0.8, 0.0, 0.8, 0.4, 0.0, 0.0],
    ])
    gid = np.array([-1, -1, -1, -1, 0, 0, -1, -1])
    eligible = np.zeros_like(theta, dtype=bool)
    eligible[0, 0] = eligible[1, 1] = True
    pi = np.array([3, 2, 1], dtype=float) / 6
    return {"theta": theta, "pi": pi, "group_id": gid, "eligible": eligible}


def test_symptom_rates_match_theta_without_noise():
    g = Generator(tiny_struct(), noise=0.0)
    X, y, meta = g.generate(60000, 0, seed=7)
    assert meta["bits_flipped"] == 0
    theta = tiny_struct()["theta"]
    for d in range(3):
        rows = X[y == d]
        n = len(rows)
        # empty records are redrawn, which conditions on "at least one symptom": compare with
        # theta / P(non-empty) (exact for independent units, and the group shares one draw)
        emp = rows.mean(axis=0)
        units = {}
        for s in np.flatnonzero(theta[d] > 0):
            key = ("g", theta[d, s]) if tiny_struct()["group_id"][s] == 0 else ("s", s)
            units[key] = theta[d, s]
        p_nonempty = 1 - np.prod([1 - p for p in units.values()])
        expected = theta[d] / p_nonempty
        se = np.sqrt(expected * (1 - np.minimum(expected, 1)) / n) + 1e-9
        assert (np.abs(emp - expected) < 4 * se + 1e-12).all(), (d, emp, expected)
    # pi_d: disease shares within sampling error
    share = np.bincount(y, minlength=3) / len(y)
    assert np.allclose(share, tiny_struct()["pi"], atol=4 * np.sqrt(0.25 / len(y)))


def test_group_members_at_same_level_share_one_draw():
    g = Generator(tiny_struct(), noise=0.0)
    X, y, _ = g.generate(20000, 0, seed=3)
    d0 = X[y == 0]
    assert (d0[:, 4] == d0[:, 5]).all()  # same level 0.4 in disease 0 -> shared draw
    d2 = X[y == 2]
    assert not (d2[:, 4] == d2[:, 5]).all()  # different levels in disease 2 -> independent


def test_flip_rate_matches_noise():
    g = Generator(tiny_struct(), noise=0.005)
    X, y, meta = g.generate(40000, 0, seed=11)
    rate = meta["empirical_flip_rate"]
    se = np.sqrt(0.005 * 0.995 / meta["bits_drawn"])
    assert abs(rate - 0.005) < 4 * se
    # symptom 7 is associated with no disease: it is 1 only through a flip
    assert abs(X[:, 7].mean() - 0.005) < 4 * np.sqrt(0.005 / len(X)) + 0.001


def test_single_symptom_records_and_determinism():
    g = Generator(tiny_struct(), noise=0.0)
    X1, y1, m1 = g.generate(1000, 100, seed=5)
    X2, y2, _ = g.generate(1000, 100, seed=5)
    assert (X1 == X2).all() and (y1 == y2).all()
    assert m1["rows_with_single_symptom_after_noise"] >= 100
    singles = X1[X1.sum(axis=1) == 1]
    assert singles.shape[0] >= 100
    assert (X1.sum(axis=1) > 0).all()


def test_theta_levels_and_promotion():
    f = np.array([[0.7, 0.3, 0.06, 0.01], [0.5, 0.2, 0.0, 0.0]])
    theta, promoted = theta_from_f(f, [0.6, 0.25, 0.05], [0.8, 0.4, 0.1], True)
    assert theta[0].tolist() == [0.8, 0.4, 0.1, 0.0]
    assert theta[1].tolist() == [0.8, 0.1, 0.0, 0.0] and promoted.tolist() == [False, True]


def test_groups_capped_at_four():
    n = 6
    jac = np.full((n, n), 0.9)
    np.fill_diagonal(jac, 0)
    gid = greedy_groups(jac, 0.5, 4)
    sizes = np.bincount(gid[gid >= 0])
    assert sizes.max() <= 4 and (gid >= 0).sum() == 6  # a 4-group and a 2-group


def test_prevalence_thirds():
    pi, tier = prevalence(np.array([10, 50, 30, 20, 40, 60]), {"common": 3, "occasional": 2, "rare": 1})
    assert tier.tolist() == [2, 0, 1, 2, 1, 0]
    assert np.isclose(pi.sum(), 1) and np.isclose(pi[5] / pi[0], 3)
