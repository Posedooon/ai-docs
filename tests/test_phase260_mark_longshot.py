"""phase260 印が人気薄を拾ったレースの 3連単 と、その馬の単勝・複勝(記述の道具)の決め。実データ・ネットワークなし。"""
from __future__ import annotations

import json
import sqlite3

import numpy as np
import pytest

import phase260_mark_longshot as q
import site_stats
from jvodds import db as jdb

POST = {"date": "2024-05-05", "post": "15:40", "n": 1}


def _at(hm: str) -> str:
    return f"2024-05-05T{hm}:00+09:00"


def _jv(rows):
    conn = sqlite3.connect(":memory:")
    conn.executescript(jdb.SCHEMA)
    conn.executemany("INSERT INTO odds_ts (race_id, data_kind, announced_at, fetched_at, horse_number, win_odds, win_flag, src_file, src_sha256) "
                     "VALUES (?,?,?,?,?,?,?,?,?)", [(rid, kind, at, at, n, o, f, "t", "0") for rid, kind, at, n, o, f in rows])
    return conn


def _runner(num, p3, odds=5.0, fin=None, p_win=None, win_ret=0.0, place_ret=0.0):
    return {"hid": f"h{num}", "num": num, "odds": odds, "p_top3": p3, "p_win": p_win, "fin": fin, "win_ret": win_ret, "place_ret": place_ret}


def _race(rid, p3s, fins, pays=None, have=("3連単",), p_wins=None, place=True, date="2024-05-05"):
    """馬番 n の確定の単勝は n + 1 倍(馬番の順 = 確定の人気の順)。勝った馬の単勝・3 着内の複勝だけ払戻がある。"""
    n = len(p3s)
    runners = []
    for i in range(n):
        odds = 2.0 + i
        runners.append(_runner(i + 1, p3s[i], odds=odds, fin=fins[i], p_win=(p_wins[i] if p_wins else 1.0 / n),
                               win_ret=odds if fins[i] == 1 else 0.0,
                               place_ret=(2.4 if fins[i] in (1, 2, 3) else 0.0) if place else None))
    return {"rid": rid, "date": date, "year": date[:4], "runners": runners, "pays": pays or {}, "have": set(have)}


P3 = [0.50, 0.45, 0.10, 0.12, 0.14, 0.16, 0.40, 0.60]  # 印の順は 8, 1, 2, 7


def test_bets12_same_as_site():
    p3 = {1: 0.10, 2: 0.55, 3: 0.40, 4: 0.40, 5: 0.70, 6: 0.05}
    order = q.model_order([_runner(n, v) for n, v in p3.items()])
    assert order[:4] == [5, 2, 3, 4]  # 同じ値は馬番の小さい方
    status, bets = site_stats.make_bets({str(n): {"top3": v} for n, v in p3.items()}, "3連単")
    assert status == site_stats.OK
    assert [tuple(str(h) for h in b) for b in q.bets12(order)] == bets
    assert len(set(q.bets12(order))) == q.POINTS == 12


def test_model_order_none():
    assert q.model_order([_runner(n, 0.3) for n in (1, 2, 3)]) is None
    assert q.model_order([_runner(1, 0.3), _runner(2, None), _runner(3, 0.2), _runner(4, 0.1)]) is None


def test_order_of_and_band():
    odds = {1: 2.0, 2: 4.0, 3: 4.0, 4: 8.0, 5: 20.0}
    assert q.order_of(odds) == [1, 2, 3, 4, 5]
    assert q.pop_of(q.order_of(odds)) == {1: 1, 2: 2, 3: 3, 4: 4, 5: 5}
    assert q.order_of({k: v for k, v in odds.items() if k != 5}) is None  # 4 頭
    assert q.order_of({n: 10.0 for n in range(1, 9)}) is None  # 1/オッズの和 0.8
    assert [q.band(k) for k in (7, 8, 9, 10, 12, 13, 18)] == [None, "8-9", "8-9", "10-12", "10-12", "13+", "13+"]


