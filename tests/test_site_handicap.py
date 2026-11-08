"""phase238 ハンデを重くされた人気馬の札(reports/phase238_handicap_up_tag_design.md)。"""

import json
import sqlite3
from datetime import datetime, timedelta, timezone

import site_handicap as s

CFG = {"enabled": True, "min_pop": 1, "max_pop": 3, "max_days": 365, "label": "ハンデ増の人気馬(前走+{d}kg)", "note": "説明", "_sha256": "x"}
JST = timezone(timedelta(hours=9))


def test_is_handicap_and_judge():
    assert s.is_handicap("4回 東京 1日目 サラ系３歳以上 ３勝クラス (混)[指] ハンデ 18頭", "芝")
    assert s.is_handicap("ﾊﾝﾃﾞ", "ダート")  # 半角も
    assert not s.is_handicap("3歳以上 2勝クラス 定量", "芝") and not s.is_handicap("ハンデ", "障害") and not s.is_handicap(None, "芝")
    prev = {"date": "2026-10-01", "rid": "r0", "w": 55.0, "handicap": True}
    assert s.judge(2, 56.0, prev, CFG) == {"d_kg": 1.0, "show": True}
    assert s.judge(3, 55.5, prev, CFG)["show"] and not s.judge(4, 56.0, prev, CFG)["show"]  # 4 番人気は出さない
    assert not s.judge(1, 55.0, prev, CFG)["show"] and not s.judge(1, 54.0, prev, CFG)["show"]  # 同じ・軽くなった
    assert not s.judge(1, 56.0, {**prev, "handicap": False}, CFG)["show"]  # 前走が定量・別定
    assert not s.judge(1, 56.0, None, CFG)["show"] and not s.judge(None, 56.0, prev, CFG)["show"] and not s.judge(1, None, prev, CFG)["show"]
    assert s.label_of({"d_kg": 1.0}, CFG) == "ハンデ増の人気馬(前走+1kg)" and s.label_of({"d_kg": 0.5}, CFG) == "ハンデ増の人気馬(前走+0.5kg)"


def _dbs(tmp_path):
    jv = sqlite3.connect(tmp_path / "jv.db")
    jv.executescript("""
        CREATE TABLE races (race_id TEXT, date TEXT, surface TEXT);
        CREATE TABLE races_jv (race_id TEXT, weight_code TEXT);
        CREATE TABLE entries_jv (race_id TEXT, horse_number INTEGER, horse_id TEXT, abnormal TEXT);
        CREATE TABLE entries (race_id TEXT, horse_number INTEGER, horse_id TEXT, weight_carried REAL);
    """)
    for rid, d, surf, wc, rows in (
            ("202605040110", "2026-10-03", "芝", "1", (("a", 1, 55.0, None), ("b", 2, 56.0, None), ("c", 3, 54.0, "取消"))),
            ("202605040311", "2026-10-10", "芝", "4", (("b", 1, 57.0, None),)),
            ("202405040110", "2024-10-01", "芝", "1", (("d", 1, 50.0, None),))):
        jv.execute("INSERT INTO races VALUES (?, ?, ?)", (rid, d, surf))
        jv.execute("INSERT INTO races_jv VALUES (?, ?)", (rid, wc))
        for h, n, w, ab in rows:
            jv.execute("INSERT INTO entries_jv VALUES (?, ?, ?, ?)", (rid, n, h, ab))
            jv.execute("INSERT INTO entries VALUES (?, ?, ?, ?)", (rid, n, h, w))
    jv.commit()
    nk = sqlite3.connect(tmp_path / "nk.db")
    nk.executescript("""
        CREATE TABLE races (race_id TEXT, date TEXT, surface TEXT, conditions TEXT);
        CREATE TABLE entries (race_id TEXT, horse_id TEXT, horse_number INTEGER, weight_carried REAL, finish_position INTEGER, win_odds REAL);
    """)
    nk.execute("INSERT INTO races VALUES ('202605050111', '2026-11-07', 'ダート', '3勝クラス ハンデ 16頭')")  # a の最後の走り(ハンデ)
    nk.execute("INSERT INTO entries VALUES ('202605050111', 'a', 1, 55.5, 3, 4.0)")
    nk.execute("INSERT INTO races VALUES ('202605050211', '2026-11-08', '芝', '3勝クラス ハンデ 16頭')")  # 今回のレース
    for h, n, w in (("a", 1, 56.5), ("b", 2, 57.0), ("c", 3, 55.0), ("d", 4, 52.0), ("e", 5, 54.0)):
        nk.execute("INSERT INTO entries VALUES ('202605050211', ?, ?, ?, NULL, NULL)", (h, n, w))
    nk.execute("INSERT INTO races VALUES ('202642110111', '2026-11-01', 'ダート', 'ハンデ')")  # 地方の場コードは読まない
    nk.execute("INSERT INTO entries VALUES ('202642110111', 'e', 1, 53.0, 1, 2.0)")
    nk.commit()
    return {"jv": jv, "nk": [nk]}


