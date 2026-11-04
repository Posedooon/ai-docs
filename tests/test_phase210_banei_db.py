"""phase210 ばんえいの通過順位と上りの取得(scripts/banei_db_fetch.py と live_launcher の 1 行)。ネットワークなし。

db のページは 2026-11-02 の帯広 1R(9 頭、取得 2026-11-04)の実物を tests/phase210_data に置いた(手元のテスト専用)。
"""
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import banei_db_fetch as bd  # noqa: E402
import live_launcher as ll  # noqa: E402
from banei_odds import Budget  # noqa: E402
from keiba_ai.odds import JST  # noqa: E402

HTML = (Path(__file__).resolve().parent / "phase210_data" / "db_race_202665110201.html").read_text(encoding="utf-8")
NOW = datetime(2026, 11, 5, 23, 0, tzinfo=JST)


def test_parse_real_page():
    rows = {r["horse_number"]: r for r in bd.parse_db_page(HTML)}
    assert len(rows) == 9
    assert rows[2] == {"horse_number": 2, "finish": "1", "pass1": 2, "pass2": 2, "pass3": 2, "agari": 46.9, "time_s": 150.9}
    assert (rows[5]["pass1"], rows[5]["pass2"], rows[5]["pass3"]) == (7, 3, 1)
    # 「タイム − 上り」の順が通過の 3 つ目(第2障害の頂上)と全部一致する(上り = 頂上からゴールまで)
    order = [r["pass3"] for r in sorted(rows.values(), key=lambda r: r["time_s"] - r["agari"])]
    assert order == sorted(order)


def test_parse_missing_table_and_values():
    assert bd.parse_db_page("<html><body>ページが無い</body></html>") == []
    broken = HTML.replace(">7-3-1<", "><").replace(">46.9<", "><")
    rows = {r["horse_number"]: r for r in bd.parse_db_page(broken)}
    assert rows[5]["pass1"] is None and rows[2]["agari"] is None  # 読めない値は None
    assert bd.to_seconds("02:30.9") == 150.9 and bd.to_seconds("") is None


def _nar_db(tmp_path):
    p = tmp_path / "nar.db"
    if p.exists():
        return p
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE races (race_id TEXT, date TEXT)")
    c.executemany("INSERT INTO races VALUES (?,?)", [("202365100101", "2023-10-01"), ("202465050401", "2024-05-04"),
                                                     ("202444050401", "2024-05-04"),  # 大井(対象外)
                                                     ("202665110401", "2026-11-04"), ("202665110501", "2026-11-05")])  # 当日は対象外
    c.commit()
    c.close()
    return p


class FakeRunner:
    net_retries = dns_wait = None

    def __init__(self, page=HTML, exc=None):
        self.urls, self.page, self.exc = [], page, exc

    def __call__(self, conn):
        return self

    def get(self, url, cache):
        assert cache is False and url.startswith("https://db.netkeiba.com/race/")
        self.urls.append(url)
        if self.exc:
            raise self.exc
        return self.page


def _run(tmp_path, runner=None, max_pages=150, now=NOW, budget=None):
    return bd.run(max_pages, db=tmp_path / "d" / "b.db", nar_db=_nar_db(tmp_path), runner_factory=runner or FakeRunner(),
                  clock=lambda: now, log_dir=tmp_path / "logs", budget=budget)


def test_run_targets_banei_until_yesterday(tmp_path):
    r = FakeRunner()
    code, s = _run(tmp_path, r)
    assert code == bd.EXIT_OK and s == {"stored": 3, "failed": 0, "remaining": 0, "stopped_by_time": False}
    assert [u[-13:-1] for u in r.urls] == ["202365100101", "202465050401", "202665110401"]  # 平地・当日は取らない
    r2 = FakeRunner()
    assert _run(tmp_path, r2)[1]["stored"] == 0 and r2.urls == []  # 取り済みは取り直さない
    c = sqlite3.connect(tmp_path / "d" / "b.db")
    assert c.execute("SELECT count(*), count(pass1) FROM pass").fetchone() == (27, 27)


def test_run_max_pages_budget_and_fail_retry(tmp_path):
    code, s = _run(tmp_path, max_pages=1)
    assert s["stored"] == 1 and s["remaining"] == 2
    code, s = _run(tmp_path, budget=Budget("2026-11-05", limit=0, log_dir=tmp_path / "b"))
    assert code == bd.EXIT_BUDGET
    code, s = _run(tmp_path, FakeRunner(page="<html>無い</html>"))
    assert code == bd.EXIT_PARTIAL and s["failed"] == 2
    r = FakeRunner()
    assert _run(tmp_path, r)[1]["stored"] == 0 and r.urls == []  # 失敗は 20 時間は取り直さない
    code, s = _run(tmp_path, FakeRunner(), now=NOW + timedelta(hours=21))
    assert s["stored"] == 3  # 失敗した 2 つの取り直し + 日が変わって前日になった 11/5 の 1 つ


