"""phase88 ポジション争い・内外の偏りの効き方の差(探索)の純粋な関数のテスト。"""

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import phase88_position_battle as p88  # noqa: E402


def test_race_info_counts_front_candidates():
    f, n = p88.race_info([0.1, 0.25, 0.3, None, 0.9, 0.6], list("abcdef"))
    assert n == 2  # 0.25 以下(境目を含む)
    assert f["d"]["grp"] is None and f["a"]["grp"] == "前"


def test_battle_classes():
    assert [p88.battle(k) for k in (0, 1, 2, 3, 5)] == ["few", "few", None, "many", "many"]
    front = {"grp": "前", "leader": False, "lone": False}
    assert p88.j_front_battle(front, 3, "many") is True and p88.j_front_battle(front, 3, "few") is None
    assert p88.j_front_battle({"grp": "後", "leader": False, "lone": False}, 0, "few") is False


def test_joint_did_matches_matched_diff():
    """4 群をまとめた差の差の点推定は、ha.matched_diff の差 2 つの差と同じ。"""
    import horse_aptitude as ha
    rng = np.random.default_rng(1)
    rows = []
    for i in range(400):
        rw = ha.Row(f"r{i // 8}", f"2024-01-{1 + i % 20:02d}", f"h{i}", float(rng.uniform(0.1, 0.6)), 0.1,
                    bool(rng.uniform() < 0.4), False, float("nan"), float("nan"))
        grp = i % 2 == 0
        rw.flags = {"a": grp if i % 4 < 2 else None, "b": grp if i % 4 >= 2 else None}
        rows.append(rw)
    dec = np.quantile([r.exp3 for r in rows], np.linspace(0.1, 0.9, 9))
    j = p88.joint_did(rows, "a", "b", dec, np.random.default_rng(0), 50)
    ma = ha.matched_diff(rows, "a", dec, np.random.default_rng(0), 10)["excess_top3"]["diff"]
    mb = ha.matched_diff(rows, "b", dec, np.random.default_rng(0), 10)["excess_top3"]["diff"]
    assert abs(j["diff"] - (ma - mb)) < 1e-9 and j["ci95"][0] <= j["diff"] <= j["ci95"][1]


def test_heads_band():
    assert [p88.heads_band(n) for n in (8, 10, 11, 14, 15, 18)] == ["<=10", "<=10", "11-14", "11-14", "15+", "15+"]


def test_lane_diff_matches_separate_gammas():
    def rs(date, c, e):
        return {"date": date, "b_day": 0.2, "c": np.array(c), "e": np.array(e), "base": 0.0}
    front = [rs("2024-01-01", [-0.5, 0.0], [0.3, 0.0]), rs("2024-01-02", [0.5, 0.0], [-0.1, 0.0])]
    back = [rs("2024-01-01", [0.0, 0.5], [0.0, -0.2]), rs("2024-01-02", [0.0, -0.5], [0.0, 0.05])]
    d = p88.lane_diff(front, back, np.random.default_rng(0), 50)
    g = lambda xs: sum(float((x["b_day"] * x["c"] * x["e"]).sum()) for x in xs) / sum(float(((x["b_day"] * x["c"]) ** 2).sum()) for x in xs)  # noqa: E731
    assert abs(d["gamma_front"] - g(front)) < 1e-12 and abs(d["diff"] - (g(front) - g(back))) < 1e-12
    assert d["n_days"] == 2 and len(d["ci95"]) == 2
