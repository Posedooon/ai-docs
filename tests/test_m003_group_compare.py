"""scripts/m003_group_compare.py(M003・H025)のテスト。合成のデータだけを使う(本物の DB は読まない)。"""
import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import m003_group_compare as mg  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402


def test_groups_cover_41_features_once():
    mg.check_groups()
    assert sum(len(v) for v in mg.GROUPS.values()) == 41


def test_versions_30_and_specs():
    v = mg.versions()
    assert len(v) == 30
    assert v["mkt"] == (True, ())
    assert v["full"][0] is False and len(v["full"][1]) == 41
    assert len(v["mkt_drop_G9"][1]) == 39 and v["mkt_drop_G9"][0]
    assert v["mkt_add_G4"] == (True, mg.GROUPS["G4"])
    assert not set(v["drop_G1"][1]) & set(mg.GROUPS["G1"])


def test_rcs_linear_outside_and_continuous():
    knots = np.array([-4.0, -3.0, -2.0, -1.5, -1.0])
    x = np.linspace(-0.9, 0.5, 30)  # 最後の節より右
    b = mg.rcs_basis(x, knots)
    assert b.shape == (30, 4)
    assert np.allclose(np.diff(b, n=2, axis=0), 0, atol=1e-9)  # 両端の外は線形
    left = mg.rcs_basis(np.linspace(-6, -4.1, 20), knots)
    assert np.allclose(left[:, 1:], 0)
    e = 1e-7
    assert np.allclose(mg.rcs_basis(np.array([-2.0 - e]), knots), mg.rcs_basis(np.array([-2.0 + e]), knots), atol=1e-6)


def test_market_cols_shape_and_interactions():
    logq = np.log(np.array([0.5, 0.3, 0.2]))
    c = mg.market_cols(logq, 3, 1, np.quantile(logq, mg.KNOT_Q))
    assert c.shape == (3, 6)
    assert np.allclose(c[:, 4], logq * 3) and np.allclose(c[:, 5], logq)
    assert np.allclose(mg.market_cols(logq, 3, 0, np.quantile(logq, mg.KNOT_Q))[:, 5], 0)


def test_m_threshold_manual():
    p = np.array([0.01, 0.1, 0.2, 0.9])
    out = mg.m_threshold(p)
    sel = np.array([0.1, 0.2])
    up = np.mean(mg.kl_bern(sel + 0.01, sel))
    down = np.mean(mg.kl_bern(sel - 0.01, sel))
    assert out["n_in_range"] == 2 and out["M"] == pytest.approx(0.1 * up + 0.1 * down)
    assert mg.kl_bern(np.array([0.2]), np.array([0.2]))[0] == pytest.approx(0.0)
    assert 0 < out["M"] < 1e-3


def test_boot_ratio_basic():
    rng = np.random.default_rng(1)
    num = rng.normal(0.5, 1.0, 2000)
    blocks = np.repeat(np.arange(200), 10)
    out = mg.boot_ratio(num, np.ones(2000), blocks, 200, n_boot=2000)
    assert out["est"] == pytest.approx(num.mean())
    assert out["ci_bonf"][0] < out["ci95"][0] < out["est"] < out["ci95"][1] < out["ci_bonf"][1]
    assert out["p_two"] < 0.01


def test_holm_and_axes():
    h = mg.holm({"a": 0.01, "b": 0.04, "c": 0.03})
    assert h == {"a": 0.03, "c": 0.06, "b": 0.06}
    assert mg.axes([0.0, 1.0], 0.5) == {"axis1": "0 と区別できない", "axis2": "M との関係は区別できない"}
    assert mg.axes([0.6, 1.0], 0.5)["axis2"] == "M 以上を確認"
    assert mg.axes([0.1, 0.5], 0.5)["axis2"] == "M との関係は区別できない"  # 端がちょうど M
    assert mg.axes([0.1, 0.4], 0.5) == {"axis1": "0 より良いと区別できる", "axis2": "M 以上を排除"}
    assert mg.axes([-0.3, -0.1], 0.5)["axis1"] == "0 より悪いと区別できる"


