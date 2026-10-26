"""phase116 配当特化のベース作り(scripts/phase116_payout_explore.py)の判定・買い目・払戻の照合のテスト。DB は読まない。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import phase116_payout_explore as p  # noqa: E402


def test_pop_ranks_tie_breaks_by_number():
    assert p.pop_ranks([2.0, 1.5, 2.0, 9.0], [7, 3, 2, 1]) == [3, 1, 2, 4]


def test_band_of():
    assert p.band_of(0.69, p.RATIO_BANDS) == "<0.7"
    assert p.band_of(1.3, p.RATIO_BANDS) == "1.3-1.6"
    assert p.band_of(5.0, p.RATIO_BANDS) == ">=1.6"
    assert p.band_of(9.99, p.PAY_BANDS) == "<10" and p.band_of(10.0, p.PAY_BANDS) == "10-30"
    assert [p.band_of(k, p.POP_BANDS) for k in (1, 3, 4, 7, 8, 18)] == ["1-3", "1-3", "4-7", "4-7", "8+", "8+"]


def test_r_flags_uses_only_pre_race_inputs_and_none_counts_zero():
    pv111 = {"win": True, "first": 1, "gap": 100, "pos4": 0.1}
    pv110 = {"fin": "4+", "margin": 3.0, "dist": 1600, "pos": "前", "side": None}
    ti = {"in_window": True, "k": 2, "j_pop": 3, "j_date": "2025-01-01", "j_class": None}
    f = p.r_flags(True, 3, pv111, pv110, 120, ti, "シルバーステート", nar=True)
    assert f == {"R1": True, "R2": True, "R3": True, "R4": True, "R5": True, "R6": True, "R7": True}
    assert p.r_sum(f, p.R_NAMES_NAR) == 7
    # 判定できない物は None で、和では 0
    g = p.r_flags(None, 0, None, None, None, None, None, nar=True)
    assert g == {"R1": None, "R2": None, "R3": None, "R4": None, "R5": False, "R6": None, "R7": None}
    assert p.r_sum(g, p.R_NAMES_NAR) == 0
    # 中央は R1〜R4 だけ
    h = p.r_flags(False, 0, {"win": True, "first": 3, "gap": 10}, {"fin": "1", "margin": 0.0, "dist": 1600}, 30, None, None, nar=False)
    assert set(h) == {"R1", "R2", "R3", "R4"} and h["R2"] is False and h["R3"] is None and h["R4"] is False


def test_r3_big_loss_scaled_by_distance():
    big = {"fin": "4+", "margin": 2.4, "dist": 2000}  # 2.0 × 2000/1600 = 2.5 → 大敗でない
    assert p.r_flags(None, 0, None, big, None, None, None, nar=False)["R3"] is False
    big["margin"] = 2.5
    assert p.r_flags(None, 0, None, big, None, None, None, nar=False)["R3"] is True


def test_r5_transfer_rules():
    first = {"in_window": True, "k": 1, "j_pop": 1}
    assert p.r_flags(None, 0, None, None, None, first, None, nar=True)["R5"] is True
    # 2026-10-26 訂正: H088 の向き(中央の人気 ≤ 5 が買いかぶり)にそろえた
    k3_hi = {"in_window": True, "k": 3, "j_pop": 5}
    assert p.r_flags(None, 0, None, None, None, k3_hi, None, nar=True)["R5"] is True
    k3_low = {"in_window": True, "k": 3, "j_pop": 6}
    assert p.r_flags(None, 0, None, None, None, k3_low, None, nar=True)["R5"] is False
    k3_none = {"in_window": True, "k": 3, "j_pop": None}
    assert p.r_flags(None, 0, None, None, None, k3_none, None, nar=True)["R5"] is False
    out = {"in_window": False, "k": 1, "j_pop": 1}
    assert p.r_flags(None, 0, None, None, None, out, None, nar=True)["R5"] is None


def _runners(n):
    return [{"pop": i + 1, "num": 10 - i} for i in range(n)]


def test_bets_for_points_and_head_minimum():
    assert len(p.bets_for("a", _runners(8))) == 3
    assert len(p.bets_for("b", _runners(8))) == 6
    assert len(p.bets_for("c", _runners(8))) == 10
    d = p.bets_for("d", _runners(8))
    assert len(d) == 3 and all(10 in nums for _bt, nums in d)  # 1 番人気(馬番 10)を軸
    assert p.bets_for("c", _runners(5)) is None and p.bets_for("b", _runners(4)) is None and p.bets_for("a", _runners(3)) is None
    assert p.bets_for("a", _runners(4)) is not None


def test_settle_matches_sorted_combination_and_missing_bet_type():
    bets = [("ワイド", (9, 8)), ("ワイド", (9, 7))]
    pays = {("ワイド", "8-9"): 450, ("ワイド", "7-9"): 0}
    st = p.settle(bets, pays, {"ワイド", "単勝"})
    assert st == {"points": 2, "yen": 450, "hit": True, "hits": [450]}
    assert p.settle(bets, pays, {"単勝"}) is None  # 払戻の記録が無い券種は外す(補わない)


def test_boot_ratio_and_diff():
    rng = np.random.default_rng(0)
    r = p.boot_ratio({"d1": 100.0, "d2": 300.0}, {"d1": 200.0, "d2": 200.0}, rng, 200)
    assert abs(r["point"] - 1.0) < 1e-9 and r["ci95"][0] <= 1.0 <= r["ci95"][1]
    d = p.boot_diff({"d1": 100.0}, {"d1": 100.0}, {"d1": 50.0}, {"d1": 100.0}, rng, 100)
    assert abs(d["point"] - 0.5) < 1e-9


def test_periods_exclude_reserved_and_artifact_check_is_read_only():
    assert p.NAR_PERIOD[1] == "2026-06-30" and p.NAR_UNTIL == "2026-07-01"
    assert p.NAR_MAIN == ("2026-01-01", "2026-06-30") and p.JRA_PERIOD == ("2021-01-01", "2024-12-31")
    cfg = ROOT / "config" / "nar_model.json"
    before = (cfg.stat().st_mtime_ns, cfg.stat().st_size)
    p._check_nar_artifact()
    assert (cfg.stat().st_mtime_ns, cfg.stat().st_size) == before