def test_race_cells_line():
    marks = [1, 2, 3, 4]
    pop7, pop8 = {1: 1, 2: 2, 3: 3, 4: 7}, {1: 1, 2: 2, 3: 3, 4: 8}
    assert q.race_cells(marks, pop7, "2022") == ["tri_all", "tri_all@2022", "tri_nopick8", "tri_pick6"]  # 7 番人気は線の外
    assert q.race_cells(marks, pop8, "2022") == ["tri_all", "tri_all@2022", "tri_pick8", "tri_pick8@2022", "tri_pick6"]
    assert q.race_cells(marks, {1: 10, 2: 2, 3: 3, 4: 4}, "2021") == [
        "tri_all", "tri_all@2021", "tri_pick8", "tri_pick8@2021", "tri_pick6", "tri_pick10", "tri_top2_8"]
    assert q.market_cells(marks, pop7) == ["mkt_all"]
    assert q.market_cells(marks, pop8) == ["mkt_all", "mkt_pick8"]


def test_horse_cells():
    marks = [1, 2, 3, 4]
    pop = {1: 5, 2: 6, 3: 8, 4: 13, 5: 7, 6: 9, 7: 11, 8: 14}
    assert q.horse_cells(marks, pop, 1, "2023") == []
    assert q.horse_cells(marks, pop, 2, "2023") == ["mark6"]
    assert q.horse_cells(marks, pop, 3, "2023") == ["mark6", "mark8", "mark8@2023", "m3_8", "mark_8-9"]
    assert q.horse_cells(marks, pop, 4, "2023") == ["mark6", "mark8", "mark8@2023", "m4_8", "mark_13+", "mark10"]
    assert q.horse_cells(marks, pop, 5, "2023") == []  # 印の外の 7 番人気
    assert q.horse_cells(marks, pop, 6, "2023") == ["unmark8", "unmark_8-9"]
    assert q.horse_cells(marks, pop, 7, "2023") == ["unmark8", "unmark_10-12"]
    assert q.horse_cells(marks, pop, 8, "2023") == ["unmark8", "unmark_13+"]


def test_cell_names():
    names = q.cell_names()
    assert len(names) == len(set(names)) == 52
    for _label, nm in q.MAINS:
        assert nm in names and all(f"{nm}@{y}" in names for y in q.YEARS)
    assert all(a in names and b in names for a, b in q.DIFFS)
    marks = [1, 2, 3, 4]
    for k in range(1, 19):  # 振り分けの名前はすべて一覧にある
        for y in q.YEARS:
            for num in (1, 2, 3, 4, 5):
                assert {f"{bt}:{nm}" for nm in q.horse_cells(marks, {num: k}, num, y) for bt in ("win", "place")} <= set(names)
            for i in range(4):
                pop = {m: (k if j == i else j + 1) for j, m in enumerate(marks)}
                assert set(q.race_cells(marks, pop, y)) | set(q.market_cells(marks, pop)) <= set(names)


def test_settle_tri():
    order4, starters = [5, 2, 3, 4], {1, 2, 3, 4, 5, 6}
    assert q.settle_tri(order4, {"2-5-4": 12340}, starters) == (12340, [12340], 0)
    assert q.settle_tri(order4, {"3-4-5": 99990}, starters) == (0, [], 0)  # ▲△ が一緒に来る組は 12 点に無い
    assert q.settle_tri(order4, {"5-2-1": 5000}, starters) == (0, [], 0)
    assert q.settle_tri(order4, {"5-2-3": 800}, starters - {4}) == (800 + 600, [800], 6)  # 走らなかった △ を含む 6 点は返還


