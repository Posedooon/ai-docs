"""phase245 ばんえいの大きく売れた馬・ずっと 1 倍台の馬の前向きの記録(scripts/banei_sold.py)。"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

import banei_odds as bo
import banei_sold as bs
import notify_counts as nc
import site_banei as sb

RID = "202665111001"  # 2026-11-10 帯広 1R(テストの中だけの架空のレース)
CFG = {**bs.load_config(), "count_from": "2026-11-09"}


def _snap(conn, rid, label, fetched, post, horses):
    cur = conn.execute("INSERT INTO snap (race_id, label, target_at, fetched_at, page_post_time, sale_state, sha256, body) "
                       "VALUES (?,?,?,?,?,?,?,?)", (rid, label, None, fetched, post, "不明", f"{rid}{label}{post}", b""))
    conn.executemany("INSERT INTO snap_win VALUES (?,?,?,?,?,?,?)",
                     [(cur.lastrowid, n, o, None, None, None, sc) for n, (o, sc) in horses.items()])


def _odds_db(path: Path, races: dict) -> Path:
    """races = {rid: [(label, 'HH:MM:SS' 取った時刻, 'HH:MM' 発走, {馬番: (単勝, 取消)}), ...]}"""
    conn = sqlite3.connect(path)
    conn.executescript(bo.SCHEMA)
    for rid, snaps in races.items():
        day = bs.rid_date(rid)
        for label, at, post, horses in snaps:
            _snap(conn, rid, label, f"{day}T{at}+09:00", post, horses)
    conn.commit()
    conn.close()
    return path


def _std(rid=RID, post="14:30", m60_at="13:30:20", m5_at="14:25:10"):
    """1 番 80→15(売れた)・2 番 ずっと 1 倍台・3 番 5→5・4 番 取消(5 分前)。"""
    return {rid: [
        ("m60", m60_at, post, {1: (80.0, 0), 2: (1.5, 0), 3: (5.0, 0), 4: (9.0, 0)}),
        ("m30", "14:00:10", post, {1: (40.0, 0), 2: (1.6, 0), 3: (5.0, 0), 4: (9.0, 0)}),
        ("m5", m5_at, post, {1: (15.0, 0), 2: (1.4, 0), 3: (5.0, 0), 4: (None, 1)}),
    ]}


def _nar_db(path: Path, finish: dict, pays: list, rid=RID, entries=True) -> Path:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE payouts (race_id TEXT, bet_type TEXT, combination TEXT, payout_yen INTEGER, popularity_rank INTEGER)")
    conn.executemany("INSERT INTO payouts VALUES (?,?,?,?,NULL)", [(rid, *p) for p in pays])
    if entries:
        conn.execute("CREATE TABLE entries (race_id TEXT, horse_number INTEGER, finish_position INTEGER, win_odds REAL)")
        conn.executemany("INSERT INTO entries VALUES (?,?,?,?)", [(rid, n, f, o) for n, (f, o) in finish.items()])
    conn.commit()
    conn.close()
    return path


def _ledger(tmp_path, rows=None, name="ledger.md"):
    """仮の台帳。rows を省くと、今の 6 つの sha で作った登録の行 1 つ(守りが通る形)。"""
    now = {p: hashlib.sha256((bs.ROOT / p).read_bytes()).hexdigest() for p in bs.GUARDED}
    lines = ["| 日 | 種 | 内容 |"]
    for date, shas in (rows if rows is not None else [("2026-11-24", {})]):
        cells = " ".join(f"`{p}` {v}" for p, v in {**now, **shas}.items() if v)
        lines.append(f"| {date} | 記述(A2) | **{bs.GUARD_MARK}** {cells} | — |")
    p = tmp_path / name
    p.write_bytes("\r\n".join(lines).encode("utf-8") + b"\n")
    return p


def _ready(tmp_path):
    """結果がそろい、look 1 に届いている report の入力。"""
    odds = _odds_db(tmp_path / "o.db", _std())
    nar = _nar_db(tmp_path / "n.db", {1: (2, 15.2), 2: (1, 1.4), 3: (3, 5.1)}, [("複勝", "1", 330)])
    return {**CFG, "looks": [1]}, odds, nar, tmp_path / "b", tmp_path / "l"


def _views(tmp_path, races, name="o.db"):
    conn = bs.open_snapshot(_odds_db(tmp_path / name, races))
    try:
        return bs.race_views(conn, CFG)
    finally:
        conn.close()


def test_classify(tmp_path):
    v = _views(tmp_path, _std())[RID]
    assert v["valid"]
    h = {x["num"]: x for x in v["horses"]}
    assert set(h) == {1, 2, 3}  # 5 分前の取消は入れない
    assert h[1]["sold"] and not h[1]["keep"] and abs(h[1]["ratio"] - 15 / 80) < 1e-9
    assert h[2]["keep"] and not h[2]["sold"] and h[2]["pop5"] == 1
    assert not h[3]["sold"] and not h[3]["keep"] and h[3]["band"] == "5-10"
    assert abs(sum(x["mtop3"] for x in h.values()) - 3.0) < 1e-9


def test_keep_needs_every_recorded_point_below_2(tmp_path):
    races = _std()
    races[RID][1][3][2] = (2.0, 0)  # 30 分前に 2.0 倍
    assert not {x["num"]: x for x in _views(tmp_path, races)[RID]["horses"]}[2]["keep"]


def test_keep_skips_missing_snap_but_not_missing_horse(tmp_path):
    races = _std()
    races[RID] = [s for s in races[RID] if s[0] != "m30"]  # 30 分前の記録そのものが無い → 飛ばして K のまま
    assert {x["num"]: x for x in _views(tmp_path, races)[RID]["horses"]}[2]["keep"]
    races = _std()
    del races[RID][1][3][2]  # 30 分前の記録はあるのに 2 番の単勝が無い → K にしない
    assert not {x["num"]: x for x in _views(tmp_path, races, "o2.db")[RID]["horses"]}[2]["keep"]


def test_keep_requires_m60_and_m5(tmp_path):
    cfg = {**CFG, "keep_required": ["m60", "m5", "m20"]}  # 必須の時点が無ければ K にしない(設定どおりに効く)
    conn = bs.open_snapshot(_odds_db(tmp_path / "o.db", _std()))
    try:
        assert not {x["num"]: x for x in bs.race_views(conn, cfg)[RID]["horses"]}[2]["keep"]
    finally:
        conn.close()


def test_time_window(tmp_path):
    assert _views(tmp_path, _std(m60_at="13:50:00"))[RID]["why"] == "60分前の時刻が窓の外"
    assert _views(tmp_path, _std(m5_at="14:15:00"), "o2.db")[RID]["why"] == "5分前の時刻が窓の外"


def test_post_time_change_uses_same_post(tmp_path):
    races = _std()
    races[RID] = [s for s in races[RID] if s[0] != "m5"] + [("m5", "14:35:00", "14:40", {1: (15.0, 0), 2: (1.4, 0), 3: (5.0, 0)})]
    assert _views(tmp_path, races)[RID]["why"] == "60分前なし(同じ発走時刻)"
    races[RID].append(("m60", "13:40:00", "14:40", {1: (70.0, 0), 2: (1.5, 0), 3: (5.0, 0)}))
    v = _views(tmp_path, races, "o2.db")[RID]
    assert v["valid"] and {x["num"]: x for x in v["horses"]}[1]["o60"] == 70.0


def test_count_from_and_track(tmp_path):
    races = {**_std(rid="202665110801"), **_std(rid="202644111001")}  # 11/08 は範囲の前、44 は帯広でない
    assert _views(tmp_path, races) == {}


def test_counts_reads_no_finish(tmp_path):
    odds = _odds_db(tmp_path / "o.db", _std())
    nar = _nar_db(tmp_path / "n.db", {}, [("複勝", "1", 300)], entries=False)  # entries の表が無くても counts は動く
    c = bs.counts(CFG, odds, nar)
    assert (c["valid_races"], c["sold"], c["keep"], c["compare"], c["sold_with_results"]) == (1, 1, 1, 2, 1)


def test_report_gate_and_once(tmp_path):
    odds = _odds_db(tmp_path / "o.db", _std())
    nar = _nar_db(tmp_path / "n.db", {1: (2, 15.2), 2: (1, 1.4), 3: (None, 5.1), 4: (None, None)},
                  [("単勝", "2", 140), ("複勝", "1", 330), ("複勝", "2", 110), ("複勝", "3", 150)])
    cfg = {**CFG, "looks": [2]}
    base, logs = tmp_path / "b", tmp_path / "l"
    g = {"ledger": _ledger(tmp_path), "misses": tmp_path / "m.jsonl"}
    r = bs.report(cfg, odds, nar, base, logs, **g)
    assert r == {"ran": False, "sold_with_results": 1, "looks_done": []}
    cfg = {**CFG, "looks": [1]}
    r = bs.report(cfg, odds, nar, base, logs, now=lambda: datetime(2026, 11, 20, 9, 0, tzinfo=bs.JST), **g)
    assert r["ran"] and r["look"] == 1
    s = r["table"]["S 大きく売れた馬"]
    assert (s["n"], s["top3"], s["place_roi"], s["win_roi"]) == (1, 1, 330.0, 0.0)
    c = r["table"]["C 比べ(S でない馬)"]
    assert (c["n"], c["top3"], c["win"]) == (2, 1, 1)  # 3 番の競走中止は外れ、複勝 150 の行があっても払わない
    assert c["place_roi"] == 55.0
    k = r["table"]["K ずっと 1 倍台"]
    assert (k["n"], k["top3"], k["exp_b"]) == (1, 1, None)  # K の比べ(5 分前 1 倍台で K でない馬)がいない
    assert (logs / "report_1.json").exists()
    assert json.loads((base / "report_runs.jsonl").read_text(encoding="utf-8").splitlines()[0])["look"] == 1
    assert not bs.report(cfg, odds, nar, base, logs, **g)["ran"]  # 同じ look は 2 回走らない
    assert "after_prev_look" not in r


def test_second_look_has_after_part(tmp_path):
    rid2 = "202665111101"
    odds = _odds_db(tmp_path / "o.db", {**_std(), **_std(rid=rid2)})
    conn = sqlite3.connect(_nar_db(tmp_path / "n.db", {1: (2, 15.2), 2: (1, 1.4), 3: (3, 5.1)}, [("複勝", "1", 330)]))
    conn.executemany("INSERT INTO entries VALUES (?,?,?,?)", [(rid2, 1, 5, 15.0), (rid2, 2, 1, 1.4), (rid2, 3, 2, 5.0)])
    conn.commit()
    conn.close()
    base, logs = tmp_path / "b", tmp_path / "l"
    nar = tmp_path / "n.db"
    g = {"ledger": _ledger(tmp_path), "misses": tmp_path / "m.jsonl"}
    assert bs.report({**CFG, "looks": [1, 2]}, odds, nar, base, logs, **g)["look"] == 1  # この時点では 2 レース目の結果が無い
    conn = sqlite3.connect(nar)
    conn.execute("INSERT INTO payouts VALUES (?,?,?,?,NULL)", (rid2, "複勝", "3", 120))
    conn.commit()
    conn.close()
    r = bs.report({**CFG, "looks": [1, 2]}, odds, nar, base, logs, **g)
    assert r["look"] == 2 and r["table"]["S 大きく売れた馬"]["n"] == 2
    a = r["after_prev_look"]
    assert (a["prev_look"], a["prev_last_race_id"], a["races"]) == (1, RID, 1)
    assert (a["table"]["S 大きく売れた馬"]["n"], a["table"]["S 大きく売れた馬"]["top3"]) == (1, 0)


def test_exp_b_none_when_band_missing():
    g = [{"band": "20-", "top3": 1}]
    assert bs._exp_b(g, [{"band": "0-3", "top3": 1}]) is None
    assert bs._exp_b(g, [{"band": "20-", "top3": 1}, {"band": "20-", "top3": 0}]) == 0.5


def test_market_top3_same_as_site():
    odds = {1: 1.4, 2: 4.6, 3: 15.0, 4: 33.2, 5: 80.1}
    a, b = bs.market_top3(odds), sb.market_top3(odds)
    assert a.keys() == b.keys() and all(abs(a[k] - b[k]) < 1e-12 for k in a)


# ---- phase316 版の守り(設計 reports/phase316_banei_sold_guard_design.md 5 章の 1〜5。6 は台帳の行と同じコミットで足す)----

def test_guard_mismatch_stops_report_before_look(tmp_path):
    """照らす相手の sha が 1 つでも登録と違うのに report が表・report_runs・logs を書いたら落ちる(look を使ってしまう)。"""
    cfg, odds, nar, base, logs = _ready(tmp_path)
    led = _ledger(tmp_path, [("2026-11-24", {"src/keiba_ai/results_rules.py": "0" * 64})])
    r = bs.report(cfg, odds, nar, base, logs, ledger=led, misses=tmp_path / "m.jsonl")
    assert not r["ran"] and [d["path"] for d in r["guard"]["diff"]] == ["src/keiba_ai/results_rules.py"]
    assert not base.exists() and not logs.exists()


def test_guard_miss_trace_stops_report_even_if_now_matches(tmp_path):
    """合わなかった日の跡(guard_misses)を report が見なくなったら落ちる(直して戻すと素通りする)。"""
    cfg, odds, nar, base, logs = _ready(tmp_path)
    led, misses = _ledger(tmp_path), tmp_path / "m.jsonl"
    g = bs.check_guard(led)
    assert g["ok"]
    bs.note_guard_miss({**g, "ok": False}, misses)
    r = bs.report(cfg, odds, nar, base, logs, ledger=led, misses=misses)
    assert not r["ran"] and r["guard"]["misses"] == 1 and not base.exists() and not logs.exists()


def test_guard_compares_with_last_row_only(tmp_path):
    """古い登録の行と今が合えば通すようになったら落ちる(前の版に戻した物を通す)。"""
    led = _ledger(tmp_path, [("2026-11-24", {}), ("2026-12-01", {"scripts/banei_odds.py": "a" * 64})])
    g = bs.check_guard(led)
    assert not g["ok"] and g["row_date"] == "2026-12-01"
    assert [(d["path"], d["registered"]) for d in g["diff"]] == [("scripts/banei_odds.py", "a" * 64)]


def test_guard_row_needs_all_six_shas(tmp_path):
    """印はあるが 6 つの sha がそろわない行(説明文)を登録の行に数えるようになったら落ちる。"""
    led = _ledger(tmp_path, [("2026-11-24", {}), ("2026-12-01", {"config/banei_sold.json": None})])
    assert bs.check_guard(led) == {"ok": True, "row_date": "2026-11-24", "diff": [], "why": None}
    only_prose = _ledger(tmp_path, [("2026-12-01", {"config/banei_sold.json": None})], "l2.md")
    assert not bs.check_guard(only_prose)["ok"]


def test_missing_ledger_counts_still_counts_and_digest_marks_unknown(tmp_path, monkeypatch):
    """台帳が無いとき counts が落ちる、または朝のまとめが跡を残さず数を出したら落ちる(合わないのに黙る)。"""
    odds = _odds_db(tmp_path / "o.db", _std())
    nar = _nar_db(tmp_path / "n.db", {}, [("複勝", "1", 300)], entries=False)
    misses, real = tmp_path / "logs" / "m.jsonl", bs.counts
    c = real(CFG, odds, nar, ledger=tmp_path / "none.md", misses=misses)
    assert (c["valid_races"], c["sold"], c["sold_with_results"]) == (1, 1, 1) and not c["guard"]["ok"]
    assert not misses.exists()  # counts は跡を書かない(書くのは朝のまとめと手の counts)
    monkeypatch.setattr(bs, "counts", lambda **k: c)
    monkeypatch.setattr(bs, "LEDGER", tmp_path / "none.md")
    monkeypatch.setattr(bs, "GUARD_MISSES", misses)
    res = nc.run(datetime(2026, 11, 25, 6, 0, tzinfo=bs.JST), tmp_path / "out.json", {"banei_sold": nc.banei_sold})
    item = res["items"]["banei_sold"]
    assert "parts" not in item and "error" in item
    assert len(misses.read_text(encoding="utf-8").splitlines()) == 1


def test_guard_trace_is_written_before_config_and_db_reads(tmp_path, monkeypatch):
    """守りの確かめが設定・DB の読みより後に戻り、読みが落ちた日に跡が残らなくなったら落ちる(直して戻すと 50 頭の表が通る)。
    5 章の 1〜6 に足す 7 本目: 11/20 の全体レビュー C2 の壊れ方は、1〜6 のどれでも落ちないため。"""
    misses = tmp_path / "logs" / "m.jsonl"
    monkeypatch.setattr(bs, "LEDGER", _ledger(tmp_path, [("2026-11-24", {"src/keiba_ai/results_rules.py": "0" * 64})]))
    monkeypatch.setattr(bs, "GUARD_MISSES", misses)

    def locked(*a, **k):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(bs, "load_config", locked)
    monkeypatch.setattr(bs, "open_snapshot", locked)
    res = nc.run(datetime(2026, 11, 25, 6, 0, tzinfo=bs.JST), tmp_path / "out.json", {"banei_sold": nc.banei_sold})
    assert "error" in res["items"]["banei_sold"]
    with pytest.raises(sqlite3.OperationalError):
        bs.main(["counts"])
    assert len(misses.read_text(encoding="utf-8").splitlines()) == 2  # 朝のまとめと手の counts で 1 行ずつ


def test_real_ledger_last_row_matches_current_six():
    """照らす相手の 6 つのどれかを、台帳に新しい登録の行を足さずに直したら落ちる(本物の台帳の最後の行と今のファイル)。"""
    g = bs.check_guard()
    assert g["ok"], g