def test_movement():
    base = np.full(100, 0.2)
    with_g = base.copy()
    with_g[:10] += 0.05
    with_g[-10:] -= 0.05
    y = np.zeros(100)
    y[:5] = 1  # 上げた側の実際 0.5 → 超過 +0.3
    out = mg.movement(with_g, base, y)
    assert out["up"]["ok"] and out["down"]["ok"] and out["ok_both"]  # 下げた側: 実際 0 → 超過 −0.2
    y2 = np.zeros(100)
    assert not mg.movement(with_g, base, y2)["up"]["ok"]


def _synthetic_races(n_races=240, seed=0):
    rng = np.random.default_rng(seed)
    years = ["2021", "2022", "2023", "2024"]
    races = []
    for i in range(n_races):
        n = int(rng.integers(6, 12))
        X = rng.normal(size=(n, 41))
        ability = X[:, 0] + rng.normal(size=n)
        order = np.argsort(-ability)
        finish = np.empty(n, int)
        finish[order] = np.arange(1, n + 1)
        keys = [f"h{i}_{j}" for j in range(n)]
        odds = np.exp(-ability + rng.normal(scale=0.5, size=n)) * 5 + 1.2
        row = m2.RaceRow(race_id=f"r{i}", date=f"{years[i % 4]}-0{1 + i % 9}-1{i % 9}", keys=keys, X=X,
                         finish=dict(zip(keys, finish.tolist())), horse_numbers={k: j + 1 for j, k in enumerate(keys)},
                         win_odds=dict(zip(keys, odds.tolist())), conditions=None, race_name=None, no_history_share=0.0,
                         a1_scores=[0.0] * n)
        inv = 1 / odds
        races.append({"row": row, "year": years[i % 4], "date": row.date, "odds": odds, "logq": np.log(inv / inv.sum()),
                      "n": n, "dirt": i % 2, "surface": "芝", "distance": 1600, "going": "良",
                      "y": (finish <= 3).astype(float), "y_win": (finish == 1).astype(float)})
    return races


def test_fit_version_probabilities_are_valid():
    races = _synthetic_races()
    train = [r for r in races if r["year"] != "2021"]
    ev = [r for r in races if r["year"] == "2021"]
    for spec in (mg.versions()["mkt"], mg.versions()["mkt_add_G2"]):
        res = mg.fit_version(train, ev, spec)
        assert res["hold_year"] == "2024" and res["inner_years"] == ["2022", "2023"]
        for p3, pw in zip(res["p3"], res["pw"]):
            assert pw.sum() == pytest.approx(1.0, abs=1e-6) and p3.sum() == pytest.approx(3.0, abs=1e-4)
            assert ((p3 >= pw - 1e-9) & (p3 <= 1 + 1e-9)).all()
        assert 0.2 <= res["calib"]["tau"] <= 3.0


def test_summarize_shapes():
    races = _synthetic_races(n_races=80)
    rng = np.random.default_rng(3)
    preds = {}
    for v in mg.versions():
        preds[v] = {"p3": [np.clip(3 / r["n"] + rng.normal(0, 0.01, r["n"]), 0.01, 0.99) for r in races],
                    "pw": [np.full(r["n"], 1 / r["n"]) for r in races]}
    out = mg.summarize(races, preds, 6e-5)
    assert set(out["primary_drop_one"]) == set(mg.GROUPS)
    assert {"axis1", "axis2", "holm_p_ref", "movement", "ci_bonf"} <= set(out["primary_drop_one"]["G1"])
    assert len(out["rank_by_primary"]) == 9
    assert set(mg.by_condition(races, preds)["芝"]) >= set(mg.GROUPS)
    assert set(mg.calib_bands(races, preds)) == {"mkt", "mkt_full", "full"}


def test_folds():
    f = mg.folds()
    assert [x[2] for x in f] == ["2021", "2022", "2023", "2024", "2023"]
    assert f[0][1] == ["2022", "2023", "2024"] and f[4][1] == ["2021", "2022"]


