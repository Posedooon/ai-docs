"""scripts/h003_forward.py・h009b_forward.py の部品と守りのテスト(合成のデータだけ)。"""
import sqlite3
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import h003_forward as h3  # noqa: E402
import h009b_forward as h9b  # noqa: E402


def test_h003_verdict_axes_and_min_count():
    t = {"n": 300, "theta_prime": 0.03, "ci90_prime": [0.012, 0.05]}
    assert h3.verdict(t, 274.5) == "軸1 0 より良いと区別できる・軸2 M 以上を確認・採用の基準を満たす"
    t2 = {"n": 300, "theta_prime": 0.012, "ci90_prime": [0.002, 0.03]}
    assert "M との関係は区別できない" in h3.verdict(t2, 274.5) and "満たす" in h3.verdict(t2, 274.5)
    t3 = {"n": 300, "theta_prime": 0.005, "ci90_prime": [-0.02, 0.03]}
    assert h3.verdict(t3, 274.5).startswith("軸1 0 と区別できない") and "満たさない" in h3.verdict(t3, 274.5)
    assert h3.verdict({"n": 100, "theta_prime": 0.1, "ci90_prime": [0.05, 0.2]}, 274.5).startswith("判定しない")


def test_h003_nar_missing_and_drop(tmp_path):
    p = tmp_path / "nar.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE races (race_id TEXT, date TEXT)")
    c.executemany("INSERT INTO races VALUES (?,?)", [("a", "2026-11-01"), ("b", "2026-11-03")])
    c.commit()
    c.close()
    assert h3.nar_missing_days(p, "2026-11-01", "2026-11-03") == ["2026-11-02"]
    rows = [SimpleNamespace(race_id="r1", horse_id="h1", date="2026-11-05"), SimpleNamespace(race_id="r2", horse_id="h2", date="2026-11-05")]
    prev = {("r1", "h1"): "2026-10-30", ("r2", "h2"): "2026-11-03"}
    kept = h3.drop_rows_spanning_missing(rows, prev, ["2026-11-02"])
    assert [r.horse_id for r in kept] == ["h2"]   # 前走 10/30 < 欠け 11/02 < 今回 11/05 の行は除く


def test_h003_forward_guards(tmp_path, monkeypatch):
    monkeypatch.setattr(h3, "OUT_DIR", tmp_path)
    monkeypatch.setattr(h3, "PERIOD_FILE", tmp_path / "forward_period.json")
    with pytest.raises(RuntimeError, match="固定されていない"):
        h3.run_forward()
    h3.set_period("2026-12-05")
    with pytest.raises(RuntimeError, match="確定日"):
        h3.run_forward(today=date(2027, 6, 20))
    (tmp_path / "forward.json").write_text("{}")
    with pytest.raises(RuntimeError, match="1回だけ"):
        h3.run_forward(today=date(2027, 7, 1))


def test_h009b_frozen_p0():
    s = h9b.FrozenEscapeState()
    s.update_day([("h1", "2024-12-30", 0.0, True, None, 0.2), ("h2", "2024-12-30", 0.5, False, None, 0.2)])
    assert s.p0() == pytest.approx(0.5)
    s.frozen = h9b.h9.EscapeState.p0(s)
    s.update_day([("h3", "2025-01-05", 0.5, False, None, 0.2), ("h4", "2025-01-05", 0.5, False, None, 0.2)])
    s.today = "2024-12-31"
    assert s.p0() == pytest.approx(0.25)   # 凍結の日まではそのまま累積
    s.today = "2025-01-06"
    assert s.p0() == pytest.approx(0.5)    # 凍結の後の日は凍結した値


def test_h009b_model_hash_stable():
    m = {"coef": np.array([0.1, -0.2]), "mean": np.array([1.0, 2.0]), "std": np.array([1.0, 3.0])}
    assert h9b.model_hash(m) == h9b.model_hash({k: v.copy() for k, v in m.items()})
    assert h9b.model_hash(m) != h9b.model_hash({**m, "coef": np.array([0.1, -0.21])})


def test_h009b_forward_guards(tmp_path, monkeypatch):
    monkeypatch.setattr(h9b, "OUT_DIR", tmp_path)
    monkeypatch.setattr(h9b, "PERIOD_FILE", tmp_path / "forward_period.json")
    with pytest.raises(RuntimeError, match="固定されていない"):
        h9b.run_forward()
    h3.set_period("2026-12-05", tmp_path / "forward_period.json")
    with pytest.raises(RuntimeError, match="確定日"):
        h9b.run_forward(today=date(2027, 6, 10))
    (tmp_path / "forward_started.json").write_text("{}")
    with pytest.raises(RuntimeError, match="1回だけ"):
        h9b.run_forward(today=date(2027, 7, 1))
    (tmp_path / "fixed_models.json").write_text("{}")
    with pytest.raises(RuntimeError, match="1回だけ"):
        h9b.run_fix()


def test_end_of_and_set_period(tmp_path):
    assert h3.end_of("2026-12-05") == "2027-06-04"
    assert h3.end_of("2026-08-31") == "2027-02-27"   # 2/31 は無いので月末 2/28 の前日
    assert h3.end_of("2027-01-01") == "2027-06-30"
    f = tmp_path / "p.json"
    assert h3.set_period("2026-12-05", f) == {"start": "2026-12-05", "end": "2027-06-04"}
    with pytest.raises(RuntimeError, match="1回だけ"):
        h3.set_period("2026-12-12", f)
    f.write_text('{"start": "2026-12-05", "end": "2027-07-01"}')
    with pytest.raises(RuntimeError, match="規則"):
        h3.forward_period(f)


def test_h003_theta_zero_rows():
    rows = [SimpleNamespace(flags={"H8": None}), SimpleNamespace(flags={"H8": False})]
    t = h3.theta(rows, np.linspace(0.1, 0.9, 9))
    assert t["n"] == 0 and h3.verdict(t, 274.5).startswith("判定しない")


def test_h003_missing_day_boundary():
    rows = [SimpleNamespace(race_id=f"r{i}", horse_id="h", date=d) for i, d in enumerate(["2026-11-02", "2026-11-03", "2026-11-05"])]
    prev = {("r0", "h"): "2026-10-01", ("r1", "h"): "2026-11-02", ("r2", "h"): "2026-11-01"}
    kept = h3.drop_rows_spanning_missing(rows, prev, ["2026-11-02"])
    # 今回の日 = 欠けた日(r0)と前走の日 = 欠けた日(r1)は残す(厳密な不等号)。前走 11/01 < 11/02 < 11/05(r2)は除く
    assert [r.race_id for r in kept] == ["r0", "r1"]


def test_h009b_saved_model_predicts_same(tmp_path):
    import json
    rng = np.random.default_rng(0)
    m = {"coef": rng.normal(size=4), "mean": rng.normal(size=4), "std": np.abs(rng.normal(size=4)) + 0.5}
    saved = json.loads(json.dumps({k: np.asarray(v).tolist() for k, v in m.items()}))
    back = {k: np.array(v) for k, v in saved.items()}
    Xs = [rng.normal(size=(8, 4)), rng.normal(size=(12, 4))]
    for a, b in zip(h9b.h9.top3_probs(m, Xs), h9b.h9.top3_probs(back, Xs)):
        assert np.allclose(a, b, atol=1e-12)
    assert h9b.model_hash(m) == h9b.model_hash(back)