def test_reading():
    assert q.reading(0.84, 1.30, 0.80, [0.9] * 4) == "C"  # 85% 未満
    assert q.reading(0.95, 0.99, 0.90, [0.9] * 4) == "C"  # 区間の上端が 100% 未満
    assert q.reading(0.85, 1.00, 0.80, [0.9] * 4) == "B"  # 境は C に入らない
    assert q.reading(1.20, 1.60, 0.89, [1.0] * 4) == "B"  # 1 本を除くと 90% 未満
    assert q.reading(1.20, 1.60, 0.95, [1.3, 1.2, 0.8, 0.8]) == "B"  # 85% 以上の年が 2 つ
    assert q.reading(0.99, 1.60, 0.95, [1.0] * 4) == "B"
    assert q.reading(1.00, 1.60, 0.90, [0.85, 0.85, 0.85, 0.5]) == "A"
    assert q.reading(1.00, 1.60, 0.90, [0.85, 0.85, None, 0.5]) == "B"
    assert q.reading(None, None, None, []) == "数えられない"


def test_cell_out_without_biggest():
    c = q.Cell()
    c.add("2024-01-06", "r1", 1200, 233300, [233300])
    c.add("2024-01-06", "r2", 1200, 0, [])
    c.add("2024-01-07", "r3", 1200, 3000, [1000, 2000])
    o = c.out()
    assert (o["n"], o["hit_units"], o["hit_tickets"], o["n_days"]) == (3, 2, 3, 2)
    assert o["roi"] == pytest.approx(236300 / 3600)
    assert o["roi_ex1"] == pytest.approx(3000 / 3600)  # 購入はそのまま、払戻から一番大きい 1 本を引く
    assert o["roi_ex3"] == 0
    assert o["max_hit"] == 233300 and o["top3"][0] == [233300, "2024-01-06", "r1"]
    assert o["max_hit_share"] == pytest.approx(233300 / 236300)
    assert o["lo"] <= o["roi"] <= o["hi"]
    assert q.Cell().out()["roi"] is None


def test_t10_odds_window():
    jv = _jv([("R", "1", _at("15:20"), 1, 9.9, "ok"),  # 20 分前
              ("R", "1", _at("15:27"), 1, 2.0, "ok"), ("R", "1", _at("15:27"), 2, 5.0, "cap"), ("R", "1", _at("15:27"), 3, 0.0, "x"),
              ("R", "1", _at("15:31"), 1, 1.5, "ok"),  # 9 分前(発走 15:40 のレースでは使わない)
              ("R", "4", _at("15:29"), 1, 1.1, "ok")])  # 中間でない区分(使わない)
    assert q.t10_odds(jv, "R", POST) == ({1: 2.0, 2: 5.0}, "ok")
    assert q.t10_odds(jv, "R", {**POST, "post": "15:50"}) == (None, "no_t10")  # 10 分前より 5 分を越えて古い
    assert q.t10_odds(jv, "X", POST) == (None, "no_t10")
    assert q.t10_odds(jv, "R", None) == (None, "no_post")
    assert q.t10_odds(jv, "R", {**POST, "n": 2}) == (None, "post_ambiguous")


def test_base_reason_and_key():
    p3, fins = [0.6, 0.5, 0.4, 0.3, 0.2], [2, 1, 3, 4, 5]
    s = _race("R", p3, fins, pays={("3連単", "2-1-3"): 4560})
    assert q.base_reason(s) is None and q.tri_key_check(s) is True
    assert q.base_reason(_race("R", p3, fins, have=("単勝",))) == "no_tri_rows"
    assert q.base_reason(_race("R", [0.6, 0.5, None, 0.3, 0.2], fins)) == "no_model"
    assert q.base_reason(_race("R", p3, fins, p_wins=[0.2, 0.2, 0.2, 0.2, 0.1])) == "model_field_mismatch"
    assert q.tri_key_check(_race("R", p3, fins, pays={("3連単", "1-2-3"): 4560})) is False
    assert q.tri_key_check(_race("R", p3, [1, 1, 3, 4, 5], pays={("3連単", "1-2-3"): 4560})) is None  # 同着


