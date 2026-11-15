"""phase292 の札「人気以上に来る(高知馬)」(設計 reports/phase292_nar_kochi_kouryu_tag_design.md 3 章の 4 本)。合成のデータだけ。"""
from __future__ import annotations

import sqlite3
import zlib

import nar_kochi_kouryu as nk
import site_nar_kochi as sk
from hist_recheck import TABLES

HTML = '<td class="Trainer"><span class="LabelGray">高知</span></td><td class="Trainer"><span class="LabelGray">佐賀</span></td>'
SAGA, KOCHI = "202655111601", "202654111601"


def _shutuba(rows):
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE nar_shutuba (race_id TEXT, fetched_at TEXT, sha256 TEXT, body BLOB)")
    for rid, t, html in rows:
        c.execute("INSERT INTO nar_shutuba VALUES (?,?,?,?)", (rid, t, "x", zlib.compress(html.encode("utf-8"))))
    return c


def test_tags_only_kochi_horses_away_with_two_kinds(monkeypatch):
    """遠征だけの決めか所属の 2 種類の数えを変えて、高知競馬場や高知だけのレースに札が付いたら落ちる。"""
    monkeypatch.setattr(sk, "affiliations", lambda html, rid: {1: "佐賀", 3: "高知", 5: "高知", 7: None})
    assert sk.pick_from_html(HTML, SAGA) == {3, 5}
    assert sk.pick_from_html(HTML, KOCHI) == set()  # 高知競馬場の交流戦は付けない(ユーザー 11/15「遠征時のみ」)
    monkeypatch.setattr(sk, "affiliations", lambda html, rid: {1: "高知", 3: "高知", 7: None})
    assert sk.pick_from_html(HTML, SAGA) == set()  # 所属が高知の 1 種類だけ(空は数えない)


def test_no_db_or_no_shutuba_gives_no_tag():
    """出馬表が無い・DB が無いときの「確認できない」の扱いが崩れて、例外や札が出たら落ちる。"""
    r, cfg = {"race_id": SAGA, "race_date": "2026-11-16"}, {"start": "2026-11-16"}
    assert sk.pick(r, None, cfg) == set()
    assert sk.pick(r, _shutuba([]), cfg) == set()
    assert sk.pick(r, sqlite3.connect(":memory:"), cfg) == set()  # nar_shutuba の表が無い


def test_start_day_boundary(monkeypatch):
    """start の比べ方(以上・未満)を変えて、前の日に札が出る・当日に出ないと落ちる。"""
    monkeypatch.setattr(sk, "affiliations", lambda html, rid: {1: "佐賀", 3: "高知"})
    c, cfg = _shutuba([(SAGA, "2026-11-16T10:00:00", HTML)]), {"start": "2026-11-16"}
    assert sk.pick({"race_id": SAGA, "race_date": "2026-11-15"}, c, cfg) == set()
    assert sk.pick({"race_id": SAGA, "race_date": "2026-11-16"}, c, cfg) == {3}


def test_counts_reads_nothing_before_start(tmp_path):
    """数えの窓の境目を変えて、start より前のレースの札の馬が混ざったら落ちる。"""
    db = tmp_path / "nar.db"
    c = sqlite3.connect(db)
    for t, cols in TABLES.items():
        c.execute(f"CREATE TABLE {t} ({cols})")
    for rid, d in (("202655111501", "2026-11-15"), ("202655111601", "2026-11-16")):
        c.execute("INSERT INTO races (race_id, date, track_code, surface) VALUES (?,?,?,?)", (rid, d, "55", "ダート"))
        for num, hid, aff in ((1, "h1", "佐賀"), (2, "h2", "高知")):
            c.execute("INSERT INTO entries (race_id, horse_id, horse_number, affiliation, win_odds, finish_position) VALUES (?,?,?,?,?,?)",
                      (rid, hid, num, aff, 3.0, num))
    c.commit()
    c.close()
    got = nk.counts(nk.load_since("2026-11-16", db))
    assert got["tagged_runs"] == 1 and got["races"] == 1 and got["max_date"] == "2026-11-16"
