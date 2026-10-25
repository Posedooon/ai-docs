import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import phase112_front_adjacent as p112  # noqa: E402
import phase92_adjacent_pairs as p92  # noqa: E402

Q = np.array([0.35, 0.2, 0.15, 0.12, 0.1, 0.08])


def test_horse_top3_matches_triples():
    h = p112.horse_top3(p92.pair_top3_prob(Q))
    t = p112.top3_from_triples(p112.harville_triples(Q))
    assert np.allclose(h, t)
    assert abs(h.sum() - 3) < 1e-9


def test_adjacent_triples_same_as_phase93():
    from keiba_ai.nar_display import apply_adjacent
    from keiba_ai.probabilities import compute_finish_probabilities
    base = compute_finish_probabilities({str(i + 1): float(v) for i, v in enumerate(Q)}, 1.0, 1.0)
    want = apply_adjacent(base, 1.10).triple
    got = p112.adjacent_triples(base.triple, 1.10)
    assert np.allclose(want, got)
    assert np.allclose(base.triple, p112.harville_triples(Q))
    # 勝率は変わらない
    assert np.allclose(got.sum(axis=(1, 2)), base.triple.sum(axis=(1, 2)))


def test_fit_r_is_one_when_actual_equals_h():
    horses = [{"grp": g, "h": h, "top3": h} for g in ("前", "中", None) for h in (0.1, 0.3, 0.6)]
    edges = np.array([0.2, 0.5])
    r = p112.fit_r(horses, edges)
    assert all(abs(v - 1) < 1e-12 for v in r.values())


def test_pair_class():
    assert p112.pair_class("前", "前") == "前×前"
    assert p112.pair_class("中", "前") == "前×中後"
    assert p112.pair_class("後", "中") == "中後×中後"
    assert p112.pair_class(None, "前") is None


def _pairs(adj_ratio: float, far_ratio: float):
    out = []
    for c in p112.CLASSES:
        for b, e in enumerate((0.05, 0.15, 0.3)):
            for k in range(10):
                out.append({"date": f"2024-01-{k + 1:02d}", "gap": 1, "cls": c, "exp": e, "exp_c": e, "obs": e * adj_ratio})
                out.append({"date": f"2024-01-{k + 1:02d}", "gap": "far", "cls": c, "exp": e, "exp_c": e, "obs": e * far_ratio})
    return out


def test_factors_ratio_of_ratios():
    edges = np.array([0.1, 0.2])
    arr, nb = p112.class_factor_arr(_pairs(1.2, 1.0), edges)
    f = p112.factors(arr.sum(0), nb, 3)[0]
    assert np.allclose(f, 1.2)
    arr, nb = p112.class_factor_arr(_pairs(1.1, 1.1), edges)
    assert np.allclose(p112.factors(arr.sum(0), nb, 3)[0], 1.0)
    assert np.allclose(p112.abs_ratio(arr.sum(0), nb, 3)[0], 1.1)


def test_period_limits():
    """レビュー 3: 地方は 2026-06-30 まで(取り置き 2026-07〜09 を読まない)、中央は 2024 まで。"""
    assert p112.LIMITS["nar"] == "2026-06-30"
    assert p112.LIMITS["jra"] <= "2024-12-31"


def test_formation_uses_only_prior_days():
    """レビュー 2: 隊列の予想は前日までの走だけ(phase87 のテストを再使用)。"""
    import test_phase87
    test_phase87.test_formation_pred_uses_only_prior_days()
