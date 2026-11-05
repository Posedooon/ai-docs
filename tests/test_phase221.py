"""phase221 市場の深さとレース番号(reports/phase221_pool_depth_design.md)。"""

import json

import numpy as np

import phase221_pool_depth as p


def test_group_and_pool_band():
    assert [p._group(v, p.RN_GROUPS) for v in (1, 3, 4, 6, 7, 9, 10, 11, 12)] == ["1-3", "1-3", "4-6", "4-6", "7-9", "7-9", "10-11", "10-11", "12"]
    assert [p._group(v, p.POP_GROUPS) for v in (1, 3, 4, 7, 8, 18)] == ["1-3", "1-3", "4-7", "4-7", "8+", "8+"]
    races = [p.Race(f"r{i}", "2024-01-06", "10:00", 1, "05", pool=v) for i, v in enumerate((10, 20, 30, 40, 50, 60))]
    b = p.pool_borders(races)
    assert set(b) == {"2024"} and b["2024"][0] < b["2024"][1]
    assert [p.pool_band(r, b) for r in races] == ["L", "L", "M", "M", "H", "H"]  # 年ごとの 3 分位


def test_diff2_is_zero_for_same_pairs():
    boot = p.Boot2(["2024-01-06", "2024-01-07"], n_boot=50)
    day = np.array([0, 0, 1, 1, 0, 1])
    a = np.array([True, False, True, False, True, False])
    v, ones = np.array([1.0, 2.0, 3.0, 4.0, 5.0, 6.0]), np.ones(6)
    d = boot.diff2(day, (a, ~a), (a, ~a), v, ones)
    assert d["v"] == 0.0 and d["ci95"] == [0.0, 0.0]
    assert boot.diff2(day, (a, ~a), (a, np.zeros(6, dtype=bool)), v, ones) is None  # 空の群


def test_race_rows_uses_t10_odds_and_final_payouts():
    fixed = json.loads(p.P37_MARKET.read_text(encoding="utf-8"))["market"]
    r = p.Race("r1", "2024-01-06", "10:00", 12, "05")
    r.runners = {1: {"ab": None, "fin": 1}, 2: {"ab": None, "fin": 3}, 3: {"ab": None, "fin": 2}, 4: {"ab": "取消", "fin": None},
                 5: {"ab": None, "fin": 5}, 6: {"ab": "中止", "fin": 4}}
    r.t10 = {1: 2.0, 2: 5.0, 3: 10.0, 5: 20.0, 6: 40.0}  # 取消の 4 は fill_t10 で外れている
    r.win_pay, r.place_pay = {1: 200}, {1: 110, 2: 150, 3: 300}
    rows = p.race_rows(r, 7, fixed, "H", True)
    assert [x["pop"] for x in rows] == [1, 2, 3, 4, 5]
    assert all(x["rng"] == "12" and x["last"] and x["pool"] == "H" and x["race"] == 7 and x["year"] == "2024" for x in rows)
    by = {x["pop"]: x for x in rows}
    assert by[1]["win"] and by[1]["top3"] and by[1]["win_ret"] == 2.0 and by[1]["place_ret"] == 1.1 and by[1]["oband"] == "<5"
    assert not by[2]["win"] and by[2]["top3"] and by[2]["place_ret"] == 1.5 and by[4]["place_ret"] == 0.0
    assert not by[5]["top3"]  # 中止は着外
    assert abs(sum(x["expw"] for x in rows) - 1.0) < 1e-6 and by[1]["expw"] > by[5]["expw"]
