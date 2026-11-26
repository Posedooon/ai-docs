import json
import sqlite3
import subprocess
import sys
import time
from datetime import datetime

import numpy as np
import pytest

from paddock import nightly3b as N
from paddock import repro3b as R
from paddock import stage3b as S


def test_build_targets_reads_only_flat_and_ids(tmp_path):
    db = tmp_path / "k.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE races (race_id TEXT, date TEXT, track_code TEXT, surface TEXT)")
    c.execute("CREATE TABLE entries (race_id TEXT, horse_id TEXT, horse_number INTEGER, finish_position INTEGER)")
    c.executemany("INSERT INTO races VALUES (?, ?, ?, ?)", [("202405010101", "2024-01-06", "05", "芝"),
                                                            ("202405010104", "2024-01-06", "05", "障害")])
    c.executemany("INSERT INTO entries VALUES (?, ?, ?, 1)", [("202405010101", "A", 3), ("202405010101", "B", 11),
                                                              ("202405010104", "C", 1)])
    c.commit()
    c.close()
    t = S.build_targets(db, ["2024-01-01", "2024-12-31"], 2024)
    assert [(x["pid"], x["nn"], x["horse_id"]) for x in t["clips"]] == [("202401060501", "03", "A"), ("202401060501", "11", "B")]
    assert t["order_seed"] == 2024


def _setup(tmp_path, n=6, year="2024"):
    bulk = tmp_path / "bulk"
    clips, manifest, feat, gait = [], {}, {}, {}
    for i in range(n):
        d = f"{year}0106"
        c = f"{d}0501_{i:02d}"
        clips.append({"pid": f"{d}0501", "nn": f"{i:02d}"})
        raw, pose = bulk / "raw" / d, bulk / "pose" / d
        raw.mkdir(parents=True, exist_ok=True)
        pose.mkdir(parents=True, exist_ok=True)
        body = f"movie{i}".encode()
        (raw / f"{c}.mp4").write_bytes(body)
        (pose / f"{c}_superanimal_quadruped_hrnet_w32_fasterrcnn_resnet50_fpn_v2.h5").write_bytes(b"h5")
        manifest[c] = {"status": "ok", "sha256": S.sha256(raw / f"{c}.mp4")}
        feat[c] = {"cadence": 1.0}
        gait[c] = {"step_cv": 0.1}
    return bulk, clips, manifest, feat, gait


def test_prune_plan_waits_for_quality_gate_and_checks_outputs(tmp_path):
    bulk, clips, manifest, feat, gait = _setup(tmp_path)
    raw_of, pose_of = (lambda d: bulk / "raw" / d), (lambda d: bulk / "pose" / d)
    rule = {"min_processed": 10, "min_rate": 0.9, "year": "2024"}
    plan, q = S.prune_plan(clips, manifest, feat, gait, raw_of, pose_of, bulk, rule)
    assert plan == [] and not q["gate"]  # 済んだ本数が点検の数に届かない
    rule["min_processed"] = 5
    del gait[clips[0]["pid"] + "_00"]  # 歩き方の行が無い物は消さない
    plan, q = S.prune_plan(clips, manifest, feat, gait, raw_of, pose_of, bulk, rule)
    assert q["gate"] and len(plan) == 5 and all(c != clips[0]["pid"] + "_00" for c, _, _ in plan)
    feat[clips[1]["pid"] + "_01"] = {"fail": "x"}  # テンポが測れない物が 1 割を超えると消さない
    feat[clips[2]["pid"] + "_02"] = {"fail": "x"}
    plan, q = S.prune_plan(clips, manifest, feat, gait, raw_of, pose_of, bulk, rule)
    assert not q["gate"] and plan == []


def test_prune_plan_never_touches_other_years(tmp_path):
    bulk, clips, manifest, feat, gait = _setup(tmp_path, year="2025")
    plan, q = S.prune_plan(clips, manifest, feat, gait, (lambda d: bulk / "raw" / d), (lambda d: bulk / "pose" / d), bulk,
                           {"min_processed": 1, "min_rate": 0.9, "year": "2024"})
    assert q["gate"] and plan == []


