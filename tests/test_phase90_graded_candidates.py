import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import fetch_graded_history as fg  # noqa: E402
import graded_candidates as gc  # noqa: E402
import graded_trends as gt  # noqa: E402
import phase90_evaluate as ev  # noqa: E402


def _idx():
    """2019 以前の重賞(新しい DB)と 2020 以降(既存の DB の形)に同じ馬の調教師を置く。"""
    g = sqlite3.connect(":memory:")
    fg.init_db(g)
    g.execute("insert into graded_races values (?,?,?,?,?,?,?,?,?)", ("201908040611", "2019-10-20", "菊花賞", "G1", "芝", 3000, 3, "ok", ""))
    for i, (hid, tn) in enumerate((("h1", "中内田充"), ("h2", "中内田充"), ("h3", "中村均")), 1):
        g.execute("insert into graded_entries values (?,?,?,?,?,?,?,?,?)", ("201908040611", hid, i, i, "j1", "騎手", i, i, 2.0))
        g.execute("insert into graded_entries_ext values (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  ("201908040611", i, "牡", 3, 57.0, "t", tn, "栗東", 480, 0, "1-1", 35.0, None))
    k = sqlite3.connect(":memory:")
    k.execute("create table races (race_id, date, race_name, surface, distance_m, conditions)")
    k.execute("create table entries (race_id, horse_id, post_position, jockey_id, jockey_name, finish_position, popularity, horse_number,"
              " sex_age, weight_carried, trainer_name, affiliation, body_weight, body_weight_diff, time, passing_order)")
    k.execute("insert into races values (?,?,?,?,?,?)", ("202009040611", "2020-09-20", "神戸新聞杯", "芝", 2200, "オープン"))
    for i, (hid, tn) in enumerate((("h1", "中内田"), ("h2", "中内田"), ("h3", "長谷川")), 1):
        k.execute("insert into entries values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  ("202009040611", hid, i, "j1", "騎手", i, i, i, "牡4", 57.0, tn, "栗東", 470, -4, 130.0 + i, "2-2"))
    return gt.Index([k], None, {}, g)


def test_trainer_map_prefix_only():
    idx = _idx()
    m = gc.trainer_map(idx)
    assert m == {"中内田充": "中内田"}  # 中村均 → 長谷川(転厩)は取り違えない
    assert gc.trainer_key(idx, "201908040611", 1, m) == "中内田" and gc.trainer_key(idx, "202009040611", 3, m) == "長谷川"


def test_existing_detail_and_margin():
    idx = _idx()
    assert idx.detail[("202009040611", 2)][:2] == ("牡", 4) and idx.detail[("202009040611", 2)][3] == "栗東"
    assert idx.prun[("h3", "202009040611")][4] == "2.0"  # 勝ち馬との走破時計の差(秒)
    assert gt._secs("1:33.5") == 93.5 and gt._secs(71.7) == 71.7


def test_race_hits_person_and_site_filter():
    idx = _idx()
    fixed = {"good_jockeys": {"j1": ["騎手", 0.05]}, "bad_trainers": {"中内田": -0.04}}
    hs = [("h1", 1, "j1", 1, 1, "中内田"), ("h3", 3, "j9", 3, 3, "長谷川")]
    out = gc.race_hits(idx, fixed, None, None, "2026-11-01", "芝", 2000, hs)
    assert out == {"h1": ["GJ+", "GT-"]}
    assert not gc.CANDIDATES["Gbw-"][4]  # 馬体重は評価だけ(サイトに出さない)


def test_evaluate_rules():
    fixed = {"band_rate": {"1番人気": 0.5}, "adj": 0.02, "candidates": {"GJ+": ["+"], "GT-": ["-"], "Gbw-": ["-"]}}
    rows = [{"rid": f"r{i}", "band": "1番人気", "top3": i % 2 == 0, "hits": ["GJ+", "Gbw-"], "has_bw": i < 2} for i in range(10)]
    out = ev.evaluate(rows, fixed)
    assert out["GJ+"]["n"] == 10 and out["GJ+"]["diff_pt"] == 0.0 and out["GT-"] == {"n": 0}
    assert out["Gbw-"]["n"] == 2  # 馬体重の無い馬は外す
    assert "bh_ref" in out["GJ+"] and len(out["GJ+"]["ci95_pt"]) == 2


def test_evaluate_guard(tmp_path, monkeypatch):
    import json
    fixed = tmp_path / "fixed.json"
    fixed.write_text(json.dumps({"hashes": {}, "eval_from": "2999-01-01"}), encoding="utf-8")
    monkeypatch.setattr(gc, "FIXED", fixed)
    monkeypatch.setattr(sys, "argv", ["phase90_evaluate.py"])
    assert ev.main() == 1  # 評価の日より前は動かない
