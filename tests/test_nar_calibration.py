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


# ---- 方法3(phase28 12章 v2) ----------------------------------------------------------------
from itertools import permutations  # noqa: E402

from keiba_ai.model_v2 import RaceRow, fit_conditional_logit  # noqa: E402


def _brute(win, s, lam2, lam3):
    n = len(win)
    t2, t3 = np.zeros(n), np.zeros(n)
    for a, b, c in permutations(range(n), 3):
        e2 = np.exp(lam2 * s)
        e3 = np.exp(lam3 * s)
        pr = win[a] * e2[b] / (e2.sum() - e2[a]) * e3[c] / (e3.sum() - e3[a] - e3[b])
        t2[[a, b]] += pr
        t3[[a, b, c]] += pr
    return t2, t3


def test_method3_matches_brute_force_and_sums():
    rng = np.random.default_rng(3)
    for n in (4, 5, 6):
        win = rng.dirichlet(np.ones(n))
        s = rng.normal(size=n)
        t2, t3 = nm.place_finish_probs(win, s, 0.8, 1.3)
        b2, b3 = _brute(win, s, 0.8, 1.3)
        assert np.allclose(t2, b2) and np.allclose(t3, b3)
        assert t2.sum() == pytest.approx(2.0) and t3.sum() == pytest.approx(3.0)
        assert np.all(win <= t2 + 1e-12) and np.all(t2 <= t3 + 1e-12)


def test_method3_equals_method1_when_place_strength_is_win():
    w = np.array([0.45, 0.25, 0.15, 0.1, 0.05])
    t2, t3 = nm.place_finish_probs(w, np.log(w), 0.8, 0.7)
    h2, h3 = nm._harville(w, 0.8, 0.7)
    assert np.allclose(t2, h2) and np.allclose(t3, h3)


def test_method3_stable_for_very_weak_horses():
    s = np.array([30.0, 10.0, 0.0, -30.0, -30.0, -30.0])
    win = np.array([0.9, 0.06, 0.02, 0.01, 0.005, 0.005])
    t2, t3 = nm.place_finish_probs(win, s, 1.0, 1.0)
    assert np.all(np.isfinite(t3)) and t3.sum() == pytest.approx(3.0) and np.all(t3 >= win - 1e-12)


def _pm(coef):
    k = len(nm.FEATURES)
    return {"coef": list(coef) + [0.0] * (k - len(coef)), "mean": [0.0] * k, "std": [1.0] * k,
            "feature_names": list(nm.FEATURES), "l2": 0.0}


def test_method3_needs_matching_X():
    cal = {"method": nm.METHOD_PLACE, "lam2": 1.0, "lam3": 1.0, "place_model": _pm([1.0])}
    w = np.array([0.4, 0.3, 0.2, 0.1])
    with pytest.raises(ValueError):
        nm.top3_from_win(w, cal)  # X なし
    with pytest.raises(ValueError):
        nm.top3_from_win(w, cal, np.zeros((4, 6)))  # 列数が違う(基準のモデルの行など)
    X = np.zeros((4, len(nm.FEATURES)))
    X[:, 0] = [1.0, 0.5, 0.0, -1.0]
    assert nm.top3_from_win(w, cal, X).sum() == pytest.approx(3.0)
    assert np.allclose(nm.top3_from_win(w[:3], cal, X[:3]), 1.0)


def _synthetic_rows(rng, n_races=300, k=3):
    rows = []
    for i in range(n_races):
        n = 6
        X = rng.normal(size=(n, k))
        sw, sp = X @ np.array([1.0, 0.0, 0.0]), X @ np.array([0.0, 1.0, -0.5])
        first = int(rng.choice(n, p=np.exp(sw) / np.exp(sw).sum()))
        rest = [j for j in range(n) if j != first]
        e = np.exp(sp[rest])
        second = rest[int(rng.choice(len(rest), p=e / e.sum()))]
        rest.remove(second)
        e = np.exp(sp[rest])
        third = rest[int(rng.choice(len(rest), p=e / e.sum()))]
        keys = [f"h{i}_{j}" for j in range(n)]
        fin = {kk: 10 for kk in keys}
        fin.update({keys[first]: 1, keys[second]: 2, keys[third]: 3})
        rows.append(RaceRow(race_id=f"r{i}", date="2025-01-01", keys=keys, X=X, finish=fin,
                            horse_numbers={kk: j + 1 for j, kk in enumerate(keys)}, win_odds={kk: 5.0 for kk in keys},
                            conditions=None, race_name=None, no_history_share=0.0, a1_scores=[]))
    return rows


def test_place_stage_fit_minimizes_brute_force_stage23_likelihood():
    rows = _synthetic_rows(np.random.default_rng(5))
    m = fit_conditional_logit(rows, 0.0, feature_names=["a", "b", "c"], stage_weights=(0.0, 1.0, 1.0))

    def nll(coef):
        tot = 0.0
        for r in rows:
            s = ((r.X - np.array(m.mean)) / np.array(m.std)) @ coef
            order = sorted(range(len(r.keys)), key=lambda j: r.finish[r.keys[j]])[:3]
            rest = [j for j in range(len(r.keys)) if j != order[0]]  # 1着は学ばない
            for pick in order[1:]:
                tot += np.log(np.exp(s[rest]).sum()) - s[pick]
                rest.remove(pick)
        return tot

    c = np.array(m.coef)
    base = nll(c)
    for d in np.eye(3) * 0.02:
        assert nll(c + d) > base and nll(c - d) > base
    # 2・3着の強さ(b・c)を学び、1着だけに効く a はほぼ 0
    raw = c / np.array(m.std)
    assert abs(raw[0]) < 0.15 and raw[1] > 0.7 and raw[2] < -0.3


