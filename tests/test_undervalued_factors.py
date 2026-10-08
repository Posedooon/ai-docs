"""過小評価の条件探し(phase23)の条件判定のテスト。データはテスト専用の合成値。"""

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import undervalued_factors as uf  # noqa: E402


def run(date, finish=3, hc=16, f3_rank=None, pos=None, surface="芝", dist=1600, cond="良", weight=55.0, jockey="J1", waku=4,
        course=("05", "芝", 1600)):
    return uf.Run(date, surface, dist, cond, finish, hc, f3_rank, pos, weight, jockey, waku, course)


CUR = {"surface": "芝", "distance": 1600, "condition": "良", "weight": 55.0, "jockey": "J1", "waku": 4}


def test_f1_f3_f4_f5():
    hist = [run("2025-01-05", finish=2), run("2025-02-05", finish=8), run("2025-03-05", finish=5),
            run("2025-07-01", finish=12, f3_rank=2, cond="不良")]
    f = uf.judge(CUR, hist, None, None, {})
    assert f["F1"] is True  # 上がり2位で12着
    assert f["F3"] is True  # 前走12着、その前3走に2着
    assert f["F4"] is True  # 不良で大敗→今回良
    assert f["F5"] is True  # 前走は118日ぶり
    assert f["F8"] is None and f["F10"] is None  # 訓練期間の基準が無ければ判定しない


def test_f2_needs_three_earlier_runs():
    hist = [run("2025-01-05", pos=0.2), run("2025-02-05", pos=0.25), run("2025-03-05", pos=0.7, finish=9)]
    assert uf.judge(CUR, hist, None, None, {})["F2"] is None  # 前の走が2走だけ
    hist.insert(0, run("2024-12-01", pos=0.15))
    assert uf.judge(CUR, hist, None, None, {})["F2"] is True  # 0.7 − 平均0.2 ≥ 0.30 かつ 9着


def test_middle_withdrawal_counts_as_bad():
    hist = [run("2025-01-05"), run("2025-02-05", finish=None, f3_rank=1)]
    assert uf.judge(CUR, hist, None, None, {})["F1"] is True  # 中止は6着以下扱い


def test_distance_weight_jockey_surface_waku():
    prev = run("2025-03-05", dist=2000, weight=57.0, jockey="J2", surface="ダート", waku=8, course=("05", "ダート", 2000))
    ctx = {"jockey_threshold": 0.1, "outer_bad_courses": {("05", "ダート", 2000)}}
    f = uf.judge(CUR, [prev], 0.6, 0.45, ctx)
    assert f["F6"] and f["F7"] and f["F8"] and f["F9"] and f["F10"]
    f2 = uf.judge({**CUR, "jockey": "J2"}, [prev], 0.6, 0.45, ctx)
    assert f2["F8"] is False  # 同じ騎手は強化ではない


def test_parse_first_ratio():
    assert uf.parse_first_ratio("3-4-5", 10) == 0.3
    assert uf.parse_first_ratio("3", 10) is None  # 値が1つ(直線など)は使わない
    assert uf.parse_first_ratio(None, 10) is None


def test_holm():
    assert uf.holm({"a": 0.001, "b": 0.02, "c": 0.04}) == {"a": True, "b": True, "c": True}
    assert uf.holm({"a": 0.001, "b": 0.04, "c": 0.03}) == {"a": True, "b": False, "c": False}


def test_logistic_recovers_identity():
    rng = np.random.default_rng(0)
    x = rng.uniform(0.05, 0.6, 20000)
    y = (rng.uniform(size=x.size) < x).astype(float)
    a, b = uf.fit_logistic(x, y)
    assert abs(a) < 0.1 and abs(b - 1) < 0.1
