"""phase156 要る元手の計算: 形の計算と抽出の点検(合成の行、DB なし)。"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from phase156_bankroll import MONTHS, PATHS, race_forms, simulate  # noqa: E402

# (馬番, 着順, 単勝オッズ, 人気)。1 番人気は 3 番(1.4 倍)で S1、2・3・4 番人気は 5・1・7 番
ROWS = [(3, 1, 1.4, 1), (5, 2, 4.0, 2), (1, 4, 6.0, 3), (7, 3, 9.0, 4), (2, 5, 20.0, 5), (4, 6, 30.0, 6)]
PAY = {"単勝": {"3": 140}, "複勝": {"3": 110, "5": 150, "7": 200},
       "馬単": {"3-5": 520}}


def test_race_forms_s1():
    c = race_forms(ROWS, PAY)
    assert c == {"F1_place_fav": 110, "F2_exacta_fav_234": 520, "F4_place_s1": 110, "F3_exacta_s1_234": 520,
                 "F5_exacta_234_s1": 0, "F6_exacta_s1_multi": 520}


def test_race_forms_s1_reverse():
    pay = dict(PAY, **{"馬単": {"1-3": 900}})  # 3 番人気の 1 番が 1 着、抜けた馬が 2 着
    c = race_forms(ROWS, pay)
    assert (c["F3_exacta_s1_234"], c["F5_exacta_234_s1"], c["F6_exacta_s1_multi"]) == (0, 900, 900)


def test_race_forms_not_s1_and_no_exacta():
    rows = [(3, 1, 2.0, 1)] + ROWS[1:]  # 1/オッズの和 1.11
    c = race_forms(rows, {"単勝": {"3": 200}, "複勝": {"3": 120}})
    assert c == {"F1_place_fav": 120}  # 馬単の払戻なし・S1 でない


def test_race_forms_excluded():
    assert race_forms(ROWS[:4], PAY) is None  # 5 頭未満
    assert race_forms(ROWS, {"単勝": {"3": 140}}) is None  # 複勝の払戻なし


def test_simulate_shapes_and_bankroll():
    rng = np.random.default_rng(0)
    pool = np.array([0.0] * 7 + [300.0] * 3)  # 100 円 1 点、回収率 90%
    r = simulate(pool, 1, 100, 10, rng)
    assert r["stake_6m"] == 100 * 10 * MONTHS
    assert 0.8 < r["roi_6m_mean"] < 1.0
    assert r["max_drawdown_p95"] >= r["max_drawdown_p50"] >= 0
    assert r["bankroll_needed_yen"] % 1000 == 0 and r["bankroll_needed_yen"] >= r["max_drawdown_p95"]
    assert PATHS == 10_000
