"""展開シミュレーション(phase11)のテスト。データ・係数はすべてテスト専用の合成値。"""

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from keiba_ai import simulation as sim
from keiba_ai.model_v2 import FEATURE_NAMES, ConditionalLogit

ROOT = Path(__file__).resolve().parents[1]


def _model(coefs=(0.0, 0.0, 0.0, 0.0, 0.0)):
    names = sim.sim_feature_names(FEATURE_NAMES)
    coef = [0.0] * len(names)
    for n, c in zip(list(sim.PACE_SCN_FEATURES) + list(sim.SIM_EXTRA), coefs):
        coef[names.index(n)] = c
    return ConditionalLogit(coef=coef, mean=[0.0] * len(names), std=[1.0] * len(names), feature_names=names, l2=0.1)


def _race(h=8):
    p = np.linspace(2, 1, h)
    p = p / p.sum()
    parts = np.column_stack([np.linspace(0, 1, h), np.zeros(h), np.full(h, 0.5)])
    return p, parts, np.zeros(h), list(range(1, h + 1))


PZ = list(np.linspace(-2, 2, 40))


def test_same_seed_same_result_and_stable_seed_across_processes():
    p, parts, nh, nums = _race()
    a = sim.simulate(p, parts, nh, nums, _model((0, 0, 0, 1.0, 0.5)), {"hist": 0.3, "nohist": 0.5}, PZ, 0.0, [-0.5, 0.5], n=2000, seed=7)
    b = sim.simulate(p, parts, nh, nums, _model((0, 0, 0, 1.0, 0.5)), {"hist": 0.3, "nohist": 0.5}, PZ, 0.0, [-0.5, 0.5], n=2000, seed=7)
    assert np.array_equal(a["p_sim"], b["p_sim"]) and np.array_equal(a["types"], b["types"])
    out = subprocess.run([sys.executable, "-c", "from keiba_ai.simulation import race_seed; print(race_seed('202506050811'))"],
                         capture_output=True, text=True, cwd=ROOT, env={"PYTHONPATH": str(ROOT / "src"), "SYSTEMROOT": "C:\\Windows"})
    assert int(out.stdout.strip()) == sim.race_seed("202506050811")


def test_centering_keeps_average_close_to_main_with_nonzero_coefs():
    p, parts, nh, nums = _race()
    s = sim.simulate(p, parts, nh, nums, _model((0.8, 0.0, 0.3, -1.5, 0.7)), {"hist": 0.3, "nohist": 0.3}, PZ, 0.0, [-0.5, 0.5],
                     n=10_000, seed=1)
    assert np.abs(s["p_sim"].mean(axis=0) - p).max() <= 0.005  # 9.7 L1
    assert np.allclose(s["p_sim"].sum(axis=1), 1.0)


def test_zero_coefs_give_main_probabilities():
    p, parts, nh, nums = _race()
    s = sim.simulate(p, parts, nh, nums, _model(), {"hist": 0.3, "nohist": 0.3}, PZ, 0.0, [-0.5, 0.5], n=500, seed=1)
    assert np.allclose(s["p_sim"], p[None, :])


def test_positions_are_ranks_and_sigma_zero_matches_prediction():
    rng = np.random.default_rng(0)
    pred = np.array([0.1, 0.5, 0.3, 0.9])
    pos = sim.sample_pos3(pred, np.full(4, 0.4), 200, rng)
    assert all(np.allclose(sorted(row), [0, 1 / 3, 2 / 3, 1]) for row in pos.tolist())
    exact = sim.sample_pos3(pred, np.zeros(4), 3, rng)
    assert np.allclose(exact, [0, 2 / 3, 1 / 3, 1])


def test_types_without_pace_are_two_and_with_pace_six():
    p, parts, nh, nums = _race()
    s = sim.simulate(p, parts, nh, nums, _model(), {"hist": 0.3, "nohist": 0.3}, None, 0.0, [-0.5, 0.5], n=1000, seed=3)
    assert set(np.unique(s["types"])) <= {0, 1} and not s["pace_sampled"]
    s2 = sim.simulate(p, parts, nh, nums, _model(), {"hist": 0.3, "nohist": 0.3}, PZ, 0.0, [-0.5, 0.5], n=5000, seed=3)
    assert set(np.unique(s2["types"])) <= set(range(6)) and len(np.unique(s2["types"])) == 6


