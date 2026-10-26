"""phase122 地方 v4 の群の特徴のテスト(合成の入力だけ。DB は読まない)。"""

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from keiba_ai import nar_v4 as v4  # noqa: E402
from keiba_ai.model_v2 import RaceRow  # noqa: E402


def _row(odds, nums=None, rid="r1"):
    keys = [f"h{i}" for i in range(len(odds))]
    nums = nums or list(range(1, len(odds) + 1))
    return RaceRow(race_id=rid, date="2026-01-05", keys=keys, X=np.zeros((len(odds), 3)), finish={k: i + 1 for i, k in enumerate(keys)},
                   horse_numbers=dict(zip(keys, nums)), win_odds=dict(zip(keys, odds)), conditions=None, race_name=None,
                   no_history_share=0.0, a1_scores=[], course="42|1600")


def test_market_q_and_ranks():
    r = _row([2.0, 4.0, 4.0, 10.0], nums=[3, 2, 1, 4])
    q = v4.market_q(r)
    assert abs(q.sum() - 1) < 1e-9
    rank = v4.pop_ranks(r, q)
    assert list(rank) == [1, 3, 2, 4]  # 同じ q は馬番の小さい方(1 番)が上
    assert v4.market_q(_row([2.0, 0.0, 3.0])) is None  # オッズの欠け = 市場の確率を作れない


def test_g3_bands_one_hot():
    r = _row([2.0, 3.0, 5.0, 8.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0])  # 12 頭
    q = v4.market_q(r)
    c = v4.g3_cols(r, q)
    assert c.shape == (12, v4.group_width("G3", 0))
    assert (c.sum(axis=1) <= 1).all()  # 1 頭はたかだか 1 つの帯
    assert c.sum() == 12  # 12 頭で基準の帯(3〜7 番人気 × ≤10 頭)は無いので全員どこかの帯


def test_g3_baseline_dropped():
    r = _row([2.0, 3.0, 5.0, 8.0, 20.0])  # 5 頭: 3〜5 番人気 × ≤10 頭は基準
    c = v4.g3_cols(r, v4.market_q(r))
    assert c.sum() == 2  # 1 番人気と 2 番人気だけ


def test_g4_g7_shapes():
    r = _row([2.0, 3.0, 5.0, 8.0], nums=[1, 2, 5, 6])
    q = v4.market_q(r)
    g4 = v4.g4_cols(r, q)
    assert g4.shape == (4, 3) and g4[0, 1] > 0 and g4[1, 2] > 0 and g4[2, 1] == 0
    g7 = v4.g7_cols(r, q)
    assert g7.shape == (4, 2)
    assert abs(g7[0, 0] - q[1]) < 1e-9 and g7[1, 1] == 1.0 and g7[2, 1] == 0.0  # 1 番(h0)の隣は 2 番だけ、2 番の隣に 1 番人気


def test_g2_missing_is_zero():
    r = _row([2.0, 3.0])
    flags = {("r1", "h0"): {"R1": True, "R2": None, "R4": False}}
    c = v4.g2_cols(r, flags)
    assert c.shape == (2, len(v4.R_NAMES) + 2)
    assert c[0, 0] == 1 and c[0, 1] == 0 and c[0, -2] == 5 and c[0, -1] == 1  # None は 0、欠けの印 5(R2・R3・R5〜R7)
    assert c[1, -2] == 7 and c[1, -1] == 0  # 無い馬は全部欠け


def test_pedigree_stats_walk_forward():
    ps = v4.PedigreeStats({"a": ("S1", "D1"), "b": (None, None)})
    assert ps.features("b", 1400) == [0.0, 0.0, 0.0, 1.0]
    f0 = ps.features("a", 1400)
    ps.update_day([("a", 1400, True)] * 50)
    f1 = ps.features("a", 1400)
    assert f1[0] > f0[0] and f1[3] == 0.0


def test_g6_bday():
    r = _row([2.0, 3.0, 4.0])
    c = v4.g6_cols(r, {"r1": None})
    assert (c[:, 0] == 0).all() and (c[:, 1] == 1).all()
    c = v4.g6_cols(r, {"r1": 0.5})
    assert c[0, 0] < 0 < c[2, 0] and (c[:, 1] == 0).all()


def test_design_width():
    import nar_v4_explore as ex

    r = _row([2.0, 3.0, 4.0])
    q = v4.market_q(r)
    aux = {"rflags": {}, "pedmap": {}, "bday": {}}
    knots = np.array([-3.0, -2.0, -1.5, -1.0, -0.5])
    market = ex.tm.market_cols(np.log(q), knots)
    X = v4.design(r, q, market, v4.GROUPS, aux)
    assert X.shape[1] == market.shape[1] + sum(v4.group_width(g, 3) for g in v4.GROUPS)


def test_power_forward():
    import nar_v4_explore as ex

    p = ex.power_forward(0.004, [-0.0016, 0.0043], 6462)
    assert 0.0014 < p["se_now"] < 0.0016
    assert p["power"]["half"]["power"] < p["power"]["ci_near_zero"]["power"] or p["power"]["ci_near_zero"]["effect"] == 0.0
    assert ex.power_forward(0.0, [-0.001, 0.001], 1000)["power"]["half"]["power"] < 0.05
