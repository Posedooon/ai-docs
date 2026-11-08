"""phase252 前向きの表(scripts/train_kind.py、設計 1.3)。"""

import json
import sqlite3
from datetime import datetime, timedelta, timezone

import train_kind as tk

JST = timezone(timedelta(hours=9))
CFG = {"pop": [1, 3], "count_from": "2026-11-14", "n_report": 3, "deadline": "2027-10-31", "n_boot": 200, "seed": 1, "_sha256": "x"}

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


def test_report_once(tmp_path):
    base, db, logs = tmp_path / "b", tmp_path / "k.db", tmp_path / "logs"
    _write(base)
    _db(db)
    now = lambda: datetime(2026, 11, 23, 9, 0, tzinfo=JST)  # noqa: E731
    assert not tk.report(base, {**CFG, "n_report": 4}, db, logs, now)["ran"]  # 札の馬 3 頭 < 4
    assert not tk.report(base, {**CFG, "deadline": "2026-11-22"}, db, logs, now)["ran"]  # 期限の後
    r = tk.report(base, CFG, db, logs, now)
    assert r["ran"] and r["show_with_results"] == 3 and r["unknown_pop13"] == 1
    g = r["groups"]
    assert g["札(合わせて)"]["n"] == 3 and g["坂路だけ"]["n"] == 2 and g["ウッドだけ"]["n"] == 1 and g["両方"]["n"] == 6 and g["記録なし"]["n"] == 3
    assert g["人気1〜3の全体"]["n"] == 12 and g["札(既存の消しなし)"]["n"] == 2
    # 見込み: 札の無い馬の人気の順位ごと 1 番人気 1/2・2 番人気 2/3・3 番人気 4/4 → 札の見込み 0.5 + 0.5 + 2/3、実際 1 頭
    assert abs(g["札(合わせて)"]["exp_diff"] - round(100 * (1 - (0.5 + 0.5 + 2 / 3)) / 3, 2)) < 0.01
    assert g["札(合わせて)"]["top3"] == round(100 / 3, 2) and g["両方"]["top3"] == round(100 * 4 / 6, 2)
    assert g["札(合わせて)"]["place_roi"] == round(120 / 3, 1)  # a2 の複勝 120 円だけ
    assert r["main"]["reading"] in ("残す", "判断せず", "外す") and len(r["main"]["ci"]) == 2
    assert set(r["sub"]) == {"札 − 両方 の 3着内率(pt)", "札 − 両方 の複勝の回収率(pt)", "札(既存の消しなし)の 3着内率 − 見込み(pt)"}
    assert (logs / "report_3.json").exists() and "2026-11.jsonl" in r["records"]
    again = tk.report(base, CFG, db, logs, now)
    assert not again["ran"] and again["why"] == "もう 1 回作った"  # 2 回目は動かない
