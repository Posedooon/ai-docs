import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import phase108_long_jockey as p  # noqa: E402


def test_band():
    assert p.band(1400) == "短" and p.band(1401) == "中" and p.band(2199) == "中" and p.band(2200) == "長"
    assert p.band(None) is None


def _sim(beta, n_races=3000, seed=1):
    rng = np.random.default_rng(seed)
    races = []
    for i in range(n_races):
        n = int(rng.integers(6, 15))
        q = rng.dirichlet(np.ones(n))
        z = rng.normal(size=n)
        u = np.log(q) + beta * z
        pr = np.exp(u - u.max())
        pr /= pr.sum()
        y = np.zeros(n)
        y[rng.choice(n, p=pr)] = 1.0
        races.append({"n": n, "y": y, "logq": np.log(q), "z_j": z})
    return races


def test_fit_clogit_recovers_beta():
    f = p.fit_clogit(p.pad(_sim(0.4), ("z_j",)), use_offset=True)
    assert abs(f["b"][0] - 0.4) < 3 * f["se"][0]


def test_fit_clogit_weights_zero_drop_races():
    races = _sim(0.4, 400)
    P = p.pad(races, ("z_j",))
    w = np.ones(len(races))
    w[200:] = 0
    a = p.fit_clogit(P, True, w)["b"]
    b = p.fit_clogit(p.pad(races[:200], ("z_j",)), True)["b"]
    assert np.allclose(a, b, atol=1e-6)


def test_softmax_masked_rows_sum_to_one():
    P = p.pad(_sim(0.0, 20), ("z_j",))
    pr = p.softmax(P["off"], P["mask"])
    assert np.allclose(pr.sum(axis=1), 1) and np.all(pr[~P["mask"]] == 0)


def test_boot_D_paired_days():
    L = [("d1", 1.0), ("d2", 3.0)]
    S = [("d1", 0.0), ("d2", 1.0)]
    r = p.boot_D(L, S, n_boot=200)
    assert r["est"] == 1.5 and r["days"] == 2 and r["n_long"] == 2


def test_priority_order():
    D = {"est": 0.1, "ci95": [0.01, 0.2]}
    yrs = {"2022": 0.1, "2023": 0.1, "2024": -0.1}
    assert p.priority({"est": -0.01, "ci95": [-0.2, 0.2]}, yrs, 1, 1, 0.9) == "P-低"
    assert p.priority({"est": 0.05, "ci95": [-0.1, 0.07]}, yrs, 1, 1, 0.9) == "P-低"  # 上側 < M
    assert p.priority(D, {"2022": -1, "2023": -1, "2024": 1}, 1, 1, 0.9) == "P-不安定"
    assert p.priority(D, yrs, -0.1, 1, 0.9) == "P-不安定"
    assert p.priority(D, yrs, 1, 1, 0.9) == "P-有望"
    assert p.priority(D, yrs, 1, 1, 0.3) == "P-待機"
    assert p.priority({"est": 0.1, "ci95": [-0.01, 0.2]}, yrs, 1, 1, 0.9) == "P-待機"


def test_js_state_uses_only_past_and_shrinks():
    s = p.JSState(k=200)
    assert s.value("a") == 0.0
    s.update_day([("a", 1.0, 0.1), ("a", 0.0, 0.1)])
    assert abs(s.value("a") - (1.0 - 0.2) / (2 + 200)) < 1e-12
    assert s.value("b") == 0.0


def test_verdict_q2b_order():
    yrs = {"2022": 1, "2023": 1, "2024": -1}
    assert p.verdict_q2b({"ci95": [-0.3, -0.1]}, yrs, 1, 1) == "逆の向き"
    assert p.verdict_q2b({"ci95": [-0.1, 0.3]}, yrs, 1, 1) == "差を確認できない"
    assert p.verdict_q2b({"ci95": [0.1, 0.3]}, {"2022": -1, "2023": -1, "2024": 1}, 1, 1) == "長距離で大きい(不安定)"
    assert p.verdict_q2b({"ci95": [0.1, 0.3]}, yrs, 1, -1) == "長距離で大きい(不安定)"
    assert p.verdict_q2b({"ci95": [0.1, 0.3]}, yrs, 1, 1) == "長距離で大きい"
    assert p.verdict_q2b({"ci95": [0.1, 0.3]}, {"2022": -1, "2023": None, "2024": 1}, None, 1) == "長距離で大きい"
    assert p.verdict_q2b({"ci95": [0.1, 0.3]}, yrs, 1, 1, converged=False).startswith("判定できない")


def test_power_uses_M():
    r = p.power_fwd(0.1)
    assert r["effect"] == p.M_X1000 and 0 < r["power"] < 0.5
