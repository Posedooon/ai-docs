"""phase252 前向きの表(scripts/train_kind.py、設計 1.3)。"""

import json
import sqlite3
from datetime import datetime, timedelta, timezone

import train_kind as tk

JST = timezone(timedelta(hours=9))
CFG = {"pop": [1, 3], "count_from": "2026-11-14", "n_interim": 2, "n_final": 3, "deadline": "2027-10-31", "wait_days": 7,
       "n_boot": 200, "seed": 1, "_sha256": "x"}

# レース: (race_id, date, [(key, num, pop, kind, guard, fade, 着順)])
RACES = [("r1", "2026-11-14", [("a1", 1, 1, "坂路だけ", "ok", True, 4), ("b1", 2, 2, "両方", "ok", False, 1), ("c1", 3, 3, "記録なし", "ok", False, 2),
                                ("u1", 4, 2, "両方", "unknown", False, 3)]),
         ("r2", "2026-11-15", [("a2", 1, 1, "ウッドだけ", "ok", False, 1), ("b2", 2, 2, "両方", "ok", False, 5), ("c2", 3, 3, "記録なし", "ok", False, 3),
                                ("x2", 4, 5, "坂路だけ", "ok", False, 2)]),
         ("r3", "2026-11-21", [("d3", 1, 1, "両方", "ok", False, 1), ("b3", 2, 2, "坂路だけ", "ok", False, 6), ("c3", 3, 3, "両方", "ok", False, 2)]),
         ("r4", "2026-11-22", [("d4", 1, 1, "両方", "ok", False, 7), ("b4", 2, 2, "両方", "ok", False, 2), ("c4", 3, 3, "記録なし", "ok", False, 1)])]


def _write(base, extra_old=True):
    base.mkdir(parents=True, exist_ok=True)
    lines = []
    if extra_old:  # 数え始めより前のレースは数えない
        lines.append({"race_id": "r0", "date": "2026-11-13", "horses": {"z": {"num": 1, "pop": 1, "kind": "坂路だけ", "guard": "ok", "show": True}}})
    for rid, d, hs in RACES:
        # 同じレースの前の行(人気が違う)は、最後の行で置き換わる
        lines.append({"race_id": rid, "date": d, "horses": {"q": {"num": 9, "pop": 1, "kind": "坂路だけ", "guard": "ok", "show": True}}})
        lines.append({"race_id": rid, "date": d, "horses": {k: {"num": n, "pop": p, "kind": kd, "guard": g, "show": kd in ("坂路だけ", "ウッドだけ") and g == "ok" and p <= 3,
                                                                 "fade": f, "handicap": False} for k, n, p, kd, g, f, _fin in hs}})
    (base / "2026-11.jsonl").write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in lines), encoding="utf-8")


def _db(path, races=RACES):
    c = sqlite3.connect(path)
    c.executescript("CREATE TABLE entries (race_id TEXT, horse_number INTEGER, finish_position INTEGER, win_odds REAL);"
                    "CREATE TABLE payouts (race_id TEXT, bet_type TEXT, combination TEXT, payout_yen INTEGER);")
    for rid, _d, hs in races:
        for _k, n, _p, _kd, _g, _f, fin in hs:
            c.execute("INSERT INTO entries VALUES (?,?,?,?)", (rid, n, fin, 3.0))
            if fin == 1:
                c.execute("INSERT INTO payouts VALUES (?,?,?,?)", (rid, "単勝", str(n), 300))
            if fin <= 3:
                c.execute("INSERT INTO payouts VALUES (?,?,?,?)", (rid, "複勝", str(n), 110 + 10 * fin))
    c.commit()
    c.close()


def test_counts(tmp_path):
    _write(tmp_path / "b")
    r = tk.counts(tmp_path / "b", CFG)
    m = r["months"]["2026-11"]
    assert m["races"] == 4 and m["pop13"] == 13 and m["unknown"] == 1 and m["show"] == 3
    assert m["kinds"] == {"坂路だけ": 2, "ウッドだけ": 1, "両方": 6, "記録なし": 3} and r["unknown_share"] == round(1 / 13, 4)