def test_marker_must_match_volume(tmp_path):
    assert "無い" in S.marker_ok(tmp_path, serial_fn=lambda r: 123)
    (tmp_path / S.MARK).write_text("123", encoding="utf-8")
    assert S.marker_ok(tmp_path, serial_fn=lambda r: 123) is None
    assert "違う" in S.marker_ok(tmp_path, serial_fn=lambda r: 999)
    assert "違う" in S.marker_ok(tmp_path, serial_fn=lambda r: None)


def test_backlog_counts_movies_without_numbers(tmp_path):
    bulk, clips, manifest, feat, gait = _setup(tmp_path, n=4)
    del feat[clips[0]["pid"] + "_00"]
    del gait[clips[1]["pid"] + "_01"]
    assert S.backlog_count(clips, feat, gait, lambda d: bulk / "raw" / d) == 2
    looks = {clips[2]["pid"] + "_02": {}}  # 見た目を使うなら、見た目の行が無い 03 も済んでいない
    assert S.backlog_count(clips, feat, gait, lambda d: bulk / "raw" / d, looks) == 3


def test_looks_jobs_only_after_pose(tmp_path):
    bulk, clips, manifest, feat, gait = _setup(tmp_path, n=4)
    d = "20240106"
    (bulk / "pose" / d / f"{d}0501_01_superanimal_quadruped_hrnet_w32_fasterrcnn_resnet50_fpn_v2.h5").unlink()  # 関節がまだ
    (bulk / "raw" / d / f"{d}0501_02.mp4").unlink()  # 動画が無い
    jobs = S.looks_jobs(S.by_date(clips), [d], lambda x: bulk / "raw" / x, lambda x: bulk / "pose" / x, {f"{d}0501_03"})
    assert [f.stem for f, _, _ in jobs] == [f"{d}0501_00"]  # 03 は済み


def test_gpu_round_runs_looks_before_pose():
    calls = []
    N.gpu_round(lambda args: calls.append(args[-1]))
    assert calls == ["looks", "pose"]


def test_nightly_holds_fetch_for_stop_relogins_and_backlog(tmp_path):
    runs = tmp_path / "runs.jsonl"
    rows = [{"targets": "targets_3b.json", "relogins": [{"at": "x"}]}, {"targets": "targets_3a.json"},
            {"targets": "targets_3b.json", "relogins": [{"at": "y"}]}]
    runs.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    assert N.relogin_two_nights(runs)
    assert N.fetch_hold_reason(tmp_path, 0) == "途中の入り直しが 2 晩続いた"
    runs.write_text(json.dumps(rows[0]) + "\n" + json.dumps({"targets": "targets_3b.json"}) + "\n", encoding="utf-8")
    assert not N.relogin_two_nights(runs)
    assert "4001" in N.fetch_hold_reason(tmp_path, 4001)
    assert N.fetch_hold_reason(tmp_path, 10) is None
    (tmp_path / "FETCH_STOP").write_text("{}", encoding="utf-8")
    assert N.fetch_hold_reason(tmp_path, 10) == "FETCH_STOP がある"
    assert N.next_time(datetime(2026, 11, 8, 21, 30), "00:30") == datetime(2026, 11, 9, 0, 30)
    assert N.next_time(datetime(2026, 11, 11, 1, 0), "00:30") == datetime(2026, 11, 12, 0, 30)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows のファイルの開き方の話")
