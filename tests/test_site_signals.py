"""phase105 印の重なり(scripts/site_signals.py)。作った例だけ。"""
import json
import sqlite3
import zlib
from datetime import datetime, timedelta, timezone

import site_signals as ss

JST = timezone(timedelta(hours=9))


def test_family_counted_once():
    sigs = [ss.Signal("H069", "a", "−", ss.FRONT), ss.Signal("H003", "b", "−", ss.FRONT),
            ss.Signal("H075", "c", "+"), ss.Signal("P34", "d", "−")]
    assert ss.count(sigs) == (1, 2)
    assert ss.count([]) == (0, 0)


def test_front_prev_hit():
    assert ss.front_prev_hit("前", 3, 0.25)
    assert not ss.front_prev_hit("前", 4, 0.0)  # 4 番人気
    assert not ss.front_prev_hit("中", 1, 0.0)
    assert not ss.front_prev_hit("前", 1, 0.26)
    assert not ss.front_prev_hit("前", None, 0.0)  # 人気が分からない
    assert not ss.front_prev_hit("前", 1, None)  # 前走の位置が分からない
    assert not ss.front_prev_hit(None, 1, 0.0)


def test_pos_group_and_popularity():
    assert [ss.pos_group(r, 9) for r in (1, 3, 4, 6, 7, 9)] == ["前", "前", "中", "中", "後", "後"]
    assert ss.popularity({"a": 2.0, "b": 2.0, "c": 5.0}) == {"a": 1, "b": 1, "c": 3}


class _Gidx:
    def __init__(self, prev, prun):
        self._prev, self.prun = prev, prun

    def prev_of(self, hid, date):
        return self._prev.get(hid)


def test_central_prev_pos4():
    g = _Gidx({"h1": ("2026-10-01", "r1", 1), "h2": ("2026-10-01", "r2", 3)},
              {("h1", "r1"): ("j", "1-1-1-1", 10, 1, 0.0), ("h2", "r2"): ("j", "", 10, 1, 0.0)})
    assert ss.central_prev_pos4(g, "h1", "2026-10-25") == 0.0
    assert ss.central_prev_pos4(g, "h2", "2026-10-25") is None  # 前走に通過順が無い(2 走前に戻らない)
    assert ss.central_prev_pos4(g, "h3", "2026-10-25") is None
    assert ss.central_prev_pos4(None, "h1", "2026-10-25") is None


def _central_row():
    probs = {"h1": {"name": "A", "top3": 0.5}, "h2": {"name": "B", "top3": 0.3}, "h3": {"name": "C", "top3": 0.2}}
    p = {"probs_json": json.dumps(probs), "odds_json": json.dumps({"A": 2.0, "B": 3.0, "C": 9.0}), "predicted_at": "x"}
    meta = {"horses": {"A": {"num": 1}, "B": {"num": 2}, "C": {"num": 3}}}
    return {"a1": (p, "pre"), "meta": meta, "res": {"by_name": {}}, "date": "2026-10-25",
            "danger": {"h2": 1}, "jump": {"h3"}, "trial": None, "graded": None}


def test_central_signals():
    g = _Gidx({"h1": ("2026-10-01", "r1", 2)}, {("h1", "r1"): ("j", "2-2-1-1", 10, 1, 0.0)})
    sig = ss.central(_central_row(), g, {1: "前", 2: "前", 3: "後"}, {1: ("有利", 1.0), 3: ("中", 0.0)})
    codes = {k: [s.code for s in v] for k, v in sig["by_key"].items()}
    assert codes["h1"] == ["H069", "H006"]  # 前走 2着なので前走逃げ勝ちではない
    assert codes["h2"] == ["P34"]  # 予想で前・人気でも前走の位置が分からない
    assert codes["h3"] == ["H075"]
    assert sig["info"]["h1"] == {"num": 1, "pop": 1, "grp": "前", "prev4": 0.0, "top3": 0.5}


def test_tag_html_only_new_codes_get_tags():
    esc = lambda s: s  # noqa: E731
    html = ss.tag_html([ss.Signal("H069", "前に行く人気馬・前走も前 −", "−", ss.FRONT), ss.Signal("H075", "障害帰り・芝 +", "+")], esc)
    assert "前に行く人気馬・前走も前 −</span>" in html and "障害帰り・芝 +</span>" not in html
    assert ss.tag_html([], esc) == ""


def test_front_win_tag_only_up_to_5th_pop():
    """前走逃げ勝ちの札(11/17 ユーザー「絞る」): 画面の絞りを外したら・境目を 5 番人気未満にしたら・人気の分からない馬に出したら落ちる。"""
    esc = lambda s: s  # noqa: E731
    sigs = [ss.Signal("H003", "前走逃げ勝ち −", "−", ss.FRONT)]
    assert "前走逃げ勝ち" in ss.tag_html(sigs, esc, pop=5)
    assert ss.tag_html(sigs, esc, pop=6) == ""
    assert ss.tag_html(sigs, esc) == ""


