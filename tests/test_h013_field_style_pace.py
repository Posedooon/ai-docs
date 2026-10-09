import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import h009_escape_pressure as hp  # noqa: E402
import h013_field_style_pace as h13  # noqa: E402


def test_composition_counts_front_at_threshold():
    # 0.25 ちょうど(過去1走で毎回先頭の馬)は前に行きたい馬に数える
    c = h13.composition([0.25, 0.1, 0.3, 0.6, 0.9, 0.5], [0.5, 0.2, 0.1, 0.05, 0.05, 0.1])
    assert c["n_front"] == 2
    assert c["share_front"] == pytest.approx(2 / 6)
    assert c["p_max"] == pytest.approx(0.5)
    assert c["p_gap"] == pytest.approx(0.3)
    assert c["EP_race"] == pytest.approx(1.0 - 0.5)
    assert c["sd_front5"] == pytest.approx(np.std([0.1, 0.25, 0.3, 0.5, 0.6]))


def test_composition_ignores_order():
    a, p = [0.2, 0.7, 0.4, 0.1, 0.9], [0.1, 0.3, 0.2, 0.05, 0.4]
    c1 = h13.composition(a, p)
    c2 = h13.composition(a[::-1], p[::-1])
    assert c1 == pytest.approx(c2)


def test_ep_race_matches_h009_without_q():
    p = np.array([0.4, 0.3, 0.1, 0.05, 0.02])
    _m, _ep, ep_race = hp.race_pressure(p, np.zeros(5), use_q=False)
    assert h13.composition([0.5] * 5, p)["EP_race"] == pytest.approx(ep_race)


def test_same_day_result_not_used():
    # 判定の日 d と同じ日の走(他のレースの結果)は逃げる確率に入らない
    st = hp.EscapeState()
    st.update_day([("h1", "2024-05-01", 0.0, True, None, 0.2)])
    before = st.horse("h1", "2024-05-05", ks=(hp.K_SHRINK,))["p"]
    st.update_day([("h1", "2024-05-05", 0.0, True, None, 0.2)])
    after = st.horse("h1", "2024-05-05", ks=(hp.K_SHRINK,))["p"]
    assert before == pytest.approx(after)


def test_going_and_class_bands():
    assert [h13.going_band(t) for t in ("良", "稍重", "重", "不良", None)] == [0, 1, 2, 2, 0]
    assert h13.class_band("３歳未勝利", "") == 0
    assert h13.class_band("３歳以上２勝クラス", "なんとか特別") == 1
    assert h13.class_band("３歳以上オープン", "なんとかステークス") == 2


def test_build_refuses_2026():
    with pytest.raises(RuntimeError):
        h13.build(end="2026-01-31")


def _fake_rows(seed=0, ep_effect=0.0):
    rng = np.random.default_rng(seed)
    rows = []
    for y in ("2021", "2022", "2023", "2024", "2025"):
        for i in range(400):
            d = f"{y}-{1 + i % 12:02d}-{1 + i % 28:02d}"
            comp = {"EP_race": rng.random(), "n_front": float(rng.integers(0, 5)), "share_front": rng.random() * 0.3,
                    "sd_front5": rng.random() * 0.1, "p_max": rng.random(), "p_gap": rng.random() * 0.3}
            pz = rng.normal()
            rows.append({"date": d, "surface": "芝", "distance": 1600, "head": 12, "going": 0, "cls": 1, "two_yo": False,
                         "pressure_z": pz, "comp": comp, "pace_z": 0.3 * pz + ep_effect * comp["EP_race"] + rng.normal()})
    return rows


def _setup(monkeypatch, tmp_path, rows):
    monkeypatch.setattr(h13, "OUT_DIR", tmp_path)
    monkeypatch.setattr(h13, "build", lambda *a, **k: rows)
    (tmp_path / "counts.json").write_text('{"decision": "検定できる(テスト)"}', encoding="utf-8")


def test_judge_skips_q1b_when_q1a_fails(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, _fake_rows(ep_effect=0.0))
    calls = []

    def fake(tr, te, k0, k1, v):
        calls.append((k0, k1))
        return {"mse_diff": {"est": 0.0, "ci95": [-0.01, 0.01]}, "dR2": 0.0}

    monkeypatch.setattr(h13, "_compare", fake)
    res = h13.run_judge()
    assert res["Q1a_pass"] is False
    assert calls and all(k == ("B0", "B0E") for k in calls)
    assert isinstance(res["Q1b"], str)


def test_judge_runs_q1b_when_q1a_passes(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, _fake_rows(ep_effect=2.0))
    res = h13.run_judge()
    assert res["Q1a_pass"] is True
    assert isinstance(res["Q1b"], dict)


def test_judge_only_once(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, _fake_rows())
    (tmp_path / "judge.json").write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit):
        h13.run_judge()


def test_judge_requires_counts_decision(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, _fake_rows())
    (tmp_path / "counts.json").write_text('{"decision": "探索(テスト)"}', encoding="utf-8")
    with pytest.raises(SystemExit):
        h13.run_judge()

@pytest.mark.parametrize("lo,dr2,exp", [(0.001, 0.0099, (True, False)), (0.001, 0.01, (True, True)), (0.0, 0.05, (False, True))])
def test_judge_verdict_boundaries(lo, dr2, exp):
    b_ci, b_eff, v = h13.judge_verdict({"mse_diff": {"ci95": [lo, 1.0]}, "dR2": dr2})
    assert (b_ci, b_eff) == exp
    assert ("採用:" in v) == (b_ci and b_eff)


def test_judge_uses_2025_population_variance(monkeypatch, tmp_path):
    rows = _fake_rows(ep_effect=2.0)
    _setup(monkeypatch, tmp_path, rows)
    res = h13.run_judge()
    y = np.array([r["pace_z"] for r in rows if r["date"].startswith("2025")])
    assert res["var_pace_z_2025"] == pytest.approx(np.var(y))
    assert res["Q1a"]["dR2"] == pytest.approx(res["Q1a"]["mse_diff"]["est"] / np.var(y))


def test_judge_started_marker_blocks_rerun(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, _fake_rows())
    (tmp_path / "judge_started.json").write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit):
        h13.run_judge()