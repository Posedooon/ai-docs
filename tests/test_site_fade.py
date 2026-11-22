"""phase117 平場の消し候補(scripts/site_fade.py)。作った例で、R の判定が phase116 と一致・1〜3 番人気以外と R < 2 に出ない・人気が無ければ出ない。"""
from __future__ import annotations

import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

import json  # noqa: E402

import phase109_prev_decompose as p109  # noqa: E402
import phase114_nar_transfer as p114  # noqa: E402
import phase116_payout_explore as p116  # noqa: E402
import phase141_buried_three as p141  # noqa: E402
import site_fade as sf  # noqa: E402
import site_soon  # noqa: E402


class _Race:
    def __init__(self, distance):
        self.distance = distance


class _Gidx:
    """graded_trends.Index の代わり: prev_of → (日付, rid, 着順)、prun[(hid, rid)] = (騎手, 通過, 頭数, 人気, 着差)、races[rid]。"""

    def __init__(self):
        self.prev = {"h1": ("2026-07-01", "r0", 1), "h2": ("2026-09-20", "r1", 8), "h3": None}
        self.prun = {("h1", "r0"): ("j", "1-1-1-1", 12, 1, "0.0"), ("h2", "r1"): ("j", "5-5-6-7", 14, 2, "2.9")}
        self.races = {"r0": _Race(1600), "r1": _Race(2000)}

    def prev_of(self, hid, date):
        return self.prev.get(hid)


def test_central_matches_phase116_definitions():
    row = {"date": "2026-10-20"}
    sig = {"info": {"h1": {"pop": 1, "grp": "前"}, "h2": {"pop": 2, "grp": "中"}, "h3": {"pop": 4, "grp": "前"}}}
    out = sf.central(row, _Gidx(), sig, conns=[])
    base = lambda en: {k: v for k, v in en["R"].items() if k != "R9"}  # noqa: E731
    # h1: 前・前走逃げ勝ち(111 日前、365 日以内)・休み明け ≥ 90 → R1 R2 R4 = 3 → 消し候補
    assert base(out["h1"]) == {"R1": True, "R2": True, "R3": None, "R4": True} and out["h1"]["fade"] is True and out["h1"]["sum"] == 3
    # h2: 前走 8 着・着差 2.9 秒 × 2000m(閾値 2.0 × 2000/1600 = 2.5)→ 大敗。前でない・30 日 → R3 だけ = 1 → 出ない
    assert base(out["h2"]) == {"R1": False, "R2": False, "R3": True, "R4": False} and out["h2"]["fade"] is False
    # h3: 前走なし → R2〜R4 None、R1 だけ。4 番人気なので人気の条件でも出ない
    assert base(out["h3"]) == {"R1": True, "R2": None, "R3": None, "R4": None} and out["h3"]["fade"] is False
    # A1 の予想が無い → R9 は None、上がりの DB が無い → up は None
    assert all(out[k]["R"]["R9"] is None and out[k]["up"] is None for k in out)
    # phase116 の関数と同じ結果(定義を二重に持たない)
    pv111, pv110, gap = sf.pv_from_prev("2026-07-01", "2026-10-20", 1, "1-1-1-1", "0.0", 1600)
    assert p116.r_flags(True, 0, pv111, pv110, gap, None, None, False) == base(out["h1"])


def _l3f_conn():
    c = sqlite3.connect(":memory:")
    c.executescript("""
    CREATE TABLE entries (race_id TEXT, horse_id TEXT, finish_position INTEGER, final_3f REAL);
    INSERT INTO entries VALUES ('r0', 'h1', 1, 35.5), ('r0', 'x1', 2, 34.0), ('r0', 'x2', 3, 34.5), ('r0', 'x3', 4, 34.8),
                               ('r1', 'h2', 8, 33.0), ('r1', 'y1', 1, 36.0);
    """)
    return c


