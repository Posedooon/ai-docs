"""地方の条件・騎手の検証(phase26)のテスト。データはテスト専用の合成値。"""

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import nar_conditions as nc  # noqa: E402
import undervalued_factors as uf  # noqa: E402


def test_periods_do_not_touch_holdout():
    assert nc.LAST == "2026-06-30" and nc.SECOND[1] <= nc.LAST and nc.FIRST[1] < nc.SECOND[0]
    assert nc.BANEI == "65" and "F2" not in nc.CONDS and "F9" not in nc.CONDS and "F10" not in nc.CONDS


def test_jra_between():
    dates = ["2025-10-05", "2025-12-01"]
    assert nc.ran_in_jra_between(dates, "2025-11-01", "2025-12-20")
    assert not nc.ran_in_jra_between(dates, "2025-12-01", "2025-12-20")  # 前走の日そのものは含まない
    assert not nc.ran_in_jra_between(None, "2025-11-01", "2025-12-20")


def test_hc_bucket():
    assert [nc.hc_bucket(n) for n in (5, 7, 8, 11, 12, 16)] == [0, 0, 1, 1, 2, 2]


def _run(date, finish=3):
    return uf.Run(date, "ダート", 1400, "良", finish, 10, None, None, 55.0, "a01", 4, ("44", "ダート", 1400))


def test_f3_needs_four_runs():
    cur = {"surface": "ダート", "distance": 1400, "condition": "良", "weight": 55.0, "jockey": "a01", "waku": 4}
    hist = [_run("2025-10-05", 2), _run("2025-10-20", 5), _run("2025-11-05", 12)]
    assert nc.judge_nar(cur, hist, None, None, {})["F3"] is None  # 3走しかない
    hist.insert(0, _run("2025-10-01", 4))
    assert nc.judge_nar(cur, hist, None, None, {})["F3"] is True


def test_calibrate_per_track_mean_matches():
    rng = np.random.default_rng(0)
    rows = []
    for i in range(6000):
        x = rng.uniform(0.05, 0.6)
        y = int(rng.uniform() < min(0.95, x * (1.3 if i % 2 else 0.8)))
        rows.append(nc.NRow("r", "2025-12-01", "44" if i % 2 else "30", i % 3, f"h{i}", None, 5, 5.0, x / 3, x,
                            int(y and rng.uniform() < 0.3), y, 0.0, False))
    nc.calibrate(rows)
    for t in ("44", "30"):
        rs = [r for r in rows if r.track == t]
        assert abs(np.mean([r.exp_raw for r in rs]) - np.mean([r.top3 for r in rs])) < 0.01  # 場ごとに平均が合う
