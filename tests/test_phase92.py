"""phase92 連番の仕組み・ワイドの参考の試算の純粋な関数のテスト。"""

import sys
from itertools import permutations
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import phase92_adjacent_pairs as p92  # noqa: E402


def test_pair_top3_prob_matches_enumeration():
    q = np.array([0.4, 0.3, 0.2, 0.1])
    m = p92.pair_top3_prob(q)
    brute = np.zeros((4, 4))
    for i, j, k in permutations(range(4), 3):
        p = q[i] * q[j] / (1 - q[i]) * q[k] / (1 - q[i] - q[j])
        for a, b in ((i, j), (i, k), (j, k)):
            brute[a, b] += p
            brute[b, a] += p
    assert np.allclose(m, brute)
    assert abs(m.sum() / 2 - 3) < 1e-9  # 3着内の組は 1 レースで 3 組


def test_region_and_form_and_key():
    assert p92.region(0, 1, 12) == "内" and p92.region(10, 11, 12) == "外" and p92.region(5, 6, 12) == "中"
    assert p92.form_class("前", "前") == "2頭とも前" and p92.form_class("前", None) == "予想なし"
    assert p92.form_class("後", "後") == "2頭とも後" and p92.form_class("前", "後") == "その他"
    assert p92.wide_key(7, 3) == "3-7"


def test_matched_removes_band_composition():
    """隣と far で帯の構成だけが違い、帯の中の超過が同じなら、重みづけた差は 0。"""
    adj = [{"date": "2024-01-01", "exp": 0.1, "obs": 0.2, "pay": 0}] * 3 + [{"date": "2024-01-02", "exp": 0.5, "obs": 0.5, "pay": 0}]
    far = [{"date": "2024-01-01", "exp": 0.1, "obs": 0.2, "pay": 0}] + [{"date": "2024-01-02", "exp": 0.5, "obs": 0.5, "pay": 0}] * 3
    edges = np.array([0.2, 0.3, 0.4, 0.45])
    m = p92.matched(adj, far, edges, np.random.default_rng(0), 50)
    assert abs(m["diff"]) < 1e-12
    raw = (sum(x["obs"] - x["exp"] for x in adj) / 4) - (sum(x["obs"] - x["exp"] for x in far) / 4)
    assert raw > 0.04  # 帯をそろえないと差が出る


def test_roi_diff():
    rows_adj = [{"date": "2024-01-01", "pay": 500}, {"date": "2024-01-02", "pay": 0}]
    rows_far = [{"date": "2024-01-01", "pay": 0}, {"date": "2024-01-02", "pay": 100}, {"date": "2024-01-02", "pay": None}]
    d = p92.roi_diff(rows_adj, rows_far, np.random.default_rng(0), 50)
    assert abs(d["roi_adjacent"] - 2.5) < 1e-12 and abs(d["roi_far"] - 0.5) < 1e-12 and d["n_far"] == 2
