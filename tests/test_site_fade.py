"""phase117 平場の消し候補(scripts/site_fade.py)。作った例で、R の判定が phase116 と一致・1〜3 番人気以外と R < 2 に出ない・人気が無ければ出ない。"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import phase116_payout_explore as p116  # noqa: E402
import site_fade as sf  # noqa: E402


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
    out = sf.central(row, _Gidx(), sig)
    # h1: 前・前走逃げ勝ち(111 日前、365 日以内)・休み明け ≥ 90 → R1 R2 R4 = 3 → 消し候補
    assert out["h1"]["R"] == {"R1": True, "R2": True, "R3": None, "R4": True} and out["h1"]["fade"] is True and out["h1"]["sum"] == 3
    # h2: 前走 8 着・着差 2.9 秒 × 2000m(閾値 2.0 × 2000/1600 = 2.5)→ 大敗。前でない・30 日 → R3 だけ = 1 → 出ない
    assert out["h2"]["R"] == {"R1": False, "R2": False, "R3": True, "R4": False} and out["h2"]["fade"] is False
    # h3: 前走なし → R2〜R4 None、R1 だけ。4 番人気なので人気の条件でも出ない
    assert out["h3"]["R"] == {"R1": True, "R2": None, "R3": None, "R4": None} and out["h3"]["fade"] is False
    # phase116 の関数と同じ結果(定義を二重に持たない)
    pv111, pv110, gap = sf.pv_from_prev("2026-07-01", "2026-10-20", 1, "1-1-1-1", "0.0", 1600)
    assert p116.r_flags(True, 0, pv111, pv110, gap, None, None, False) == out["h1"]["R"]


def test_is_fade_needs_pop_and_two_materials():
    assert sf.is_fade(1, 2) and sf.is_fade(3, 5)
    assert not sf.is_fade(4, 5) and not sf.is_fade(None, 5) and not sf.is_fade(1, 1)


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
    assert "R=" in sf.tag_html(out[1], lambda s: s) and sf.tag_html(out[2], lambda s: s) == ""
    assert sf.card_extra(out, lambda s: s) and not sf.card_extra({2: out[2]}, lambda s: s)