def _nar_db():
    c = sqlite3.connect(":memory:")
    c.executescript("""
        CREATE TABLE races (race_id TEXT, date TEXT, track_code TEXT);
        CREATE TABLE entries (race_id TEXT, horse_id TEXT, horse_number INT, finish_position INT, passing_order TEXT);
        CREATE TABLE nar_shutuba (race_id TEXT, fetched_at TEXT, sha256 TEXT, body BLOB);
    """)
    c.executemany("INSERT INTO races VALUES (?,?,?)", [("p1", "2026-10-10", "44"), ("p2", "2026-10-12", "44"), ("t", "2026-10-25", "44")])
    c.executemany("INSERT INTO entries VALUES (?,?,?,?,?)", [
        ("p1", "a", 1, 1, "1-1"), ("p1", "x", 2, 2, "2-2"), ("p1", "y", 3, 3, "3-3"),
        ("p2", "b", 1, 3, "3-3"), ("p2", "x", 2, 1, "1-1"), ("p2", "y", 3, 2, "2-2"),
        ("p2", "a", 4, 5, ""),  # a の最後の走は通過順なし → None
    ])
    return c


def test_nar_prev_pos4_last_run_without_passing_is_none():
    c = _nar_db()
    from keiba_ai.nar_formation import Run
    jra = {"z": [Run("2026-09-01", 0.5, 0.1, False), Run("2026-10-30", 0.0, 0.9, False)], "a": [Run("2026-10-20", 0.0, 0.0, False)]}
    out = ss.nar_prev_pos4(c, ["a", "b", "x", "z"], "2026-10-25", jra)
    assert out["a"] is None  # 地方の走があれば中央の走は見ない
    assert out["b"] == 1.0
    assert out["x"] == 0.0
    assert out["z"] == 0.1  # 転入馬: 当日より前の中央の最後の走


def _shutuba(rows):
    body = "".join(f'<tr class="HorseList"><td class="Umaban1">{n}</td><td class="Popular Txt_R">{o}</td></tr>' for n, o in rows)
    return zlib.compress(("<table>" + body + "</table>").encode("utf-8"))


def test_nar_popularity_uses_only_live_window():
    c = _nar_db()
    c.execute("INSERT INTO nar_shutuba VALUES (?,?,?,?)", ("t", "2026-10-25T08:30:00+09:00", "", _shutuba([(1, 9.0), (2, 2.0)])))
    pop, at = ss.nar_popularity(c, "t", "2026-10-25T15:00:00+09:00")
    assert pop == {} and at is None  # 朝の予想オッズは使わない
    c.execute("INSERT INTO nar_shutuba VALUES (?,?,?,?)", ("t", "2026-10-25T14:30:00+09:00", "", _shutuba([(1, 1.5), (2, 4.0)])))
    pop, at = ss.nar_popularity(c, "t", "2026-10-25T15:00:00+09:00")
    assert pop == {1: 1, 2: 2} and at == "2026-10-25T14:30:00+09:00"


def test_record_once_per_content_and_not_after_post(tmp_path):
    ss._LAST.clear()
    post = "2026-10-25T15:00:00+09:00"
    before = datetime(2026, 10, 25, 14, 0, tzinfo=JST)
    sigs = {1: [ss.Signal("H070", "x", "−", ss.FRONT)]}
    info = {1: {"num": 1, "pop": 1}}
    assert ss.record("nar", "t", "2026-10-25", post, "p", info, sigs, now=before, log_dir=tmp_path)
    assert not ss.record("nar", "t", "2026-10-25", post, "p", info, sigs, now=before, log_dir=tmp_path)  # 同じ内容
    info2 = {1: {"num": 1, "pop": 2}}
    assert ss.record("nar", "t", "2026-10-25", post, "p", info2, sigs, now=before, log_dir=tmp_path)  # 人気が変わった
    after = datetime(2026, 10, 25, 15, 0, tzinfo=JST)
    assert not ss.record("nar", "t", "2026-10-25", post, "p", {1: {"num": 1, "pop": 3}}, sigs, now=after, log_dir=tmp_path)
    assert not ss.record("nar", "t", "2026-10-25", None, "p", info, sigs, now=before, log_dir=tmp_path)
    lines = (tmp_path / "2026-10.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    x = json.loads(lines[0])
    assert x["horses"]["1"]["signals"][0]["code"] == "H070" and "finish" not in json.dumps(x)
    ss._LAST.clear()  # 読み直しても同じ内容は書かない
    assert not ss.record("nar", "t", "2026-10-25", post, "p", info2, sigs, now=before, log_dir=tmp_path)
