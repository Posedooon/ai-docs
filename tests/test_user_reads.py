"""phase154 読みのボタン: 入力の検査・判定・集計・毎時の答え合わせ(一時のファイルと一時の DB だけ。ネットワークなし)。"""
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pytest

from keiba_ai import user_bets as ub
from keiba_ai import user_reads as ur

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import bets_settle  # noqa: E402

RID = "202605040812"
NOW = datetime(2026, 10, 25, 15, 0, tzinfo=ub.JST)
# 5 頭 + 取消 1 頭(6 番)。4 角は 1〜5 番がそのまま 1〜5 番手、1〜3 着は 1〜3 番 → 前残り。1 番人気は 1 番(3着内)
ROWS = [(1, 1, 2.5, "3-3-2-1"), (2, 2, 4.0, "1-1-1-2"), (3, 3, 6.0, "5-5-4-3"), (4, 4, 10.0, "2-2-3-4"), (5, 5, 15.0, "4-4-5-5"),
        (6, None, None, None)]


def _payload(**kw):
    base = {"rid": RID, "kind": "jra", "date": "2026-10-25", "shape": "前残り", "upset": None, "horses": {"3": "来る", "1": "飛ぶ"}}
    base.update(kw)
    return base


# ---- 入力の検査(設計 2・3 章) ----
def test_validate_keeps_only_fixed_words_and_sorts():
    rec = ur.validate({**_payload(), "note": "自由なメモ", "post_time": "2026-10-25 15:45", "late": False}, now=NOW)
    assert set(rec) == {"id", "ts", "rid", "kind", "date", "shape", "upset", "horses"}  # 余計な項目は捨てる
    assert rec["horses"] == {"1": "飛ぶ", "3": "来る"} and list(rec["horses"]) == ["1", "3"] and rec["ts"] == "2026-10-25 15:00:00"
    assert ur.validate(_payload(horses={"2": None, "4": ""}))["horses"] == {}  # 空の値は外した扱い
    assert ur.is_empty(ur.validate(_payload(shape=None, horses={}))) and not ur.is_empty(rec)


@pytest.mark.parametrize("kw", [
    {"rid": "x"}, {"kind": "abc"}, {"kind": "nar"}, {"date": "../x"}, {"shape": "逃げ"}, {"upset": "大荒れ"},
    {"horses": {"0": "来る"}}, {"horses": {"19": "来る"}}, {"horses": {"01": "来る"}}, {"horses": {"a": "来る"}},
    {"horses": {"1": "多分"}}, {"horses": ["1"]}, {"horses": {str(i): "来る" for i in range(1, 19)} | {"x": 1}},
])
def test_validate_rejects(kw):
    with pytest.raises(ur.ReadError):
        ur.validate(_payload(**kw))
    assert issubclass(ur.ReadError, ub.BetError)  # 閲覧サーバーは購入の記録と同じに 400 で返す


def test_load_and_last(tmp_path):
    p = tmp_path / "reads.jsonl"
    a, b = ur.validate(_payload(), now=NOW), ur.validate(_payload(shape="差し"), now=NOW)
    c = ur.validate(_payload(rid="202605040811"), now=NOW)
    for r in (a, b, c):
        ur.append(p, r)
    p.write_text(p.read_text(encoding="utf-8") + "{broken\n[1]\n", encoding="utf-8")  # 壊れた行は飛ばす
    assert [r["id"] for r in ur.load(p)] == [a["id"], b["id"], c["id"]] and ur.last(p, RID)["id"] == b["id"]
    assert ur.last(p, "202605040801") is None and ur.load(tmp_path / "none.jsonl") == []