def test_last_runs_and_weights(tmp_path):
    conns = _dbs(tmp_path)
    prev = s.last_runs(["a", "b", "c", "d", "e"], "2026-11-08", conns, 365)
    assert prev["a"] == {"date": "2026-11-07", "rid": "202605050111", "w": 55.5, "handicap": True}  # keiba.db の新しい方
    assert prev["b"] == {"date": "2026-10-10", "rid": "202605040311", "w": 57.0, "handicap": False}  # 最後の走りは定量
    assert "c" not in prev and "d" not in prev and "e" not in prev  # 取消・365 日より前・地方は前走にしない
    assert s.last_runs(["a"], "2026-11-07", conns, 365)["a"]["date"] == "2026-10-03"  # 同じ日の走りは前走にしない
    assert s.current_weights("202605050211", conns) == {"a": 56.5, "b": 57.0, "c": 55.0, "d": 52.0, "e": 54.0}


def _row(post="2026-11-08T15:25:00+09:00"):
    info = {h: {"num": n, "pop": n} for h, n in (("a", 1), ("b", 2), ("c", 3), ("d", 4), ("e", 5))}
    a1 = ({"probs_json": json.dumps({"a": {"name": "エー"}}), "odds_json": json.dumps({"エー": 2.4}), "predicted_at": "x", "odds_as_of": "y"}, "pre")
    return {"rid": "202605050211", "date": "2026-11-08", "surface": "芝", "meta": {"conditions": "3勝クラス ハンデ 16頭"},
            "signals": {"info": info, "src": "pre"}, "a1": a1, "post_time": post, "post_hoc": False}


def test_central_tag_and_record(tmp_path):
    conns = _dbs(tmp_path)
    res = s.central(_row(), CFG, conns)
    by = res["by_key"]
    assert by["a"]["show"] and by["a"]["d_kg"] == 1.0 and by["a"]["label"] == "ハンデ増の人気馬(前走+1kg)" and by["a"]["odds"] == 2.4
    assert not by["b"]["show"] and not by["c"]["show"] and not by["d"]["show"]
    html = s.tag_html(by["a"], lambda x: x, res["note"])
    assert "ハンデ増の人気馬(前走+1kg)" in html and "title='説明'" in html and s.tag_html(by["b"], lambda x: x, "n") == ""
    assert s.central(_row(), {**CFG, "enabled": False}, conns) is None  # 切ってあれば何もしない
    other = {**_row(), "meta": {"conditions": "定量"}}
    conns["nk"][0].execute("UPDATE races SET conditions = '定量' WHERE race_id = '202605050211'")
    assert s.central(other, CFG, conns) is None  # ハンデ戦でない
    now = datetime(2026, 11, 8, 15, 0, tzinfo=JST)
    assert s.record(_row(), res, now, tmp_path / "log") and not s.record(_row(), res, now, tmp_path / "log")  # 同じ内容は 2 回書かない
    line = json.loads((tmp_path / "log" / "2026-11.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert line["horses"]["a"]["show"] and "finish" not in json.dumps(line) and line["config_sha"] == "x"
    assert not s.record(_row(), res, datetime(2026, 11, 8, 15, 30, tzinfo=JST), tmp_path / "log2")  # 発走の後は書かない
    assert not s.record({**_row(), "post_hoc": True}, res, now, tmp_path / "log3")
