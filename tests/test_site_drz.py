"""複勝の傾き(phase164)のテスト。合成のデータと一時の DB だけ。"""
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_site  # noqa: E402
import site_drz  # noqa: E402
import site_soon  # noqa: E402

PAR = {"lam2": 0.8879955024734549, "lam3": 0.7382318476280054, "calib_top3": [0.016381887886265056, 1.0116744576523198]}
WIN = {1: 2.0, 2: 4.5, 3: 6.0, 4: 9.0, 5: 12.0, 6: 20.0, 7: 35.0, 8: 60.0}


def test_params_file_matches():
    assert site_drz.load_params() == PAR  # phase152 の candidates.json の ma_2020
    assert site_drz.load_params(Path("no_such.json")) is None


def test_e3_same_as_phase152():
    pr = pytest.importorskip("phase146_retro")
    q = pr.normalize(WIN)
    want, _ = pr.apply_ma(q, pr.harville_top3(q, PAR["lam2"], PAR["lam3"]), {**PAR, "calib_win": [0.0, 1.0]})
    got = site_drz.e3_of(WIN, PAR)
    assert abs(sum(got.values()) - 3.0) < 1e-9
    assert all(abs(got[n] - want[n]) < 1e-12 for n in WIN)


def test_marks_rules():
    e3 = site_drz.e3_of(WIN, PAR)
    place = {n: 1.0 for n in WIN}
    place[4] = 1.0 / e3[4] + 0.01  # v ≥ 1 になる
    place[8] = 100.0  # v は大きいが単勝 50 倍以上
    ms = site_drz.marks(WIN, place, PAR)
    assert [m["num"] for m in ms] == [4] and ms[0]["v"] >= 1.0
    place[4] = 1.0 / e3[4] - 0.01
    assert site_drz.marks(WIN, place, PAR) == []
    assert site_drz.marks({n: o for n, o in WIN.items() if n != 8}, place, PAR) is None  # 7 頭


def _db(tmp_path, with_run=True):
    db = tmp_path / "odds.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE odds_capture_runs (race_id TEXT, target_label TEXT, odds_as_of TEXT)")
    conn.execute("CREATE TABLE odds_capture_quotes (race_id TEXT, target_label TEXT, horse_number INTEGER, horse_name TEXT, bet_type TEXT, "
                 "odds_low REAL, odds_high REAL, is_scratched_display INTEGER, invalid_reason TEXT)")
    if with_run:
        conn.execute("INSERT INTO odds_capture_runs VALUES ('R1', 'T-10', '2026-10-25T14:20:00+09:00')")
    e3 = site_drz.e3_of(WIN, PAR)
    for n, o in WIN.items():
        lo = 1.0 / e3[n] + 0.05 if n == 3 else 1.1
        conn.execute("INSERT INTO odds_capture_quotes VALUES ('R1', 'T-10', ?, '', 'win', ?, ?, 0, NULL)", (n, o, o))
        conn.execute("INSERT INTO odds_capture_quotes VALUES ('R1', 'T-10', ?, '', 'place', ?, ?, 0, NULL)", (n, lo, lo + 1))
    conn.execute("INSERT INTO odds_capture_quotes VALUES ('R1', 'T-10', 9, '', 'win', 3.0, 3.0, 1, NULL)")  # 取消の表示は読まない
    conn.commit()
    conn.close()
    return db


def test_for_race(tmp_path):
    d = site_drz.for_race("R1", _db(tmp_path))
    assert d["status"] == "ok" and [m["num"] for m in d["marks"]] == [3] and d["as_of"].startswith("2026-10-25")
    (tmp_path / "b").mkdir()
    assert site_drz.for_race("R1", _db(tmp_path / "b", with_run=False))["status"] == "before"  # T−10 の前
    assert site_drz.for_race("R1", tmp_path / "none.db") == {"status": "before", "marks": [], "as_of": None}


def test_card_line():
    h = build_site.soon_helpers()
    base = {"kind": "jra", "rid": "R1", "href": "race_R1.html", "post_time": "2026-10-25 14:30", "track": "東京", "r": 11, "name": "", "signal": "",
            "top": {"num": 1, "frame": 1, "name": "アア", "top3": 0.7, "pop": 1}, "dangers": [], "front_n": 1, "bias": "記録なし", "pop_at": None}
    assert "複勝の傾き" not in site_soon.card_html(base, h)  # 読めない・地方は行ごと出さない
    assert "発走 10 分前から" in site_soon.card_html({**base, "drz": {"status": "before", "marks": []}}, h)
    assert "<span class='lbl'>複勝の傾き</span>該当なし" in site_soon.card_html({**base, "drz": {"status": "ok", "marks": []}}, h)
    html = site_soon.card_html({**base, "drz": {"status": "ok", "marks": [(5, 3, "イイ", 1.083)]}}, h)
    assert "イイ <span class='note'>v 1.08</span>" in html and "(未確認)" in html