# ---- 判定(設計 4 章) ----
def test_race_facts_match_horse_aptitude():
    """前残りの指標は horse_aptitude.finish_race と同じ値(3着内の 4 角の平均 − 全馬の平均)。"""
    import horse_aptitude as ha
    f = ur.race_facts(ROWS)
    assert f["runners"] == [1, 2, 3, 4, 5] and f["top3"] == [1, 2, 3] and f["favorite"] == 1
    assert f["front_bias"] == pytest.approx((0.2 + 0.4 + 0.6) / 3 - 0.6)  # 負 = 前残り
    r = ha.RaceRec("x", "2026-10-25", None, "ダート", 1200, None,
                   [ha.Runner(f"h{n}", n, fin, None, None, ha.last_corner(p), o) for n, fin, o, p in ROWS if o])
    ha.finish_race(r)
    assert f["front_bias"] == pytest.approx(r.front_bias)
    assert sum(f["p3"].values()) == pytest.approx(3.0) and f["p3"][1] > f["p3"][5]  # Harville の 3着内の合計は 3


def test_race_facts_no_judgement_cases():
    rows = [(1, 1, 3.0, "1-1"), (2, 2, 3.0, None), (3, 3, 6.0, "3-3"), (4, 4, 8.0, "0")]
    f = ur.race_facts(rows)
    assert f["front_bias"] is None and f["favorite"] is None  # 3着内の 4 角が欠ける・同じオッズの 1 番人気が 2 頭


def test_judge():
    f = ur.race_facts(ROWS)
    rec = ur.validate(_payload(shape="差し", upset="荒れる", horses={"1": "来る", "4": "飛ぶ", "5": "来る", "6": "来る"}), now=NOW)
    res = ur.judge(rec, f)
    assert res["settled"] and [(h["num"], h["hit"]) for h in res["horses"]] == [(1, True), (4, True), (5, False)]  # 6 は取消で外す
    assert res["shape"]["actual"] == "前残り" and res["shape"]["hit"] is False
    assert res["upset"]["fav"] == 1 and res["upset"]["fav_top3"] is True and res["upset"]["hit"] is False
    assert ur.judge(ur.validate(_payload(upset="固い"), now=NOW), f)["upset"]["hit"] is True
    assert ur.judge(rec, None) == {"settled": False}
    tie = ur.judge(ur.validate(_payload(upset="固い"), now=NOW),
                   ur.race_facts([(1, 1, 3.0, "1"), (2, 2, 3.0, "2"), (3, 3, 6.0, "3"), (4, 4, 9.0, "4")]))
    assert tie["upset"]["hit"] is None and tie["shape"]["actual"] == "前残り"  # 同じオッズの 1 番人気が 2 頭 → 判定なし
    three = ur.judge(rec, ur.race_facts([(1, 1, 3.0, "1"), (2, 2, 4.0, "2"), (3, 3, 6.0, "3")]))
    assert three["shape"]["actual"] is None and three["shape"]["hit"] is None  # 全馬が 3着内 → 差 0 → 判定なし


def test_summarize_counts_by_kind_week_and_late():
    f = ur.race_facts(ROWS)
    rec = ur.validate(_payload(shape="差し", upset="荒れる", horses={"1": "来る", "4": "飛ぶ"}), now=NOW)
    settled = {"races": {RID: {"kind": "jra", "date": "2026-10-25", **ur.judge(rec, f)},
                         "202605040811": {"kind": "jra", "date": "2026-10-25", "settled": False},
                         "202665102512": {"kind": "nar", "date": "2026-10-26", "settled": False}},
               "late": {"jra": 2}}
    s = ur.summarize(settled)
    j = s["jra"]
    assert j["races"] == 1 and j["pending"] == 1 and j["late"] == 2 and s["nar"]["pending"] == 1
    assert j["all"]["来る"]["n"] == 1 and j["all"]["来る"]["hit"] == 1 and j["all"]["来る"]["exp"] == pytest.approx(f["p3"][1], abs=1e-4)
    assert j["all"]["飛ぶ"]["exp"] == pytest.approx(1 - f["p3"][4], abs=1e-4) and j["all"]["差し"] == {**j["all"]["差し"], "n": 1, "hit": 0}
    assert j["all"]["荒れる"]["fav_top3"] == 1 and list(j["weeks"]) == ["2026-10-19"]


