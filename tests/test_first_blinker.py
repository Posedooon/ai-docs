"""phase287 初ブリンカーの札(設計 reports/phase287_first_blinker_design.md)。5 本。"""
from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import blinker_today as bt  # noqa: E402
import site_blinker as sb  # noqa: E402
import site_race  # noqa: E402

D = "2026-11-21"


def test_first_only_when_every_prior_run_had_no_blinker():
    """着用の履歴を見なくしたら落ちる: 前走すべて非着用なら初、1 走でも着用(競走除外の走の申告も)なら初ではない。"""
    assert sb.classify(True, [("2026-10-01", 0, None), ("2026-11-01", 0, None)], False) is True
    assert sb.classify(True, [("2026-10-01", 1, None), ("2026-11-01", 0, None)], False) is False
    assert sb.classify(True, [("2026-10-01", 0, None), ("2026-11-01", 1, "競走除外")], False) is False


def test_unknown_when_no_real_prior_run_or_local_overseas_run():
    """確かめられない馬の除外を外したら落ちる: 前走なし・取消だけ・地方か海外の走がある馬は出さない(None)。"""
    assert sb.classify(True, [], False) is None
    assert sb.classify(True, [("2026-10-01", 0, "取消")], False) is None
    assert sb.classify(True, [("2026-10-01", 0, None)], True) is None


def _dbs(tmp: Path) -> dict:
    jv = sqlite3.connect(tmp / "jv.db")
    jv.execute("CREATE TABLE entries_jv (horse_id TEXT, date TEXT, blinker INTEGER, abnormal TEXT)")
    jv.execute("CREATE TABLE runs_ext (horse_id TEXT, date TEXT)")
    jv.executemany("INSERT INTO entries_jv VALUES (?,?,?,?)", [("H1", "2026-11-08", 0, None), ("H2", "2026-11-08", 0, None)])
    jv.commit()
    hi = sqlite3.connect(tmp / "hist.db")
    hi.execute("CREATE TABLE runs (horse_id TEXT, date TEXT, blinker INTEGER, abnormal TEXT)")
    hi.commit()
    mn = sqlite3.connect(tmp / "main.db")
    mn.execute("CREATE TABLE races (race_id TEXT, date TEXT)")
    mn.execute("INSERT INTO races VALUES ('202605050101', '2026-11-15')")  # L(11/08)と今日の間の中央の開催日
    mn.commit()
    for c in (jv, hi, mn):
        c.close()
    (tmp / "live").mkdir()
    return {"jv_db": tmp / "jv.db", "hist_db": tmp / "hist.db", "main_db": tmp / "main.db", "live_dir": tmp / "live"}


def _copy(data: Path, day: str, horses: dict) -> None:
    data.mkdir(exist_ok=True)
    races = {"202605050501": {str(n): {"horse_id": h, "name": h, "blinker": b, "kind": "2"} for n, (h, b) in horses.items()}}
    (data / f"{day}.json").write_text(json.dumps({"day": day, "status": "ok", "races": races}), encoding="utf-8")


def test_gap_day_without_copy_blocks_the_day_and_copy_fills_history(tmp_path):
    """履歴の穴の守りを外したら落ちる: L より後の開催日(11/15)の写しが無ければ 1 頭も出さない。
    写しがあれば、その日の着用(H1 は 11/15 に着用済み)を履歴に足すので、H1 は初にならず H2 だけ初。"""
    kw, data = _dbs(tmp_path), tmp_path / "data"
    _copy(data, D, {1: ("H1", 1), 2: ("H2", 1)})
    res = sb.judge_day(D, data, **kw)
    assert res["status"] == "gap" and res["missing"] == ["2026-11-15"] and res["first"] == {}
    _copy(data, "2026-11-15", {3: ("H1", 1), 4: ("H2", 0)})
    assert sb.judge_day(D, data, **kw)["first"] == {"202605050501": {2: "H2"}}


def test_no_jvlink_call_when_a_guard_holds(tmp_path):
    """呼ぶ前の守りを外したら落ちる: STOP・写しが ok・その日 3 回・第 1 レースの 67 分前を過ぎた・TARGET(確かめられないときも)
    のどれかがあれば呼ばない(締め切りは 1 時間前の 0B41・10 分前の 0B31 と lock を取り合わないため)。"""
    posts = lambda d: {"202605050501": f"{d}T10:00:00+09:00", "202605050502": f"{d}T10:30:00+09:00"}  # noqa: E731
    at = lambda d, hm: (lambda: datetime.fromisoformat(f"{d}T{hm}:00+09:00"))  # noqa: E731
    ok = dict(target=lambda: False, now=at(D, "08:52"))
    assert bt.why_not_call(D, tmp_path, posts, **ok) is None
    assert bt.why_not_call(D, tmp_path, posts, target=lambda: False, now=at(D, "08:53")) is not None  # 10:00 の 67 分前
    assert bt.why_not_call(D, tmp_path, posts, target=lambda: True, now=at(D, "08:00")) is not None
    assert bt.why_not_call(D, tmp_path, posts, target=lambda: None, now=at(D, "08:00")) is not None
    assert bt.why_not_call(D, tmp_path, lambda d: {}, **ok) is not None  # 中央の開催日でない
    for _ in range(3):
        bt.append_call(D, {"kind": "result", "called": True}, tmp_path)
    assert bt.why_not_call(D, tmp_path, posts, **ok) is not None
    E = "2026-11-22"
    (tmp_path / "STOP").write_text("x", encoding="utf-8")
    assert bt.why_not_call(E, tmp_path, posts, target=lambda: False, now=at(E, "08:00")) == "STOP がある"
    (tmp_path / "STOP").unlink()
    _copy(tmp_path, E, {1: ("H1", 1)})
    assert bt.why_not_call(E, tmp_path, posts, target=lambda: False, now=at(E, "08:00")) == "写しはもう ok"


def test_tag_only_from_start_and_not_over_five(tmp_path):
    """start の比べ・1 頭 5 つの上限を外したら落ちる: 始める日より前の日は出ない。5 つ並んだ行には足さず、4 つなら足す。"""
    (tmp_path / f"{D}.first.json").write_text(json.dumps({"day": D, "status": "ok", "first": {"202605050501": {"2": "H2"}}}),
                                              encoding="utf-8")
    cfg = {"enabled": True, "start": D}
    res = sb.central({"rid": "202605050501", "date": D}, cfg, tmp_path)
    assert res["by_num"] == {2: "H2"}
    assert sb.central({"rid": "202605050501", "date": "2026-11-15"}, cfg, tmp_path) is None
    four = " <span class='tag warn'>x</span>" * 4
    assert "初ブリンカー" in site_race.first_blinker_tags(res, 2, four)
    assert site_race.first_blinker_tags(res, 2, four + " <span class='tag'>y</span>") == ""