def test_stamp_survives_child_writing_same_log(tmp_path):
    """ログの開き方を今までの "ab" に戻すと、子が書いている間に足した区切りの行が消えて落ちる(phase201_stage3b_log_design.md)。"""
    log = tmp_path / "nightly.log"
    child = "import time\nfor i in range(300):\n    print(f'child {i}', flush=True); time.sleep(0.003)\n"
    with N.open_log(log) as out:
        p = subprocess.Popen([sys.executable, "-u", "-c", child], stdout=out, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL)
        t0 = time.monotonic()
        while log.stat().st_size == 0 and time.monotonic() - t0 < 10:
            time.sleep(0.01)
        for i in range(20):
            N.stamp(log, f"STAMP {i}")
            time.sleep(0.02)
        assert p.wait(timeout=30) == 0
    text = log.read_text(encoding="utf-8", errors="replace")
    assert [i for i in range(20) if f" STAMP {i}\n" not in text] == []
    assert [i for i in range(300) if f"child {i}\n" not in text] == []


def test_selected_uses_trait_and_state_only():
    spec = {"use_classes": ["馬の性質", "その日の状態の候補"]}
    a = {"features": {"hind_spread": {"class": "馬の性質"}, "cadence": {"class": "使わない(測りの誤差)"}}}
    a2 = {"features": {"cadence_robust": {"class": "その日の状態の候補"}, "lead_ahead": {"class": "その日の状態の候補"},
                       "gloss_hi": {"class": "判定しない(対照が 0 を含まない)"}}}
    a2_spec = {"second_look_ref": {"cadence_robust": "cadence"}, "pair_label": {"lead_ahead": "馬と引き手の組の性質"}}
    got = R.selected(spec, a, a2, a2_spec)
    # 引き綱の前後は「その日の状態の候補」でも組の数値なので使わない(3a2 は両方の基準を越えたときだけ組の名前を付ける)
    assert [(s["name"], s["second_look"]) for s in got] == [("hind_spread", False), ("cadence_robust", True)]


def _a2_row(a: float, b: float, bctl=(-0.1, 0.1)) -> dict:
    """3a2 の結果の 1 数値(A の対照で判定しないになった形)。"""
    def part():
        return {"A_halves": {"icc": a, "ci": [a - 0.05, a + 0.05]}, "B_pairs": {"icc": b, "ci": [b - 0.05, b + 0.05]},
                "control_centered": {"ci": list(bctl)}}
    return {"class": "判定しない(対照が 0 を含まない)", "raw": part(), "rank": part(), "gate": {"ok": True}}


def test_selected_race_center_exception_only_for_a_control():
    a2 = {"features": {"gloss_hi": _a2_row(0.8, 0.1), "gloss_peak": _a2_row(0.8, 0.1, bctl=(0.02, 0.1)),
                       "cadence_robust": _a2_row(0.7, 0.45)}}
    a2_spec = {"A_halves": {"point": 0.5, "lower": 0.4}, "B_pairs": {"point": 0.3, "lower": 0.2},
               "race_center": ["gloss_hi", "gloss_peak"], "pair_label": {}, "second_look_ref": {"cadence_robust": "cadence"}}
    spec = {"use_classes": ["馬の性質", "その日の状態の候補"], "race_center_exception": True}
    got = R.selected(spec, {"features": {}}, a2, a2_spec)
    # A の対照を外すと状態の候補になる毛艶だけ。B の対照が 0 を含まない物と、race_center でないテンポの作り直しは足さない
    assert [(s["name"], s["class"], s["exception"]) for s in got] == [("gloss_hi", "その日の状態の候補", True)]
    assert R.needs_check_a(got[0])
    assert R.selected({**spec, "race_center_exception": False}, {"features": {}}, a2, a2_spec) == []


