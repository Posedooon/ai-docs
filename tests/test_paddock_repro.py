import json
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from paddock import repro  # noqa: E402


def test_icc1_known_values():
    assert repro.icc1(np.array([[1.0, 1.0], [2.0, 2.0], [3.0, 3.0]])) == pytest.approx(1.0)
    rng = np.random.default_rng(0)
    assert abs(repro.icc1(rng.normal(size=(4000, 2)))) < 0.05


def test_build_targets_first_two_runs_only(tmp_path):
    db = tmp_path / "k.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE races (race_id TEXT, date TEXT, track_code TEXT)")
    c.execute("CREATE TABLE entries (race_id TEXT, horse_id TEXT, horse_number INTEGER, horse_name TEXT,"
              " finish_position INTEGER)")
    c.executemany("INSERT INTO races VALUES (?, ?, ?)", [("202505040101", "2025-10-04", "05"),
                                                        ("202508040203", "2025-10-12", "08"),
                                                        ("202505040512", "2025-11-01", "05"),
                                                        ("202505040612", "2025-12-06", "05")])
    c.executemany("INSERT INTO entries VALUES (?, ?, ?, ?, 1)", [
        ("202505040101", "A", 3, "エー"), ("202508040203", "A", 7, "エー"), ("202505040512", "A", 1, "エー"),
        ("202505040101", "B", 4, "ビー"),
        ("202508040203", "C", 2, "シー"), ("202505040612", "C", 5, "シー")])  # C の 2 走目は期間の外
    c.commit()
    c.close()
    t = repro.build_targets(db, ["2025-10-04", "2025-11-30"])
    assert t["horses"] == 1
    assert [(x["pid"], x["nn"], x["run"]) for x in t["clips"]] == [("202510040501", "03", 1),
                                                                   ("202510120803", "07", 2)]


def synthetic(n_horses=300, seed=1):
    """2 走は同じ場の別の日。カメラのずれは場ごと(日をまたいで残る、レビューの指摘 2 の形)。"""
    rng = np.random.default_rng(seed)
    days = {"05": ["2025100405", "2025101105", "2025101805"], "08": ["2025100408", "2025101108"],
            "03": ["2025102503", "2025110103"]}
    offset = {"05": 2.0, "08": 0.0, "03": -2.0}
    targets, feats = [], {}
    for h in range(n_horses):
        trait = rng.normal()
        v = list(days)[h % 3]
        d1, d2 = rng.choice(days[v], 2, replace=False)
        for run, d in ((1, d1), (2, d2)):
            clip = f"{d}{h % 12 + 1:02d}"
            nn = f"{h:03d}"
            cid = f"{clip}_{nn}"
            targets.append({"pid": clip, "nn": nn, "horse_id": f"H{h}", "run": run})
            stable = trait + offset[v] + rng.normal(0, 0.4)
            state = rng.normal() + offset[v]
            noise = rng.normal()
            feats[cid] = {
                "cadence": stable, "cadence_h1": stable + rng.normal(0, 0.1), "cadence_h2": stable + rng.normal(0, 0.1),
                "hind_spread": state, "hind_spread_h1": state + rng.normal(0, 0.1),
                "hind_spread_h2": state + rng.normal(0, 0.1),
                "head_bob": noise, "head_bob_h1": rng.normal(), "head_bob_h2": rng.normal(),
            }
    return targets, feats


def test_analyze_sorts_trait_state_and_noise():
    targets, feats = synthetic()
    spec = {"features": ["cadence", "hind_spread", "head_bob"], "bootstrap": 200, "seed": 1,
            "A_halves": {"point": 0.5, "lower": 0.4}, "B_pairs": {"point": 0.3, "lower": 0.2}, "min_complete": 0.8}
    res = repro.analyze(targets, feats, spec)
    assert res["complete_rate"] == 1.0
    f = res["features"]
    assert f["cadence"]["class"] == "馬の性質"
    assert f["hind_spread"]["class"] == "その日の状態の候補"
    assert f["head_bob"]["class"] == "使わない(測りの誤差)"
    # 場×日のずれは、平均を引く前の対照には出て、引いた後の対照には出ない
    assert f["hind_spread"]["control_raw"]["icc"] > 0.2
    assert f["hind_spread"]["control_centered"]["ci"][0] <= 0 <= f["hind_spread"]["control_centered"]["ci"][1]


def test_run_refuses_without_ledger_start_row(tmp_path, monkeypatch):
    spec, targets, ledger = tmp_path / "spec.json", tmp_path / "t.json", tmp_path / "ledger.md"
    spec.write_text("{}", encoding="utf-8")
    targets.write_text(json.dumps({"clips": []}), encoding="utf-8")
    ledger.write_text("| 2026-11-04 | 記述(A2) | 別の行 |\n", encoding="utf-8")
    monkeypatch.setattr(repro, "SPEC", spec)
    monkeypatch.setattr(repro, "TARGETS", targets)
    monkeypatch.setattr(repro, "LEDGER", ledger)
    monkeypatch.setattr(repro, "OUT", tmp_path / "out.json")
    with pytest.raises(SystemExit, match="開始の行"):
        repro.cmd_run(None)
    ledger.write_text(f"| {repro.START_MARK} | {repro.sha256(spec)} | {repro.sha256(targets)} |\n", encoding="utf-8")
    (tmp_path / "out.json").write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit, match="1 回だけ"):
        repro.cmd_run(None)
