"""phase140 地方の3着内を直接学ぶモデル(影)のテスト。"""
import json
import re
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from keiba_ai import nar_top3 as nt  # noqa: E402
from keiba_ai.model_v2 import RaceRow  # noqa: E402
from keiba_ai.nar_model import FEATURES  # noqa: E402

import train_nar_top3 as tt  # noqa: E402


def _X(n, seed=0):
    return np.random.default_rng(seed).normal(size=(n, len(FEATURES)))


def _row(date, n=8, seed=0, finish=None):
    keys = [f"h{i}" for i in range(n)]
    finish = finish or list(range(1, n + 1))
    return RaceRow(race_id=f"r{date}{seed}", date=date, keys=keys, X=_X(n, seed), finish=dict(zip(keys, finish)),
                   horse_numbers={k: i + 1 for i, k in enumerate(keys)}, win_odds={k: 2.0 + i for i, k in enumerate(keys)},
                   conditions=None, race_name=None, no_history_share=0.0, a1_scores=[])


def test_rank_norm_order_and_ties():
    r = nt.rank_norm(np.array([3.0, 1.0, 2.0, 2.0]))
    assert r[0] == 0.0 and r[1] == 1.0
    assert r[2] == r[3] == pytest.approx(0.5)


def test_race_features_shape_and_gap():
    s = np.array([2.0, 1.0, 0.5, 0.0, -1.0])
    F = nt.race_features(s, _X(5))
    assert F.shape == (5, len(nt.NAMES))
    assert F[:, nt.NAMES.index("s_gap3")] == pytest.approx(s - 0.5)
    assert F[:, nt.NAMES.index("log_n")] == pytest.approx(np.full(5, np.log(5)))


def test_three_or_fewer_runners_excluded():
    with pytest.raises(ValueError):
        nt.race_features(np.zeros(3), _X(3))
    with pytest.raises(ValueError):
        nt.normalize(np.zeros(3), np.full(3, 1 / 3))


@pytest.mark.parametrize("n", [4, 8, 14])
def test_normalize_sums_to_three_with_bounds(n):
    rng = np.random.default_rng(n)
    z = rng.normal(scale=3, size=n)
    w = rng.dirichlet(np.ones(n))
    p = nt.normalize(z, w)
    assert p.sum() == pytest.approx(3.0, abs=1e-6)
    assert np.all(p >= w - 1e-12) and np.all(p <= nt.CAP + 1e-12)


def test_normalize_with_strong_favorite_floor():
    w = np.array([0.9, 0.04, 0.03, 0.02, 0.01])
    z = np.array([-5.0, 0.0, 0.0, 0.0, 0.0])  # 下限が効く馬がいても合計は 3
    p = nt.normalize(z, w)
    assert p[0] >= 0.9 and p.sum() == pytest.approx(3.0, abs=1e-6)


def test_fit_logistic_recovers_direction_and_roundtrip():
    rng = np.random.default_rng(1)
    F = rng.normal(size=(4000, len(nt.NAMES)))
    y = (rng.random(4000) < 1 / (1 + np.exp(-(F[:, 0] * 1.5 - 0.5)))).astype(float)
    m = nt.fit_logistic(F, y, 0.001)
    assert m["converged"] and m["coef"][0] > 1.0
    m2 = json.loads(json.dumps(m))
    assert nt.logits(F[:5], m2) == pytest.approx(nt.logits(F[:5], m))
    with pytest.raises(ValueError):
        nt.logits(F[:5], {**m, "names": list(reversed(m["names"]))})


def test_window_model_uses_only_rows_before_target():
    rows = [_row("2024-03-01", seed=i) for i in range(6)] + [_row("2024-07-05", seed=9)]
    seen = {}

    def fake_fit(tr, *a, **k):
        seen["max"] = max(r.date for r in tr)
        return None

    orig = tt.fit_conditional_logit
    tt.fit_conditional_logit = fake_fit
    try:
        tt.window_model(rows, "2024-07-01")
    finally:
        tt.fit_conditional_logit = orig
    assert seen["max"] < "2024-07-01"