# ---- 毎時の答え合わせ(bets_settle の中) ----
def _db(path: Path, rid: str, rows, day: str = "2026-10-25") -> None:
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE races (race_id TEXT, date TEXT)")
    c.execute("CREATE TABLE entries (race_id TEXT, horse_number INTEGER, finish_position INTEGER, win_odds REAL, passing_order TEXT)")
    c.execute("CREATE TABLE payouts (race_id TEXT, bet_type TEXT, combination TEXT, payout_yen INTEGER, popularity_rank INTEGER)")
    for r in (rid, "202605040810", "202605040811"):
        c.execute("INSERT INTO races VALUES (?,?)", (r, day))
    c.executemany("INSERT INTO entries VALUES (?,?,?,?,?)", [(rid, *x) for x in rows])
    c.executemany("INSERT INTO payouts VALUES (?,?,?,?,NULL)", [(rid, "単勝", "1", 250), (rid, "複勝", "1", 110)])
    c.commit()
    c.close()


def test_bets_settle_runs_reads(tmp_path):
    reads = tmp_path / "reads" / "reads.jsonl"  # bets の隣(bets_path の既定の導き方)
    at = lambda h, m: datetime(2026, 10, 25, h, m, tzinfo=ub.JST)  # noqa: E731
    first = ur.validate(_payload(shape="前残り"), now=at(15, 0))
    best = ur.validate(_payload(shape="差し", horses={"1": "来る"}), now=at(15, 30))  # 発走前の最後 → 有効
    after = ur.validate(_payload(shape="前残り", horses={}), now=at(15, 50))  # 発走(15:45)の後 → 件数だけ
    marked = {**ur.validate(_payload(rid="202605040810", upset="固い"), now=at(10, 0)), "late": True}  # 記録の時の late
    pending = ur.validate(_payload(rid="202605040811", upset="固い"), now=at(10, 0))  # 結果がまだ無い
    withdraw = [ur.validate(_payload(rid="202605040809", upset="固い"), now=at(11, 0)),
                ur.validate(_payload(rid="202605040809", shape=None, horses={}), now=at(11, 5))]  # 取り消し
    for r in (first, best, after, marked, pending, *withdraw):
        ur.append(reads, r)
    jra = tmp_path / "k.db"
    _db(jra, RID, ROWS)
    posts = {RID: "2026-10-25T15:45:00+09:00"}
    out = bets_settle.run(tmp_path / "bets" / "bets.jsonl", {"jra": jra, "nar": tmp_path / "none.db"}, tmp_path / "bets" / "settled.json",
                          jra_lookup=lambda day: posts)
    assert out["bets"] == 0 and out["reads"] == {"reads": 7, "races": 2, "settled": 1, "late": 2}
    s = json.loads((tmp_path / "reads" / "settled.json").read_text(encoding="utf-8"))
    assert set(s["races"]) == {RID, "202605040811"} and s["late"] == {"jra": 2}
    a = s["races"][RID]
    assert a["id"] == best["id"] and a["settled"] and a["shape"]["hit"] is False and a["horses"][0]["hit"] is True and a["date"] == "2026-10-25"
    assert s["races"]["202605040811"]["settled"] is False


def test_bets_settle_without_reads_writes_nothing(tmp_path):
    out = bets_settle.run(tmp_path / "bets" / "bets.jsonl", {"jra": tmp_path / "none.db"}, tmp_path / "bets" / "settled.json")
    assert out["reads"] == {"reads": 0} and not (tmp_path / "reads").exists()


# ---- 購入の記録の発走時刻(設計 7 章) ----
def test_bet_post_time_reads_iso_and_plain():
    now = datetime(2026, 10, 25, 15, 30, tzinfo=ub.JST)
    base = {"rid": RID, "kind": "jra", "date": "2026-10-25", "bet_type": "単勝", "method": "通常", "nums": [3], "unit_yen": 100}
    for pt in ("2026-10-25T15:45:00+09:00", "2026-10-25 15:45", "2026-10-25T06:45:00+00:00"):
        rec = ub.validate({**base, "post_time": pt}, now=now)
        assert rec["post_time"] == "2026-10-25 15:45" and rec["minutes_to_post"] == 15, pt
    for pt in ("abc", "2026-10-25", None, 20261025):
        rec = ub.validate({**base, "post_time": pt}, now=now)
        assert rec["post_time"] is None and rec["minutes_to_post"] is None
