"""phase200 段 A(JV-Link の時間割・中央の DB の選び方・RACE の週次の更新)のテスト。JV-Link には行かない。"""
from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import jvlink_slots as S  # noqa: E402
import phase200_race_update as U  # noqa: E402
from keiba_ai import jvdata as J  # noqa: E402
from keiba_ai import sources  # noqa: E402
from test_jvdata import hr, ra, se  # noqa: E402


# ---- 時間割 ----
@pytest.mark.parametrize("when,blocked", [
    (datetime(2026, 11, 9, 21, 0), False),   # 月 21:00(RACE の週次)
    (datetime(2026, 11, 9, 22, 40), True),   # 23:30 の調教の 60 分前より後
    (datetime(2026, 11, 3, 21, 10), True),   # 火 22:00 の週次の 60 分前より後
    (datetime(2026, 11, 4, 0, 50), True),    # 火の週次(〜01:00)の後 15 分
    (datetime(2026, 11, 4, 1, 20), False),
    (datetime(2026, 11, 4, 7, 30), True),    # 08:00 の調教の前
])
def test_blocked(when, blocked):
    assert (S.blocked(when) is not None) == blocked


def test_deadline_is_next_fixed_minus_margin():
    assert S.deadline(datetime(2026, 11, 9, 21, 0)) == datetime(2026, 11, 9, 23, 15)
    assert S.deadline(datetime(2026, 11, 4, 1, 20)) == datetime(2026, 11, 4, 7, 45)


# ---- 中央の DB の選び方 ----
def _db(p: Path, races: list[tuple[str, str]], finished: bool = True) -> Path:
    c = sqlite3.connect(p)
    J.init_jv_db(c)
    for rid, d in races:
        c.execute("INSERT INTO races (race_id, date) VALUES (?,?)", (rid, d))
        c.execute("INSERT INTO entries (race_id, horse_number, finish_position) VALUES (?,1,?)", (rid, 1 if finished else None))
    c.commit()
    c.close()
    return p


def test_frozen_and_purpose_required(tmp_path):
    assert sources.central_db("frozen").source == "keiba.db"
    with pytest.raises(ValueError):
        sources.central_db("current")
    with pytest.raises(ValueError):
        sources.central_db("research", jv=tmp_path / "x.db")


def test_research_stops_when_jv_is_behind(tmp_path):
    jv = _db(tmp_path / "jv.db", [("202605040101", "2026-10-04")])
    assert sources.central_db("research", "2026-10-04", jv=jv).source == "keiba_jv.db"
    with pytest.raises(sources.StaleSourceError):
        sources.central_db("research", "2026-10-11", jv=jv)


def test_display_falls_back_only_when_netkeiba_has_newer_results(tmp_path):
    jv = _db(tmp_path / "jv.db", [("202605040101", "2026-10-04")])
    nk = _db(tmp_path / "nk.db", [("202605040101", "2026-10-04"), ("202605040301", "2026-10-11")])
    c = sources.central_db("display", jv=jv, nk=nk, today="2026-11-03")
    assert c.source == "keiba.db" and c.nk_max_result_date == "2026-10-11" and c.record()["path"] == "nk.db"
    nk2 = _db(tmp_path / "nk2.db", [("202605040101", "2026-10-04"), ("202605040301", "2026-10-11")], finished=False)
    assert sources.central_db("display", jv=jv, nk=nk2, today="2026-11-03").source == "keiba_jv.db"  # 出馬表だけの先のレースは数えない


# ---- RACE の週次の更新 ----
def _raw_lines(*recs: bytes) -> bytes:
    return b"".join(b"RA2026.dat\t" + r + b"\r\n" for r in recs)


def _fake_run(raw_bytes: bytes | None, summary: dict):
    def run(cmd, **_kw):
        args = dict(zip(cmd[::1], cmd[1:] + [""]))
        if raw_bytes is not None:
            Path(args["-RawPath"]).write_bytes(raw_bytes)
        Path(args["-SummaryPath"]).write_text(json.dumps(summary), encoding="utf-8")
    return run


OK = {"init_rc": 0, "open_rc": 0, "read_rc": 0, "readcount": 2, "lastfiletimestamp": "20261102133654", "exception": None}


