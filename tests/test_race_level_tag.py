"""phase255 前向きの表のテスト: counts、比べる馬の決め方、人気の順位をそろえた差の手計算、読み方の向き、切りの日、
札ごとに段を 1 回だけ、levels の比べと割合。"""

import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import race_level_tag as rlt  # noqa: E402

JST = rlt.JST


def _cfg(**kw):
    cfg = json.loads((ROOT / "config" / "race_level.json").read_text(encoding="utf-8"))
    cfg["_sha256"] = "test"
    cfg.update(kw)
    return cfg


def _h(pop, level, prev_fin, tag, num, guard="ok", **kw):
    return {"num": num, "pop": pop, "level": level, "prev_fin": prev_fin, "tag": tag, "guard": guard, "fade": False, "handicap": False, **kw}


def _write_records(base: Path, races: dict):
    base.mkdir(parents=True, exist_ok=True)
    with (base / "2026-11.jsonl").open("w", encoding="utf-8") as f:
        for rid, (date, hs) in races.items():
            f.write(json.dumps({"race_id": rid, "date": date, "horses": hs}, ensure_ascii=False) + "\n")


def test_counts(tmp_path):
    _write_records(tmp_path, {
        "R1": ("2026-11-14", {"a": _h(1, "弱い", 1, "weak_win", 1), "b": _h(5, "強い", 3, "strong_opp", 2), "c": _h(2, "中", 1, None, 3),
                              "d": _h(9, None, None, None, 4, guard="unknown"), "e": _h(None, "弱い", 1, None, 5)}),
        "R0": ("2026-11-08", {"a": _h(1, "弱い", 1, "weak_win", 1)}),  # count_from より前は数えない
    })
    c = rlt.counts(tmp_path, _cfg())
    assert c["total"] == {"races": 1, "horses": 4, "weak_win": 1, "strong_opp": 1, "unknown": 1, "na": 0}
    assert c["months"]["2026-11"]["levels"] == {"弱い": 1, "中": 1, "強い": 1}


def test_members():
    cfg = _cfg()
    tag1 = {"pop": 2, "level": "弱い", "prev_fin": 1, "tag": "weak_win", "other": False}
    comp1 = {"pop": 2, "level": "強い", "prev_fin": 1, "tag": None, "other": False}
    assert rlt.members(tag1, "札", "weak_win", cfg) and not rlt.members(tag1, "比べる馬", "weak_win", cfg)
    assert rlt.members(comp1, "比べる馬", "weak_win", cfg) and rlt.members(comp1, "札の無い全部", "weak_win", cfg)
    assert not rlt.members({**comp1, "prev_fin": 2}, "比べる馬", "weak_win", cfg)
    assert not rlt.members({**comp1, "level": "測れない"}, "比べる馬", "weak_win", cfg)
    assert not rlt.members({**comp1, "pop": 4}, "札の無い全部", "weak_win", cfg)
    comp2 = {"pop": 6, "level": "中", "prev_fin": 9, "tag": None, "other": False}
    assert rlt.members(comp2, "比べる馬", "strong_opp", cfg) and not rlt.members({**comp2, "level": "強い"}, "比べる馬", "strong_opp", cfg)


def test_tables_hand():
    cfg = _cfg(n_boot=200)
    rs = []

    def add(date, pop, level, prev_fin, tag, t3, pp=0):
        rs.append({"date": date, "pop": pop, "level": level, "prev_fin": prev_fin, "tag": tag, "other": False, "t3": t3, "win": False,
                   "wp": 0, "pp": pp})

    # 札(1 番人気 2 頭・2 番人気 1 頭)と比べる馬(1 番人気 4 頭・2 番人気 2 頭)
    add("2026-11-14", 1, "弱い", 1, "weak_win", True, 150)
    add("2026-11-14", 1, "弱い", 1, "weak_win", False)
    add("2026-11-15", 2, "弱い", 1, "weak_win", False)
    for t3 in (True, True, True, False):
        add("2026-11-14", 1, "中", 1, None, t3, 120 if t3 else 0)
    for t3 in (True, False):
        add("2026-11-15", 2, "強い", 1, None, t3, 200 if t3 else 0)
    add("2026-11-15", 3, "測れない", 1, None, True)  # どの群にも入らない
    add("2026-11-15", 3, "中", 2, None, True)  # 札の無い全部にだけ入る
    tab = rlt.tables(rs, "weak_win", cfg)
    # 見込み = 2 頭 × 3/4 + 1 頭 × 1/2 = 2.0、実際 1 → (1 − 2) / 3
    assert tab["main"]["pt"] == pytest.approx(100 * (1 - 2.0) / 3, abs=0.01)
    assert tab["groups"]["札"]["n"] == 3 and tab["groups"]["比べる馬"]["n"] == 6 and tab["groups"]["札の無い全部"]["n"] == 7
    assert tab["sub"]["札 − 比べる馬 の複勝の回収率(pt)"]["pt"] == pytest.approx(round(150 / 3 - (120 * 3 + 200) / 6, 1), abs=0.05)
    lo, hi = tab["main"]["ci"]
    assert lo <= tab["main"]["pt"] <= hi