def test_central_r9_and_up():
    """phase144: R9(H105)= 1〜2 番人気で A1 の勝率が一意の最大、上がり好走(H103)= 前走 3着内で上がり 3 位以内。"""
    row = {"date": "2026-10-20", "a1": ({"probs_json": json.dumps({"h1": {"win": 0.30}, "h2": {"win": 0.20}, "h3": {"win": 0.10}})}, "pre")}
    sig = {"info": {"h1": {"pop": 1, "grp": "前"}, "h2": {"pop": 2, "grp": "中"}, "h3": {"pop": 4, "grp": "前"}}}
    out = sf.central(row, _Gidx(), sig, conns=[_l3f_conn()])
    assert out["h1"]["R"]["R9"] is True and out["h1"]["sum"] == 4 and "R9" in out["h1"]["hits"]
    assert out["h2"]["R"]["R9"] is False and out["h3"]["R"]["R9"] is False  # 4 番人気は False
    # h1: 前走 1 着、上がり 35.5 は 4 位(34.0・34.5・34.8 より遅い)→ False。h2: 前走 8 着 → None
    assert out["h1"]["up"] is False and out["h2"]["up"] is None
    assert "上がり好走" not in sf.tag_html(out["h1"], lambda s: s)


class _GidxPrev:
    """前走だけの graded_trends.Index の代わり(通過・着差・距離は無い)。"""

    def __init__(self, prev):
        self.prev, self.prun, self.races = prev, {}, {}

    def prev_of(self, hid, date):
        return self.prev.get(hid)


def _crowd(n: int) -> dict:
    """n 頭のうち a1・a2 の 2 頭だけが上がり好走(前走 1・2 着で上がり 1・2 位)の中央のレース。"""
    c = sqlite3.connect(":memory:")
    c.executescript("""
    CREATE TABLE entries (race_id TEXT, horse_id TEXT, finish_position INTEGER, final_3f REAL);
    INSERT INTO entries VALUES ('r0', 'a1', 1, 34.0), ('r0', 'a2', 2, 34.2), ('r0', 'x1', 4, 35.0), ('r0', 'x2', 5, 35.5);
    """)
    keys = [f"a{i}" for i in range(1, n + 1)]
    gidx = _GidxPrev({"a1": ("2026-11-01", "r0", 1), "a2": ("2026-11-01", "r0", 2)})
    sig = {"info": {k: {"pop": i + 1, "grp": "中"} for i, k in enumerate(keys)}}
    return sf.central({"date": "2026-11-23"}, gidx, sig, conns=[c])


def test_central_up_crowded_at_four_tenths_hides_tag_but_keeps_up():
    """5 頭中 2 頭(4 割ちょうど)なら札を出さず、判定の up は残す。境目を「4 割より多い」に変えるか、up を書き換えたら落ちる
    (ワイドの自動購入と 12/27 の数え直しは up を読む)。"""
    out = _crowd(5)
    assert out["a1"]["up"] is True and out["a2"]["up"] is True
    assert all(en.get("up_crowded") for en in out.values())
    assert "上がり好走" not in sf.tag_html(out["a1"], lambda s: s) and sf.up_keys(out) == []


def test_central_up_below_four_tenths_shows_tag():
    """6 頭中 2 頭(4 割未満)なら今までどおり札が出る。線を下げるか、いつも外す形にしたら落ちる。"""
    out = _crowd(6)
    assert not any(en.get("up_crowded") for en in out.values())
    assert "上がり好走" in sf.tag_html(out["a1"], lambda s: s) and sorted(sf.up_keys(out)) == ["a1", "a2"]


