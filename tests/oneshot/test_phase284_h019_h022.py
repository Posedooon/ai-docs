"""phase284 着順のばらつき(H019)・着差の改善の傾き(H022)(reports/phase284_h019_h022_stage1_design.md)。11/16 に run して閉じたので tests/oneshot/ に移した(全体テストでは集めない)。"""

import pytest

import phase284_h019_h022 as g


def test_prev_runs_exclude_same_day():
    """過去走を「今回の日より前」で切るのを「今回の日以前」に変えたら、当日の自分のレース(結果)が入って落ちる。"""
    runs = [("2022-04-01", "r1"), ("2022-04-20", "r2"), ("2022-05-01", "r3"), ("2022-05-08", "r4")]
    assert g.prev_runs(runs, "2022-05-01", 3) == ["r1", "r2"]
    assert g.prev_runs(runs, "2022-05-02", 2) == ["r2", "r3"]


def test_missing_edges():
    """欠けの境(ばらつきは 2 走で欠け・3 走で値。傾きは 2 走か、最新・3 走前の欠けで欠け、真ん中の欠けでは欠けない)を変えたら落ちる。"""
    assert g.sd_of([0.1, 0.5]) is None
    assert g.sd_of([0.0, 0.5, 1.0]) == pytest.approx((1 / 6) ** 0.5)
    assert g.slope_of([0.2, 0.4]) is None
    assert g.slope_of([None, 0.4, 0.6]) is None
    assert g.slope_of([0.2, 0.4, None]) is None
    assert g.slope_of([0.2, None, 0.6]) == pytest.approx(0.2)


def test_slope_direction_and_value():
    """古い順に並べた 3 走がよくなると正になる向きか、値(等間隔の 3 点の最小二乗 = (最新 − 最も古い)/2)を変えたら落ちる。"""
    assert g.slope_of([-1.0, 0.0, 0.5]) == pytest.approx(0.75)
    assert g.slope_of([0.5, 0.0, -1.0]) == pytest.approx(-0.75)
