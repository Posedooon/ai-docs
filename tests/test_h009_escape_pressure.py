"""phase42 H009 逃げ圧力の部品のテスト(合成データ)。"""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import h009_escape_pressure as hp  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402
from keiba_ai.probabilities import compute_finish_probabilities  # noqa: E402


def test_first_ratio_and_straight():
    assert hp.first_ratio("1-1-1", 10) == (0.0, True)
    assert hp.first_ratio("4-3", 7) == (0.5, False)
    assert hp.first_ratio("3", 10) is None and hp.first_ratio(None, 10) is None
    assert hp.straight_race("04", "芝", 1000, None) and hp.straight_race("05", "ダート", 1400, "直")
    assert not hp.straight_race("04", "ダート", 1000, "左")


def _rec(h, d, x, led, e):
    return (h, d, x, led, e, 0.2)


def test_escape_state_prior_window_and_same_day():
    st = hp.EscapeState()
    st.update_day([_rec("a", "2021-01-05", 0.0, True, 0.5), _rec("b", "2021-01-05", 0.6, False, -0.2)])
    h = st.horse("a", "2021-01-10")
    assert h["p"] == pytest.approx((1 + 2 * 0.5) / (1 + 2))  # p0 = 1/2
    # 同じ日・後の日の走は馬の窓に入らない(build では日の終わりにだけ update_day するので p0 も前の日まで)
    st.update_day([_rec("a", "2021-01-10", 0.9, False, -0.3)])
    assert st.horse("a", "2021-01-10")["n_runs"] == 1 and st.horse("a", "2021-01-11")["n_runs"] == 2
    # 730 日より前の走は窓の外
    assert st.horse("a", "2023-01-08")["n_runs"] == 1  # 2021-01-05 は 733 日前で外、2021-01-10 は 728 日前で中
    assert st.horse("zz", "2021-01-10")["n_runs"] == 0


def test_q_sign_and_f_all():
    st = hp.EscapeState()
    # 母集団: 位置と超過が無関係な馬たち
    rng = np.random.default_rng(0)
    for i in range(200):
        d = f"2021-{1 + i % 12:02d}-{1 + i % 27:02d}"
        st.update_day([_rec(f"p{j}", d, x, x == 0.0, 0.0) for j, x in enumerate(rng.random(5))])
    # 後ろになるほど崩れる馬 → q > 0、後ろでも走る馬 → q < 0
    days = ["2022-01-01", "2022-02-01", "2022-03-01", "2022-04-01", "2022-05-01", "2022-06-01"]
    xs = [0.0, 0.2, 0.4, 0.6, 0.8, 1.0]
    for d, x in zip(days, xs):
        st.update_day([_rec("dep", d, x, x == 0.0, 0.6 - x), _rec("ind", d, x, x == 0.0, x - 0.4)])
    assert st.horse("dep", "2022-07-01")["q_raw_0.5"] > 0 > st.horse("ind", "2022-07-01")["q_raw_0.5"]
    # いつも逃げる馬は傾きが作れない → q = 0、印 F_all = 1
    for d in days[:4]:
        st.update_day([_rec("lead", d, 0.0, True, 0.3)])
    h = st.horse("lead", "2022-07-01")
    assert h["F_all"] == 1.0 and h["q_raw_0.5"] == 0.0 and not h["slope_ok"]


def test_shrink():
    assert hp.shrunk_q(0.1, (-0.4, 0.5), 0.5) == pytest.approx(0.25)
    assert hp.shrunk_q(0.1, None, 0.5) == 0.0


def test_race_pressure_excludes_self():
    p = np.array([0.6, 0.3, 0.1, 0.05])
    q = np.array([1.0, 0.0, -1.0, 0.0])
    m, ep, epr = hp.race_pressure(p, q)
    assert m[0] == pytest.approx(0.6 * 1.5)
    p2 = p.copy()
    p2[0] = 0.1  # 本人の逃げる確率を変えても、本人の EP は変わらない
    _, ep2, _ = hp.race_pressure(p2, q)
    assert ep2[0] == pytest.approx(ep[0])
    assert epr == pytest.approx(m.sum() - m.max())


def test_harville_matches_existing():
    w = np.array([0.4, 0.25, 0.15, 0.1, 0.06, 0.04])
    mine = hp.harville_top3(w)
    ref = compute_finish_probabilities({str(i): v for i, v in enumerate(w)}, 1.0, 1.0).top3
    assert mine == pytest.approx([ref[str(i)] for i in range(len(w))], abs=1e-9)
    assert mine.sum() == pytest.approx(3.0)


def test_fit_cl_matches_model_v2():
    rng = np.random.default_rng(1)
    races, Xs, rows = [], [], []
    for i in range(150):
        n = int(rng.integers(6, 12))
        X = rng.normal(size=(n, 3))
        s = X @ np.array([0.8, -0.5, 0.2]) + rng.gumbel(size=n)
        order = np.argsort(-s)
        fin = np.empty(n, int)
        fin[order] = np.arange(1, n + 1)
        keys = [f"h{i}_{j}" for j in range(n)]
        rr = m2.RaceRow(race_id=f"r{i}", date="2022-01-01", keys=keys, X=X, finish=dict(zip(keys, fin.tolist())),
                        horse_numbers={k: j + 1 for j, k in enumerate(keys)}, win_odds={}, conditions=None, race_name=None,
                        no_history_share=0.0, a1_scores=[0.0] * n)
        rows.append(rr)
        Xs.append(X)
    ref = m2.fit_conditional_logit(rows, 0.001, feature_names=["a", "b", "c"], stage_weights=(1.0, 0.5, 0.25))
    mine = hp.fit_cl(hp.stack(rows, Xs))
    assert mine["coef"] == pytest.approx(ref.coef, abs=1e-4)


def test_holm_and_guard():
    out = hp.holm({"P1": 0.03, "P3": 0.01})
    assert out["P3"] == pytest.approx(0.02) and out["P1"] == pytest.approx(0.03)
    with pytest.raises(RuntimeError):
        hp.build("2026-03-01")


def test_sample_top3_counts():
    rng = np.random.default_rng(0)
    sizes = np.array([5, 8, 6])
    starts = np.concatenate([[0], np.cumsum(sizes)[:-1]])
    race_of = np.repeat(np.arange(3), sizes)
    s = np.zeros(sizes.sum())
    s[starts[1] + 7] = 50.0  # 2レース目の8番目の馬はほぼ必ず1着
    fin = hp.sample_top3(s, race_of, starts, rng)
    assert all(len(f) == 3 for f in fin) and fin[1][0] == 7