def test_central_h116_checked_label():
    """phase163 H116(11/02): 中央の 1〜3 番人気で R2・R3・R4 のうち 2 つ以上の馬だけ「2014〜19年で来にくい」。R1・R9 で届いた消し候補は(探索)のまま。"""
    row = {"date": "2026-10-20"}
    sig = {"info": {"h1": {"pop": 1, "grp": "前"}, "h2": {"pop": 2, "grp": "中"}, "h3": {"pop": 4, "grp": "前"}}}
    out = sf.central(row, _Gidx(), sig, conns=[])
    # h1: R2・R4(+ R1)→ H116 の形。h2: R3 だけ。h3: 4 番人気
    assert out["h1"]["checked"] is True and out["h2"]["checked"] is False and out["h3"]["checked"] is False
    t = sf.tag_html(out["h1"], lambda s: s)
    assert f"人気ほど来ない: 先行しそう・前走逃げ切り・休み明け({sf.CHECK_LABEL})</span>" in t and sf.CHECK_NOTE in t and "R=" not in t
    assert out["h1"]["reason"] == f"先行しそう・前走逃げ切り・休み明け({sf.CHECK_LABEL})" and out["h2"]["reason"] == "前走大敗"
    # R1 + R2 + R9 の 1 番人気: 消し候補だが R2〜R4 は 1 つ → 付けない
    en = sf.entry({"R1": True, "R2": True, "R3": False, "R4": False, "R9": True}, sf.NAMES_JRA, 1)
    en["checked"] = sf.past_checked(en["R"], 1)
    t2 = sf.tag_html(en, lambda s: s)
    assert en["fade"] and not en["checked"] and "人気ほど来ない: 先行しそう・前走逃げ切り・買われすぎの本命</span>" in t2 and sf.CHECK_NOTE not in t2
    assert sf.past_checked({"R2": True, "R3": True}, 3) and sf.past_checked({"R3": True, "R4": True}, 1)
    assert not sf.past_checked({"R2": True, "R3": True}, 4) and not sf.past_checked({"R2": True, "R4": True}, None)
    assert not sf.past_checked({"R2": True, "R3": None, "R4": False}, 1)
    # phase228: 含む印は 1 語にまとめ、含まれる印の位置に書く(先行争い ⊃ 先行しそう、転入のシルバーステート産駒 ⊃ 転入)
    assert sf.fade_reason({"hits": ["R1", "R3", "R7"]}) == "先行争い・前走大敗"
    assert sf.fade_reason({"hits": ["R5", "R6", "R8"]}) == "転入のシルバーステート産駒・休み明け2走目"
    assert sf.fade_reason({"hits": ["R7"]}) == "先行争い" and sf.fade_reason({}) == ""


def test_r9_and_model_top_rules():
    assert sf.r9_flag(1, "a", "a") is True and sf.r9_flag(2, "a", "a") is True
    assert sf.r9_flag(3, "a", "a") is False and sf.r9_flag(1, "a", "b") is False
    assert sf.r9_flag(None, "a", "a") is None and sf.r9_flag(1, "a", None) is None
    assert sf.model_top({"a": {"win": 0.3}, "b": {"win": 0.2}}) == "a"
    assert sf.model_top({"a": {"win": 0.3}, "b": {"win": 0.3}}) is None  # 同じ最大
    assert sf.model_top({"a": {"win": 0.3}, "b": {}}) is None  # 値の無い馬
    assert sf.model_top({"a": {"win": 0.3}, "b": {"win": 0.2}}) == p141.model_top_horse({("r", "a"): 0.3, ("r", "b"): 0.2}, "r", ["a", "b"])


def test_up_good_matches_phase109_c3():
    assert sf.up_good(1, 3) is True and sf.up_good(3, 1) is True
    assert sf.up_good(2, 4) is False
    assert sf.up_good(4, 1) is None and sf.up_good(None, 1) is None and sf.up_good(1, None) is None
    ranks = sf.l3f_rank_map([_l3f_conn()], ["r0"])["r0"]
    assert ranks == p109.l3f_ranks([{"horse_id": h, "finish_position": f, "final_3f": t}
                                    for h, f, t in [("h1", 1, 35.5), ("x1", 2, 34.0), ("x2", 3, 34.5), ("x3", 4, 34.8)]])


def test_is_fade_needs_pop_and_two_materials():
    assert sf.is_fade(1, 2) and sf.is_fade(3, 5)
    assert not sf.is_fade(4, 5) and not sf.is_fade(None, 5) and not sf.is_fade(1, 1)


def test_card_needs_three_forms():
    """カードの札の境目(形 3 つ)を 2 に戻すと、1 番人気の約 4 割に付く元の形に戻って落ちる。"""
    e = lambda s: s  # noqa: E731
    assert not sf.card_extra({1: {"fade": True, "pop": 1, "sum": 2}}, e)
    assert sf.CARD_LABEL in sf.card_extra({1: {"fade": True, "pop": 1, "sum": 3}}, e)[0]


def _nar_conn():
    c = sqlite3.connect(":memory:")
    c.executescript("""
    CREATE TABLE races (race_id TEXT, date TEXT, track_code TEXT, distance_m INTEGER);
    CREATE TABLE entries (race_id TEXT, horse_id TEXT, horse_number INTEGER, passing_order TEXT, finish_position INTEGER,
                          time REAL, win_odds REAL, jockey_name TEXT);
    INSERT INTO races VALUES ('n1', '2026-06-01', '44', 1400), ('n2', '2026-10-01', '44', 1400);
    INSERT INTO entries VALUES ('n1', 'a', 1, '1-1-1', 1, 90.0, 2.0, 'J1'), ('n1', 'b', 2, '8-8-8', 9, 93.5, 10.0, 'J2'),
                               ('n2', 'b', 3, '2-2-2', 2, 91.0, 3.0, 'J2'), ('n2', 'c', 4, '1-1-1', 1, 90.5, 2.5, 'J3');
    """)
    return c