def test_judge_guard(tmp_path, monkeypatch):
    import sys as _sys
    from pathlib import Path as _P
    _sys.path.insert(0, str(_P(__file__).resolve().parents[1] / "scripts"))
    import train_nar as tn

    monkeypatch.setattr(tn, "CALCHECK5", tmp_path / "calcheck5.json")
    iso = nm.fit_iso(np.array([0.1, 0.2, 0.3, 0.6]), np.array([0.0, 0.0, 1.0, 1.0]))
    art = nm.NarArtifact(model={}, calibration={"method": nm.METHOD_ISOTONIC, "place_model": {}, "iso": dict(iso)}, periods={},
                         fitted_at="", metrics={"valid": {"full_period_check_pass": True}})
    with pytest.raises(RuntimeError, match="--confirmed"):
        tn.judge_guard(art, confirmed=False)
    with pytest.raises(RuntimeError, match="calcheck5"):
        tn.judge_guard(art, confirmed=True)  # calcheck5.json が無い(calcheck3・方法2 に戻らない)
    import json as _json
    m = nm.METHOD_ISOTONIC
    one_way = {"chosen": m, "iso": iso, "methods": {m: {"forward": {"pass": True}, "reverse": {"pass": False}}}}
    tn.CALCHECK5.write_text(_json.dumps(one_way), encoding="utf-8")
    with pytest.raises(RuntimeError, match="両方"):
        tn.judge_guard(art, confirmed=True)
    one_way["methods"][m]["reverse"]["pass"] = True
    tn.CALCHECK5.write_text(_json.dumps(one_way), encoding="utf-8")
    tn.judge_guard(art, confirmed=True)  # 条件がそろえば通る
    art.calibration["iso"]["y"] = [v * 0.9 for v in art.calibration["iso"]["y"]]
    with pytest.raises(RuntimeError, match="g が"):
        tn.judge_guard(art, confirmed=True)
    art.calibration["iso"] = dict(iso)
    art.calibration["method"] = nm.METHOD_PLACE
    with pytest.raises(RuntimeError, match="違います"):
        tn.judge_guard(art, confirmed=True)
    art.calibration["method"] = m
    art.metrics["valid"]["full_period_check_pass"] = False
    with pytest.raises(RuntimeError, match="期間全体"):
        tn.judge_guard(art, confirmed=True)


# ---- 方法5(phase28 14章 v3) ----------------------------------------------------------------
def test_iso_monotone_range_and_order():
    rng = np.random.default_rng(7)
    p = rng.uniform(0, 1, 3000)
    y = (rng.uniform(0, 1, 3000) < p ** 1.5).astype(float)
    iso = nm.fit_iso(p, y)
    assert np.all(np.diff(iso["y"]) >= 0) and min(iso["y"]) >= 0.001 and max(iso["y"]) <= 0.999
    assert iso["sha256"] == nm.iso_hash(iso["x"], iso["y"])
    win = np.array([0.4, 0.25, 0.15, 0.1, 0.06, 0.04])
    X = np.zeros((6, len(nm.FEATURES)))
    X[:, 0] = [2.0, 1.0, 0.5, 0.0, -1.0, -2.0]
    cal = {"method": nm.METHOD_ISOTONIC, "lam2": 1.0, "lam3": 1.0, "place_model": _pm([1.0]), "iso": iso}
    t2, t3 = nm.finish_probs(win, cal, X)
    assert np.all(win <= t2 + 1e-12) and np.all(t2 <= t3 + 1e-12) and np.all(t3 < 1) and np.all(t3 > 0)
    assert np.allclose(nm.finish_probs(win[:3], cal, X[:3])[1], 1.0)
    # 保存・読み込み(JSON を通す)で同じ出力
    import json as _json
    cal2 = _json.loads(_json.dumps(cal))
    assert np.allclose(nm.finish_probs(win, cal2, X)[1], t3)


def test_honmei_index_ties_use_win():
    assert nm.honmei_index(np.array([0.5, 0.7, 0.7]), np.array([0.5, 0.2, 0.3])) == 2
    t3 = np.array([0.3, 0.8, 0.6])
    assert nm.honmei_index(t3, np.array([0.9, 0.05, 0.05])) == int(np.argmax(t3))


def test_window_plan_uses_only_past_and_no_2026():
    import sys as _sys
    from pathlib import Path as _P
    _sys.path.insert(0, str(_P(__file__).resolve().parents[1] / "scripts"))
    import train_nar as tn

    plan = tn.window_plan()
    assert [p["target"][0] for p in plan] == ["2024-10-01", "2025-01-01", "2025-04-01", "2025-07-01", "2025-10-01"]
    for p in plan:
        assert p["train"][1] < p["select"][0] <= p["select"][1] < p["target"][0]
        assert p["target"][1] <= "2025-12-31"
    assert plan[0]["train"] == ("2024-01-01", "2024-06-30") and plan[0]["select"] == ("2024-07-01", "2024-09-30")
    assert tn.CAL_V2[1] == "2026-06-30" < tn.HOLDOUT[0]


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