def test_gloss_prep_skips_gray_and_centers_coat_then_race():
    g = {"keys": ["gloss_hi"], "skip_coats": ["芦毛", "白毛"], "min_coat_clips": 2}
    vals = {"202401060501_01": {"gloss_hi": 1.0, "gloss_hi_h1": 1.0}, "202401060501_02": {"gloss_hi": 4.0, "gloss_hi_h1": 4.0},
            "202401060501_03": {"gloss_hi": 9.0},  # 芦毛
            "202401060502_01": {"gloss_hi": 5.0, "gloss_hi_h1": 5.0}, "202401060502_02": {"gloss_hi": 6.0, "gloss_hi_h1": 6.0},
            "202401060502_03": {"gloss_hi": 4.0}}  # 栃栗毛 1 本だけ(2 本未満)
    coat = {"202401060501_01": "鹿毛", "202401060501_02": "栗毛", "202401060501_03": "芦毛",
            "202401060502_01": "鹿毛", "202401060502_02": "栗毛", "202401060502_03": "栃栗毛"}
    assert R.gloss_prep(vals, coat, g) == {"gloss_hi": {"鹿毛", "栗毛"}}
    assert vals["202401060501_03"]["gloss_hi"] is None and vals["202401060502_03"]["gloss_hi"] is None
    # 毛色の平均(鹿毛 3・栗毛 5)を先に引く → 1R −2・−1、2R +2・+1 → レースの平均を引く。先にレースだと ±1.5・±0.5
    got = [vals[c]["gloss_hi"] for c in ("202401060501_01", "202401060501_02", "202401060502_01", "202401060502_02")]
    assert got == pytest.approx([-0.5, 0.5, 0.5, -0.5])
    h1 = [vals[c]["gloss_hi_h1"] for c in ("202401060501_01", "202401060501_02", "202401060502_01", "202401060502_02")]
    assert h1 == pytest.approx([-0.5, 0.5, 0.5, -0.5])  # 前半・後半も同じ引き算


def test_forms_gloss_cover_counts_only_eligible_coats():
    st = {"202401060501": {f"202401060501_{i:02d}" for i in range(1, 6)}}
    coat = dict(zip(sorted(st["202401060501"]), ["鹿毛", "鹿毛", "栗毛", "芦毛", "芦毛"]))
    vals = {"202401060501_01": {"gloss_hi": -1.0}, "202401060501_02": {"gloss_hi": 0.5}, "202401060501_03": {"gloss_hi": 0.5}}
    sel = [{"name": "gloss_hi", "class": "その日の状態の候補"}]
    spec = {"min_cover": 0.8, "diff_for": [], "prev_max_days": 120, "min_diff_horses": 3}
    assert len(R.forms(sel, vals, st, {}, spec, {"gloss_hi": {"鹿毛", "栗毛"}}, coat)["gloss_hi:level"]) == 3  # 芦毛 2 頭を分母から外す
    assert R.forms(sel, vals, st, {}, spec)["gloss_hi:level"] == {}  # 外さないと 3/5 で 8 割に届かない


def test_gloss_joint_needs_both_in_same_direction():
    def f(prom, v):
        return {"promising_rule": prom, "main_q5_minus_q1_adj3_pt": {"v": v, "ci95": [v - 1, v + 1]}}
    keys = ["gloss_hi", "gloss_peak"]
    j = R.gloss_joint({"gloss_hi:level": f(True, 2.0), "gloss_peak:level": f(True, 1.5),
                       "gloss_hi:diff": f(True, 2.0), "gloss_peak:diff": f(False, 0.1)}, keys)
    assert j["毛艶:level"]["reading"] == "P-有望の目安" and j["毛艶:diff"]["reading"] == "P-待機"
    assert R.gloss_joint({"gloss_hi:level": f(True, 2.0), "gloss_peak:level": f(True, -2.0)}, keys)["毛艶:level"]["reading"] == "P-待機"
    assert R.gloss_joint({"gloss_hi:level": f(True, 2.0)}, keys)["毛艶:level"]["reading"] == "P-待機"  # check-a で片方が落ちた
    assert R.gloss_joint({"gloss_hi:level": f(False, 0.0)}, keys)["毛艶:level"]["reading"] == "—"


