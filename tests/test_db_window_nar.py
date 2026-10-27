"""phase133 P-5: 地方の期間を絞る読み込み load_window_nar。合成の DB だけ。中央の load_window は変えていないことも確かめる。"""
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import db_window as dw  # noqa: E402
import db_window_nar as dwn  # noqa: E402
from test_db_window import DDL  # noqa: E402


def _nar(path: Path) -> Path:
    c = sqlite3.connect(path)
    for s in DDL:
        c.execute(s)
    for rid, d in (("202544010101", "2025-01-01"), ("202644060101", "2026-06-30"), ("202644070101", "2026-07-01"), ("202644100101", "2026-10-02")):
        c.execute("INSERT INTO races (race_id, date) VALUES (?, ?)", (rid, d))
        c.execute("INSERT INTO entries (race_id, horse_number, finish_position) VALUES (?, 1, 1)", (rid,))
        c.execute("INSERT INTO payouts (race_id, bet_type, combination, payout_yen) VALUES (?, 'win', '1', 200)", (rid,))
    c.commit()
    c.close()
    return path


def test_load_window_nar_limits(tmp_path):
    db = _nar(tmp_path / "nar.db")
    conn = dwn.load_window_nar("2024-01-01", "2026-06-30", nar_db=db)
    assert sorted(r[0] for r in conn.execute("SELECT race_id FROM races")) == ["202544010101", "202644060101"]
    assert conn.execute("SELECT count(*) FROM entries").fetchone()[0] == 2 and conn.execute("SELECT count(*) FROM payouts").fetchone()[0] == 2
    with pytest.raises(dw.WindowError, match="2026-06-30"):
        dwn.load_window_nar("2024-01-01", "2026-07-01", nar_db=db)
    with pytest.raises(dw.WindowError):
        dwn.load_window_nar("2026-06-30", "2026-01-01", nar_db=db)


def test_db_window_hash_unchanged():
    """db_window.py は H003・H009b・段 B・T6 の固定のハッシュ(改行をそろえた中身 b1ec661d…)に入る。変えていないこと。"""
    import hashlib

    b = (ROOT / "scripts" / "db_window.py").read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(b).hexdigest().startswith("b1ec661d")
