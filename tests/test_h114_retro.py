"""phase162 H114 の守りと読み(合成の記録だけ。DB・JV-Link は開かない)。"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import h114_retro as r  # noqa: E402


def _rec(date, group, marks, strict=False):
    return {"rid": f"{date.replace('-', '')}01", "date": date, "group": group, "strict": strict, "marks": marks,
            "ranks": {str(n): i + 1 for i, n in enumerate(marks)}}


@pytest.fixture
def tmp_logs(tmp_path, monkeypatch):
    monkeypatch.setattr(r, "LOG", tmp_path)
    monkeypatch.setattr(r, "RECORDS", tmp_path / "records.jsonl")
    monkeypatch.setattr(r, "COUNTS", tmp_path / "counts.json")
    monkeypatch.setattr(r, "RUN", tmp_path / "run.json")
    ledger = tmp_path / "ledger.md"
    ledger.write_text("台帳\n", encoding="utf-8")
    monkeypatch.setattr(r, "LEDGER", ledger)
    monkeypatch.setattr(r.h, "head", lambda: "HEAD")
    monkeypatch.setattr(r.h, "dirty", lambda paths: [])
    return tmp_path


def test_prior_starts_use_only_days_before(tmp_path):
    """初出走の判定は、その日より前の出走(着順か確定単勝のある行)だけ。同じ日・後の日の出走、取消(両方 NULL)は数えない(reviewer 4)。"""
    import sqlite3
    db = tmp_path / "k.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE races (race_id TEXT, date TEXT)")
    c.execute("CREATE TABLE entries (race_id TEXT, horse_id TEXT, finish_position INTEGER, win_odds REAL)")
    c.executemany("INSERT INTO races VALUES (?,?)", [("A", "2025-02-01"), ("B", "2025-03-01"), ("C", "2025-03-08"), ("D", "2025-01-10")])
    c.executemany("INSERT INTO entries VALUES (?,?,?,?)", [("A", "h1", 3, 5.0), ("B", "h2", 1, 2.0), ("C", "h3", 2, 4.0), ("D", "h4", None, None)])
    c.commit()
    c.close()
    got = r.h.prior_start_set({"h1", "h2", "h3", "h4"}, "2025-03-01", dbs=(db,))
    assert got == {"h1": "2025-02-01"}


def test_t10_uses_only_interim_odds_at_or_before_t(tmp_path):
    """T−10 は区分 1 のうち t 以前の最新だけ。t より後と確定(区分 4)は使わない。collect は t − 5 分より古ければ欠けにする(reviewer 4)。"""
    jdb = r.h.jdb
    conn = jdb.connect(tmp_path / "jv.db")
    rows = [("1", "2025-03-01T14:20:00+09:00", 3.0), ("1", "2025-03-01T14:31:00+09:00", 2.0), ("4", "2025-03-01T14:25:00+09:00", 1.5)]
    for kind, at, w in rows:
        conn.execute("INSERT INTO odds_ts (race_id, data_kind, announced_at, fetched_at, horse_number, win_odds, win_flag, src_file, src_sha256) "
                     "VALUES (?,?,?,?,?,?,?,?,?)", ("202506010101", kind, at, at, 1, w, "ok", "test", "0"))
    at, snap = jdb.as_of(conn, "202506010101", "2025-03-01T14:30:00+09:00")
    assert at == "2025-03-01T14:20:00+09:00" and snap[1]["win"] == 3.0
    assert r.h.SPEC["window_minutes"] == 5 and r.h.SPEC["t_minus"] == 10
    conn.close()


def test_gate_needs_250_marks_and_low_missing():
    assert r.gate({"high_marks": 250, "missing_share": 0.05})["pass"]
    assert not r.gate({"high_marks": 249, "missing_share": 0.0})["pass"]
    assert not r.gate({"high_marks": 400, "missing_share": 0.051})["pass"]


def test_axes_two_way_reading():
    assert r.axes({"diff_q": [0.01, 0.02, 0.1, 0.2, 0.3], "roi_mark_q": [1.01, 1.02, 1.1, 1.2, 1.3], "keep": True}) == \
        {"axis1": "差は 0 より良い", "axis2": "100% より良い", "keep": True}
    a = r.axes({"diff_q": [-0.1, -0.05, 0.02, 0.1, 0.12], "roi_mark_q": [0.70, 0.72, 0.80, 0.88, 0.95], "keep": False})
    assert a["axis1"] == "区別できない" and a["axis2"] == "100% は今回のデータで排除できた"
    assert r.axes({"diff_q": [-0.3, -0.2, -0.1, -0.05, -0.01], "roi_mark_q": [0.9, 0.92, 0.98, 1.04, 1.06]})["axis1"] == "差は 0 より悪い"
    assert r.axes({"diff_q": [0.0, 0.01, 0.05, 0.1, 0.12], "roi_mark_q": [0.9, 0.92, 0.98, 1.04, 1.0]})["axis1"] == "区別できない"


def test_drop_top():
    rows = [("2025-03-01", 1, 100.0, 0.0), ("2025-03-01", 2, 100.0, 120.0), ("2025-03-02", 1, 100.0, 500.0)]
    assert r.drop_top(rows) == 0.6
    assert r.drop_top(rows[:1]) is None


def test_counts_once_and_filters_period(tmp_logs, monkeypatch):
    recs = [_rec("2024-12-31", "high", [1]), _rec("2025-03-01", "high", [1, 2]), _rec("2026-09-30", "low", [3]), _rec("2026-10-01", "high", [4])]
    reasons = {"no_post": 0, "post_ambiguous": 0, "no_t10": 0, "few_alive": 0, "no_hid": 0}
    monkeypatch.setattr(r.h, "collect", lambda period, with_t3=True: (recs, dict(reasons)))
    out = r.run_counts()
    assert out["races"] == 2 and out["high_marks"] == 2 and out["low_marks"] == 1
    assert not out["gate"]["pass"]
    assert out["by_year"]["2025"]["high_marks"] == 2
    with pytest.raises(SystemExit):
        r.run_counts()


def test_run_refuses_without_gate_ledger_or_sha(tmp_logs, monkeypatch):
    recs = [_rec("2025-03-01", "high", [1, 2, 3])]
    b = r.h.dumps_records(recs)
    r.RECORDS.write_bytes(b)
    c = {"gate": {"pass": False}, "high_marks": 3, "missing_share": 0.0, "records_sha": r.h.sha_bytes(b), "period": ["2025-01-01", "2026-09-30"]}
    r.COUNTS.write_text(json.dumps(c), encoding="utf-8")
    with pytest.raises(SystemExit, match="門"):
        r.run_judge()
    c["gate"]["pass"] = True
    r.COUNTS.write_text(json.dumps(c), encoding="utf-8")
    with pytest.raises(SystemExit, match="台帳"):
        r.run_judge()
    r.LEDGER.write_text(f"台帳 {r.LEDGER_MARK}\n", encoding="utf-8")
    r.RECORDS.write_bytes(b + b"\n")
    with pytest.raises(SystemExit, match="sha"):
        r.run_judge()


def test_run_writes_once_with_reading(tmp_logs, monkeypatch):
    recs = [_rec("2025-03-01", "high", [1, 2]), _rec("2025-03-01", "low", [1]), _rec("2026-02-01", "high", [1], strict=True), _rec("2026-02-01", "low", [2])]
    b = r.h.dumps_records(recs)
    r.RECORDS.write_bytes(b)
    r.COUNTS.write_text(json.dumps({"gate": {"pass": True}, "high_marks": 3, "missing_share": 0.0, "records_sha": r.h.sha_bytes(b),
                                    "period": ["2025-01-01", "2026-09-30"]}), encoding="utf-8")
    r.LEDGER.write_text(f"{r.LEDGER_MARK}\n", encoding="utf-8")
    monkeypatch.setitem(r.SPEC, "n_boot", 200)

    def fake_payout(rs, which="複勝", marks_key="marks"):
        rows = [(x["date"], x["ranks"][str(n)], 100.0, 110.0 if n == 1 else 0.0) for x in rs for n in x["marks"]]
        return rows, {"bets": len(rows), "refunded": 0, "no_result": 0, "no_payout_row": 0}
    monkeypatch.setattr(r.h, "payout_rows", fake_payout)
    out = r.run_judge()
    assert out["main"]["n_mark"] == 3 and out["main"]["n_ctrl"] == 2
    assert set(out["secondary"]["by_year"]) == {"2025", "2026"}
    assert out["reading"]["axis1"] in ("差は 0 より良い", "区別できない", "差は 0 より悪い")
    with pytest.raises(SystemExit, match="1 回"):
        r.run_judge()


def test_run_stops_on_missing_payout_rows(tmp_logs, monkeypatch):
    recs = [_rec("2025-03-01", "high", [1, 2])]
    b = r.h.dumps_records(recs)
    r.RECORDS.write_bytes(b)
    r.COUNTS.write_text(json.dumps({"gate": {"pass": True}, "high_marks": 2, "missing_share": 0.0, "records_sha": r.h.sha_bytes(b),
                                    "period": ["2025-01-01", "2026-09-30"]}), encoding="utf-8")
    r.LEDGER.write_text(f"{r.LEDGER_MARK}\n", encoding="utf-8")
    monkeypatch.setattr(r.h, "payout_rows", lambda rs, which="複勝", marks_key="marks": ([], {"bets": 0, "refunded": 0, "no_result": 0, "no_payout_row": 2}))
    with pytest.raises(SystemExit, match="払戻"):
        r.run_judge()
    assert not r.RUN.exists()
