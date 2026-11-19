"""phase306(地方の天候・馬場は予想に効くか)の守り。設計 reports/phase306_nar_going_check_design.md 9 章の 5 本。
11/17 に run したので、11/19 に tests/oneshot/ へ移した(ユーザー「移す」。全体テストでは集めない)。"""
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import phase306_nar_going as p  # noqa: E402

ENTRY_COLS = ("race_id", "horse_id", "horse_number", "post_position", "jockey_id", "trainer_name", "weight_carried", "finish_position",
              "passing_order", "final_3f", "win_odds", "popularity", "sex_age", "time", "body_weight")


def _db(path: Path, races: list[tuple]) -> None:
    """races = [(race_id, 日付, 馬場, [着順(馬 h1.. の順)])]。場は 44(大井)、ダート、6 頭。"""
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE races (race_id, date, track_code, distance_m, track_condition, conditions, race_name, surface)")
    conn.execute(f"CREATE TABLE entries ({', '.join(ENTRY_COLS)})")
    for rid, d, going, fins in races:
        conn.execute("INSERT INTO races VALUES (?,?,?,?,?,?,?,?)", (rid, d, "44", 1200, going, "", "", "ダート"))
        for i, fin in enumerate(fins):
            conn.execute(f"INSERT INTO entries VALUES ({','.join('?' * len(ENTRY_COLS))})",
                         (rid, f"h{i + 1}", i + 1, i + 1, "j", "t", 55.0, fin, f"{fin}-{fin}", 38.0, 5.0, i + 1, "牡4", 75.0, 440 + 10 * i))
    conn.commit()
    conn.close()


def _set_finish(path: Path, race_id: str, fins: list[int]) -> None:
    conn = sqlite3.connect(path)
    for i, fin in enumerate(fins):
        conn.execute("UPDATE entries SET finish_position = ?, passing_order = ? WHERE race_id = ? AND horse_id = ?",
                     (fin, f"{fin}-{fin}", race_id, f"h{i + 1}"))
    conn.commit()
    conn.close()


RACES = [("202444050101", "2024-05-01", "良", [1, 2, 3, 4, 5, 6]), ("202444050801", "2024-05-08", "重", [6, 5, 4, 3, 2, 1]),
         ("202444051501", "2024-05-15", "良", [1, 2, 3, 4, 5, 6]), ("202444051502", "2024-05-15", "重", [2, 1, 3, 4, 5, 6]),
         ("202444052201", "2024-05-22", "重", [3, 2, 1, 4, 5, 6])]
TARGET = "202444051502"
FRONTS = {TARGET: {f"h{i + 1}": 0.2 + 0.1 * i for i in range(6)}}


def test_window_edges():
    """評価と学びだけの境を 1 日ずらす・2026-06-30 より後を読めるようにすると落ちる(G の履歴が足りない行や取り置きが評価に入る)。"""
    assert [p.block_of(d) for d in ("2024-01-01", "2024-09-30", "2024-10-01", "2025-03-31", "2025-04-01", "2026-06-30")] == [-1, -1, 0, 0, 1, 3]
    for d in ("2023-12-31", "2026-07-01"):
        with pytest.raises(p.WindowError):
            p.block_of(d)
    with pytest.raises(p.WindowError):
        p.window_copy(Path("unused.db"), Path("no_such.db"), end="2026-07-01")


def test_g_reads_only_earlier_days(tmp_path):
    """当日・後日の結果を書き換えて G が動いたら落ちる(未来の結果の漏れ)。前の日の結果を変えても動かなければ、履歴を読んでいないので落ちる。"""
    db = tmp_path / "w.db"
    _db(db, RACES)
    before = p.going_table(db, FRONTS)[TARGET]["G"]
    assert np.abs(before).sum() > 0
    for rid in ("202444051501", TARGET, "202444052201"):  # 同じ日の前のレース・そのレース・後の日
        _set_finish(db, rid, [6, 5, 4, 3, 2, 1])
    assert np.array_equal(p.going_table(db, FRONTS)[TARGET]["G"], before)
    _set_finish(db, "202444050801", [1, 2, 3, 4, 5, 6])  # 前の日(同じ群)
    assert not np.array_equal(p.going_table(db, FRONTS)[TARGET]["G"], before)


def test_group_rules(tmp_path):
    """稍重を良の側に数える・馬場の欠けを群に入れる・朝の版がそのレースの馬場を読む・場の 2 群の入れ違い、のどれかで落ちる。"""
    assert [p.group_of(g) for g in ("良", "稍重", "重", "不良", None, "−")] == ["良", "稍重", "重不良", "重不良", None, None]
    data = SimpleNamespace(block=np.zeros(4, dtype=int), grp=np.array(["良", "稍重", "重不良", ""]), track=np.array(["44"] * 4),
                           month=np.array([5] * 4), weather=np.array(["晴"] * 4), date_id=np.arange(4), n_dates=4)
    d = np.array([0.0, 1.0, 1.0, -5.0])
    assert p.main1_stats(data, d, d, n_boot=10)["D"]["pt"] == pytest.approx(100.0)
    db = tmp_path / "w.db"
    _db(db, RACES)
    row = p.going_table(db, FRONTS)[TARGET]
    assert (row["grp"], row["grp_first"]) == ("重不良", "良")
    assert {t for t in p.TRACKS if p.venue_side(t) == "稍重以上"} == {"43", "45", "47", "50"}


def test_strata_weights():
    """層をまとめる・片方の側しか無い層を入れる・重みを良の件数に替えると落ちる(場と月の構成の違いが差に混ざる)。"""
    val = np.array([1, 1, 0, 0, 1, 1, 1, 1, 1, 1], dtype=float)
    strata = np.array(["A", "A", "A", "B", "B", "B", "B", "C", "C", "C"])
    side = np.array([1, 1, 0, 1, 0, 0, 0, 1, 1, 1])
    res = p.strat_diff(val, strata, side, np.arange(10), 10, n_boot=10)
    assert res["pt"] == pytest.approx(100 * (2 * 1 + 1 * -1) / 3)
    assert (res["strata_used"], res["strata"]) == (2, 3)


def test_run_guard(tmp_path):
    """開始の行が 0・2 つ・6 章の外、出力が既にある、件数が counts と違う、のどれかで run が通ると落ちる(2 回目の run・違う入力での run)。"""
    counts = {"race_id_sha256": "a", "g_sha256": "b", "block_counts": {"0": [10, 90]}, "main1_sha256": "c", "code_sha256": {"x": "y"}}
    line = f"| 2026-11-18 | 記述(A2) | {p.LEDGER_MARK} |\n"
    good = f"## 5. 前\n{p.LEDGER_CH6}\n{line}"
    p.run_ready(tmp_path, good, counts, dict(counts))
    for text in (f"{p.LEDGER_CH6}\n", good + line, f"## 5. 前\n{line}{p.LEDGER_CH6}\n"):
        with pytest.raises(SystemExit):
            p.run_ready(tmp_path, text, counts, dict(counts))
    with pytest.raises(SystemExit):
        p.run_ready(tmp_path, good, counts, {**counts, "block_counts": {"0": [11, 99]}})
    (tmp_path / "run.json").write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit):
        p.run_ready(tmp_path, good, counts, dict(counts))