def test_night_key_and_time_cap(tmp_path):
    assert bd.night_key(datetime(2026, 11, 5, 23, 0, tzinfo=JST)) == bd.night_key(datetime(2026, 11, 6, 7, 0, tzinfo=JST)) == "2026-11-05"
    assert bd.night_key(datetime(2026, 11, 6, 12, 0, tzinfo=JST)) == "2026-11-06"
    ticks = iter([0.0, 1.0, 400.0, 401.0])  # 開始・1 枚目の前・2 枚目の前(6 分を越えた)
    code, s = bd.run(150, db=tmp_path / "d" / "b.db", nar_db=_nar_db(tmp_path), runner_factory=FakeRunner(), clock=lambda: NOW,
                     log_dir=tmp_path / "logs", timer=lambda: next(ticks))
    assert code == bd.EXIT_OK and s["stored"] == 1 and s["stopped_by_time"] and s["remaining"] == 2
    assert (tmp_path / "logs" / "budget_2026-11-05.json").exists()  # 夜の区切りの名前


def test_run_stop_and_no_drive(tmp_path, monkeypatch):
    code, s = _run(tmp_path, FakeRunner(exc=bd.npd.bf.Stop(2, "bot")))
    assert code == 22
    code, s = bd.run(1, db=Path("Q:/nowhere/b.db"), nar_db=_nar_db(tmp_path), runner_factory=FakeRunner(), clock=lambda: NOW,
                     log_dir=tmp_path / "logs")
    assert code == bd.EXIT_NO_DRIVE


def test_check_counts_only_until_end(tmp_path):
    nar_db = tmp_path / "nar.db"
    c = sqlite3.connect(nar_db)
    c.execute("CREATE TABLE races (race_id TEXT, date TEXT)")
    c.execute("CREATE TABLE entries (race_id TEXT, horse_number INTEGER, time REAL)")
    c.executemany("INSERT INTO races VALUES (?,?)", [("202465050401", "2024-05-04"), ("202665110201", "2026-11-02")])
    c.executemany("INSERT INTO entries VALUES (?,?,?)", [("202465050401", r["horse_number"], r["time_s"]) for r in bd.parse_db_page(HTML)])
    c.commit()
    c.close()
    db = tmp_path / "b.db"
    conn = bd.connect(db)
    bd.store(conn, "202465050401", HTML, bd.parse_db_page(HTML))
    bd.store(conn, "202665110201", HTML, bd.parse_db_page(HTML))  # 2026 年は数えない
    conn.close()
    out = bd.check(db, nar_db)
    assert out["races"] == 1 and out["time_compared"] == 9 and out["time_mismatch"] == 0 and out["crest_order_rate"] == 1.0


# ---- launcher -------------------------------------------------------------------------------------
@pytest.mark.parametrize("h, m, key", [(22, 9, None), (22, 10, "22:10"), (23, 55, None), (0, 5, "00:00"), (7, 30, "07:30"),
                                       (7, 31, None), (12, 0, None)])
def test_banei_db_night_window(tmp_path, monkeypatch, h, m, key):
    monkeypatch.setattr(ll, "BANEI_DIR", tmp_path / "banei")
    st = ll.DayState("2026-11-05", tmp_path / "s.json", {})
    jobs = ll.due_jobs(datetime(2026, 11, 5, h, m, tzinfo=JST), st)
    got = [j for j in jobs if j[0] == "banei_db"]
    assert (got[0][2] if got else None) == key
    if got:
        assert jobs[-1][0] == "banei_db" and got[0][1] == ["scripts/banei_db_fetch.py", "run", "--max-pages", "150"]


@pytest.mark.parametrize("rc, act", [(0, ll.OK), (1, ll.OK), (13, ll.SKIP), (14, ll.DAY_STOP), (15, ll.DAY_STOP),
                                     (28, ll.TICK_SKIP), (22, ll.ALL_STOP), (20, ll.ALL_STOP)])
def test_banei_db_action(rc, act):
    assert "banei_db" in ll.BANEI_JOBS and "banei_db" not in ll.NAR_JOBS
    assert ll.action("banei_db", rc) == act