def test_nar_flags(monkeypatch):
    monkeypatch.setattr(sf, "ROOT", Path("/nonexistent"))  # 中央の DB は読まない(転入の判定は None)
    r = {"race_date": "2026-10-20", "formation": {"rank3": {1: 1, 2: 2, 3: 3}, "n_front": 3},
         "horses": [{"horse_number": 1, "horse_id": "a"}, {"horse_number": 2, "horse_id": "b"},
                    {"horse_number": 3, "horse_id": "c", "lore_adj": [{"label": "転入・シルバーステート産駒"}]}, {"horse_number": 4, "horse_id": "d"}]}
    sig = {"info": {1: {"pop": 1, "grp": "前"}, 2: {"pop": 2, "grp": "中"}, 3: {"pop": 3, "grp": "後"}, 4: {"pop": 4, "grp": None}}}
    out = sf.nar(r, _nar_conn(), sig)
    a = out[1]["R"]  # 前・前走(6/1)逃げ勝ち・休み明け 141 日・逃げ候補 3 頭以上 → R1 R2 R4 R7
    assert a["R1"] and a["R2"] and a["R4"] and a["R7"] and a["R3"] is None and a["R5"] is False and out[1]["fade"]
    b = out[2]["R"]  # 直前は 10/1 の 2 着(19 日前)→ R2 False・R3 None・R4 False
    assert b["R1"] is False and b["R2"] is False and b["R3"] is None and b["R4"] is False and not out[2]["fade"]
    assert out[4]["R"]["R1"] is None and out[4]["sum"] == 0 and not out[4]["fade"]
    assert out[3]["R"]["R6"] is None  # 転入馬でない(中央の走が読めない)と R6 は判定しない
    assert "人気ほど来ない: 先行争い・前走逃げ切り・休み明け</span>" in sf.tag_html(out[1], lambda s: s) and sf.tag_html(out[2], lambda s: s) == ""
    assert out[1]["reason"] == "先行争い・前走逃げ切り・休み明け"  # 地方も直前の画面の理由を持つ(phase228)
    assert sf.CARD_LABEL in sf.card_extra(out, lambda s: s)[0] and not sf.card_extra({2: out[2]}, lambda s: s)
    # phase144 R8(H104): b は前々走 6/1 → 前走 10/1(122 日)→ 今回 19 日 → 休み明け 2 走目。a は走が 1 つ → None
    assert out[2]["R"]["R8"] is True and out[2]["sum"] == 1 and not out[2]["fade"]
    assert out[1]["R"]["R8"] is None
    assert out[2]["R"]["R8"] == p141.j_rest2(["2026-06-01", "2026-10-01"], "2026-10-20", sf.NAR_FROM)
    # 上がりの列が無い DB では上がり好走は None(サイトは止めない)
    assert all(en["up"] is None for en in out.values())


