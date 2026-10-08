"""scripts/horse_aptitude.py(phase31)の判定・前処理のテスト(合成データ)。"""
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import horse_aptitude as ha  # noqa: E402


def _runner(hid, num, fin, odds=5.0, time=None, f3=None, corner=None, exp3=0.3, expw=0.1):
    x = ha.Runner(hid, num, fin, time, f3, corner, odds)
    x.exp3, x.expw = exp3, expw
    return x


def _race(rid, date, runners, cond="良", track="05", surface="芝", dist=1600):
    return ha.RaceRec(rid, date, track, surface, dist, cond, runners)


def _field(rid, date, star_fin, cond="良", n=6, **kw):
    """馬 S と、その他 n-1 頭のレース。S は star_fin 着、他は順に。"""
    others = [f for f in range(1, n + 1) if f != star_fin]
    runners = [_runner("S", 1, star_fin)] + [_runner(f"{rid}_{i}", i + 2, f) for i, f in enumerate(others)]
    return _race(rid, date, runners, cond=cond, **kw)


def test_shrunk():
    assert ha.shrunk([0.6, 0.6]) == pytest.approx(1.2 / 5)


def test_finish_race_derived_values():
    r = _race("r", "2021-01-01", [
        _runner("a", 1, 1, time=96.0, f3=35.0, corner=None),
        _runner("b", 2, 2, time=96.3, f3=34.5, corner=None),
        _runner("c", 3, 3, time=96.5, f3=34.5, corner=None),
        _runner("d", 4, None, time=None, f3=None, corner=None),
        _runner("e", 5, 4, time=97.1, f3=36.0, corner=None),
    ])
    for x, c in zip(r.runners, (1, 2, 3, None, 5)):
        x.corner = c
    ha.finish_race(r)
    a, b, c, d, e = r.runners
    assert b.tdiff == pytest.approx(0.3) and e.tdiff == pytest.approx(1.1) and d.tdiff is None
    assert b.f3_rank == 1 and c.f3_rank == 1 and a.f3_rank == 3  # 同タイムは最良の順位
    assert e.corner == pytest.approx(5 / 5)
    assert r.front_bias == pytest.approx((1 + 2 + 3) / 3 / 5 - (1 + 2 + 3 + 5) / 4 / 5)


def test_last_corner():
    assert ha.last_corner("3-3-2-1") == 1
    assert ha.last_corner("7") == 7
    assert ha.last_corner(None) is None


def _rows_for(races):
    for r in races:
        ha.finish_race(r)
    return ha.build_rows(races, fb_q25=0.0, test=("2021-01-01", "2025-12-31"))


def _flag(rows, rid, hyp, hid="S"):
    return next(rw.flags[hyp] for rw in rows if rw.race_id == rid and rw.horse_id == hid)


def test_h1a_uses_only_past_and_not_today_result():
    past = [_field(f"p{i}", f"2021-0{i}-01", 1, cond="不良") for i in (1, 2)]
    for fin in (1, 6):
        today = _field("t", "2021-05-01", fin, cond="重")
        rows = _rows_for(past + [today])
        # 過去2走とも 3着内(e=0.7)→ A = 1.4/5 = 0.28 ≥ 0.15。今回の着順に関係なく同じ
        assert _flag(rows, "t", "H1a") is True
    good_day = _field("g", "2021-05-01", 1, cond="良")
    assert _flag(_rows_for(past + [good_day]), "g", "H1a") is None  # 今回が良なら判定しない


def test_window_excludes_runs_older_than_three_years():
    past = [_field(f"p{i}", f"2021-0{i}-01", 1, cond="不良") for i in (1, 2)]
    today = _field("t", "2024-03-01", 1, cond="不良")
    assert _flag(_rows_for(past + [today]), "t", "H1a") is False


def test_same_day_results_not_used():
    past = [_field("p1", "2021-01-01", 1, cond="不良")]
    same_day = _field("s1", "2021-05-01", 1, cond="不良")
    other = _race("s2", "2021-05-01", [_runner("S2", 1, 2)] + [_runner(f"o{i}", i + 2, i + 3) for i in range(4)], cond="不良")
    rows = _rows_for(past + [same_day, other])
    assert _flag(rows, "s1", "H1a") is False  # 当日の別のレースはまだ履歴に入っていない(1走しかない)


def test_h1b_board_but_not_top3():
    past = [_field("p1", "2021-01-01", 4, cond="不良"), _field("p2", "2021-02-01", 5, cond="重")]
    rows = _rows_for(past + [_field("t", "2021-05-01", 1, cond="重")])
    assert _flag(rows, "t", "H1b") is True
    past2 = [_field("p1", "2021-01-01", 1, cond="不良"), _field("p2", "2021-02-01", 2, cond="重")]
    rows2 = _rows_for(past2 + [_field("t", "2021-05-01", 1, cond="重")])
    assert _flag(rows2, "t", "H1b") is False  # 3着内が半分を超える