def test_dev_period_within_holdout_limit():
    assert tt.DEV_END <= tt.NAR_LIMIT
    assert all(q[1] <= tt.DEV_END for q in tt.TRAIN_QUARTERS + tuple(tt.DEV_Q.values()))
    assert tt.CONFIRM[0] > tt.DEV_END


def test_passes_rules():
    base = {"delta_ci95": (0.0005, 0.002), "delta": 0.0012, "weakest_new": 0.95, "weakest_cmp": 0.80, "brier_diff_ci95": (-0.001, 0.0001)}
    assert tt.passes(base, "dev")["all"] and tt.passes(base, "confirm")["all"]
    assert not tt.passes({**base, "delta": 0.0008}, "confirm")["main"]  # 点推定 < M
    assert not tt.passes({**base, "weakest_new": 0.70}, "confirm")["weakest"]  # 相手 + 0.05 を越える
    assert not tt.passes({**base, "brier_diff_ci95": (0, 0.001)}, "dev")["brier"]


def test_confirm_guard_needs_flag_dev_and_ledger(tmp_path, monkeypatch):
    monkeypatch.setattr(tt, "CONFIRM_OUT", tmp_path / "confirm.json")
    monkeypatch.setattr(tt, "DEV_OUT", tmp_path / "dev.json")
    monkeypatch.setattr(tt, "LEDGER", tmp_path / "ledger.md")
    monkeypatch.setattr(tt, "v4_check", lambda: [])
    with pytest.raises(SystemExit):
        tt.confirm_guard(False)
    with pytest.raises(SystemExit):
        tt.confirm_guard(True)  # dev.json が無い
    (tmp_path / "dev.json").write_text(json.dumps({"decision": "止める(P-待機)"}), encoding="utf-8")
    with pytest.raises(SystemExit):
        tt.confirm_guard(True)
    (tmp_path / "dev.json").write_text(json.dumps({"decision": "進む", "confirm_l2": 0.01}), encoding="utf-8")
    with pytest.raises(SystemExit):
        tt.confirm_guard(True)  # 台帳に開始の行が無い
    (tmp_path / "ledger.md").write_text(tt.LEDGER_MARK, encoding="utf-8")
    assert tt.confirm_guard(True)["confirm_l2"] == 0.01
    (tmp_path / "confirm.json").write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit):
        tt.confirm_guard(True)  # 出力があれば止まる


def test_dev_runs_once(tmp_path, monkeypatch):
    monkeypatch.setattr(tt, "DEV_OUT", tmp_path / "dev.json")
    (tmp_path / "dev.json").write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit):
        tt.run_dev()


def test_shadow_not_imported_by_live_or_site():
    targets = [ROOT / "scripts" / n for n in ("live_launcher.py", "nar_predict.py", "build_site.py")]
    targets += sorted((ROOT / "scripts").glob("site_*.py"))
    targets += [ROOT / "src" / "keiba_ai" / n for n in ("nar_display.py", "nar_model.py", "nar.py")]
    for p in targets:
        if p.exists():
            assert not re.search(r"\bnar_top3\b(?!_)", p.read_text(encoding="utf-8")), p.name  # nar_top3_display.json は別物


def test_v4_registration_unchanged():
    assert tt.v4_check() == []


def test_comparator_matches_display_formula():
    from keiba_ai import nar_display as nd

    _, calib, iso = tt.load_prod()
    from keiba_ai import nar_model as nm

    w = np.random.default_rng(3).dirichlet(np.ones(10))
    t3 = tt.comp_top3(w, calib, iso)
    raw = nm.finish_probs(w, calib)[1]  # 予想(nar_predict)と同じ入口
    _, expect = nd.apply_top3_display(w, np.minimum(w * 2, 0.999), raw, iso)
    assert t3 == pytest.approx(expect)