def test_apply_check_a_needs_same_progress():
    sel = [{"name": "hind_spread", "second_look": False, "exception": False},
           {"name": "gloss_hi", "second_look": False, "exception": True},
           {"name": "gloss_peak", "second_look": False, "exception": True}]
    prog = {"前半": {"ok": 10, "rate": 1.0}}
    assert R.apply_check_a(sel[:1], None, prog) == sel[:1]
    with pytest.raises(SystemExit, match="先に check-a"):
        R.apply_check_a(sel, None, prog)
    ca = {"progress": prog, "features": {"gloss_hi": {"pass": True}, "gloss_peak": {"pass": False}}}
    assert [s["name"] for s in R.apply_check_a(sel, ca, prog)] == ["hind_spread", "gloss_hi"]
    with pytest.raises(SystemExit, match="進み"):
        R.apply_check_a(sel, {**ca, "progress": {"前半": {"ok": 9, "rate": 1.0}}}, prog)


def test_code_problems_counts_rows_from_other_code():
    shas = {"features": "f", "gait": "g", "looks": "l"}
    feat = {"a": {"code": "f"}, "b": {"code": "x"}}
    gait = {"a": {"code": "g"}, "b": {"code": "g"}}
    looks = {"a": {"code": "old"}}
    assert R.code_problems(["a", "b"], feat, gait, looks, shas) == {"features": 1, "gait": 0, "looks": 1}
    assert R.code_problems(["a", "b"], feat, gait, None, shas) == {"features": 1, "gait": 0}


def test_race_rel_coverage_and_prev_diff():
    cen = {"202401060501_01": 1.0, "202401060501_02": 3.0, "202401060502_01": 5.0}
    st = {"202401060501": {"202401060501_01", "202401060501_02"},
          "202401060502": {"202401060502_01", "202401060502_02", "202401060502_03"}}
    assert R.race_rel(cen, st, 0.8) == {"202401060501_01": -1.0, "202401060501_02": 1.0}  # 2R は 1/3 しか値が無い
    horse = {"202401060501_01": "A", "202402100503_04": "A", "202409010501_01": "A"}
    cen2 = {"202401060501_01": 1.0, "202402100503_04": 1.5, "202409010501_01": 4.0}
    assert R.prev_diff(cen2, horse, 120) == {"202402100503_04": 0.5}  # 9 月は前の走から 120 日を超える


class FakeBoot:
    """phase214 の Boot と同じ使い方(開催日のまとまりの重み)。"""

    def __init__(self, days, n_boot=200, seed=0):
        self.days = sorted(set(days))
        self.pos = {d: i for i, d in enumerate(self.days)}
        rng = np.random.default_rng(seed)
        self.W = rng.multinomial(len(self.days), np.full(len(self.days), 1 / len(self.days)), size=n_boot).astype(float)

    def _sums(self, di, m, v):
        return np.bincount(di[m], weights=v[m], minlength=len(self.days))

    def diff(self, di, ma, mb, num, den, scale=1.0):
        na, da, nb, db = self._sums(di, ma, num), self._sums(di, ma, den), self._sums(di, mb, num), self._sums(di, mb, den)
        bs = (self.W @ na) / (self.W @ da) - (self.W @ nb) / (self.W @ db)
        lo, hi = np.nanpercentile(bs, [2.5, 97.5])
        return {"v": round(float(na.sum() / da.sum() - nb.sum() / db.sum()) * scale, 4), "ci95": [round(lo * scale, 4), round(hi * scale, 4)]}


def synth_rows(effect: float, n=6000, seed=5):
    """数値 x が高いほど 3着内に来やすい(effect)。人気とも結びつけ、層を引く形が効くようにする。"""
    rng = np.random.default_rng(seed)
    rows = []
    for i in range(n):
        x = rng.normal()
        pop = "1-3" if x + rng.normal() > 1 else ("4-7" if x + rng.normal() > -0.5 else "8+")
        exp3 = {"1-3": 0.55, "4-7": 0.25, "8+": 0.08}[pop]
        p3 = min(0.95, max(0.01, exp3 + 0.03 * (pop == "1-3") + effect * x))  # 人気帯ごとの市場のずれも入れる
        top3 = rng.random() < p3
        d = f"2024-{1 + i % 12:02d}-{1 + (i // 12) % 28:02d}"
        rows.append({"clip": f"c{i}", "date": d, "popg": pop, "cls": "1勝", "exp3": exp3, "expw": exp3 / 3,
                     "win": top3 and rng.random() < 0.33, "top3": top3, "win_ret": 0.0, "place_ret": 2.0 * top3, "x": x})
    return rows


