"""phase298 若手騎手の時期ごとの表と直近の勢い(reports/phase298_rookie_jockey_design.md 1 章「本数とテスト」の 4 本)。
11/16 に run して置いたので tests/oneshot/ に移した(ユーザー「移す」。全体テストでは集めない)。"""

import pytest

import phase298_rookie_jockey as g


def test_window_stops_on_2025():
    """窓の境(2024-12-31 まで)をずらしたら落ちる。2024-12-31 は入り、2025-01-01 の行があれば止まる。"""
    g.check_window(["2020-01-05", "2024-12-31"])
    with pytest.raises(SystemExit):
        g.check_window(["2024-12-31", "2025-01-01"])


def test_career_year_turns_on_march_1():
    """年目の数え方(3/1 に替わる)を変えたら落ちる。免許の翌年 2/28 は 1 年目、3/1 は 2 年目。"""
    assert g.career_year("2021-02-28", "2020-03-01") == 1
    assert g.career_year("2021-03-01", "2020-03-01") == 2


def test_b_material_uses_only_earlier_days():
    """主 B の材料に同じ日の前のレースか後の日の騎乗を入れたら落ちる。"""
    dates = ["2021-01-09", "2021-01-09", "2021-01-10", "2021-01-10", "2021-01-16"]
    vals = [1.0, 2.0, 10.0, 20.0, 100.0]
    assert g.prior_means(dates, vals, 2) == [None, None, 1.5, 1.5, 15.0]


def test_wide_interval_is_not_closed():
    """区間の半分の幅が 1.0pt を超えたら「判定できない」にする境を外したら落ちる(ちょうど 1.0 は「差を確認できない」)。"""
    assert g.read_main({"v": 0.5, "ci95": [-0.52, 1.5]}, g.LABELS_C, need_halves=False) == g.LABELS_C["wide"]
    assert g.read_main({"v": 0.5, "ci95": [-0.5, 1.5]}, g.LABELS_C, need_halves=False) == g.LABELS_C["none"]