def test_reading_directions():
    assert rlt.reading("weak_win", "interim", [0.5, 3.0]) == "外す" and rlt.reading("weak_win", "interim", [-3.0, 1.0]) == "続ける"
    assert rlt.reading("weak_win", "final", [-5.0, -1.0]) == "残す" and rlt.reading("weak_win", "final", [-2.0, 2.0]) == "判断せず"
    assert rlt.reading("weak_win", "final", [1.0, 3.0]) == "外す"
    assert rlt.reading("strong_opp", "interim", [-3.0, -0.5]) == "外す" and rlt.reading("strong_opp", "interim", [-1.0, 3.0]) == "続ける"
    assert rlt.reading("strong_opp", "final", [0.5, 4.0]) == "残す" and rlt.reading("strong_opp", "final", [-4.0, -0.5]) == "外す"
    assert rlt.reading("strong_opp", "final", [None, None]) == "判断せず"


def test_cut_date():
    hs = [{"date": "2026-11-14", "tag": "weak_win"}, {"date": "2026-11-14", "tag": None}, {"date": "2026-11-15", "tag": "weak_win"},
          {"date": "2026-11-21", "tag": "strong_opp"}]
    assert rlt.cut_date(hs, "weak_win", 2) == "2026-11-15" and rlt.cut_date(hs, "weak_win", 3) is None
    assert rlt.cut_date(hs, "strong_opp", 1) == "2026-11-21"


def _db(path: Path, races: dict):
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE entries (race_id TEXT, horse_number INTEGER, finish_position INTEGER, win_odds REAL)")
    c.execute("CREATE TABLE payouts (race_id TEXT, bet_type TEXT, combination TEXT, payout_yen INTEGER)")
    for rid, fins in races.items():
        for num, fin in fins.items():
            c.execute("INSERT INTO entries VALUES (?, ?, ?, ?)", (rid, num, fin, 3.0))
            if fin is not None and fin <= 3:
                c.execute("INSERT INTO payouts VALUES (?, '複勝', ?, 150)", (rid, str(num)))
        c.execute("INSERT INTO payouts VALUES (?, '単勝', ?, 300)", (rid, str(next(n for n, f in fins.items() if f == 1))))
    c.commit()
    c.close()


def test_report_each_stage_once(tmp_path):
    base, logs, db = tmp_path / "rec", tmp_path / "logs", tmp_path / "keiba.db"
    races, fins = {}, {}
    for i in range(4):
        rid = f"R{i}"
        races[rid] = (f"2026-11-{14 + i:02d}", {"a": _h(1, "弱い", 1, "weak_win", 1), "b": _h(2, "強い", 1, None, 2), "c": _h(5, "強い", 4, "strong_opp", 3),
                                                "d": _h(6, "弱い", 2, None, 4)})
        fins[rid] = {1: 4 if i % 2 else 2, 2: 1, 3: 3, 4: 5}
    _write_records(base, races)
    _db(db, fins)
    cfg = _cfg(n_interim=2, n_final=4, n_boot=200)
    now = lambda: datetime(2026, 12, 1, 12, 0, tzinfo=JST)  # noqa: E731
    r1 = rlt.report(base, cfg, db, logs, now)
    assert r1["weak_win"]["ran"] and r1["strong_opp"]["ran"]
    runs = rlt.read_jsonl(base / "report_runs.jsonl")
    assert {(r["tag"], r["stage"]) for r in runs} <= {("weak_win", "interim"), ("weak_win", "final"), ("strong_opp", "interim"), ("strong_opp", "final")}
    n_runs = len(runs)
    r2 = rlt.report(base, cfg, db, logs, now)  # 同じ段は 2 回目を作らない
    assert len(rlt.read_jsonl(base / "report_runs.jsonl")) == n_runs and not r2["weak_win"]["ran"]
    # 結果がそろわず wait_days もたっていなければ待つ
    base2 = tmp_path / "rec2"
    _write_records(base2, races)
    db2 = tmp_path / "k2.db"
    _db(db2, {k: v for k, v in fins.items() if k != "R1"})
    r3 = rlt.report(base2, cfg, db2, logs, lambda: datetime(2026, 11, 18, 12, 0, tzinfo=JST))
    assert not r3["weak_win"]["ran"] and "結果がまだ" in r3["weak_win"]["why"]


def test_compare_levels_and_shares():
    a = {"x": {"prev_rid": "P", "K": 6, "T": 2, "s": -0.1, "level": "弱い", "guard": "ok", "gap": "<35"},
         "y": {"prev_rid": "Q", "K": 7, "T": 3, "s": 0.0, "level": "中", "guard": "ok", "gap": "85+"}}
    b = {"x": {**a["x"]}, "y": {**a["y"], "K": 8, "level": "強い"}, "z": {"prev_rid": None, "K": 0, "T": 0, "level": "測れない", "guard": "ok"}}
    c = rlt.compare_levels(a, b)
    assert c["n"] == 2 and c["same"]["level"] == 1 and c["same"]["K"] == 1 and c["level_diff_n"] == 1
    s = rlt.shares(b)
    assert s["with_prev"] == 2 and s["measurable"] == 2 and s["by_gap"]["85+"]["強い"] == 1.0
