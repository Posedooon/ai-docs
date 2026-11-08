"""phase245 ばんえいの大きく売れた馬・ずっと 1 倍台の馬の前向きの記録(scripts/banei_sold.py)。"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

import banei_odds as bo
import banei_sold as bs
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
    r = bs.report(cfg, odds, nar, base, logs)
    assert r == {"ran": False, "sold_with_results": 1, "looks_done": []}
    cfg = {**CFG, "looks": [1]}
    r = bs.report(cfg, odds, nar, base, logs, now=lambda: datetime(2026, 11, 20, 9, 0, tzinfo=bs.JST))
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
    assert not bs.report(cfg, odds, nar, base, logs)["ran"]  # 同じ look は 2 回走らない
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
    assert bs.report({**CFG, "looks": [1, 2]}, odds, nar, base, logs)["look"] == 1  # この時点では 2 レース目の結果が無い
    conn = sqlite3.connect(nar)
    conn.execute("INSERT INTO payouts VALUES (?,?,?,?,NULL)", (rid2, "複勝", "3", 120))
    conn.commit()
    conn.close()
    r = bs.report({**CFG, "looks": [1, 2]}, odds, nar, base, logs)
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
