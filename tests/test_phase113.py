import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase99_adjacent_proximity as p99  # noqa: E402
import phase113_first_corner as p113  # noqa: E402


def test_classes():
    assert p113.dist_class(299.9, [300.0, 377.0]) == "短"
    assert p113.dist_class(300.0, [300.0, 377.0]) == "中"
    assert p113.dist_class(377.0, [300.0, 377.0]) == "長"
    assert p113.head_class(12, "jra") == "≤12" and p113.head_class(13, "jra") == "13〜15" and p113.head_class(16, "jra") == "16以上"
    assert p113.head_class(9, "nar") == "≤9" and p113.head_class(12, "nar") == "12以上"


def _rows():
    rng = np.random.default_rng(1)
    out = []
    for c, cls, bump in (("A", "長", 0.0), ("B", "長", 0.01), ("C", "短", 0.03), ("D", "短", 0.02)):
        for k in range(60):
            for gap in (1, "far"):
                e = float(rng.choice([0.05, 0.12, 0.3]))
                o = float(rng.random() < e + (bump if gap == 1 else 0))
                out.append({"date": f"2024-0{1 + k % 9}-{1 + k % 27:02d}", "cluster": c, "dist_class": cls, "gap": gap,
                            "exp": e, "obs": o, "region": ("内", "中", "外")[k % 3]})
    return out


def test_point_matches_phase99():
    rows = _rows()
    edges = np.array([0.08, 0.1, 0.2, 0.25])
    res = p113.did_cluster(rows, edges, np.random.default_rng(0), 200)
    sel = lambda g, c: [x for x in rows if x["gap"] == g and x["dist_class"] == c]  # noqa: E731
    ref = p99.matched_k([(sel(1, "長"), sel("far", "長")), (sel(1, "短"), sel("far", "短"))],
                        lambda x: p113.stratum(x, edges), np.random.default_rng(0), 200)
    assert abs(res["did_short_minus_long"]["diff"] - ref["did"]["diff"]) < 1e-12
    assert res["n_clusters"]["短"] == 2 and res["n_clusters"]["長"] == 2
    lo, hi = res["did_short_minus_long"]["ci95_cluster"]
    assert lo <= res["did_short_minus_long"]["diff"] <= hi


def test_cluster_boot_sums():
    arr = np.arange(12, dtype=float).reshape(3, 4)
    b = p113.cluster_boot(arr, np.random.default_rng(0), 50)
    assert b.shape == (50, 4)
    assert np.allclose(b.sum(1) % 1, 0)


def test_period_and_est_fixed():
    assert p113.LIMITS["nar"] == "2026-06-30" and p113.LIMITS["jra"] <= "2024-12-31"
    import hashlib
    assert hashlib.sha256(p113.EST.read_bytes()).hexdigest()[:12] == p113.EST_SHA