def test_version_order():
    s = _race("R", P3, [1, 3, 4, 5, 6, 7, 8, 2])
    t10 = {1: 2.0, 2: 3.0, 3: 4.0, 4: 5.0, 5: 6.0, 6: 7.0, 7: 8.0, 8: 3.5}
    full = _jv([("R", "1", _at("15:28"), n, o, "ok") for n, o in t10.items()] + [("R", "1", _at("15:28"), 9, 30.0, "ok")])
    assert q.version_order("t10", s, POST, full) == ([1, 2, 8, 3, 4, 5, 6, 7, 9], "ok")  # 走らなかった 9 番も人気に数える
    assert q.version_order("final", s, POST, full) == ([1, 2, 3, 4, 5, 6, 7, 8], "ok")
    short = _jv([("R", "1", _at("15:28"), n, o, "ok") for n, o in t10.items() if n != 8])
    assert q.version_order("t10", s, POST, short) == (None, "runner_without_odds")
    few = _jv([("R", "1", _at("15:28"), n, o, "ok") for n, o in t10.items() if n <= 4])
    assert q.version_order("t10", s, POST, few) == (None, "few_or_overround")
    assert q.version_order("t10", s, None, full) == (None, "no_post")


def test_decide_tally_counts(monkeypatch, tmp_path):
    monkeypatch.setattr(q, "JV_LOCK", tmp_path / "no.lock")
    a = _race("A", P3, [1, 3, 4, 5, 6, 7, 8, 2], pays={("3連単", "1-8-2"): 50000})
    b = _race("B", P3, [4, 5, 1, 2, 3, 6, 7, 8], pays={("3連単", "3-4-5"): 7000}, place=False)  # 発走時刻なし・複勝の行なし
    c = _race("C", [0.5, None, 0.3, 0.2, 0.1], [1, 2, 3, 4, 5])
    races = [a, b, c]
    t10 = {1: 2.0, 2: 3.0, 3: 4.0, 4: 5.0, 5: 6.0, 6: 7.0, 7: 8.0, 8: 3.5}  # 8 番は 10 分前には 3 番人気
    jv = _jv([("A", "1", _at("15:28"), n, o, "ok") for n, o in t10.items()])
    rows, st = q.decide(races, {"A": POST}, jv)
    assert st == {"races": 3, "model": 2, "tri": 2, "key_checked": 2, "key_ok": 2, "pop:t10": 1, "pop:final": 2, "t10:no_post": 1,
                  "no_model": 1, "t10:extra_horse": 0, "final:extra_horse": 0}
    assert rows[0]["marks"] == [8, 1, 2, 7] and rows[0]["order"] == {"t10": [1, 2, 8, 3, 4, 5, 6, 7], "final": [1, 2, 3, 4, 5, 6, 7, 8]}
    assert rows[1]["order"] == {"final": [1, 2, 3, 4, 5, 6, 7, 8]} and rows[2]["marks"] is None
    h = q.input_hash(rows)
    assert len(h) == 64 and h == q.input_hash(rows) and h != q.input_hash([{**rows[0], "marks": [1, 8, 2, 7]}, *rows[1:]])

    for ver in q.VERSIONS:  # 件数だけの回と精算の回で件数が同じ。件数だけの回は額を持たない
        dry, real = q.tally(races, rows, ver, False), q.tally(races, rows, ver, True)
        assert {k: (x.n, x.excluded) for k, x in dry.items()} == {k: (x.n, x.excluded) for k, x in real.items()}
        assert all(not x.stake and not x.ret and not x.hits for x in dry.values())

    f = q.tally(races, rows, "final", True)  # 確定の人気: ◎ の 8 番が 8 番人気
    assert [f[k].n for k in ("tri_all", "tri_pick8", "tri_top2_8", "tri_nopick8", "mkt_all", "mkt_pick8")] == [2, 2, 2, 0, 2, 2]
    o = f["tri_pick8"].out()
    assert (o["stake"], o["ret"], o["hit_units"], o["roi_ex1"]) == (2400, 50000, 1, 0)
    assert f["mkt_all"].out()["ret"] == 0  # 1〜4 番人気の 12 点に 1-8-2 は無い
    assert (f["win:mark8"].n, f["win:mark8"].excluded, sum(f["win:mark8"].ret.values())) == (2, 0, 0)
    assert (f["place:mark8"].n, f["place:mark8"].excluded, sum(f["place:mark8"].ret.values())) == (1, 1, 240)  # 8 番は A で 2 着
    assert (f["win:mark6"].n, f["place:mark6"].n, f["place:mark6"].excluded, f["win:unmark8"].n) == (4, 2, 2, 0)
    assert (f["win:m1_8"].n, f["win:mark_8-9"].n, f["win:mark10"].n) == (2, 2, 0)

    t = q.tally(races, rows, "t10", True)  # 10 分前の人気: △ の 7 番が 8 番人気、人気順の 12 点は 1・2・8・3
    assert [t[k].n for k in ("tri_all", "tri_pick8", "tri_top2_8", "mkt_all", "mkt_pick8")] == [1, 1, 0, 1, 1]
    assert t["mkt_all"].out()["ret"] == 50000
    assert (t["win:mark8"].n, t["win:m4_8"].n, t["win:m1_8"].n, sum(t["place:mark8"].ret.values())) == (1, 1, 0, 0)

    outs = {nm: x.out() for nm, x in f.items()}
    main = q.main_readings(outs)
    assert [m["cell"] for m in main.values()] == [nm for _l, nm in q.MAINS]
    assert main["1 全レースの 12 点"]["reading"] == "B" and main["3 拾った 8 番人気以下の馬の単勝"]["reading"] == "C"
    diffs = {f"{x} - {y}": q.p116.boot_diff(f[x].ret, f[x].stake, f[y].ret, f[y].stake, np.random.default_rng(0), 50) for x, y in q.DIFFS}
    assert all(isinstance(ln, str) for ln in q.brief({"versions": {v: {"main": main, "diffs": diffs} for v in q.VERSIONS}}))

    d = {"races": races, "model": {"model_races": 2, "beta": 6.0}, "loaded": {"races_max_date": "2024-05-05"}}
    cnt = q.counts_of(d, rows, st)
    back = json.loads(json.dumps(cnt, ensure_ascii=False))
    assert all(back[k] == cnt[k] for k in q.SAME_KEYS)  # counts.json に書いて読み直しても同じ(--run の照らし合わせ)
    assert cnt["n_cells"] == 52 and cnt["cells"]["final"]["place:mark8"] == [1, 1] and cnt["guards"]["G1 母集団・作り直し・β・日付"] is False
    assert all(isinstance(ln, str) for ln in q.brief_counts(cnt))