def test_lead_tie_uses_smaller_horse_number_and_small_field():
    assert sim.lead_index(np.array([0.2, 0.1, 0.1]), [3, 5, 2]) == 2
    p, parts, nh, nums = _race(h=4)
    s = sim.simulate(p, parts, nh, nums, _model((0, 0, 0, 1, 0)), {"hist": 0.3, "nohist": 0.3}, PZ, 0.0, [-0.5, 0.5], n=800, seed=2)
    summ = sim.summarize(s, ["a", "b", "c", "d"])
    assert summ["n"] == 800 and abs(sum(r["share"] for r in summ["types"]) - 1) < 1e-9


def test_summary_marks_small_types_unknown_and_best_worst_requires_difference():
    p, parts, nh, nums = _race()
    s = sim.simulate(p, parts, nh, nums, _model(), {"hist": 0.3, "nohist": 0.3}, PZ, 0.0, [-0.5, 0.5], n=1500, seed=4)
    keys = [f"k{i}" for i in range(8)]
    summ = sim.summarize(s, keys)
    assert all(("win" in r) == (r["count"] >= sim.MIN_TYPE_SIMS) for r in summ["types"])
    assert all(v is None for v in sim.best_worst(summ, keys).values())  # 係数0なら型の間に差はない


def test_groups_do_not_overlap():
    g = sim._groups(np.array([0.0, 0.2, 0.4, 0.6, 0.8, 1.0, 0.5]), 0)
    assert g[0] == "lead" and g.count("lead") == 1
    assert sorted(set(g[1:])) == ["back", "front", "mid"]


