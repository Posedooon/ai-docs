"""馬場・ペースのシナリオ(phase8)のテスト。データ・係数はすべてテスト専用の合成値。"""

import json
import sqlite3
from datetime import date, timedelta

import numpy as np
import pytest

from keiba_ai import cli, scenario, storage
from keiba_ai.cache import TwoStageCache
from keiba_ai.model_v2 import FEATURE_NAMES, ConditionalLogit
from test_cli import _FakeFetcher, _rules, _shutuba_html  # tests/ は conftest で sys.path に入る(`uv run pytest` でも収集できるよう tests. を外した)


def test_normalize_going():
    assert scenario.normalize_going("稍") == "稍重"
    assert scenario.normalize_going("不") == "不良"
    assert scenario.normalize_going("良") == "良"
    assert scenario.normalize_going("--") is None  # 想定外は確認できない(良とはみなさない)
    assert scenario.normalize_going(None) is None


def _scenario_artifact(coef_pos=2.0, enabled_for=("a1",)):
    names = scenario.scenario_feature_names(FEATURE_NAMES)
    coef = [0.0] * len(names)
    coef[names.index("pace_x_pos_scn")] = coef_pos
    model = ConditionalLogit(coef=coef, mean=[0.0] * len(names), std=[1.0] * len(names), feature_names=names, l2=0.1)
    return scenario.ScenarioArtifact(
        model=model.__dict__, pace_values={"slow": -1.0, "middle": 0.0, "high": 1.0}, base_pz=0.0,
        enabled_for=list(enabled_for), checks={}, train_period=("a", "b"), fitted_at="test",
    )


def _predict(html=None, **kw):
    race_id = "202605040211"
    url = cli.NETKEIBA_SHUTUBA_URL.format(race_id=race_id)
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    return cli.predict_race(race_id, _FakeFetcher({url: html or _shutuba_html(6)}), TwoStageCache(sqlite3.connect(":memory:")),
                            conn, auto_fetch_odds=False, calibration=None, rules=_rules(), **kw)


def _assert_consistent(p):
    assert sum(p["win"].values()) == pytest.approx(1.0)
    assert sum(p["top2"].values()) == pytest.approx(2.0)
    assert sum(p["top3"].values()) == pytest.approx(3.0)
    for k in p["win"]:
        assert p["win"][k] <= p["top2"][k] + 1e-12 <= p["top3"][k] + 2e-12


def test_going_override_is_marked_manual():
    _, pred = _predict(going="重")
    assert pred.going_info == {"announced": None, "used": "重", "manual": True}
    assert any("手動で「重」" in n for n in pred.notices)
    with pytest.raises(ValueError):
        _predict(going="やや重")


def test_scenarios_without_model_disable_pace_and_keep_main_prediction():
    _, pred = _predict(scenarios=True, scenario_model=None)
    scn = pred.scenarios
    assert not scn["pace_enabled"] and "まだありません" in scn["pace_reason"]
    assert scn["paces"] == ["none"]
    assert set(scn["probs"]) == {f"{g}|none" for g in ("base",) + scenario.GOINGS}
    assert scn["probs"]["base|none"]["win"] == pytest.approx(dict(pred.finish.win))  # 指定なし=通常予想
    for p in scn["probs"].values():
        _assert_consistent(p)
    assert scn["announced_going"] is None  # 未発表は良とみなさない


def test_pace_disabled_when_base_model_not_enabled_or_course_unavailable():
    _, pred = _predict(scenarios=True, scenario_model=_scenario_artifact(enabled_for=("v2",)))
    assert not pred.scenarios["pace_enabled"] and "A1" in pred.scenarios["pace_reason"]
    _, pred = _predict(scenarios=True, scenario_model=_scenario_artifact())  # DB が空 → コースの件数不足
    assert not pred.scenarios["pace_enabled"] and "対象外" in pred.scenarios["pace_reason"]


def test_pace_scenarios_differential_and_consistent(monkeypatch):
    monkeypatch.setattr(scenario, "course_pace_available", lambda history, race: True)
    _, pred = _predict(scenarios=True, scenario_model=_scenario_artifact())
    scn = pred.scenarios
    assert scn["pace_enabled"] and scn["paces"] == ["none", "slow", "middle", "high"]
    for p in scn["probs"].values():
        _assert_consistent(p)
    # 平均(pz=基準)は指定なしと一致。通常予想の印・確率は切替で変わらない
    assert scn["probs"]["base|middle"]["win"] == pytest.approx(scn["probs"]["base|none"]["win"])
    assert scn["probs"]["base|none"]["win"] == pytest.approx(dict(pred.finish.win))
    assert 0.0 <= scn["honmei_min_top3"] <= pred.finish.top3[scn["honmei"]]


