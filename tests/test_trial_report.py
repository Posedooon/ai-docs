"""scripts/training/trial_report.py(phase50 5章・11章)のテスト。手で作った版の表・ログだけを使う。"""
import sqlite3
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from training import daily, trial_report as tr  # noqa: E402

START = date(2026, 10, 10)


def hid(horse: str) -> str:
    """手で付けた名前 → 10 桁の血統登録番号の形。"""
    return horse if horse.isdigit() else f"2019{sum(ord(ch) * 7 ** i for i, ch in enumerate(horse)):06d}"[:10]


def hc_body(center: int, d: str, t: str, horse: str, f4: bool = True) -> str:
    # f4 52.0・ラップ 13.0・f3 39.0・13.0・f2 26.0・13.0・13.0(合計とラップが合う)
    timed = "0520" + "130" + "0390" + "130" + "0260" + "130" + "130" if f4 else "0" * 24
    body = f"{center}{d.replace('-', '')}{t}{hid(horse)}" + timed
    assert len(body) == 47
    return body


def iso(d: date, hh: int, mm: int = 0) -> str:
    return datetime(d.year, d.month, d.day, hh, mm).astimezone().isoformat(timespec="milliseconds")


def jvname(d: date, hh: int) -> str:
    return f"HCSW{d.strftime('%Y%m%d')}{hh:02d}0000.jvd"