def test_judge_calibration_fails_for_miscalibrated_model():
    """わざと誤らせた合成データ(前の馬の勝率を過大)では条件1が不合格になる。"""
    rng = np.random.default_rng(0)
    good, bad = [], []
    for i in range(3000):
        h = 10
        pc = np.full(h, 1 / h)
        winner = (i // 4) % h  # ハナ/取れずのどちらでも各馬が同じ回数だけ勝つ決定的な割り当て
        groups = sim._groups(np.linspace(0, 1, h), 0)
        base = {"hana": bool(i % 4 == 0), "winner": winner, "groups": groups, "ll_main": 2.30, "pred_hana": 0.25,
                "course_group": "芝〜1400", "mean_gap": 0.0, "rho_sim": 0.4, "rho_actual": 0.4, "pace_sampled": True}
        good.append({**base, "p_cond": pc, "ll_cond": 2.30 - 0.01})
        skew = np.where(np.array(groups) == "front", 3.0, 1.0)
        skew = skew / skew.sum()
        bad.append({**base, "p_cond": skew, "ll_cond": 2.30 - 0.01})
    assert sim.judge(good)["passed"]["1_calibration"]
    assert not sim.judge(bad)["passed"]["1_calibration"]


def test_simulation_model_rejected_by_normal_loader(tmp_path):
    from keiba_ai.model_v2 import load_artifact
    from keiba_ai.scenario import load_scenario

    art = sim.SimulationArtifact(model=_model().__dict__, sigma={"hist": 0.3, "nohist": 0.3}, course_pz={}, pace_cuts=[-0.5, 0.5],
                                 base_pz=0.0, enabled_for=[], checks={}, train_period=("a", "b"), fitted_at="t",
                                 lead_logit=[-4.0, 1.5], sampler=sim.SAMPLER)
    path = tmp_path / "model_simulation.json"
    sim.save_simulation(art, path)
    assert load_artifact(path) is None and load_scenario(path) is None
    assert sim.load_simulation(path) is not None


def test_course_group_bands():
    assert sim.course_group("芝", 1400) == "芝〜1400"
    assert sim.course_group("ダート", 1800) == "ダート1401〜1800"
    assert sim.course_group("芝", 2500) == "芝1801〜"


def _artifact(enabled=("a1",)):
    return sim.SimulationArtifact(model=_model((0.5, 0.0, 0.2, -1.0, 0.4)).__dict__, sigma={"hist": 0.3, "nohist": 0.5},
                                  course_pz={"05|芝|1800": PZ}, pace_cuts=[-0.5, 0.5], base_pz=0.0, enabled_for=list(enabled),
                                  checks={}, train_period=("a", "b"), fitted_at="t", lead_logit=[-4.0, 1.5], sampler=sim.SAMPLER)


def test_build_simulation_view_paths():
    from keiba_ai import cli
    from keiba_ai.model_v2 import HorseHistoryV2

    race = {"race_id": "202605040211", "date": "2026-10-04", "track_code": "05", "surface": "芝", "distance_m": 1800, "conditions": "3歳以上オープン"}
    entries = [{"horse_id": f"h{i}", "horse_number": i, "horse_name": f"馬{i}", "jockey_name": f"j{i}"} for i in range(1, 7)]
    wp = {f"h{i}": v for i, v in zip(range(1, 7), [0.3, 0.2, 0.15, 0.15, 0.1, 0.1])}
    hist = HorseHistoryV2()
    v = cli.build_simulation_view(wp, race, entries, hist, "a1", _artifact(), "202605040211", n=2000)
    assert v["available"] and v["summary"]["pace_sampled"] and len(v["summary"]["types"]) == 6
    assert abs(sum(v["summary"]["overall"].values()) - 1) < 1e-9
    assert not cli.build_simulation_view(wp, race, entries, hist, "a1", None, "x")["available"]
    assert "合格していません" in cli.build_simulation_view(wp, race, entries, hist, "v2", _artifact(), "x")["reason"]
    no_num = [dict(e, horse_number=None) for e in entries]
    assert "馬番" in cli.build_simulation_view(wp, race, no_num, hist, "a1", _artifact(), "x")["reason"]
    text = "\n".join(cli.format_simulation(v, {k: k for k in wp}))
    assert "展開シミュレーション" in text and "当日の出来" in text


def test_predict_with_simulate_does_not_change_main_prediction():
    from test_scenario import _predict

    _, base = _predict()
    _, withsim = _predict(simulate=True, simulation_model=_artifact())
    assert dict(withsim.finish.win) == pytest.approx(dict(base.finish.win))
    assert withsim.simulation is not None and not withsim.simulation["available"]  # 合成の出馬表は馬番が未確定
    assert withsim.plan_a.bets == base.plan_a.bets


def test_sigma_vector_backward_compatible_and_front_smaller():
    pred = np.array([0.0, 0.5, 1.0])
    nh = np.zeros(3)
    assert np.allclose(sim.sigma_vector(pred, nh, {"hist": 0.4, "nohist": 0.6}), 0.4)  # "a" なし = a=1
    v = sim.sigma_vector(pred, nh, {"hist": 0.4, "nohist": 0.6, "a": 0.3})
    assert v[0] == pytest.approx(0.4 * 0.3) and v[0] < v[1] < v[2] and v[2] == pytest.approx(0.4)


def _synthetic_rows(sigma_true, a_true, n=300, h=12, seed=5):
    from types import SimpleNamespace

    rng = np.random.default_rng(seed)
    nh_col = list(FEATURE_NAMES).index("no_history")
    rows = []
    for i in range(n):
        pred = np.argsort(np.argsort(rng.random(h))) / (h - 1)
        sig = sim.sigma_vector(pred, np.zeros(h), {"hist": sigma_true, "nohist": sigma_true, "a": a_true})
        actual = sim.sample_pos3(pred, sig, 1, rng)[0]
        X = np.zeros((h, len(FEATURE_NAMES)))
        X[:, nh_col] = 0.0
        rows.append(SimpleNamespace(race_id=f"R{i}", keys=[f"k{j}" for j in range(h)], pace_parts=np.column_stack([pred, np.zeros(h), np.zeros(h)]),
                                    actual_pos3=actual, X=X, actual_pz=0.0))
    return rows, nh_col


def test_fit_sigma_recovers_known_parameters_and_is_deterministic():
    rows, nh_col = _synthetic_rows(0.5, 0.3)
    fit = sim.fit_sigma(rows, nh_col, max_races=300, draws=60)
    assert fit["a"] <= 0.5 and abs(fit["hist"] - 0.5) < 0.2   # 前の馬ほどぶれが小さいことを捉える
    assert fit["a"] >= sim.A_GRID[0]                            # 下限0.1
    small = sim.fit_sigma(rows, nh_col, max_races=40, draws=10)
    assert sim.fit_sigma(rows, nh_col, max_races=40, draws=10) == small   # 共通乱数で決定的(小さい設定で 2 回)
    rows1, _ = _synthetic_rows(0.5, 1.0, seed=6)
    assert sim.fit_sigma(rows1, nh_col, max_races=300, draws=60)["a"] >= 0.7  # 一定のぶれなら a は大きい


# --- phase13: 2段階サンプリング ---------------------------------------------------------------


def test_two_stage_leader_frequency_matches_lead_logit():
    pred = np.linspace(0, 1, 8)
    w = [-4.0, 1.5]
    pos = sim.sample_pos3(pred, np.full(8, 0.9), 20000, np.random.default_rng(0), lead_w=w)
    freq = (pos == 0.0).mean(axis=0)
    assert np.allclose(freq, sim.lead_probs(pred, w), atol=0.01)
    assert np.allclose(np.sort(pos, axis=1)[0], np.arange(8) / 7)  # 各回は 0, 1/7, ..., 1 の並び


def test_two_stage_hana_share_equals_lead_probability_of_predicted_leader():
    p, parts, nh, nums = _race()
    w = [-4.0, 1.5]
    s = sim.simulate(p, parts, nh, nums, _model((0, 0, 0, 1.0, 0.5)), {"hist": 0.9, "nohist": 0.9, "a": 0.3}, PZ, 0.0,
                     [-0.5, 0.5], n=20000, seed=5, lead_w=w)
    assert abs(s["hana"].mean() - sim.lead_probs(parts[:, 0], w)[s["lead"]]) < 0.01
    assert np.abs(s["p_sim"].mean(axis=0) - p).max() < 1e-4  # 中心化は2段階でも成り立つ


def test_lead_monotonic():
    assert sim.lead_monotonic([-4.27, 1.64])
    assert not sim.lead_monotonic([-1.0, 1.0])  # p=1 付近で増加
    assert not sim.lead_monotonic([0.5, -1.0])


def test_fit_lead_logit_recovers_front_preference():
    from types import SimpleNamespace

    rng = np.random.default_rng(1)
    rows = []
    true_w = [-5.0, 1.0]
    for _ in range(600):
        h = int(rng.integers(6, 16))
        pred = rng.permutation(h) / (h - 1)
        leader = rng.choice(h, p=sim.lead_probs(pred, true_w))
        actual = np.full(h, 0.5)
        actual[leader] = 0.0
        rows.append(SimpleNamespace(keys=[str(i) for i in range(h)], actual_pos3=actual,
                                    pace_parts=np.column_stack([pred, np.zeros(h), np.zeros(h)])))
    fit = sim.fit_lead_logit(rows)
    assert fit["races"] == 600 and fit["monotonic"]
    assert abs(fit["w"][0] - true_w[0]) < 1.5


def test_old_single_stage_artifact_is_rejected(tmp_path):
    art = sim.SimulationArtifact(model=_model().__dict__, sigma={"hist": 0.3, "nohist": 0.3}, course_pz={}, pace_cuts=[-0.5, 0.5],
                                 base_pz=0.0, enabled_for=["v2"], checks={}, train_period=("a", "b"), fitted_at="t")
    path = tmp_path / "old.json"
    sim.save_simulation(art, path)
    assert sim.load_simulation(path) is None  # sampler なし(phase11 版)は無効
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(sampler=sim.SAMPLER, lead_logit=[-4.0])
    path.write_text(json.dumps(data), encoding="utf-8")
    assert sim.load_simulation(path) is None  # 係数の数が不正
