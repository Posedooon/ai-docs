"""phase211 抜けた人気の相手のワイド(scripts/phase211_partner_wide.py)。合成のデータだけ。"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import phase211_partner_wide as p211  # noqa: E402
from db_window_nar import NAR_LIMIT  # noqa: E402


def test_windows_keep_reserved_unread():
    assert p211.JRA_WIN[1] < "2025-01-01"
    assert p211.NAR_WIN[1] == NAR_LIMIT


def test_form_points():
    pts = p211.form_points([5, 3, 8, 1, 2, 7])
    assert pts["W23"] == [("ワイド", (3, 8))]
    assert pts["W234"] == [("ワイド", (3, 8)), ("ワイド", (3, 1)), ("ワイド", (8, 1))]
    assert len(pts["W2345"]) == 6 and all(5 not in hs for _, hs in pts["W2345"])
    assert pts["WF234"] == [("ワイド", (5, 3)), ("ワイド", (5, 8)), ("ワイド", (5, 1))]
    assert pts["T123"] == [("3連複", (5, 3, 8))]
    assert len(pts["T1_234"]) == 3 and all(hs[0] == 5 for _, hs in pts["T1_234"])
    assert pts["P1"] == [("複勝", (5,))]


def test_price_hits_refund_and_missing_rows():
    pay = {"ワイド": {"3-8": 750, "5-8": 150, "3-5": 120}, "3連複": {"3-5-8": 400}}
    starters = set(range(1, 9))
    pts = p211.form_points([5, 3, 8, 1, 2])
    assert p211.price(pts["W23"], pay, starters) == (750, 1)
    assert p211.price(pts["T123"], pay, starters) == (400, 1)
    assert p211.price(pts["WF234"], pay, starters) == (270, 2)
    assert p211.price(pts["Q23"], pay, starters) is None  # 馬連の払戻の行が無い
    assert p211.price(pts["W23"], pay, starters - {8}) == (100, 0)  # 取り消した馬を含む点は返還


@pytest.mark.parametrize("region,odds,band,standout", [
    ("jra", 1.9, "1.5-1.9", True), ("jra", 1.94, "1.5-1.9", True), ("jra", 2.0, "2.0-2.9", False),
    ("jra", 1.1, "<=1.4", True), ("jra", 12.5, "3.0+", False),
    ("nar", 1.5, "1.3-1.5", True), ("nar", 1.6, "1.6-1.9", False), ("nar", 1.0, "<=1.2", True),
])
def test_band_and_standout(region, odds, band, standout):
    assert p211.fav_band(region, odds) == band
    assert p211.is_standout(region, odds) is standout


def test_order_and_final_starters():
    rows = [(1, 3, 5.0, 2), (2, 1, 1.4, 1), (3, None, 9.0, 4), (4, 2, 7.0, 3), (5, None, None, None), (6, 5, 20.0, 5)]
    odds, pops, fin = p211.final_starters(rows)
    assert set(odds) == {1, 2, 3, 4, 6}  # 5 は取消
    assert fin[3] == 99 and fin[2] == 1
    assert p211.order_of(odds, pops) == [2, 1, 4, 3, 6]
    assert p211.order_of({1: 3.0, 2: 3.0, 3: 4.0, 4: 9.0, 5: 9.0}) == [1, 2, 3, 4, 5]  # 同じオッズは馬番の小さい方が上
    assert p211.order_of({1: 2.0, 2: 3.0, 3: 4.0, 4: 9.0}) is None  # 4 頭
