"""phase296 前走で 1 番人気だった人気馬を 2014〜2019 で読み直す(reports/phase296_prev_fav_old_design.md)。11/16 に run して閉じたので tests/oneshot/ に移した(全体テストでは集めない)。"""

import pytest

import phase296_prev_fav_old as g


def test_window_edges():
    """評価の窓(2014-06-07〜2019-12-28)の境をずらすか、2020 以降の日付を読んでも止まらないようにしたら落ちる。"""
    assert not g.in_eval("2014-06-06") and g.in_eval("2014-06-07") and g.in_eval("2019-12-28") and not g.in_eval("2019-12-29")
    g.check_window(["2013-06-07", "2019-12-28"])
    with pytest.raises(SystemExit):
        g.check_window(["2014-06-07", "2020-01-05"])
    with pytest.raises(SystemExit):
        g.check_window(["2013-06-06", "2015-01-04"])


def test_short_gap_edge():
    """H116 と重なる馬を外す境(前走から 89 日は残り・90 日は外れる)を変えたら落ちる。"""
    assert g.short_gap("2016-04-01", "2016-01-03") is True   # 89 日
    assert g.short_gap("2016-04-01", "2016-01-02") is False  # 90 日


def test_reading_needs_all_conditions():
    """「同じ向き」に要る条件(主の上端 < 0・前後半とも負・重ならない版の上端 < 0・人気の中で引いた版の点 < 0)のどれかを外したら落ちる。"""
    main = {"v": -1.5, "ci95": [-2.5, -0.5], "halves": [-1.2, -1.8]}
    short = {"v": -1.4, "ci95": [-2.6, -0.2]}
    rank = {"v": -1.1}
    assert g.reading(main, short, rank) == g.SAME
    assert g.reading({**main, "halves": [-1.2, 0.3]}, short, rank) == g.UNSEEN
    assert g.reading(main, {**short, "ci95": [-2.6, 0.1]}, rank) == g.UNSEEN
    assert g.reading(main, short, {"v": 0.2}) == g.UNSEEN
    assert g.reading({"v": 1.0, "ci95": [0.2, 1.8], "halves": [0.9, 1.1]}, short, rank) == g.REVERSE
