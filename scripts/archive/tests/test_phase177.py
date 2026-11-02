"""phase177: 1 レース分の引き方(主の馬が R≥2 なら買わない・相手の R≥2 を外す)。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase177_subtract_roi as p177  # noqa: E402


def _race(fav_r: int, leg_r: tuple[int, int, int], fav_odds: float = 1.3):
    runners = [{"num": 5, "pop": 1, "odds": fav_odds, "place_ret": 1.1, "R_sum": fav_r, "add": None}]
    for i, (num, r) in enumerate(zip((2, 7, 9), leg_r)):
        runners.append({"num": num, "pop": i + 2, "odds": 5.0 + i, "place_ret": None, "R_sum": r, "add": None})
    return {"runners": runners, "have": {"単勝", "複勝", "馬単"}, "pays": {("馬単", "5-7"): 1250}}


def test_all_and_cut_main():
    b = p177.race_bets(_race(0, (0, 0, 0)))
    assert b["P1_place_fav"] == {"all": (1.0, 1.1), "cut_main": (1.0, 1.1)}
    assert b["P3_exacta_s1_234"]["all"] == (3.0, 12.5)
    b = p177.race_bets(_race(2, (0, 0, 0)))
    assert b["P1_place_fav"]["cut_main"] is None and b["P2_place_s1"]["cut_main"] is None
    assert b["P3_exacta_s1_234"]["cut_main"] is None and b["P3_exacta_s1_234"]["cut_legs"] == (3.0, 12.5)


def test_cut_legs_and_add_flag():
    b = p177.race_bets(_race(1, (2, 0, 3)))["P3_exacta_s1_234"]
    assert b["cut_legs"] == (1.0, 12.5) and b["cut_both"] == (1.0, 12.5)
    r = _race(1, (0, 0, 0))
    r["runners"][0]["add"] = True  # R8/R9 で 2 本になる
    assert p177.race_bets(r)["P2_place_s1"]["cut_main"] is None


def test_not_s1():
    b = p177.race_bets(_race(0, (0, 0, 0), fav_odds=2.0))
    assert "P1_place_fav" in b and "P2_place_s1" not in b and "P3_exacta_s1_234" not in b
