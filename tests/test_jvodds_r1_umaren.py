"""phase155 R1(馬連の品質の試験)。合成の DB だけ。payouts の馬連の行だけを読み、着順の列(entries)は開かないことを SQL の追跡で守る。"""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from jvodds import db as odb  # noqa: E402
from jvodds import db_umaren as udb  # noqa: E402
from jvodds import r1_umaren as r1  # noqa: E402


def _umaren(tmp_path):
    c = udb.connect(tmp_path / "u.db")
    row = lambda rid, kind, at, pair, odds, flag="ok": (rid, kind, at, "2026-10-30T00:00:00+09:00", pair, odds, flag, 1, 16, 16, "7", 100, "f", "s")  # noqa: E731
    rows = [row("202106010101", "1", "2021-01-10T15:00:00+09:00", "01-02", 10.0), row("202106010101", "1", "2021-01-10T15:30:00+09:00", "01-02", 12.3),
            row("202106010101", "4", "2021-01-10T15:45:00+09:00", "01-02", 12.3), row("202106010101", "4", "2021-01-10T15:45:00+09:00", "03-04", 55.0),
            row("202106010102", "4", "2021-01-10T16:15:00+09:00", "01-02", 20.0),            # 払戻 2130 と 130 円ずれ
            row("202106010103", "4", "2021-01-10T16:45:00+09:00", "05-06", None, "no_vote"),  # 的中の組が確定に無い
            row("202506010101", "4", "2025-01-05T16:45:00+09:00", "01-02", 9.9),             # 2025 は照合しない
            row("202106010104", "1", "2021-01-10T17:00:00+09:00", "01-02", 3.0)]             # 確定なし
    c.executemany("INSERT INTO umaren_ts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    for rid in ("202106010101", "202106010102", "202106010103", "202506010101", "202106010104"):
        c.execute("INSERT INTO fetch_log (race_id, key, mode, started_at, ok) VALUES (?,?,?,?,1)", (rid, rid, "backfill", "x"))
    c.execute("INSERT INTO race_thin VALUES (?,?,?,?,?,?)", ("202106010101", "x", "2021-01-10T15:30:00+09:00", "2021-01-10T14:30:00+09:00", 20, 7))
    c.execute("INSERT INTO race_thin VALUES (?,?,?,?,?,?)", ("202106010102", "x", "2021-01-10T16:00:00+09:00", "2021-01-10T15:00:00+09:00", 20, 9))
    return c


def _odds(tmp_path):
    c = odb.connect(tmp_path / "o.db")
    c.execute("INSERT INTO odds_ts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
              ("202106010101", "1", "2021-01-10T15:33:00+09:00", "x", 1, 2.0, "ok", 1, None, None, None, None, 16, 16, None, None, "f", "s"))
    c.execute("INSERT INTO odds_ts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
              ("202106010102", "1", "2021-01-10T16:08:00+09:00", "x", 1, 2.0, "ok", 1, None, None, None, None, 16, 16, None, None, "f", "s"))
    return c


def _pays(tmp_path):
    c = sqlite3.connect(tmp_path / "p.db")
    c.execute("CREATE TABLE payouts (race_id TEXT, bet_type TEXT, combination TEXT, payout_yen INTEGER, popularity_rank INTEGER)")
    c.execute("CREATE TABLE entries (race_id TEXT, horse_number INTEGER, finish_position INTEGER)")
    c.executemany("INSERT INTO payouts VALUES (?,?,?,?,?)", [("202106010101", "馬連", "1-2", 1230, 3), ("202106010101", "単勝", "1", 200, 1),
                                                           ("202106010102", "馬連", "2-1", 2130, 5), ("202106010103", "馬連", "5-6", 500, 2),
                                                           ("202506010101", "馬連", "1-2", 990, 1), ("202106010104", "馬連", "1-2", 300, 1)])
    c.execute("INSERT INTO entries VALUES (?,?,?)", ("202106010101", 1, 1))
    c.commit()
    return c


def test_r1_counts_and_match(tmp_path):
    u, o, p = _umaren(tmp_path), _odds(tmp_path), _pays(tmp_path)
    sqls = []
    p.set_trace_callback(sqls.append)
    out = r1.run(u, o, [p])
    pc = out["payout_check"]
    assert pc["races_in_scope"] == 4 and pc["match"] == 1 and pc["mismatch"] == 1 and pc["no_final_pair"] == 1 and pc["no_final_rows"] == 1
    assert pc["match_share"] == round(1 / 3, 4) and pc["mismatch_diff_yen"] == {"n": 1, "max_abs": 130} and pc["by_year"]["2021"]["match"] == 1
    assert out["races_ok"] == 5 and out["flags_kind1_rows"] == {"ok": 3} and out["mid_points_kept"]["median"] in (7, 9)
    g = out["last_mid_vs_0b41_minutes(0B41 − 0B42、正なら 0B42 が早く終わる)"]
    assert g["n"] == 2 and g["early_more_than_5min"] == 1  # 0102 は 8 分早く終わる
    assert all("entries" not in s and "finish" not in s for s in sqls) and any("馬連" in s for s in sqls)


def test_pair_key_and_compare():
    assert r1.pair_key("6-2") == "02-06" and r1.pair_key("12-3") == "03-12"
    assert r1.compare({"02-06": (12.3, "ok")}, [("2-6", 1230)])[0] == "match"
    assert r1.compare({"02-06": (12.3, "ok")}, [("2-6", 1240)])[0] == "match"  # ±10 円
    assert r1.compare({"02-06": (12.3, "ok")}, [("2-6", 1250)])[0] == "mismatch"
    assert r1.compare({}, [("2-6", 1250)])[0] == "no_final_pair"
