"""phase61 地方の結果・払戻の当日の表示(速報)。fixture は 2026-10-11 に実際に取得した結果ページ(テスト専用)。"""

import sqlite3
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import site_nar  # noqa: E402
from keiba_ai import storage  # noqa: E402

FIX = ROOT / "tests" / "fixtures"
FULL = (FIX / "nar_result_full_202635101101.html").read_text(encoding="utf-8")
SOKU = (FIX / "nar_result_sokuhou_202646101101.html").read_text(encoding="utf-8")
SCHEMA = ("CREATE TABLE nar_live_results (race_id TEXT PRIMARY KEY, date TEXT NOT NULL, fetched_at TEXT NOT NULL, status TEXT NOT NULL, "
          "sha256 TEXT NOT NULL, html_zlib BLOB NOT NULL)")


def _db(rows):
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    conn.execute(SCHEMA)
    for rid, status, html in rows:
        blob = html if isinstance(html, bytes) else zlib.compress(html.encode("utf-8"))
        conn.execute("INSERT INTO nar_live_results VALUES (?,?,?,?,?,?)", (rid, "2026-10-11", "2026-10-11T12:00:01+09:00", status, "s", blob))
    conn.commit()
    return conn


def test_full_page_shows_all_finishes_and_payouts():
    conn = _db([("202635101101", "confirmed", FULL)])
    r = site_nar.race_result(conn, "202635101101", "2026-10-11", today="2026-10-11")
    assert r["source"] == "live" and len(r["finish"]) == 12 and sorted(v for v in r["finish"].values() if v)[:3] == [1, 2, 3]
    kinds = {p[0] for p in r["pays"]}
    assert {"単勝", "複勝"} <= kinds and "速報(10/11 12:00 取得" in r["note"] and "確認できない" not in r["note"]
    num1 = next(n for n, f in r["finish"].items() if f == 1)
    assert site_nar._finish_text(r, num1) == "1着(速報)"


def test_sokuhou_page_marks_missing_horses_unconfirmable():
    """保存時に confirmed でも、行が足りなければ載っていない馬は「確認できない」(着順なしと出さない)。"""
    conn = _db([("202646101101", "confirmed", SOKU)])
    r = site_nar.race_result(conn, "202646101101", "2026-10-11", today="2026-10-11")
    assert len(r["finish"]) == 3 and "確認できない" in r["note"]
    missing = next(n for n in range(1, 13) if n not in r["finish"])
    assert site_nar._finish_text(r, missing) == "確認できない"


def test_official_entries_take_priority_and_no_mixing():
    conn = _db([("202635101101", "confirmed", FULL)])
    storage.insert_race(conn, {"race_id": "202635101101", "date": "2026-10-11"})
    storage.insert_entry(conn, {"race_id": "202635101101", "horse_id": "h", "horse_number": 1, "finish_position": 5})
    conn.commit()
    r = site_nar.race_result(conn, "202635101101", "2026-10-11", today="2026-10-12")
    assert r["source"] == "official" and r["finish"] == {1: 5} and r["pays"] == []  # 正式があれば速報の払戻は混ぜない
    assert site_nar._finish_text(r, 1) == "5着"
    assert "払戻は確認できない" in site_nar.payout_section(r, [])


def test_cancelled_broken_and_absent():
    conn = _db([("r1", "cancelled", FULL), ("r2", "confirmed", b"x")])
    assert site_nar._finish_text(site_nar.race_result(conn, "r1", "2026-10-11"), 1) == "中止"
    broken = site_nar.race_result(conn, "r2", "2026-10-11")
    assert "読めない" in broken["note"] and site_nar._finish_text(broken, 1) == "確認できない"
    assert site_nar.race_result(conn, "r3", "2026-10-11") is None
    plain = sqlite3.connect(":memory:")
    storage.init_db(plain)
    assert site_nar.race_result(plain, "r1", "2026-10-11") is None  # 表が無い DB でも落ちない


def test_stale_note_after_race_day():
    conn = _db([("202635101101", "confirmed", FULL)])
    r = site_nar.race_result(conn, "202635101101", "2026-10-11", today="2026-10-13")
    assert "正式な取り込みがまだ無い" in r["note"]


def test_payout_section_marks_honmei_without_hit_label():
    conn = _db([("202635101101", "confirmed", FULL)])
    r = site_nar.race_result(conn, "202635101101", "2026-10-11", today="2026-10-11")
    win = next(p for p in r["pays"] if p[0] == "単勝")
    hon = int(win[1])
    horses = [{"horse_number": hon, "horse_name": "テスト馬", "top3_max": True}]
    html = site_nar.payout_section(r, horses)
    assert "テスト馬" in html and "◎" in html and "的中" not in html and "外れ" not in html  # 的中・外れは出さない