def test_guards():
    st = {"model": 100, "tri": 96, "key_checked": 90, "key_ok": 90, "pop:t10": 87, "pop:final": 96}
    sh = q.shares(st)
    assert sh["tri_rows"] == 0.96 and sh["tri_key"] == 1.0 and sh["t10"] == pytest.approx(87 / 96)
    model = {"model_races": q.EXPECT["model_races"], "beta": q.EXPECT["beta"]}
    d = {"races": [{"date": "2021-01-05"}] * q.EXPECT["races"], "model": model}
    assert all(q.guards(d, st).values())
    assert q.guards(d, {**st, "pop:t10": 80})["G4 発走 10 分前の単勝が取れたレース"] is False
    assert q.guards(d, {**st, "key_ok": 80})["G3 組番の書き方"] is False
    assert q.guards(d, {**st, "tri": 94})["G2 3連単 の払戻の行があるレース"] is False
    g1 = "G1 母集団・作り直し・β・日付"
    assert q.guards({**d, "model": {**model, "beta": 6.0}}, st)[g1] is False
    assert q.guards({**d, "races": d["races"][:-1]}, st)[g1] is False
    assert q.guards({**d, "races": d["races"][:-1] + [{"date": "2025-01-05"}]}, st)[g1] is False
    assert q.guards({**d, "races": []}, st)[g1] is False
