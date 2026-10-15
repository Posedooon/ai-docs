"""scripts/m004_segment_weights.py の部品のテスト(合成のデータだけ)。"""
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import m004_segment_weights as m4  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402


def _rows(n_races=150, p=4, seed=0, seg_effect=0.0):
    rng = np.random.default_rng(seed)
    rows, segs = [], []
    for i in range(n_races):
        n = 8
        X = rng.normal(size=(n, p))
        s = i % 2
        w = np.array([1.0, -0.5, 0.0, 0.3]) + (seg_effect * np.array([0, 0, 1.0, 0]) if s else 0)
        u = X @ w + rng.gumbel(size=n)
        order = np.argsort(-u)
        finish = np.empty(n, dtype=int)
        finish[order] = np.arange(1, n + 1)
        keys = [f"h{i}_{j}" for j in range(n)]
        rows.append(m2.RaceRow(race_id=f"r{i}", date="2022-01-01", keys=keys, X=X, finish=dict(zip(keys, finish.tolist())),
                               horse_numbers={k: j + 1 for j, k in enumerate(keys)}, win_odds={k: 2.0 for k in keys},
                               conditions=None, race_name=None, no_history_share=0.0, a1_scores=[0.0] * n))
        segs.append(s)
    return rows, np.array(segs)


def test_one_segment_matches_v2_fit():
    rows, _ = _rows()
    ref = m2.fit_conditional_logit(rows, 0.001, [f"c{i}" for i in range(4)], (1.0, 0.5, 0.25))
    # ずれの列が無い(全部を市場の列とみなす)とき、損失は v2 と同じ
    m = m4.fit_seg(rows, np.zeros(len(rows), dtype=int), 1, 4, 0.01, l2=0.001, stage_weights=(1.0, 0.5, 0.25))
    assert np.allclose(m.wc, ref.coef, atol=1e-5)
    assert m.wd.size == 0


def test_win_probabilities_valid():
    rows, segs = _rows(n_races=30, seg_effect=1.0)
    m = m4.fit_seg(rows, segs, 2, 1, 0.01, stage_weights=(1.0, 0.5, 0.25))
    X = rows[0].X
    p = m.win_probabilities(X, 1)
    assert p.sum() == pytest.approx(1.0) and (p > 0).all()


def test_segment_deviation_learned_and_shrunk():
    rows, segs = _rows(n_races=400, seed=1, seg_effect=1.5)
    loose = m4.fit_seg(rows, segs, 2, 1, 0.001)
    tight = m4.fit_seg(rows, segs, 2, 1, 10.0)
    # 条件 1 で特徴 2(ずれの列の index 1。先頭の 1 列を市場とみなす)の重みが大きい
    assert (loose.wc[2] + loose.wd[1, 1]) - (loose.wc[2] + loose.wd[0, 1]) > 0.5
    assert np.abs(tight.wd).max() < np.abs(loose.wd).max()


def test_segmenters():
    r = {"surface": "ダート", "distance": 1400, "venue": "05"}
    assert m4.SEGMENTERS["surface"][1](r) == 1
    assert m4.SEGMENTERS["dist"][1](r) == 0
    assert m4.SEGMENTERS["dist"][1]({**r, "distance": 1401}) == 1
    assert m4.SEGMENTERS["dist"][1]({**r, "distance": 2001}) == 2
    assert m4.SEGMENTERS["venue"][0][m4.SEGMENTERS["venue"][1](r)] == "東京"
    assert m4.SEGMENTERS["venue"][1]({**r, "venue": "99"}) == 10
