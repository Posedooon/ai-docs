"""地方モデルの勝率 → 3着内率の変換(phase28 11章 v2)のテスト。合成データ。"""
from types import SimpleNamespace

import numpy as np
import pytest

from keiba_ai import nar_model as nm
from keiba_ai.probabilities import compute_finish_probabilities


def test_method1_equals_harville_and_small_fields():
    w = np.array([0.4, 0.3, 0.2, 0.1])
    fp = compute_finish_probabilities({i: float(x) for i, x in enumerate(w)}, 0.8, 0.7)
    got = nm.top3_from_win(w, {"method": nm.METHOD_LAMBDA, "lam2": 0.8, "lam3": 0.7})
    assert np.allclose(got, [fp.top3[i] for i in range(4)])
    assert np.allclose(nm.top3_from_win(np.array([0.5, 0.3, 0.2]), {"method": nm.METHOD_LAMBDA}), 1.0)


def test_method2_sum_cap_and_floor():
    w = np.array([0.6, 0.15, 0.1, 0.08, 0.04, 0.03])
    cal = {"method": nm.METHOD_LOGISTIC, "lam2": 0.8, "lam3": 0.7, "a": 0.5, "b": 1.6}
    p3 = nm.top3_from_win(w, cal)
    top2, _ = nm._harville(w, 0.8, 0.7)
    assert np.all(p3 <= 1.0) and np.all(p3 >= np.minimum(top2, 0.999) - 1e-12)
    assert p3.sum() == pytest.approx(3.0, abs=0.05)


def test_sum_to_redistributes_capped():
    p = nm._sum_to(np.array([0.9, 0.9, 0.5, 0.1]), 3.0)
    assert p.max() <= 0.999 + 1e-12 and p.sum() == pytest.approx(3.0)


def _sample_race(rng, p, lam2, lam3):
    n = len(p)
    first = rng.choice(n, p=p)
    rest = [i for i in range(n) if i != first]
    q = np.power(p[rest], lam2)
    second = rest[rng.choice(len(rest), p=q / q.sum())]
    rest2 = [i for i in rest if i != second]
    r = np.power(p[rest2], lam3)
    third = rest2[rng.choice(len(rest2), p=r / r.sum())]
    finish = {i: 10 for i in range(n)}
    finish.update({first: 1, second: 2, third: 3})
    return SimpleNamespace(keys=list(range(n)), finish=finish)


def test_fit_recovers_lambda_roughly():
    rng = np.random.default_rng(1)
    probs, rows = [], []
    for _ in range(1500):
        raw = rng.gamma(1.0, size=10)
        p = raw / raw.sum()
        probs.append(p)
        rows.append(_sample_race(rng, p, 0.8, 0.7))
    cal = nm.fit_top3_calibration(probs, rows, nm.METHOD_LAMBDA)
    assert abs(cal["lam2"] - 0.8) < 0.15 and abs(cal["lam3"] - 0.7) < 0.2