def test_reading_and_cut():
    assert tk.reading("interim", [0.1, 3.0]) == "外す" and tk.reading("interim", [-1.0, 2.0]) == "続ける"
    assert tk.reading("interim", [-5.0, -1.0]) == "続ける" and tk.reading("interim", [None, None]) == "続ける"  # 中間は残すを出さない
    assert tk.reading("final", [-5.0, -1.0]) == "残す" and tk.reading("final", [-1.0, 1.0]) == "判断せず"
    assert tk.reading("final", [0.5, 2.0]) == "外す" and tk.reading("final", [None, None]) == "判断せず"
    hs = [{"date": "2026-11-14", "kind": "坂路だけ"}, {"date": "2026-11-14", "kind": "両方"}, {"date": "2026-11-15", "kind": "ウッドだけ"},
          {"date": "2026-11-15", "kind": "坂路だけ"}, {"date": "2026-11-21", "kind": "坂路だけ"}]
    assert tk.cut_date(hs, 1) == "2026-11-14" and tk.cut_date(hs, 2) == "2026-11-15" and tk.cut_date(hs, 3) == "2026-11-15"
    assert tk.cut_date(hs, 4) == "2026-11-21" and tk.cut_date(hs, 5) is None


def test_report_stages(tmp_path):
    """中間(続ける → 表は開かない)の後、期限の後に期限の日までのレースで最後を 1 回。2 回目は動かない。"""
    base, db, logs = tmp_path / "b", tmp_path / "k.db", tmp_path / "logs"
    _write(base)
    _db(db)
    now = lambda: datetime(2026, 11, 30, 9, 0, tzinfo=JST)  # noqa: E731
    cfg = {**CFG, "n_interim": 3, "n_final": 100, "deadline": "2026-11-22"}
    early = lambda: datetime(2026, 11, 22, 9, 0, tzinfo=JST)  # noqa: E731
    r0 = tk.report(base, {**cfg, "deadline": "2027-10-31"}, db, logs, early)  # 中間だけ動き、最後は 3 頭 < 100
    assert r0["ran"] and r0["why"] == "final: 札の馬 3 頭 < 100" and len(r0["stages"]) == 1
    it = r0["stages"][0]
    assert it["stage"] == "interim" and it["reading"] == "続ける" and it["cut_date"] == "2026-11-21" and "groups" not in it  # 表は開かない
    assert (logs / "report_interim_3.json").exists()
    full = json.loads((logs / "report_interim_3.json").read_text(encoding="utf-8"))
    assert full["races"] == 3 and full["main"]["level"] == 99.0 and full["groups"]["人気1〜3の全体"]["n"] == 9  # r4(11/22)は入らない
    r = tk.report(base, cfg, db, logs, now)  # 期限の後: 期限の日までのレースで最後
    assert r["ran"] and len(r["stages"]) == 1
    r = r["stages"][0]
    assert r["stage"] == "final" and r["by_deadline"] and r["cut_date"] == "2026-11-22" and r["main"]["level"] == 95.0
    assert r["interim_run"]["stage"] == "interim" and r["interim_run"]["reading"] == "続ける"
    assert r["show_with_results"] == 3 and r["tag_records"] == 3 and r["unknown_pop13"] == 1 and r["missing_races"] == []
    g = r["groups"]
    assert g["札(合わせて)"]["n"] == 3 and g["坂路だけ"]["n"] == 2 and g["ウッドだけ"]["n"] == 1 and g["両方"]["n"] == 6 and g["記録なし"]["n"] == 3
    assert g["人気1〜3の全体"]["n"] == 12 and g["札(既存の消しなし)"]["n"] == 2
    # 見込み: 札の無い馬の人気の順位ごと 1 番人気 1/2・2 番人気 2/3・3 番人気 4/4 → 札の見込み 0.5 + 0.5 + 2/3、実際 1 頭
    assert abs(g["札(合わせて)"]["exp_diff"] - round(100 * (1 - (0.5 + 0.5 + 2 / 3)) / 3, 2)) < 0.01
    assert g["札(合わせて)"]["top3"] == round(100 / 3, 2) and g["両方"]["top3"] == round(100 * 4 / 6, 2)
    assert g["札(合わせて)"]["place_roi"] == round(120 / 3, 1)  # a2 の複勝 120 円だけ
    assert r["main"]["reading"] in ("残す", "判断せず", "外す") and len(r["main"]["ci"]) == 2
    assert set(r["sub"]) == {"札 − 両方 の 3着内率(pt)", "札 − 両方 の複勝の回収率(pt)", "札(既存の消しなし)の 3着内率 − 見込み(pt)"}
    assert (logs / "report_final_100.json").exists() and "2026-11.jsonl" in r["records"]
    runs = [json.loads(x) for x in (base / "report_runs.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [x["stage"] for x in runs] == ["interim", "final"] and all(len(x["file_sha256"]) == 64 for x in runs)
    again = tk.report(base, cfg, db, logs, now)
    assert not again["ran"] and again["why"] == "もう全部の段を作った"  # 2 回目は動かない
    assert [json.loads(x)["stage"] for x in (base / "report_runs.jsonl").read_text(encoding="utf-8").splitlines()] == ["interim", "final"]


def test_report_waits_for_results_and_stops_after_fade(tmp_path, monkeypatch):
    """D* までの結果がそろうまで動かない(wait_days 日後からは欠けとして進める)。中間で外したら最後は動かない。"""
    base, db, logs = tmp_path / "b", tmp_path / "k.db", tmp_path / "logs"
    _write(base)
    _db(db, [x for x in RACES if x[0] != "r2"])  # 11/15 の r2 の結果がまだ
    on = lambda y, m, d: (lambda: datetime(y, m, d, 9, 0, tzinfo=JST))  # noqa: E731
    r = tk.report(base, CFG, db, logs, on(2026, 11, 16))  # 中間 2 頭は 11/15 で届くが、r2 の結果がまだ
    assert not r["ran"] and r["why"].startswith("interim: 2026-11-15 までの 1 レースの結果がまだ")
    assert not (base / "report_runs.jsonl").exists() and r["tag_records"] == 3  # 印は書かない。D* は結果の有無で動かない
    monkeypatch.setattr(tk, "tables", lambda rs, cfg, level=95.0: {"days": 0, "groups": {}, "sub": {}, "main": {"pt": 2.0, "level": level, "ci": [1.0, 3.0]}})
    r = tk.report(base, CFG, db, logs, on(2026, 11, 22))  # 7 日後: 欠けとして進める → 中間で外す(表は開く)
    assert r["ran"] and r["why"] == "interim で外す" and len(r["stages"]) == 1
    assert r["stages"][0]["missing_races"] == ["r2"] and r["stages"][0]["main"]["reading"] == "外す" and "groups" in r["stages"][0]
    again = tk.report(base, CFG, db, logs, on(2026, 12, 30))
    assert not again["ran"] and again["why"] == "interim で外した(この後の段は動かない)"
    assert not (logs / "report_final_3.json").exists()


def test_report_deadline_before_interim(tmp_path):
    base, db, logs = tmp_path / "b", tmp_path / "k.db", tmp_path / "logs"
    _write(base)
    _db(db)
    r = tk.report(base, {**CFG, "n_interim": 4, "n_final": 8, "deadline": "2026-11-22"}, db, logs, lambda: datetime(2026, 12, 1, tzinfo=JST))
    assert not r["ran"] and r["why"] == "interim: 期限 2026-11-22 までに 4 頭に届かなかった(件数だけ)" and not logs.exists()