def test_table_finds_effect_and_not_popularity_bias():
    halves = {"前半": ["2024-01-01", "2024-06-30"], "後半": ["2024-07-01", "2024-12-31"]}
    rows = synth_rows(0.05)
    b = R.borders({r["clip"]: r["x"] for r in rows}, [0.2, 0.4, 0.6, 0.8])
    t = R.table(rows, b, FakeBoot, halves, 200, 0)
    assert t["main_q5_minus_q1_adj3_pt"]["ci95"][0] > 0 and t["promising_rule"]
    rows0 = synth_rows(0.0, seed=6)
    t0 = R.table(rows0, b, FakeBoot, halves, 200, 0)
    lo, hi = t0["main_q5_minus_q1_adj3_pt"]["ci95"]
    assert lo <= 0 <= hi and not t0["promising_rule"]  # 人気帯のずれ(+3pt)は層を引くと消える
    raw = t0["raw_q5_minus_q1_top3_minus_exp_pt"]["v"]
    assert raw > 0.5  # 層を引かないと人気帯のずれが Q5 − Q1 に乗る(reviewer の指摘 2 の形)


def test_ledger_and_run_guard(tmp_path, monkeypatch):
    shas = {"spec": "a" * 64}
    line = f"| {R.START_MARK} | {'a' * 64} |"
    assert R.ledger_problem(line, shas) is None
    assert "もうある" in R.ledger_problem(line + "\n| " + R.RESULT_MARK + " |", shas)
    out = tmp_path / "out.json"
    out.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(R, "OUT", out)
    with pytest.raises(SystemExit, match="1 回だけ"):
        R.cmd_run(None)


def test_real_spec_and_cap():
    spec = json.loads(R.SPEC.read_text(encoding="utf-8"))
    # cap_per_24h は登録の時の値。spec は台帳の開始の行の sha256 に入るので、夜の回の CAP(phase330 で 4,000)に合わせて書き換えない
    assert spec["period"] == ["2024-01-01", "2024-12-31"] and spec["cap_per_24h"] == 2000
    assert spec["min_cover"] == 0.8 and spec["prev_max_days"] == 120 and spec["min_processed"] == 0.9
    assert spec["prune"] == {"min_processed": 2000, "min_rate": 0.9}
    assert spec["looks"] is True  # 3a2 で腹の中ほどの深さがその日の状態の候補に残った
    sel = R.selected(spec, json.loads(R.A_RES.read_text(encoding="utf-8")), json.loads(R.A2_RES.read_text(encoding="utf-8")),
                     json.loads(R.A2_SPEC.read_text(encoding="utf-8")))
    assert {s["name"] for s in sel} == {"hind_spread", "hind_reach", "head_height", "depth_mid", "gloss_hi", "gloss_peak"}
    assert not any(s["second_look"] for s in sel)  # テンポの作り直しは 3a2 で判定しない(race_center でないので例外にも入らない)
    assert {s["name"] for s in sel if R.needs_check_a(s)} == {s["name"] for s in sel if s["exception"]} == {"gloss_hi", "gloss_peak"}
    a2_spec = json.loads(R.A2_SPEC.read_text(encoding="utf-8"))
    assert spec["gloss"]["keys"] == a2_spec["race_center"] and spec["gloss"]["skip_coats"] == ["芦毛", "白毛"]
    assert sum(1 + (s["class"] in spec["diff_for"]) for s in sel) == 11  # 形は level 6・diff 5
    assert "looks" in R.CODE and "repro3a2" in R.CODE
