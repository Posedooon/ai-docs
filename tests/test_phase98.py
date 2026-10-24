"""phase98 隣の馬番 × 当日の内外の偏り(探索)の純粋な関数のテスト。手で作った値だけ。"""

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import phase92_adjacent_pairs as p92  # noqa: E402
import phase98_adjacent_bias as p98  # noqa: E402


def _lane(rid, date, R, resid, track="05", surface="芝"):
    return {"race_id": rid, "date": date, "R": R, "resid": resid, "track": track, "surface": surface}


def test_b_loo_excludes_own_race():
    lane = [_lane("a", "2024-01-01", 1, 0.3), _lane("b", "2024-01-01", 2, -0.1), _lane("c", "2024-01-01", 3, None),
            _lane("d", "2024-01-01", 4, 0.2, surface="ダート"), _lane("e", "2024-01-02", 1, 0.5)]
    b = p98.b_loo(lane)
    assert b["a"] == (-0.1 / (1 + p98.K), 1)                       # 自分(0.3)は入らない
    assert b["c"] == ((0.3 - 0.1) / (2 + p98.K), 2)                 # 自分の r が無いレースは他の 2 つ
    assert b["d"] == (None, 0) and b["e"] == (None, 0)              # 同じ日・場・芝ダの他のレースが無い
    h1 = p98.b_loo(lane, parity=1)                                  # R が奇数の他のレースだけ
    assert h1["b"] == (0.3 / (1 + p98.K), 1) and h1["a"] == (None, 0)


def test_classes_and_strata():
    assert p98.n_band(3) == "1-3" and p98.n_band(4) == "4-7" and p98.n_band(8) == "8+"
    e = (0.01, 0.03)
    assert [p98.size_class(v, e) for v in (0.0, -0.01, 0.02, -0.05, None)] == ["小さい", "小さい", "中", "大きい", None]
    assert p98.dir_class(-0.05, e) == "内有利" and p98.dir_class(0.05, e) == "外有利"
    assert p98.dir_class(0.02, e) is None and p98.dir_class(0.0, e) == "小さい" and p98.size_class(0.1, None) is None
    races = [{"track": "05", "surface": "芝", "n_others": n, "b_loo": v} for n, v in ((5, 0.01), (5, -0.02), (5, 0.03), (2, 0.5))]
    se = p98.strat_edges(races)
    assert set(se) == {("05", "芝", "4-7"), ("05", "芝", "1-3")}      # 層の中で切る(レビュー 2)


def test_quad_slope_sign():
    c = np.array([-0.5, -0.25, 0.0, 0.25, 0.5])
    assert p98.quad_slope(np.array([1.0, 0, 0, 0, 1.0]), c) > 0      # 両端が来た
    assert p98.quad_slope(np.array([0, 0, 1.0, 0, 0]), c) < 0


def test_reliability():
    r = p98.reliability([1.0, 2.0, 3.0, 4.0], [1.1, 1.9, 3.2, 3.9])
    assert r["split_half_r"] > 0.99 and abs(r["spearman_brown"] - 2 * r["split_half_r"] / (1 + r["split_half_r"])) < 1e-12
    assert p98.reliability([1.0], [1.0]) == {}


def test_matched2_matches_two_matched():
    rng = np.random.default_rng(3)

    def rows(n, shift):
        out = []
        for i in range(n):
            ex = float(rng.uniform(0.01, 0.3))
            out.append({"date": f"2024-01-{1 + i % 25:02d}", "exp": ex, "obs": float(rng.uniform() < ex + shift)})
        return out
    a_adj, a_far, b_adj, b_far = rows(300, 0.0), rows(600, 0.0), rows(300, 0.05), rows(600, 0.0)
    edges = p92.band_edges(a_adj + a_far + b_adj + b_far)
    m = p98.matched2(a_adj, a_far, b_adj, b_far, edges, np.random.default_rng(0), 50)
    ma = p92.matched(a_adj, a_far, edges, np.random.default_rng(0), 10)["diff"]
    mb = p92.matched(b_adj, b_far, edges, np.random.default_rng(0), 10)["diff"]
    assert abs(m["diff"] - (mb - ma)) < 1e-12 and abs(m["a"] - ma) < 1e-12 and m["ci95"][0] <= m["diff"] <= m["ci95"][1]
