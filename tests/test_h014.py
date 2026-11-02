"""phase49 H014 の特徴と群の作りのテスト(手で作った調教の記録だけ。実際の JRA-VAN の行は使わない)。"""
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import h014_training_explore as h  # noqa: E402


def r(d, t="0600", kind="S", center=1, zf=0.0, zl=0.0, has=True):
    return (d, t, kind, center, zf, zl, has)


def test_robust_z_median_mad_and_null_rules():
    z = h.robust_z([float(x) for x in range(1, 11)] + [None])
    assert z[-1] is None and abs(z[4] - (5 - 5.5) / (2.5 * 1.4826)) < 1e-9
    assert h.robust_z([1.0] * 9) == [None] * 9                # 10 頭未満
    assert h.robust_z([1.0] * 12) == [None] * 12              # MAD = 0


def test_window_excludes_race_day_and_best_slope():
    D = date(2022, 6, 12)
    recs = [r("2022-06-05", zf=-1.0), r("2022-06-09", zf=-0.5), r("2022-06-09", t="0700", zf=-2.0, zl=0.3),
            r("2022-06-12", zf=-9.0)]                         # レースの日の調教は使わない
    f = h.features(recs, D)
    assert f["T1"] == -2.0 and f["T2"] == 0.3 and f["center"] == 1
    assert f["T3"] is None                                    # 前の週(D−14〜D−8)の記録なし


def test_week_boundaries_and_d2_variant():
    D = date(2022, 6, 12)
    recs = [r("2022-06-04", zf=-3.0), r("2022-06-05", zf=-1.0), r("2022-06-11", zf=-2.0)]
    f = h.features(recs, D)
    assert f["T3"] == -3.0                                    # D−8 = 06-04 は前の週
    assert f["T1"] == -2.0 and f["T1_d2"] == -1.0             # D−1 の 1 本は D−2 版に入らない


def test_t8_self_diff_excludes_best_record():
    D = date(2022, 6, 12)
    past = [r(f"2022-0{m}-01", zf=v) for m, v in ((2, 1.0), (3, 2.0), (4, 3.0))]
    f = h.features(past + [r("2022-06-10", zf=-1.0)], D)
    assert f["T8"] == -1.0 - 2.0
    f2 = h.features(past[:2] + [r("2022-06-10", zf=-1.0)], D)
    assert f2["T8"] is None                                   # 過去 3 本未満


def test_wood_last_and_unavailable_periods():
    D = date(2022, 6, 12)
    recs = [r("2022-06-01", kind="W", zf=-1.0), r("2022-06-08", t="0500", kind="W", zf=0.5, zl=-0.2),
            r("2022-06-08", t="0400", kind="W", zf=-3.0)]
    f = h.features(recs, D)
    assert f["T4"] == 0.5 and f["T5"] == -0.2                 # 日付・時刻が最も遅い 1 本
    # 栗東のウッドは 2021-12-07 から: 2021-11 のレースは NULL
    assert h.features([r("2021-11-20", kind="W", zf=-1.0)], date(2021, 11, 28))["T4"] is None
    # 美浦の坂路は 2023-05-29〜09-27 が無い: 窓がかかれば NULL
    miho = [r("2023-07-10", center=0, zf=-1.0)]
    assert h.features(miho, date(2023, 7, 15))["T1"] is None
    assert h.features([r("2023-10-10", center=0, zf=-1.0)], date(2023, 10, 15))["T1"] == -1.0


def test_t6_t7_period_and_counts():
    D = date(2022, 6, 12)
    f = h.features([r("2022-06-05"), r("2022-06-06", kind="W"), r("2022-06-07", has=False)], D)
    assert f["T6"] == 2 and f["T7"] == 0
    assert h.features([], D)["T7"] == 1 and h.features([], D)["T6"] == 0
    assert h.features([], date(2021, 12, 15))["T6"] is None   # D−14 が 2021-12-07 より前
    assert h.features([], date(2023, 10, 5))["T6"] is None    # 窓が美浦の坂路の無い期間にかかる
    assert h.features([], date(2023, 10, 20))["T6"] == 0


def test_flags_quantiles_ties_and_years():
    rows = [{"year": "2022", "T6": v} for v in (0, 1, 1, 1, 1, 1, 1, 1, 1, 5)] + [{"year": "2021", "T6": 9}]
    fl = h.flags(rows, "T6")
    assert fl[-1] is None                                     # T6 は 2022〜2024 だけ
    assert fl[0] is False and fl[9] is True                   # 多いほど良い
    rows2 = [{"year": "2021", "T1": float(v)} for v in range(10)]
    fl2 = h.flags(rows2, "T1")
    assert fl2[0] is True and fl2[9] is False and fl2[5] is None   # 小さいほど良い
    rows3 = [{"year": "2022", "T7": v} for v in (0, 1, None)]
    assert h.flags(rows3, "T7") == [True, False, None]


def test_no_read_after_2024():
    import pytest
    with pytest.raises(RuntimeError):
        h.rows_of("2025-01-31")
