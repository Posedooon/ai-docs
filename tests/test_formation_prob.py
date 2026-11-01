"""phase168 位置の流れの見込み: 得点の向き・確率の合計・ハナの段・種の再現・区分の一致・当てはめの部品。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from keiba_ai import formation_prob as fp  # noqa: E402
from keiba_ai import hana  # noqa: E402


def test_run_last_and_base_values():
    r = hana.parse_run("2026-01-01", "3-5-9", 9, 1600)
    assert r.first == 2 / 8 and r.third == 4 / 8 and r.last == 1.0
    assert fp.base_values([]) == (0.5, 0.5, 1.0)
    e3, el, nh = fp.base_values([r, hana.parse_run("2026-01-02", "1-1", 9, 1600)])
    assert abs(e3 - (0.5 + 0.0) / 2) < 1e-9 and abs(el - (1.0 + 0.0) / 2) < 1e-9 and nh == 0.0


def test_group_index_matches_site():
    import build_site as bs
    for n in range(2, 19):
        for rank in range(1, n + 1):
            assert fp.GROUPS[fp.group_index(rank, n)] == bs.pos_group(rank, n)


def test_scores_direction_and_probs_sum():
    exp = np.array([0.1, 0.5, 0.9, 0.3, 0.7, 0.2])
    nh = np.zeros(6)
    rng = np.random.default_rng(0)
    g = fp.group_probs(fp.sample_ranks(fp.scores(exp, nh, 0.1, 0.0), 2000, rng))
    assert np.allclose(g.sum(axis=1), 1.0)
    assert g[0, 0] > g[1, 0] > g[2, 0]  # exp が小さいほど前
    k, _ = fp.group_bounds(6)
    assert abs(g[:, 0].sum() - k) < 1e-9  # 各回に前の馬はちょうど k 頭


def test_leader_stage_matches_hana():
    exp = np.array([0.5] * 8)
    hp = np.array([0.5, 0.2, 0.1, 0.05, 0.05, 0.04, 0.03, 0.03])
    rng = np.random.default_rng(1)
    ranks = fp.sample_ranks(fp.scores(exp, np.zeros(8), 0.3, 0.0), 4000, rng, leader_p=hp)
    lead_rate = (ranks == 1).mean(axis=0)
    assert np.abs(lead_rate - hp).max() < 0.03


def test_seed_reproducible_and_nohist_bias():
    exp = np.array([0.3, 0.3, 0.5])
    nh = np.array([0.0, 1.0, 0.0])
    a = fp.group_probs(fp.sample_ranks(fp.scores(exp, nh, 0.2, 1.0), 500, np.random.default_rng(fp.race_seed("x"))))
    b = fp.group_probs(fp.sample_ranks(fp.scores(exp, nh, 0.2, 1.0), 500, np.random.default_rng(fp.race_seed("x"))))
    assert np.array_equal(a, b)
    assert a[1, 0] > a[0, 0]  # b > 0 なら履歴の無い馬は前に寄る


def test_contest_label():
    assert fp.contest_label({1: 0.5, 2: 0.1}) == ("単騎の見込み", [1])
    assert fp.contest_label({1: 0.3, 2: 0.2, 3: 0.15}) == ("3 頭で争う", [1, 2, 3])
    assert fp.contest_label({1: 0.1, 2: 0.1}) == ("混戦", [])


def test_race_point_probs_respects_show():
    part = {"p3": {"show": False, "tau": 0.2, "b": 0.0}, "p4": {"show": True, "tau": 0.2, "b": 0.0}}
    rng = np.random.default_rng(0)
    assert fp.race_point_probs(np.array([0.2, 0.8]), np.zeros(2), part, "p3", rng, None, 100) is None
    g = fp.race_point_probs(np.array([0.2, 0.8]), np.zeros(2), part, "p4", rng, None, 100)
    assert g.shape == (2, 3)


def test_site_parts():
    import build_site as bs
    frames = {1: 1, 2: 1, 3: 2}
    fprob = {"p3": {1: (0.62, 0.30, 0.08), 3: (0.1, 0.3, 0.6)}, "p4": {1: (0.48, 0.40, 0.12)}}
    assert bs.fprob_text(fprob, 1) == "3角 前62/中30/後8% → 4角 前48/中40/後12%"
    assert bs.fprob_text(fprob, 3) == "3角 前10/中30/後60%"
    assert bs.fprob_text(fprob, 2) == "" and bs.fprob_text(None, 1) == ""
    hl = bs.hana_line({1: 0.5, 2: 0.2, 3: 0.1}, frames, False)
    assert "(2 頭で争う)" in hl and "50%" in hl
    assert bs.flow_short(fprob, 1) == "3角 前62% → 4角 前48%" and bs.flow_short(fprob, 3) == "3角 後60%"
    fl = bs.flow_lines(fprob, {1: 0.5, 2: 0.2, 3: 0.1}, frames, [3], False)
    assert fl.count("<b>流れ</b>") == 1 and "3角 前62% → 4角 前48%" in fl and "3角 後60%" in fl
    assert "前62/中30/後8%" not in fl  # 全部の割合は「数字の見方」へ(phase180)
    assert bs.flow_lines({}, {1: 0.5}, frames, None, False) == ""
    g = bs.formation_groups({1: 1, 2: 2, 3: 3}, 3, frames, [], hana_p={1: 0.5, 2: 0.2, 3: 0.1}, fprob=fprob, focus=[3])
    assert "流れ" in g and "単騎の見込み" not in g and "(2 頭で争う)" in g
    assert "数字の見方" in g and "前62/中30/後8%" in g and "前10/中30/後60%" in g
    assert "数字の見方" not in bs.formation_groups({1: 1, 2: 2}, 2, frames, [])  # 説明する数字が無ければ折りたたみも無し


def test_soft_groups_ties():
    import phase168_formation_fit as m
    # 10 頭(前 1〜3、後 8〜10)、3 位に 2 頭の同着 → 真の順位は 3・4 なので 2 頭とも 前 0.5・中 0.5
    y = m.soft_groups(np.array([1, 2, 3, 3, 5, 6, 7, 8, 9, 10]), 10)
    assert np.allclose(y[2], [0.5, 0.5, 0.0]) and np.allclose(y[3], [0.5, 0.5, 0.0])
    assert np.allclose(y[0], [1, 0, 0]) and np.allclose(y[9], [0, 0, 1])
    assert np.allclose(y.sum(axis=1), 1.0) and abs(y[:, 0].sum() - 3) < 1e-9 and abs(y[:, 2].sum() - 3) < 1e-9
    # 同着なしなら actual_groups と同じ 0/1
    rk = np.array([4, 1, 6, 2, 5, 3])
    y2 = m.soft_groups(rk, 6)
    assert np.array_equal(y2.argmax(axis=1), m.actual_groups(rk, 6)) and set(np.unique(y2)) <= {0.0, 1.0}
    # 1 位に 4 頭の同着(6 頭、前 1〜2、後 5〜6): 真の順位 1〜4 → 前 0.5・中 0.5
    y3 = m.soft_groups(np.array([1, 1, 1, 1, 5, 6]), 6)
    assert np.allclose(y3[0], [0.5, 0.5, 0.0]) and abs(y3[:, 0].sum() - 2) < 1e-9


def test_noise_scale_delta():
    exp = np.array([0.1, 0.5, 0.9])
    assert np.allclose(fp.noise_scale(exp, 0.0), 1.0)  # δ=0 は一律
    k = fp.noise_scale(exp, 1.0)
    assert k[0] > k[1] == 1.0 > k[2]  # δ>0: 前寄りの馬ほどぶれが大きい、履歴なし(0.5)は 1
    # δ=0 の抽選は scale なしと同じ(同じ種)
    s = fp.scores(exp, np.zeros(3), 0.3, 0.0)
    a = fp.sample_ranks(s, 200, np.random.default_rng(5))
    b = fp.sample_ranks(s, 200, np.random.default_rng(5), scale=fp.noise_scale(exp, 0.0))
    assert np.array_equal(a, b)
    # δ>0 で、他の馬が中立(exp 0.5、κ=1)なら前寄りの馬の「前」が減り「後」が増える(位置は動かず幅だけ広がる)
    e6 = np.array([0.1, 0.5, 0.5, 0.5, 0.5, 0.5])
    s6 = fp.scores(e6, np.zeros(6), 0.2, 0.0)
    g0 = fp.group_probs(fp.sample_ranks(s6, 4000, np.random.default_rng(0), scale=fp.noise_scale(e6, 0.0)))
    g1 = fp.group_probs(fp.sample_ranks(s6, 4000, np.random.default_rng(0), scale=fp.noise_scale(e6, 2.0)))
    assert g1[0, 0] < g0[0, 0] and g1[0, 2] > g0[0, 2]


def test_fit_coord_shape():
    import phase168_formation_fit as m
    race = {"rid": "r1", "n": 6, "exp3": np.array([0.1, 0.5, 0.9, 0.3, 0.7, 0.2]), "expl": np.array([0.9, 0.5, 0.1, 0.3, 0.7, 0.2]),
            "nohist": np.zeros(6), "r3": np.array([1, 3, 6, 2, 5, 4]), "r4": np.array([6, 4, 1, 3, 5, 2])}
    hp = np.full(6, 1 / 6)
    m.TAU_GRID, m.B_GRID, m.DELTA_GRID = (0.1, 0.3), (0.0, 0.5), (-1.0, 0.0, 1.0)
    try:
        r = m.fit_coord([race], "p3", [hp], leader=True)
    finally:
        m.TAU_GRID = tuple(float(x) for x in np.geomspace(0.02, 1.0, 20))
        m.B_GRID, m.DELTA_GRID = (-1.0, -0.5, 0.0, 0.5, 1.0), (-2.0, -1.5, -1.0, -0.5, 0.0, 0.5, 1.0, 1.5, 2.0)
    assert {"tau", "b", "delta", "logloss", "steps"} <= set(r) and [s[0] for s in r["steps"]] == ["start", "delta", "tau", "b"]
    assert r["logloss"] <= r["steps"][0][1]["logloss"]  # 座標の探索で悪くならない


def test_fit_script_parts():
    import phase168_formation_fit as m
    race = {"rid": "r1", "n": 6, "exp3": np.array([0.1, 0.5, 0.9, 0.3, 0.7, 0.2]), "expl": np.array([0.9, 0.5, 0.1, 0.3, 0.7, 0.2]),
            "nohist": np.zeros(6), "r3": np.array([1, 3, 6, 2, 5, 4]), "r4": np.array([6, 4, 1, 3, 5, 2])}
    hp = np.full(6, 1 / 6)
    ll3 = m.logloss([race], "p3", 0.1, 0.0, 200, [hp], leader=True)
    ll4 = m.logloss([race], "p4", 0.1, 0.0, 200, [hp], leader=True)
    assert ll3 < np.log(3) and ll4 < np.log(3)
    ev = m.evaluate([race] * 3, "p3", 0.1, 0.0, [hp] * 3, leader=True)
    assert ev["races"] == 3 and ev["horses"] == 18 and set(ev["bands"]) == {"前", "中", "後"}
    a0 = {"logloss": 2.0}
    assert m.criteria(ev, a0)["c1_logloss_lt_A0"]
