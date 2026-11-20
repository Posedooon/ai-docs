"""phase322 右回り・左回りの調べの道具(設計 reports/phase322_turn_direction_design.md 3 章のテスト 4〜7)。本物の DB・結果・台帳は使わない。
run の後に tests/oneshot/ へ移す(承認の後)。"""
from __future__ import annotations

import numpy as np
import pytest

import phase322_turn_direction as t

R = t.Run


def test_window_edges():
    """W の評価の始め・終わり、A の終わりを 1 日ずらすか、W の過去走の 2020 年以降の行を通すと落ちる(見てはいけない窓の境)。"""
    assert not t.in_win("2014-06-06", t.W_EVAL) and t.in_win("2014-06-07", t.W_EVAL) and t.in_win("2019-12-28", t.W_EVAL)
    assert t.in_win("2024-03-29", t.A_EVAL) and not t.in_win("2024-03-30", t.A_EVAL) and not t.in_win("2020-12-31", t.A_EVAL)
    t.check_dates(["2012-01-05", "2019-12-28"], *t.W_LOAD, "W")
    with pytest.raises(SystemExit):
        t.check_dates(["2019-12-28", "2020-01-05"], *t.W_LOAD, "W")
    with pytest.raises(SystemExit):
        t.check_dates(["2024-03-30"], *t.A_LOAD, "A")


def test_main_x_drops_today_venue_and_same_day():
    """主の x が今日の場(06)の走を今日の回りの側か寄せる先の平均のどちらかに入れるか、評価の日と同じ日の走を数えると落ちる。"""
    D = "2018-05-06"
    runs = [R("2016-01-10", "芝", "08", "右", 0.0), R("2017-03-01", "芝", "05", "左", 0.5), R("2017-06-01", "芝", "08", "右", 0.0),
            R("2018-01-07", "芝", "06", "右", 1.0), R(D, "芝", "08", "右", 1.0), R("2017-07-01", "ダート", "08", "右", 1.0)]
    x, cls = t.turn_x(runs, D, "芝", "06", "右", main=True)
    m = 0.5 / 3  # 今日の場を除いた芝の 3 走の平均
    assert cls == "q" and x == pytest.approx((0 + 3 * m) / 5 - (0.5 + 3 * m) / 4)
    xs, cs = t.turn_x(runs, D, "芝", "06", "右", main=False)  # 副は今日の場を含む(同じ日は含まない)
    ms = 1.5 / 4
    assert cs == "q" and xs == pytest.approx((1.0 + 3 * ms) / 6 - (0.5 + 3 * ms) / 4)


def test_q_direction_and_first_time_bands():
    """Q を 第 1 − 第 5 にするか、x が作れない馬を分位の帯に入れるか、(a) と (b) を取り違えると落ちる。"""
    D = "2018-05-06"
    only_today = [R("2017-01-01", "芝", "06", "右", 0.8), R("2017-02-01", "芝", "05", "左", 0.2)]
    assert t.turn_x(only_today, D, "芝", "06", "右")[1] == "b"
    assert t.turn_x([R("2017-02-01", "芝", "05", "左", 0.2)], D, "芝", "06", "右")[1] == "a"
    assert t.turn_x([R("2017-01-01", "芝", "08", "右", 0.8)], D, "芝", "06", "右")[1] == "c"
    bounds = [-0.2, -0.1, 0.1, 0.2]
    assert [t.band_of(x, "q", bounds) for x in (-0.3, 0.0, 0.3)] == ["1", "3", "5"]
    assert [t.band_of(None, c, bounds) for c in t.FIRST] == list(t.FIRST)
    band = np.array(["5", "5", "1", "1", "a"], dtype=object)
    r = np.array([0.3, 0.1, -0.1, -0.1, 0.9])
    day = np.array([0, 1, 0, 1, 0])
    boot = t.Boot(day, 2, n_boot=50)
    q = t.q_pair(boot, r, np.zeros(5, dtype=np.int64), band, np.ones(5, dtype=bool))
    assert q["Q"]["v"] == pytest.approx(30.0) and q["Q_matched"]["v"] == pytest.approx(30.0)
    assert q["Q"]["n_a"] == 2 and q["Q"]["n_b"] == 2


def test_nar_expedition_kind():
    """所属と同じ地域の場を遠征に数えるか、岩手・所属なし・中央所属を入れるか、大井の左回りのレースを主に入れると落ちる。"""
    assert t.nar_kind("大井", "44", "右") is None and t.nar_kind("兵庫", "51", "右") is None
    assert all(t.nar_kind(a, "43", "左") is None for a in ("岩手", None, "栗東", "美浦"))
    oi = t.nar_kind("浦和", "44", "左")
    assert oi is not None and oi["oi_left"] and oi["group"] is None
    k = t.nar_kind("大井", "42", "左")
    assert k["group"] == "target" and k["dir_sub"] == "大井の馬が左へ"
    assert t.nar_kind("浦和", "44", "右")["dir_sub"] == "左の馬が大井へ"
    assert t.nar_kind("浦和", "43", "左")["group"] == "control"
    assert t.nar_kind("兵庫", "43", "左")["group"] is None