def _timed_field(rid, date, star_fin, star_tdiff, n=8):
    others = [f for f in range(1, n + 1) if f != star_fin]
    runners = [_runner("S", 1, star_fin, time=100.0 + star_tdiff)]
    for i, f in enumerate(others):
        runners.append(_runner(f"{rid}_{i}", i + 2, f, time=100.0 if f == 1 else 101.0))
    return _race(rid, date, runners)


def test_h5_close_defeats():
    past = [_timed_field("a", "2021-01-01", 4, 0.3), _timed_field("b", "2021-02-01", 9, 2.0),
            _timed_field("c", "2021-03-01", 5, 0.5)]
    rows = _rows_for(past + [_field("t", "2021-05-01", 1)])
    assert _flag(rows, "t", "H5") is True
    past[1] = _timed_field("b", "2021-02-01", 2, 0.1)
    rows = _rows_for(past + [_field("t", "2021-05-01", 1)])
    assert _flag(rows, "t", "H5") is False  # 直近3走に3着内がある


def test_h7_needs_four_timed_horses_and_ties():
    past = _race("p", "2021-01-01", [_runner(h, i + 1, i + 1, time=t) for i, (h, t) in
                                     enumerate((("A", 95.0), ("B", 95.0), ("C", 96.0), ("D", 97.0), ("E", 98.0)))])
    today = _race("t", "2021-05-01", [_runner(h, i + 1, i + 1) for i, h in enumerate("ABCDEF")])
    rows = _rows_for([past, today])
    assert _flag(rows, "t", "H7", "A") is True and _flag(rows, "t", "H7", "B") is True
    assert _flag(rows, "t", "H7", "C") is False and _flag(rows, "t", "H7", "F") is False


def test_h4_sire_score_uses_only_past_offspring():
    # 父 P の産駒 K が過去に不良で好走、今回 S(父 P、重の経験なし)と E(重の経験あり)が重に出走
    past_k = _race("pk", "2021-01-01", [_runner("K", 1, 1)] + [_runner(f"k{i}", i + 2, i + 2) for i in range(5)], cond="不良")
    past_e = _race("pe", "2021-02-01", [_runner("E", 1, 6)] + [_runner(f"e{i}", i + 2, i + 1) for i in range(5)], cond="重")
    today = _race("t", "2021-05-01", [_runner("S", 1, 9), _runner("E", 2, 1), _runner("N", 3, 2)]
                  + [_runner(f"t{i}", i + 4, i + 3) for i in range(3)], cond="重")
    races = [past_k, past_e, today]
    for r in races:
        ha.finish_race(r)
    rows = ha.build_rows(races, 0.0, test=("2021-01-01", "2025-12-31"), sires={"K": "P", "S": "P", "E": "P"})
    score = {rw.horse_id: rw.flags["H4_score"] for rw in rows if rw.race_id == "t"}
    # 父 P の重・不良の産駒の走: K の 1走(e=0.7)と E の 1走(e=-0.3)→ (0.7-0.3)/(2+30)
    assert score["S"] == pytest.approx(0.4 / 32)
    assert score["E"] == "exp" and score["N"] == "nosire"
    ha.apply_h4_threshold(rows)
    flags = {rw.horse_id: rw.flags["H4"] for rw in rows if rw.race_id == "t"}
    assert flags["E"] is False and flags["N"] is None


def test_load_races_keeps_race_with_scratched_horse(tmp_path):
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE races (race_id, date, track_code, surface, distance_m, track_condition, conditions, race_name)")
    conn.execute("CREATE TABLE entries (race_id, horse_id, horse_number, finish_position, time, final_3f, passing_order, win_odds)")
    conn.execute("CREATE TABLE payouts (race_id, bet_type, combination, payout_yen)")
    conn.execute("INSERT INTO races VALUES ('r1','2021-01-01','05','芝',1600,'良','3歳以上1勝','x')")
    conn.execute("INSERT INTO races VALUES ('r2','2021-01-01','05','芝',1600,'良','2歳 新馬','x')")
    conn.execute("INSERT INTO races VALUES ('r3','2026-01-10','05','芝',1600,'良','3歳以上1勝','x')")
    for rid in ("r1", "r2", "r3"):
        for i in range(1, 7):
            conn.execute("INSERT INTO entries VALUES (?,?,?,?,?,?,?,?)",
                         (rid, f"{rid}h{i}", i, i, 96.0 + i, 35.0, f"{i}-{i}", 3.0 + i))
    conn.execute("INSERT INTO entries VALUES ('r1','scr',7,NULL,NULL,NULL,NULL,NULL)")  # 取消(オッズなし)
    conn.execute("INSERT INTO payouts VALUES ('r1','単勝','1',400)")
    races = ha.load_races(conn)
    assert [r.race_id for r in races] == ["r1"]  # 新馬と 2026 年は読み込まない
    assert len(races[0].runners) == 6 and races[0].has_win_pay and races[0].win_pay[1] == 400
