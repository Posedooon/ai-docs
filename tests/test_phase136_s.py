"""phase136: 地方の印の合成 S(表示だけ)。phase111 と同じ定義・同じ重みであることを確かめる。"""
from __future__ import annotations

import hashlib
import itertools
import json
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import site_signals as ss  # noqa: E402


def test_s_signals_match_phase111():
    import phase111_front_signals as p111
    for grp, pos4, win, first, gap, pop, nf in itertools.product(("前", "中", "後"), (0.1, 0.25, 0.6), (True, False), (1, 3),
                                                                  (30, 400), (1, 3, 4), (0, 3, 5)):
        pv = {"pos4": pos4, "win": win, "first": first, "gap": gap}
        assert ss.s_signals(grp, pv, pop, nf) == p111.signals(grp, pv, pop, nf, nar=True)


def test_s_signals_missing_inputs():
    pv = {"pos4": 0.1, "win": True, "first": 1, "gap": 30}
    assert ss.s_signals(None, pv, 1, 3) is None
    assert ss.s_signals("前", None, 1, 3) is None
    assert ss.s_signals("前", pv, None, 3) is None  # 発走前の人気が無い
    assert ss.s_signals("前", pv, 1, None) is None


def test_config_matches_phase111_explore():
    cfg = json.loads((ROOT / "config" / "nar_front_s.json").read_text(encoding="utf-8"))
    src = (ROOT / cfg["source"]).read_bytes()
    assert hashlib.sha256(src).hexdigest() == cfg["source_sha256"]
    r = json.loads(src)["results"]["nar"]
    assert cfg["coef"] == {n: r["block_date"]["stats"][f"M1.{n}"]["est"] for n in r["names"]}


def test_s_value_sums_hit_coefficients():
    coef = {"F": -0.01, "P": -0.02, "T": 0.005}
    assert ss.s_value({"F": 1, "P": 0, "T": 1}, coef) == 100 * (-0.01 + 0.005)
    assert ss.s_value(None, coef) is None


@dataclass
class R:
    date: str


def _db():
    c = sqlite3.connect(":memory:")
    c.execute("create table races (race_id text, date text, track_code text)")
    c.execute("create table entries (race_id text, horse_id text, passing_order text, finish_position int)")
    for rid, d in (("A", "2026-10-01"), ("B", "2026-10-10")):
        c.execute("insert into races values (?, ?, '30')", (rid, d))
        for i in range(1, 6):
            c.execute("insert into entries values (?, ?, ?, ?)", (rid, f"o{rid}{i}", f"{i}-{i}-{i}", i))
    c.execute("insert into entries values ('A', 'h1', '3-3-3', 2)")
    c.execute("insert into entries values ('B', 'h1', '1-1-1', 1)")  # 最後の地方の走: 逃げて勝ち
    c.execute("insert into entries values ('B', 'h2', null, 4)")  # 通過順なし
    return c


def test_nar_prev_detail():
    c = _db()
    out = ss.nar_prev_detail(c, ["h1", "h2", "h3"], "2026-10-20")
    assert out["h1"]["win"] and out["h1"]["first"] == 1 and out["h1"]["gap"] == 10 and out["h1"]["pos4"] <= ss.THR
    assert out["h2"] is None and out["h3"] is None  # 通過順なし・地方の走なし
    # 最後の地方の走より後に中央の走がある → 前走は中央(phase111 では missing)
    assert ss.nar_prev_detail(c, ["h1"], "2026-10-20", {"h1": [R("2026-10-15")]})["h1"] is None
    assert ss.nar_prev_detail(c, ["h1"], "2026-10-20", {"h1": [R("2026-09-01")]})["h1"] is not None


def test_tag_html_shows_s_only_when_given():
    e = lambda s: s  # noqa: E731
    assert ss.tag_html(None, e) == ""
    assert "S -4.0pt" in ss.tag_html(None, e, -4.0)
    assert "印 +0 −0" not in ss.tag_html(None, e, 1.0)
    assert "S +1.0pt" in ss.tag_html([ss.Signal("H070", "x", "−")], e, 1.0)