def make_conn(rows):
    c = sqlite3.connect(":memory:")
    c.executescript(daily.SCHEMA)
    for kind, center, d, t, horse, div, made, f4, jvf, fetched in rows:
        c.execute("INSERT INTO training_versions VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                  (kind, center, d.isoformat(), t, horse, div, made, hc_body(center, d.isoformat(), t, horse, f4), jvf, fetched, "raw"))
    return c


def test_hc_body_parses():
    from training import jvdata
    r = jvdata.parse_line("HC", hc_body(0, "2026-10-11", "0630", "2019100001"))
    assert r["f4"] == 52.0 and r["sum_mismatch"] == 0
    assert jvdata.parse_line("HC", hc_body(0, "2026-10-11", "0630", "2019100001", f4=False))["f4"] is None


def test_file_ts_and_visibility():
    assert tr.file_ts("HCSW20261011183000.jvd") == datetime(2026, 10, 11, 18, 30).astimezone()
    assert tr.file_ts("nodigits.jvd") is None


def test_coverage_candidates():
    D = date(2026, 10, 12)
    d1 = D - timedelta(days=1)
    rows = [  # 調教日 D−1。A は D−1 の 23:30 に取得(i で間に合う)、B は D の 08:00 に取得(i では間に合わない、ii では間に合う)
        ("HC", 0, d1, "0600", "A", "1", d1.strftime("%Y%m%d"), True, jvname(d1, 20), iso(d1, 23, 30)),
        ("HC", 0, d1, "0610", "B", "1", d1.strftime("%Y%m%d"), True, jvname(D, 7), iso(D, 8)),
    ]
    vers = tr.load_versions(make_conn(rows), d1, d1)
    final_cut = tr.midnight(START + timedelta(days=42))
    ci = tr.coverage(vers, [D], "i", final_cut, 1)["by_kind"]["美浦の坂路"]
    cii = tr.coverage(vers, [D], "ii", final_cut, 1)["by_kind"]["美浦の坂路"]
    ciii = tr.coverage(vers, [D], "iii", final_cut, 1)["by_kind"]["美浦の坂路"]
    assert (ci["covered"], ci["final"]) == (1, 2)
    assert cii["covered"] == 2
    assert ciii["covered"] == 1  # B のファイル名の時刻は D の 07:00(D の 00:00 より後)


def test_t6_drift_and_deleted_version():
    D = date(2026, 10, 20)
    d1, d3 = D - timedelta(days=1), D - timedelta(days=3)
    rows = [
        # 馬 A: D−3 の記録は締めの前に届いている → ずれ 0
        ("HC", 1, d3, "0600", "A", "1", d3.strftime("%Y%m%d"), True, jvname(d3, 20), iso(d3, 23)),
        # 馬 B: D−1 の記録が締めの後に届く → 締めの版の T6 が 1 少ない
        ("HC", 1, d1, "0600", "B", "1", d1.strftime("%Y%m%d"), True, jvname(D, 9), iso(D, 11)),
        # 馬 C: D−3 の記録が締めの後に区分 0(削除)になる → 締めの版の T6 が 1 多い
        ("HC", 1, d3, "0700", "C", "1", d3.strftime("%Y%m%d"), True, jvname(d3, 20), iso(d3, 23)),
        ("HC", 1, d3, "0700", "C", "0", D.strftime("%Y%m%d"), True, jvname(D, 9), iso(D, 11)),
    ]
    vers = tr.load_versions(make_conn(rows), D - timedelta(days=15), D)
    final_cut = tr.midnight(START + timedelta(days=42))
    out = tr.t6_drift(vers, [D], (14, 1), "i", final_cut)["all"]
    assert out["n"] == 3 and out["zero_rate"] == pytest.approx(1 / 3) and out["mean"] == 0.0
    ch = tr.changed_after(vers, [D], "i", final_cut)
    assert ch["changed"] == 1  # C の削除は D の締めの後の中身の変化(B は D−1 なので対象の範囲 D−14〜D−2 の外)


def test_version_changes_and_premises():
    d = date(2026, 10, 15)
    rows = [
        ("HC", 0, d, "0600", "A", "1", "20261015", False, jvname(d, 12), iso(d, 14)),
        ("HC", 0, d, "0600", "A", "1", "20261016", True, jvname(d + timedelta(days=1), 9), iso(d + timedelta(days=1), 11)),  # f4 NULL → 数値
        ("HC", 0, d, "0610", "B", "1", "20261015", True, jvname(d, 12), iso(d, 14)),
        ("HC", 0, d, "0610", "B", "1", "20261015", True, jvname(d, 18), iso(d, 18, 10)),  # 同じ中身の再提供
        ("HC", 0, d, "0620", "C", "1", "20261015", True, jvname(d, 23), iso(d, 18)),  # ファイルの時刻が取得より後 → (iii) の前提に反する
    ]
    vers = tr.load_versions(make_conn(rows), d, d)
    final_cut = tr.midnight(START + timedelta(days=42))
    vc = tr.version_changes(vers, final_cut, START + timedelta(days=35))
    assert (vc["records"], vc["changes"], vc["same_content_reprovided"], vc["f4_null_flips"]) == (3, 1, 1, 1)
    assert tr.iii_premise(vers, final_cut)["violations"] == 1 and not tr.iii_premise(vers, final_cut)["holds"]
    iiv = tr.ii_violation(vers, final_cut)
    assert iiv["violations"] == 0  # A の 2 つ目は made 10/16、取得 10/16 11:00 < 10/17 00:00


def test_slot_quality_counts_and_stuck():
    d = START
    log = [
        {"type": "end", "spec": "SLOP", "class": "ok", "started": iso(d, 8, 1), "ended": iso(d, 8, 5)},
        {"type": "end", "spec": "WOOD", "class": "no_data", "started": iso(d, 8, 6), "ended": iso(d, 8, 7)},
        {"type": "slot", "slot": datetime(d.year, d.month, d.day, 11).astimezone().isoformat(), "result": "skipped_target_running"},
        {"type": "end", "spec": "SLOP", "class": "temp", "started": iso(d, 14, 1), "ended": iso(d, 16, 1)},  # 120 分 → 止まっていた 1 時間
    ]
    q = tr.slot_quality(log, START)
    assert q["slots_x_specs"] == 35 * 5 * 2
    assert q["by_result"]["ok"] == 1 and q["by_result"]["no_data"] == 1 and q["by_result"]["skipped_target_running"] == 2
    assert q["by_result"]["temp"] == 1 and q["stuck_hours"] == pytest.approx(1.0) and q["stuck_days"] == [START.isoformat()]


def test_decide_order():
    q = {"good_rate": 0.95, "stuck_hours": 0.0}
    cover = {(c, lag): {"min_rate": 0.9} for c in tr.CANDS for lag in (1, 2)}
    drift = {(c, lag): {"all": {"zero_rate": 0.99}} for c in tr.CANDS for lag in (1, 2)}
    cover[("ii", 1)] = {"min_rate": 0.97}
    out = tr.decide(q, 30, {"holds": False}, {"rate": 0.0}, cover, drift)
    assert out["chosen"] == {"cand": "ii", "window": "D−14〜D−1"} and not out["ask_user"]
    assert out["tried"][1]["skipped"]  # (iii) は前提を満たさないので飛ばす
    out2 = tr.decide(q, 20, {"holds": True}, {"rate": 0.0}, cover, drift)
    assert out2["chosen"] is None and out2["ask_user"] and not out2["valid"]["c_judge_days"]
    cover_none = {(c, lag): {"min_rate": 0.5} for c in tr.CANDS for lag in (1, 2)}
    assert tr.decide(q, 30, {"holds": True}, {"rate": 0.0}, cover_none, drift)["ask_user"]


def test_race_days_authorizer(tmp_path):
    p = tmp_path / "r.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE races (race_id TEXT, date TEXT, race_name TEXT)")
    c.execute("CREATE TABLE entries (race_id TEXT, finish_position INTEGER)")
    c.executemany("INSERT INTO races VALUES (?,?,?)", [("202605040101", "2026-10-11", "x"), ("202644101101", "2026-10-11", "y"),
                                                        ("202608040101", "2026-10-12", "z")])
    c.commit()
    c.close()
    assert sorted(tr.race_days(p, date(2026, 10, 10), date(2026, 10, 20))) == ["2026-10-11", "2026-10-12"]


def test_build_report_runs_and_reads_only_window():
    d1 = START + timedelta(days=1)
    rows = [("HC", 0, START, "0600", "A", "1", START.strftime("%Y%m%d"), True, jvname(START, 20), iso(START, 23)),
            ("HC", 0, START + timedelta(days=60), "0600", "Z", "1", "20261209", True, jvname(START, 20), iso(START, 23))]
    rep = tr.build_report(make_conn(rows), [], START, race_day_list=[d1.isoformat()])
    assert rep["judge_days"] == [d1.isoformat()] and rep["decision"]["ask_user"]
    assert rep["version_changes"]["records"] == 1  # 試行の範囲の外(60 日後)の行は読まない


def test_main_guards(tmp_path, monkeypatch):
    monkeypatch.setattr(tr, "OUT", tmp_path / "trial.json")
    with pytest.raises(SystemExit, match="42 日"):
        tr.main(["--start", date.today().isoformat()])
    (tmp_path / "trial.json").write_text("{}")
    with pytest.raises(SystemExit, match="1回だけ"):
        tr.main(["--start", "2026-01-01"])
