"""phase183 地方の ◎ の複勝 1 点と買い目A の前向きの比べ(scripts/site_place_trial.py・nar_place_trial.py)。作った例だけ。"""
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import nar_place_trial as npt  # noqa: E402
import site_place_trial as spt  # noqa: E402

JST = timezone(timedelta(hours=9))
POST = "2026-11-02T15:00:00+09:00"
BETS = [{"type": "馬単", "nums": [3, 5]}, {"type": "馬連", "nums": [3, 5]}]


def rec(log, rid="r1", now=datetime(2026, 11, 2, 14, 0, tzinfo=JST), verdict="買い", honmei=3, bets=BETS, pop=None, post=POST):
    return spt.record(rid, "2026-11-02", post, "p", verdict, honmei, bets, "exacta", pop or {"3": 1, "5": 2}, now=now, log_dir=log)


def test_record_once_per_content_and_not_after_post(tmp_path):
    spt._LAST.clear()
    assert rec(tmp_path)
    assert not rec(tmp_path)  # 同じ内容
    assert rec(tmp_path, verdict="少額")  # 判定が変わった
    assert not rec(tmp_path, now=datetime(2026, 11, 2, 15, 0, tzinfo=JST), verdict="見送り")  # 発走の後
    assert not rec(tmp_path, post=None)
    assert not rec(tmp_path, honmei=None)
    lines = (tmp_path / "2026-11.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2 and "finish" not in lines[0] and "payout" not in lines[0]
    spt._LAST.clear()  # 読み直しても同じ内容は書かない
    assert not rec(tmp_path, verdict="少額")


def test_load_records_t10_duplicates_and_broken(tmp_path):
    spt._LAST.clear()
    rec(tmp_path, now=datetime(2026, 11, 2, 14, 30, tzinfo=JST), verdict="買い")
    rec(tmp_path, now=datetime(2026, 11, 2, 14, 55, tzinfo=JST), verdict="見送り")  # T−10 より後(使わない)
    rec(tmp_path, rid="r2", now=datetime(2026, 11, 2, 14, 52, tzinfo=JST))  # T−10 の行が無い
    p = tmp_path / "2026-11.jsonl"
    first = p.read_text(encoding="utf-8").splitlines()[0]
    with p.open("a", encoding="utf-8") as f:
        f.write(first + "\n")  # 二重
        f.write('{"race_id": "r3", "date": "2026-11-02"')  # 途中の行
    out, st = spt.load_records("2026-11-02", log_dir=tmp_path)
    assert set(out) == {"r1"} and out["r1"]["verdict"] == "買い"
    assert st == {"lines": 5, "broken": 1, "duplicate": 1, "races": 2, "no_t10": 1}
    assert spt.load_records("2026-11-03", log_dir=tmp_path)[0] == {}


def nar_db(entries, payouts):
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE entries (race_id TEXT, horse_number INTEGER, finish_position INTEGER, win_odds REAL)")
    conn.execute("CREATE TABLE payouts (race_id TEXT, bet_type TEXT, combination TEXT, payout_yen INTEGER)")
    conn.executemany("INSERT INTO entries VALUES ('r1', ?, ?, ?)", entries)
    conn.executemany("INSERT INTO payouts VALUES ('r1', ?, ?, ?)", payouts)
    return conn


ENT = [(3, 1, 1.4), (5, 3, 4.0), (7, 2, 9.0), (9, None, 30.0)]  # 9 は競走中止(取消ではない)
PAY = [("複勝", "3", 110), ("複勝", "7", 300), ("複勝", "5", 150), ("馬単", "3-7", 1500), ("馬連", "3-7", 900)]
R1 = {"race_id": "r1", "honmei": 3, "bets": BETS, "pop": {"3": 1, "5": 2}}


def test_settle_ok_and_fav():
    s = spt.settle(nar_db(ENT, PAY), R1)
    assert s == {"status": "ok", "plan": [200, 0], "place": [100, 110], "fav": [100, 110]}
    hit = {**R1, "bets": [{"type": "馬単", "nums": [3, 7]}, {"type": "馬連", "nums": [7, 3]}]}
    assert spt.settle(nar_db(ENT, PAY + [("馬連", "3-7", 100)]), hit)["plan"] == [200, 2500]  # 同着は足す・馬連は昇順


def test_settle_excludes():
    assert spt.settle(nar_db([], PAY), R1)["status"] == "結果なし"
    assert spt.settle(nar_db(ENT, [p for p in PAY if p[0] != "複勝"]), R1)["status"] == "複勝の払戻の行なし"
    scr = [(3, 1, 1.4), (5, None, None), (7, 2, 9.0)]
    assert spt.settle(nar_db(scr, PAY), R1)["status"] == "取消・除外"
    assert spt.settle(nar_db(ENT, PAY), {**R1, "bets": [{"type": "3連複", "nums": [3, 5, 7]}]})["status"] == "払戻の行なし"
    assert spt.settle(nar_db(ENT, PAY), {**R1, "pop": {}})["fav"] is None


def test_paired_diff_level_and_sign():
    rows = [("d1", [100, 120], [200, 0]), ("d1", [100, 0], [200, 600]), ("d2", [100, 110], [300, 0]), ("d3", [100, 100], [200, 100])]
    a = spt.paired_diff(rows, 0.95)
    b = spt.paired_diff(rows, 0.9875)
    assert a["roi_a"] == 0.825 and a["roi_b"] == round(700 / 900, 4) and a["diff"] == round(0.825 - 700 / 900, 4)
    assert b["lo"] < a["lo"] < a["diff"] < a["hi"] < b["hi"]
    assert spt.paired_diff(rows[:1], 0.95)["diff"] is None  # 開催日 1 日は区間を作らない


def test_order_key_first_n():
    xs = [{"date": "2026-11-03", "post_time": "2026-11-03T10:00:00+09:00", "race_id": "b"},
          {"date": "2026-11-02", "post_time": "2026-11-02T20:00:00+09:00", "race_id": "c"},
          {"date": "2026-11-02", "post_time": "2026-11-02T11:00:00+09:00", "race_id": "a"}]
    assert [x["race_id"] for x in sorted(xs, key=spt.order_key)] == ["a", "c", "b"]


def test_look_guards(tmp_path, monkeypatch):
    monkeypatch.setattr(npt, "LOG", tmp_path)
    monkeypatch.setattr(npt, "REG", tmp_path / "registration.json")
    monkeypatch.setattr(npt, "LOOK", tmp_path / "look.json")
    ledger = tmp_path / "ledger.md"
    ledger.write_text("| 行 |\n", encoding="utf-8")
    monkeypatch.setattr(npt, "LEDGER", ledger)
    with pytest.raises(SystemExit):
        npt.look()  # 登録が無い
    reg = npt.register(600, today="2026-11-01")
    assert reg["start_date"] == "2026-11-02" and reg["level"] == 0.9875 and set(reg["modules"]) == set(npt.MODULES)
    with pytest.raises(SystemExit):
        npt.register(600)  # 登録は 1 回
    with pytest.raises(SystemExit, match="look の開始"):
        npt.look()  # 台帳に開始の行が無い
    (tmp_path / "look.json").write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit, match="1 回"):
        npt.look()
    assert json.loads((tmp_path / "registration.json").read_text(encoding="utf-8"))["n_target"] == 600