def test_update_loads_and_advances_fromtime(tmp_path):
    db = tmp_path / "keiba_jv.db"
    raw = _raw_lines(ra(date="20261011", made="20261013", kk="04", hh="03", rr="01"),
                     se(date="20261011", made="20261013", kk="04", hh="03", rr="01"),
                     hr(date="20261011", made="20261013", kk="04", hh="03", rr="01"))
    out = U.update(datetime(2026, 11, 9, 21, 0), db=db, raw_dir=tmp_path / "raw", guards=False, run=_fake_run(raw, OK), parity=False)
    assert out["ok"] and out["fromtime"] == U.INITIAL_FROMTIME and out["next_fromtime"] == "20261102133654"
    c = sqlite3.connect(db)
    assert c.execute("SELECT race_id FROM races").fetchall() == [("202605040301",)]
    assert U.plan_fromtime(c) == "20261102133654"
    files = json.loads(c.execute("SELECT files FROM load_log WHERE source='jvlink'").fetchone()[0])
    c.close()
    assert files["raw_gz"].endswith(".txt.gz") and not list((tmp_path / "raw").glob("*.txt"))
    # 同じ物をもう一度入れても同じ(冪等)
    U.update(datetime(2026, 11, 9, 21, 5), db=db, raw_dir=tmp_path / "raw", guards=False, run=_fake_run(raw, OK), parity=False)
    c = sqlite3.connect(db)
    assert c.execute("SELECT COUNT(*) FROM races").fetchone()[0] == 1 and c.execute("SELECT COUNT(*) FROM payouts").fetchone()[0] == 8
    c.close()


def test_failure_does_not_advance_fromtime(tmp_path):
    db = tmp_path / "keiba_jv.db"
    out = U.update(datetime(2026, 11, 9, 21, 0), db=db, raw_dir=tmp_path / "raw", guards=False,
                   run=_fake_run(None, {**OK, "read_rc": -201}), parity=False)
    assert not out["ok"] and "read_rc -201" in out["error"]
    c = sqlite3.connect(db)
    assert U.plan_fromtime(c) == U.INITIAL_FROMTIME
    assert c.execute("SELECT ok, last_file_ts FROM load_log").fetchone() == (0, None)
    c.close()


def test_bad_record_rolls_back_whole_file(tmp_path):
    db = tmp_path / "keiba_jv.db"
    raw = _raw_lines(ra(date="20261011", made="20261013"), ra()[:-5])  # 2 行目が短い
    out = U.update(datetime(2026, 11, 9, 21, 0), db=db, raw_dir=tmp_path / "raw", guards=False, run=_fake_run(raw, OK), parity=False)
    assert not out["ok"]
    c = sqlite3.connect(db)
    assert c.execute("SELECT COUNT(*) FROM races").fetchone()[0] == 0 and U.plan_fromtime(c) == U.INITIAL_FROMTIME
    c.close()


def test_task_entry_runs_update_and_appends_log(tmp_path, monkeypatch):
    import phase200_task as T
    monkeypatch.setattr(T, "LOG", tmp_path / "task.log")
    calls = []

    class R:
        returncode = 2

    assert T.main(run=lambda cmd, **kw: calls.append((cmd, kw["cwd"])) or R()) == 2
    assert calls[0][0][-1] == "scripts/phase200_race_update.py" and calls[0][1] == T.ROOT
    assert "phase200_task" in (tmp_path / "task.log").read_text(encoding="utf-8")


def test_trial_time_is_open():
    assert S.blocked(datetime(2026, 11, 4, 1, 30)) is None
    assert S.deadline(datetime(2026, 11, 4, 1, 30)) == datetime(2026, 11, 4, 7, 45)


def test_no_data_keeps_fromtime(tmp_path):
    out = U.update(datetime(2026, 11, 9, 21, 0), db=tmp_path / "keiba_jv.db", raw_dir=tmp_path / "raw", guards=False,
                   run=_fake_run(None, {**OK, "open_rc": -1}), parity=False)
    assert out["ok"] and out["next_fromtime"] == U.INITIAL_FROMTIME
