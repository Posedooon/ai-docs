"""phase130 R1 の検査が結果(着順・払戻)を開かないことと、一致率の数え方。合成の DB だけ。"""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from jvodds import db as jdb  # noqa: E402
from jvodds import r1_check  # noqa: E402


class _Guard:
    """結果の列・表を読む SQL が来たら落とす接続の包み。"""

    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, *a):
        low = sql.lower()
        assert "finish_position" not in low and "payouts" not in low and "passing_order" not in low, sql
        return self.conn.execute(sql, *a)


def test_r1_counts_and_forbidden(tmp_path):
    jv = jdb.connect(tmp_path / "jv.db")
    rows = []
    for at in ("2026-10-25T14:00:00+09:00", "2026-10-25T14:08:00+09:00", "2026-10-25T14:16:00+09:00"):
        for num, odds in ((1, 2.5), (2, 12.3)):
            rows.append(("202608040912", "1", at, "f", num, odds, "ok", None, "x", "s"))
    rows.append(("202608040912", "4", "2026-10-25T00:00:00+09:00", "f", 1, 2.6, "ok", None, "x", "s"))
    rows.append(("202608040912", "4", "2026-10-25T00:00:00+09:00", "f", 2, 12.3, "ok", None, "x", "s"))
    jv.executemany("INSERT INTO odds_ts (race_id, data_kind, announced_at, fetched_at, horse_number, win_odds, win_flag, win_pop, src_file, src_sha256) "
                   "VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
    jv.execute("INSERT INTO fetch_log (race_id, key, mode, started_at, ok) VALUES ('202608040912','k','probe','2026-10-27T12:00:00+09:00',1)")
    main = sqlite3.connect(":memory:")
    main.execute("CREATE TABLE entries (race_id TEXT, horse_number INTEGER, win_odds REAL, finish_position INTEGER)")
    main.executemany("INSERT INTO entries VALUES (?,?,?,?)", [("202608040912", 1, 2.6, 1), ("202608040912", 2, 12.9, 5)])
    t3 = sqlite3.connect(":memory:")
    t3.execute("CREATE TABLE odds_capture_runs (race_id TEXT, odds_as_of TEXT)")
    t3.execute("CREATE TABLE odds_capture_quotes (race_id TEXT, horse_number INTEGER, bet_type TEXT, odds_low REAL)")
    t3.execute("INSERT INTO odds_capture_runs VALUES ('202608040912', '2026-10-25T14:09:00+09:00')")
    t3.executemany("INSERT INTO odds_capture_quotes VALUES (?,?,?,?)", [("202608040912", 1, "win", 2.5), ("202608040912", 2, "win", 12.5)])
    rep = r1_check.check(_Guard(jv), _Guard(t3), [_Guard(main)])
    assert rep["races"] == 1 and rep["time_points_per_race"] == {"min": 3, "median": 3, "max": 3} and rep["gap_minutes_top"][0] == (8, 2)
    assert rep["races_without_intermediate"] == 0 and rep["pre10_row"] == {"races_with_row": 1, "rate": 1.0}  # T*=14:17、T*−10=14:07 以前の最新 14:00
    assert rep["final_vs_entries"] == {"compared": 2, "agree_within_0.1": 1, "rate": 0.5, "jv_final_rows": 2, "entries_rows": 2}, rep["final_vs_entries"]
    t = rep["t3_vs_jv"]
    assert t["races_matched_within_180s"] == 1 and t["horses_compared"] == 2 and t["agree_within_0.1"] == 1 and t["dt_seconds_min_median_max"] == (-60, -60, -60)