def test_freeze_mismatches(tmp_path, monkeypatch):
    (tmp_path / "config").mkdir()
    (tmp_path / "src" / "keiba_ai").mkdir(parents=True)
    (tmp_path / "config" / "a.json").write_text("x")
    (tmp_path / "src" / "keiba_ai" / "m.py").write_text("y")
    rec = {"main": {"config_sha256": {"a.json": mg._sha(tmp_path / "config" / "a.json")},
                    "code_sha256": {"m.py": mg._sha(tmp_path / "src" / "keiba_ai" / "m.py")}},
           "display": {"config_sha256": {}, "scripts_sha256": {"t.py": "00"}}}
    (tmp_path / "f.json").write_text(json.dumps(rec))
    monkeypatch.setattr(mg, "ROOT", tmp_path)
    monkeypatch.setattr(mg, "FREEZE", tmp_path / "f.json")
    assert mg.freeze_mismatches() == ["scripts/t.py"]
    (tmp_path / "config" / "a.json").write_text("changed")
    assert "config/a.json" in mg.freeze_mismatches()


def test_counts_then_run_end_to_end(tmp_path, monkeypatch):
    """合成のデータで --counts → --run を通す(JSON への変換・キーの名前・守りの照合)。"""
    races = _synthetic_races(n_races=160, seed=5)
    info = {"window": {"race_id_sha256": "abc"}, "excluded_no_full_odds": {}, "rows_all": len(races)}
    monkeypatch.setattr(mg, "OUT_DIR", tmp_path)
    monkeypatch.setattr(mg, "load_races", lambda: (races, info))
    monkeypatch.setattr(mg, "git_dirty", lambda: False)
    monkeypatch.setattr(mg, "freeze_mismatches", lambda: [])
    monkeypatch.setattr(mg, "N_BOOT", 200)
    monkeypatch.setattr(mg, "MIN_FOLD_RACES", 10)
    c = mg.run_counts()
    assert c["M"]["M"] > 0 and c["versions"] == 30 and "timing_run_estimate_min" in c
    out = mg.run_main()
    saved = json.loads((tmp_path / "run.json").read_text(encoding="utf-8"))
    assert saved["primary_folds_used"] == ["eval_2021", "eval_2022", "eval_2023"]
    assert set(saved["per_fold"]) == {"eval_2021", "eval_2022", "eval_2023", "eval_2024", "sens_2021_22_to_2023"}
    assert set(saved["sensitivity_2021_22_to_2023"]) == set(mg.GROUPS)
    assert saved["primary_pooled"]["n_races"] == sum(1 for r in races if r["year"] in mg.PRIMARY)
    assert out["M"] == c["M"]["M"]
    with pytest.raises(RuntimeError, match="1回だけ"):
        mg.run_main()


def test_run_refuses_changed_code(tmp_path, monkeypatch):
    monkeypatch.setattr(mg, "OUT_DIR", tmp_path)
    monkeypatch.setattr(mg, "git_dirty", lambda: False)
    monkeypatch.setattr(mg, "freeze_mismatches", lambda: [])
    (tmp_path / "counts.json").write_text(json.dumps({"code_sha256": {"x": "y"}, "M": {"M": 1e-4}}))
    with pytest.raises(RuntimeError, match="counts.json の時点と違う"):
        mg.run_main()
    assert not (tmp_path / "run_started.json").exists()


def test_m_threshold_refuses_small_share():
    with pytest.raises(RuntimeError):
        mg.m_threshold(np.array([0.01] * 9 + [0.2]))


def test_run_guards(tmp_path, monkeypatch):
    monkeypatch.setattr(mg, "OUT_DIR", tmp_path)
    with pytest.raises(RuntimeError, match="counts.json がありません"):
        mg.run_main()
    (tmp_path / "counts.json").write_text("{}")
    (tmp_path / "run_started.json").write_text("{}")
    with pytest.raises(RuntimeError, match="1回だけ"):
        mg.run_main()
    with pytest.raises(RuntimeError, match="1回だけ"):
        mg.run_counts()
