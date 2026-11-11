"""phase268 予想3 の counts → run の道を、作り物のレースで最後まで通す(本物の DB・結果は使わない)。
1 回だけの run が途中で落ちて「半分だけ見た」ことにならないための確かめ。"""
from __future__ import annotations

import json
from datetime import date, timedelta

import numpy as np
import pytest

import yosou3
import yosou3_features as yf
import yosou3_model as ym


def _races(seed: int = 0) -> list:
    rng = np.random.default_rng(seed)
    out = []
    days = []
    for start, n_days in (("2022-01-08", 60), ("2024-07-06", 24), ("2025-01-05", 30)):
        d0 = date.fromisoformat(start)
        days += [(d0 + timedelta(days=7 * k)).isoformat() for k in range(n_days // 2)]
    for i, D in enumerate(days):
        for r in range(3):
            rid = f"{D.replace('-', '')}{r:02d}"
            n = 12
            post = yf.iso_post(D, f"1{r}:00")
            x = yf.LRace(rid, D, post, 1600 + 200 * r, r % 2, "3歳以上1勝クラス" if r else "3歳 未勝利 馬齢")
            strength = rng.normal(size=n)
            t1 = rng.normal(size=n)
            odds = np.round(np.exp(1.2 - 0.8 * strength + rng.normal(scale=0.3, size=n)) + 1.1, 1)
            score = 0.8 * strength - 0.7 * t1 + rng.gumbel(size=n)
            order = np.argsort(-score)
            fin = np.empty(n, dtype=int)
            fin[order] = np.arange(1, n + 1)
            for k in range(n):
                num = k + 1
                x.entries[num] = {"hid": f"H{i}{r}{k}", "sex_age": "牡4", "w": 55.0 + (k % 3), "started": k != 11, "valid": True,
                                  "fin": int(fin[k])}
                st = yf.static_features(D, x.conditions, x.dist, x.entries[num], [], None, None, None, None)
                st["T1"] = float(t1[k]) if k % 5 else float("nan")
                x.static[num] = st
                x.place_pay = {int(np.flatnonzero(fin == j)[0]) + 1: 150 + 50 * j for j in (1, 2, 3)}
            alive = {k + 1: float(odds[k]) for k in range(n)}
            for t in (60, 90, 120):
                jit = {k: max(1.1, v * (1 + 0.02 * (t - 60) / 60)) for k, v in alive.items()}
                x.snaps[t] = (jit, (post - timedelta(minutes=t + 1)).isoformat(), "ok")
            out.append(x)
    return out


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    races = _races()
    monkeypatch.setattr(yf, "load_learning", lambda results=False, log=print, **kw: {
        "races": races, "why": {}, "db": {"db": "fake"}, "sale_meta": None, "level_config_sha": None, "n_rows": 0})
    monkeypatch.setattr(yosou3, "LOGS", tmp_path)
    monkeypatch.setattr(yosou3, "COUNTS", tmp_path / "counts.json")
    monkeypatch.setattr(yosou3, "OUT", tmp_path / "run.json")
    monkeypatch.setattr(yosou3, "CANDIDATE", tmp_path / "model_candidate.json")
    ledger = tmp_path / "ledger.md"
    monkeypatch.setattr(yosou3, "LEDGER", ledger)
    monkeypatch.setattr(ym, "ROUNDS", 6)
    monkeypatch.setattr(ym, "GRID", ym.GRID[:2])   # 道を通すだけなので格子は 2 つ(本番は 6)
    monkeypatch.setattr(yosou3.subprocess, "run", lambda *a, **k: type("R", (), {"stdout": ""})())
    return tmp_path, ledger


def test_counts_then_run_end_to_end(sandbox):
    tmp, ledger = sandbox
    yosou3.cmd_counts()
    c = json.loads((tmp / "counts.json").read_text(encoding="utf-8"))
    assert set(c["parts"]) == {"fit", "val", "select"} and c["parts"]["select"]["horses_main"] > 0
    s = json.dumps(c, ensure_ascii=False)
    assert not any(k in s for k in ('"actual', '"place_roi', '"top3', '"ll"'))  # 答え・払戻・成績は counts に無い
    with pytest.raises(SystemExit):   # 台帳に開始の行が無ければ止まる
        yosou3.cmd_run()
    ledger.write_text(f"| x | {yosou3.LEDGER_MARK} |\n", encoding="utf-8")
    yosou3.cmd_run()
    out = json.loads((tmp / "run.json").read_text(encoding="utf-8"))
    assert out["n_tried"] == len(ym.GRID) + 2 and {r["name"] for r in out["results_select"]} >= {"market", "context", "grid1"}
    assert set(out["gates"]) >= {"gate0"}
    if out["gates"]["gate0"]:
        assert set(out["gates"]) == {"gate0", "gate1", "gate2", "gate3", "gate4"}
        assert set(out["gate4_tables"]) == {"90", "120"} and "labels" in out["select_tables"]
    with pytest.raises(SystemExit):   # 2 回目は止まる
        yosou3.cmd_run()


def test_run_stops_when_code_changed(sandbox, monkeypatch):
    tmp, ledger = sandbox
    yosou3.cmd_counts()
    ledger.write_text(f"| x | {yosou3.LEDGER_MARK} |\n", encoding="utf-8")
    monkeypatch.setattr(yosou3, "deps_sha", lambda: {"changed": "x"})
    with pytest.raises(SystemExit):
        yosou3.cmd_run()
    assert not (tmp / "run.json").exists()


def test_write_candidate(sandbox):
    tmp, _ = sandbox
    rng = np.random.default_rng(5)
    X = rng.normal(size=(300, len(yf.FEATURES)))
    X[::7, 3] = np.nan
    y = (rng.random(300) < 0.25).astype(float)
    trees, _ = ym.fit_trees(X, y, np.zeros(300), {"max_leaf_nodes": 7, "min_samples_leaf": 20}, 3)
    yosou3.write_candidate(trees, np.array([-3.0, -2.5, -2.0, -1.5, -1.0]), {"coef": [0.0] * 6, "intercept": 0.0},
                           {"name": "grid1"}, {"X": X})
    art = json.loads((tmp / "model_candidate.json").read_text(encoding="utf-8"))
    assert len(art["trees"]) == 3 and art["check_max_abs_diff_select"] <= 1e-9 and art["features"] == list(yf.FEATURES)
