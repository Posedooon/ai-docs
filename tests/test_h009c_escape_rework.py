"""phase45 H009c 逃げ依存度の作り直しの部品のテスト(合成データ)。"""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import h009c_escape_rework as hc  # noqa: E402


def test_ranks_and_ratio():
    assert list(hc.avg_ranks([3.0, 1.5, 3.0, 10.0])) == [2.5, 1.0, 2.5, 4.0]  # 同じ値は平均の順位
    assert hc.ratio(1, 10) == 0.0 and hc.ratio(10, 10) == 1.0
    assert hc.pos_class(1) == 0 and hc.pos_class(3) == 1 and hc.pos_class(4) == 2


def _run(d, x, led, e2, good, cls):
    return (d, x, led, None, e2, good, cls)


def test_qb_subtracts_null_expectation():
    rates = [0.5, 0.3, 0.1]  # 位置ごとの好走率(前に行けば誰でも好走しやすい)
    # 逃げ 2・2〜3番手 2・それ以外 6、好走は逃げの 1 と 2〜3番手の 1 だけ
    runs = [_run("2024-01-01", 0.0, True, 0, True, 0), _run("2024-01-02", 0.0, True, 0, False, 0),
            _run("2024-01-03", 0.2, False, 0, True, 1), _run("2024-01-04", 0.2, False, 0, False, 1)] + \
           [_run(f"2024-02-0{i}", 0.8, False, 0, False, 2) for i in range(1, 7)]
    obs, exp, g = hc.qb_parts(runs, rates, front=False)
    assert g == 2 and obs == 0.5
    assert exp == pytest.approx(2 * 0.5 / (2 * 0.5 + 2 * 0.3 + 6 * 0.1))  # 依存なしでも好走の中の逃げの割合は高い
    assert hc.qb_parts([_run("2024-01-01", 0.5, False, 0, False, 2)], rates, False) is None  # 好走なし


def test_qa_and_q_value():
    runs = [_run(f"2024-01-0{i}", x, x == 0, 0.5 - x, False, 0) for i, x in enumerate([0.0, 0.25, 0.5, 0.75, 1.0], 1)]
    b, sxx = hc.qa_parts(runs)
    assert b == pytest.approx(-1.0)
    assert hc.q_value("qa", (b, sxx), {"qa": 0.5}, 0.0) > 0  # 後ろほど崩れる → プラス
    assert hc.q_value("qb", (0.5, 0.3, 4), {"qb": 2.0}, 0.0) == pytest.approx(0.2 * 4 / 6)
    assert hc.q_value("qb", None, {"qb": 2.0}, 0.0) == 0.0


def test_state_uses_previous_days_only():
    st = hc.EscapeState2()
    st.update_day([("h", "2024-01-01", 0.0, True, 0.2, 0.3, True, 0)])
    a = st.horse("h", "2024-01-05")
    st.update_day([("h", "2024-01-05", 1.0, False, -0.2, -0.5, False, 2)])  # 同じ日の走は入らない
    b = st.horse("h", "2024-01-05")
    assert a["n_runs"] == b["n_runs"] == 1


def test_resid_corr_removes_shared_p():
    rng = np.random.default_rng(0)
    p = rng.random(2000)
    a = 2 * p + rng.normal(0, 0.1, 2000)  # p だけで決まる値
    b = 2 * p + rng.normal(0, 0.1, 2000)
    assert np.corrcoef(a, b)[0, 1] > 0.9
    assert abs(hc.resid_corr(a, b, p[:, None], p[:, None])) < 0.1  # p を除けば相関は消える


def test_guard_2026():
    with pytest.raises(RuntimeError):
        hc.build("2026-01-10")
