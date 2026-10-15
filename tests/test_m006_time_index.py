"""scripts/m006_time_index.py の部品のテスト(合成のデータ、手計算の例)。"""
import math
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import m006_time_index as m6  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402


def run(date, fig, dist):
    return m2.PastRun(date=date, finish_norm=None, market_log=None, pop_norm=None, margin_per_km=None,
                      l3f_rank_norm=None, prize_log=None, distance_m=dist, dnf=False, fig=fig)


def sc(x):
    return 2.0 * math.tanh(x / 2.0)


def test_new_features_hand_computed():
    runs = [run("2023-01-01", 1.0, 1200), run("2023-02-01", -0.5, 1800), run("2023-03-01", 0.4, 1400),
            run("2023-04-01", None, 1200), run("2023-05-01", 2.0, 1000), run("2023-06-10", 3.0, 1200)]
    surf = ["ダート", "芝", "ダート", "ダート", "芝", "ダート"]
    race = {"date": "2023-06-10", "surface": "ダート", "distance_m": 1600}
    f = m6.new_features(runs, surf, race)
    # 当日(06-10)の走りは使わない。同じダートで fig のある走り: 1.0・0.4
    assert f["V1"] == pytest.approx([sc(0.4), sc(1.0), (sc(1.0) + sc(0.4)) / 2, 0.0])
    # ダートかつ |距離 − 1600| ≤ 400: 1200(1.0)・1400(0.4)
    assert f["V2"] == pytest.approx([sc(0.4), sc(1.0), (sc(1.0) + sc(0.4)) / 2, 0.0])
    # 直近 5 つの fig(古い → 新しい): 1.0・−0.5・0.4・2.0、重み 1/8・1/4・1/2・1
    v = [sc(1.0), sc(-0.5), sc(0.4), sc(2.0)]
    w = np.array([0.125, 0.25, 0.5, 1.0])
    assert f["V3"] == pytest.approx([sc(2.0), max(v), float(np.dot(w, v) / w.sum()), 0.0])


def test_new_features_missing_and_distance():
    runs = [run("2023-01-01", 1.0, 2400)]
    f = m6.new_features(runs, ["芝"], {"date": "2023-02-01", "surface": "芝", "distance_m": 1600})
    assert f["V1"][3] == 0.0 and f["V2"] == [0.0, 0.0, 0.0, 1.0]   # 800m 違いは V2 に入らない
    f = m6.new_features([], [], {"date": "2023-02-01", "surface": "芝", "distance_m": 1600})
    assert all(f[v] == [0.0, 0.0, 0.0, 1.0] for v in m6.VARS)


def test_design_replaces_fig_columns():
    n, p = 3, len(m6.mg.FEATS)
    X = np.arange(n * p, dtype=float).reshape(n, p)
    row = m2.RaceRow(race_id="r", date="2023-01-01", keys=["a", "b", "c"], X=X, finish={}, horse_numbers={},
                     win_odds={}, conditions=None, race_name=None, no_history_share=0.0, a1_scores=[0.0] * 3)
    new = {v: np.full((n, 4), -1.0) for v in m6.VARS}
    r = {"row": row, "new": new, "logq": np.log(np.array([0.5, 0.3, 0.2])), "n": 3, "dirt": 0}
    knots = np.quantile(np.log(np.linspace(0.02, 0.6, 50)), m6.mg.KNOT_Q)
    base, v1, add = (m6.design(r, (True, s), knots) for s in ("base", "V1", "add_V1"))
    k = base.shape[1] - p
    assert np.array_equal(base[:, k:], X)
    assert np.all(v1[:, k + np.array(m6.FIG_COLS)] == -1.0)
    others = [i for i in range(p) if i not in m6.FIG_COLS]
    assert np.array_equal(v1[:, k + np.array(others)], X[:, others])
    assert add.shape[1] == base.shape[1] + 4