def test_pace_deltas_zero_at_base_and_apply_pace_normalizes():
    model = ConditionalLogit(**_scenario_artifact(coef_pos=1.5).model)
    parts = np.array([[0.0, 0.1, 0.5], [1.0, -0.2, 0.2]])
    assert np.allclose(scenario.pace_deltas(model, parts, 0.3, 0.3), 0.0)
    d = scenario.pace_deltas(model, parts, 1.0, 0.0)
    assert d[1] > d[0]  # 係数>0 なら、ハイペースで後方(位置1.0)の馬が上がる
    p = scenario.apply_pace({"a": 0.5, "b": 0.5}, d)
    assert sum(p.values()) == pytest.approx(1.0) and p["b"] > p["a"]


def test_scenario_model_rejected_by_normal_loader(tmp_path):
    from keiba_ai.model_v2 import load_artifact

    path = tmp_path / "model_scenario.json"
    scenario.save_scenario(_scenario_artifact(), path)
    assert load_artifact(path) is None  # 通常予想の経路では読まない(M5)
    assert scenario.load_scenario(path) is not None
    other = tmp_path / "x.json"
    other.write_text(json.dumps({"kind": "v2"}), encoding="utf-8")
    assert scenario.load_scenario(other) is None


def test_tercile_values():
    cuts, values = scenario.tercile_values([-2, -1, 0, 0.1, 1, 2])
    assert values["slow"] < values["middle"] < values["high"]
    assert cuts[0] < cuts[1]


def test_judge_calibration_uses_groups():
    """合計が常に3になる全体比ではなく、ペース×位置のグループで判定する(N1)。"""
    races = [{"ll_main": 2.0, "ll_scn": 1.9, "br_main": 0.5, "br_scn": 0.45, "direction": 0.01} for _ in range(50)]
    horses = [(b, g, 0.3, 1 if i % 10 < 3 else 0) for b in scenario.PACES for g in ("front", "mid", "back") for i in range(60)]
    res = scenario.judge(races, horses)
    assert res["passed"]["1_accuracy"] and res["passed"]["2_direction"] and res["passed"]["3_calibration"]
    bad = [(b, g, 0.6 if g == "front" else 0.15, 1 if i % 10 < 3 else 0)
           for b in scenario.PACES for g in ("front", "mid", "back") for i in range(60)]
    assert not scenario.judge(races, bad)["passed"]["3_calibration"]


def _pace_db(swap_same_day=False):
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    d0 = date(2024, 1, 1)
    horses = ["h1", "h2", "h3", "h4"]

    def race(rid, d, speed):
        storage.insert_race(conn, {"race_id": rid, "date": d, "track_code": "05", "surface": "芝", "distance_m": 1600,
                                   "conditions": "サラ系３歳以上 1勝クラス"})
        for num, h in enumerate(horses, start=1):
            storage.insert_entry(conn, {"race_id": rid, "horse_id": h, "horse_number": num, "finish_position": num,
                                        "passing_order": f"{num}-{num}", "time": 96 + num * 0.2 + speed,
                                        "final_3f": 35 + num * 0.1 - speed, "win_odds": 3.0 + num, "jockey_name": f"j{num}"})

    for i, day in enumerate(range(0, 280, 7)):
        race(f"R{day:03d}", (d0 + timedelta(days=day)).isoformat(), ((i * 7) % 5 - 2) * 0.3)
    same = (d0 + timedelta(days=287)).isoformat()
    race("S1", same, 1.5 if swap_same_day else 0.0)
    race("S2", same, 0.4)
    return conn


def test_training_pz_matches_stored_pace_and_has_no_same_day_leak():
    from keiba_ai.model_v2 import build_dataset, build_history

    conn = _pace_db()
    rows = {r.race_id: r for r in build_dataset(conn, lambda f: 0.0, with_pace_parts=True)}
    assert rows["S2"].actual_pz is not None
    hist = build_history(conn, "2099-01-01")
    assert hist.runs["h1"][-1].pace_z == pytest.approx(rows["S2"].actual_pz)  # 学習時 pz == 保存される pace_z
    assert rows["S2"].pace_parts.shape == (4, 3)
    other = {r.race_id: r for r in build_dataset(_pace_db(swap_same_day=True), lambda f: 0.0, with_pace_parts=True)}
    assert other["S2"].actual_pz == pytest.approx(rows["S2"].actual_pz)  # 同日の別レースを変えても不変


def test_format_scenarios_text():
    _, pred = _predict(scenarios=True, scenario_model=None)
    names = pred.horse_names
    text = "\n".join(cli.format_scenarios(pred.scenarios, names, "high"))
    assert "計算できません" in text and "印・買い目・見送りは変わりません" in text
    assert "全シナリオでの3着内率の最小値" in text


def test_pace_label_is_unknown_in_text_and_replay():
    result, pred = _predict(scenarios=True, scenario_model=None)
    text = "\n".join(cli.format_prediction(result, pred, "general"))
    assert "想定ペース: 確認できない" in text
    from keiba_ai.replay import build_prediction_replay_data, render_html

    data = build_prediction_replay_data(result, pred)
    assert data["scenarios"]["probs"]["base|none"]
    assert any("想定ペース: 確認できない" in n for n in data["notes"])
    html = render_html(data)
    assert len(html) < 200_000