def test_nar_up_and_r8_rules(monkeypatch):
    monkeypatch.setattr(sf, "ROOT", Path("/nonexistent"))
    c = sqlite3.connect(":memory:")
    c.executescript("""
    CREATE TABLE races (race_id TEXT, date TEXT, track_code TEXT, distance_m INTEGER);
    CREATE TABLE entries (race_id TEXT, horse_id TEXT, horse_number INTEGER, passing_order TEXT, finish_position INTEGER,
                          time REAL, win_odds REAL, jockey_name TEXT, final_3f REAL);
    INSERT INTO races VALUES ('n0', '2023-09-01', '44', 1400), ('n1', '2026-09-01', '44', 1400), ('n2', '2026-10-01', '44', 1400);
    INSERT INTO entries VALUES ('n1', 'a', 1, '5-5-5', 2, 90.0, 2.0, 'J1', 37.0), ('n1', 'z1', 2, '1-1-1', 1, 89.8, 3.0, 'J2', 38.5),
                               ('n1', 'z2', 3, '3-3-3', 3, 90.3, 5.0, 'J3', 38.0), ('n1', 'z3', 4, '9-9-9', 9, 92.0, 30.0, 'J4', 39.0),
                               ('n0', 'b', 1, '2-2-2', 3, 90.0, 4.0, 'J1', 38.0), ('n2', 'b', 2, '2-2-2', 3, 90.5, 4.0, 'J1', 39.9),
                               ('n2', 'w1', 1, '1-1-1', 1, 90.0, 2.0, 'J2', 38.0), ('n2', 'w2', 3, '3-3-3', 2, 90.2, 3.0, 'J3', 38.1),
                               ('n2', 'w3', 4, '4-4-4', 4, 91.0, 9.0, 'J4', 38.2);
    """)
    r = {"race_date": "2026-10-20", "formation": {"rank3": {}, "n_front": 0},
         "horses": [{"horse_number": 1, "horse_id": "a"}, {"horse_number": 2, "horse_id": "b"}]}
    sig = {"info": {1: {"pop": 1, "grp": "中"}, 2: {"pop": 5, "grp": "中"}}}
    out = sf.nar(r, c, sig)
    assert out[1]["up"] is True  # 前走 2 着・上がり 37.0 は 1 位
    assert out[2]["up"] is False  # 前走 3 着・上がり 39.9 は 4 位
    assert out[2]["R"]["R8"] is None  # 前々走 2023-09-01 は地方 DB の始まりより前 → 外す(phase141 レビュー重大1)
    assert "上がり好走" in sf.tag_html(out[1], lambda s: s) and sf.up_keys(out) == [1]


def test_nar_transfer_tag_h088(monkeypatch):
    """phase178: 中央の最後が 5 番人気以内で地方 1〜3 走目 → 札。地方の人気では絞らない。"""
    jra = {"a": [("2026-08-01", 3, "1勝")], "b": [("2026-08-01", 6, "1勝")], "c": [("2026-03-01", 2, "未勝利")],
           "e": [("2023-09-01", 1, "未勝利")]}
    hist = {"c": [("2026-05-01", "J"), ("2026-06-01", "J"), ("2026-07-01", "J")], "e": [("2026-09-01", "J")]}
    monkeypatch.setattr(sf, "nar_history", lambda conn, ids, date: ({}, hist, jra))
    r = {"race_date": "2026-10-20", "formation": {},
         "horses": [{"horse_number": i, "horse_id": h} for i, h in ((1, "a"), (2, "b"), (3, "c"), (4, "d"), (5, "e"))]}
    sig = {"info": {1: {"pop": 6}, 2: {"pop": 1}, 3: {"pop": 1}, 4: {"pop": 2}, 5: {"pop": 1}}}
    out = sf.nar(r, None, sig)
    assert out[1]["transfer"] is True  # 中央 3 番人気・地方 1 走目(地方では 6 番人気でも付ける)
    assert out[2]["transfer"] is False  # 中央 6 番人気
    assert out[3]["transfer"] is None  # 地方 4 走目
    assert out[4]["transfer"] is None  # 転入馬でない
    assert out[5]["transfer"] is None  # 中央の最後が 2023-10 より前(数えきれない)
    for num, hid in ((1, "a"), (2, "b"), (3, "c")):
        ti = p114.transfer_info(r["race_date"], jra[hid], [x[0] for x in hist.get(hid, [])])
        assert out[num]["transfer"] == p114.j_main(ti, sig["info"][num]["pop"])
    assert sf.TRANSFER_LABEL in sf.tag_html(out[1], lambda s: s) and "tag warn" in sf.tag_html(out[1], lambda s: s)
    assert sf.TRANSFER_LABEL not in sf.tag_html(out[2], lambda s: s)
    assert out[1]["R"]["R5"] is True  # 消し候補の R5 は変えない


def test_soon_card_shows_up_row():
    it = {"href": "x.html", "post_time": "2026-10-28 15:00", "track": "大井", "r": 11, "name": "", "signal": "", "kind": "nar",
          "top": {"num": 1, "frame": 1, "name": "A", "top3": 0.5, "pop": 1}, "values": [], "dangers": [], "ups": [(2, 2, "B")],
          "front_n": 1, "bias": "記録なし", "pop_at": None}
    h = site_soon.card_html(it, {"pct": lambda v: f"{v:.0%}"})
    assert "上がり好走</span>2 B" in h
    it["ups"] = []
    assert "上がり好走</span>該当なし" in site_soon.card_html(it, {"pct": lambda v: f"{v:.0%}"})
