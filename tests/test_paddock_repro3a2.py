import json

import numpy as np
import pytest

from paddock import repro3a2 as R

SPEC = {"features": ["trait", "state", "noise", "lead_ahead"], "candidates": ["trait", "state", "noise", "lead_ahead"],
        "race_center": [], "skip_coats_for": [], "coat_sensitivity": [], "pair_label": {"lead_ahead": "馬と引き手の組の性質"},
        "second_look_ref": {}, "bootstrap": 200, "seed": 1, "A_halves": {"point": 0.5, "lower": 0.4},
        "B_pairs": {"point": 0.3, "lower": 0.2}, "min_complete": 0.8, "min_feature_pairs": 0.8}


def synthetic(n_horses=480, seed=3):
    """1 レースに数頭。2 走は同じ場の別の日。場ごとのずれは日をまたいで残る。"""
    rng = np.random.default_rng(seed)
    days = {"05": ["2025100405", "2025101105"], "08": ["2025100408", "2025101108"], "03": ["2025102503", "2025110103"]}
    offset = {"05": 2.0, "08": 0.0, "03": -2.0}
    targets, gait, base = [], {}, {}
    for h in range(n_horses):
        v = list(days)[h % 3]
        trait, lead = rng.normal(), rng.normal()
        for run, d in ((1, days[v][0]), (2, days[v][1])):
            clip = f"{d}{h % 4 + 1:02d}"
            nn = f"{h:03d}"
            cid = f"{clip}_{nn}"
            targets.append({"pid": clip, "nn": nn, "horse_id": f"H{h}", "run": run})
            base[cid] = {"cadence": 1.0, "head_height": 0.0}
            row = {}
            for name, center in (("trait", trait), ("state", rng.normal()), ("lead_ahead", lead)):
                x = center + offset[v]
                row[name], row[name + "_h1"], row[name + "_h2"] = x, x + rng.normal(0, 0.1), x + rng.normal(0, 0.1)
            row["noise"], row["noise_h1"], row["noise_h2"] = rng.normal(), rng.normal(), rng.normal()
            gait[cid] = row
    return targets, gait, base


def test_evaluate_sorts_trait_state_noise_and_labels_lead_as_pair():
    targets, gait, base = synthetic()
    feats = R.merge(targets, base, gait, {}, {}, SPEC)
    res = R.evaluate(targets, feats, base, {}, SPEC)
    cls = {f: r["class"] for f, r in res["features"].items()}
    assert cls == {"trait": "馬の性質", "state": "その日の状態の候補", "noise": "使わない(測りの誤差)",
                   "lead_ahead": "馬と引き手の組の性質"}
    a = res["features"]["trait"]["a_control"]
    assert a["ci"][0] <= 0 <= a["ci"][1]
    assert res["features"]["trait"]["gate"]["ok"]


def test_gate_fails_when_feature_missing_in_one_venue():
    targets, gait, base = synthetic()
    for c, r in gait.items():
        if c[8:10] == "03":
            for tag in ("", "_h1", "_h2"):
                r.pop("trait" + tag)
    feats = R.merge(targets, base, gait, {}, {}, SPEC)
    res = R.evaluate(targets, feats, base, {}, SPEC)
    assert res["features"]["trait"]["class"] == "判定しない(組が足りない)"
    assert res["features"]["trait"]["gate"]["by_venue"]["03"].startswith("0/")


def test_race_center_and_coat_skip():
    targets = [{"pid": "202510040501", "nn": "01", "horse_id": "A", "run": 1},
               {"pid": "202510040501", "nn": "02", "horse_id": "B", "run": 1}]
    looks = {"202510040501_01": {"gloss_hi": 1.0, "lather": 0.2}, "202510040501_02": {"gloss_hi": 3.0, "lather": 0.4}}
    spec = {**SPEC, "candidates": ["gloss_hi", "lather"], "race_center": ["gloss_hi"], "skip_coats_for": ["lather"]}
    feats = R.merge(targets, {}, {}, looks, {"B": "芦毛"}, spec)
    assert feats["202510040501_01"]["gloss_hi"] == -1.0 and feats["202510040501_02"]["gloss_hi"] == 1.0
    assert feats["202510040501_01"]["lather"] == 0.2 and "lather" not in feats["202510040501_02"]


def test_ledger_problem_rules():
    shas = {"spec": "a" * 64, "gait": "b" * 64}
    start = f"| x | {R.START_MARK} | {'a' * 64} {'b' * 64} |"
    assert R.ledger_problem("| 別の行 |", shas) == "台帳に開始の行が無い"
    assert R.ledger_problem(start, shas) is None
    assert "違う" in R.ledger_problem(start, {**shas, "gait": "c" * 64})
    assert "無効" in R.ledger_problem(start + "\n| " + R.INVALID_MARK + " |", shas)
    assert "もうある" in R.ledger_problem(start + "\n| " + R.RESULT_MARK + " |", shas)
    # 無効にした古い開始の行の後に、新しい開始の行があれば通る
    assert R.ledger_problem(start + "\n| " + R.INVALID_MARK + " |\n" + start, shas) is None


def test_run_refuses_before_reading_anything(tmp_path, monkeypatch):
    out = tmp_path / "out.json"
    out.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(R, "OUT", out)
    with pytest.raises(SystemExit, match="1 回だけ"):
        R.cmd_run(None)
    out.unlink()
    spec, targets, base, ledger = (tmp_path / n for n in ("s.json", "t.json", "b.jsonl", "l.md"))
    spec.write_text("{}", encoding="utf-8")
    targets.write_text(json.dumps({"clips": []}), encoding="utf-8")
    base.write_text("", encoding="utf-8")
    ledger.write_text("| 別の行 |\n", encoding="utf-8")
    for k, v in (("SPEC", spec), ("TARGETS", targets), ("BASE", base), ("LEDGER", ledger)):
        monkeypatch.setattr(R, k, v)
    with pytest.raises(SystemExit, match="開始の行が無い"):
        R.cmd_run(None)


def test_real_spec_matches_design():
    spec = json.loads(R.SPEC.read_text(encoding="utf-8"))
    assert len(spec["candidates"]) == 16
    assert set(spec["features"]) == set(spec["candidates"]) - set(spec["excluded_zero"]) - set(spec["excluded_points"])
    assert all(v > spec["zero"]["max_frac"] for v in spec["excluded_zero"].values())
    assert all(v < spec["min_feature_pairs"] for v in spec["excluded_points"].values())
    assert set(spec["second_look_ref"]) <= set(spec["features"])
    assert spec["expect"] == {"ok_clips": 4353, "complete_pairs": 2102}
    assert spec["A_halves"] == {"point": 0.5, "lower": 0.4} and spec["B_pairs"] == {"point": 0.3, "lower": 0.2}
