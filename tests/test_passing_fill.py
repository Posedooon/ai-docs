"""phase60 通過順位の補填のテスト。fixture は 2026-10-10 東京1R の実際の結果ページ(列は空、表あり。テスト専用)。"""

import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import passing_fill as pf  # noqa: E402
from keiba_ai import cli, parser, storage  # noqa: E402

RID = "202605040301"
HTML = (ROOT / "tests" / "fixtures" / "jra_result_sameday_202605040301.html").read_text(encoding="utf-8")


class _Cache:
    def __init__(self, pages):
        self.pages = pages

    def get(self, key):
        return self.pages.get(key)


def _db(scratch_last=False):
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    res = parser.parse_race_result(HTML, race_id=RID)
    storage.insert_race(conn, {**res["race"], "race_id": RID, "date": "2026-10-10", "track_code": "05"})
    for e in res["entries"]:
        storage.insert_entry(conn, {**e, "race_id": RID})
    if scratch_last:  # テスト専用: 着順の無い馬を作る(競走中止の想定)
        conn.execute("update entries set finish_position=null where race_id=? and horse_number=15", (RID,))
    conn.commit()
    return conn


def _cache():
    return _Cache({cli.NETKEIBA_RESULT_URL.format(race_id=RID): HTML})


def test_sameday_page_has_empty_column():
    res = parser.parse_race_result(HTML, race_id=RID)
    assert all(e.get("passing_order") is None for e in res["entries"])  # 当日のページは列が空(phase60 1章)


def test_fill_race_fills_finishers_only(tmp_path):
    conn = _db(scratch_last=True)
    j = tmp_path / "j.jsonl"
    assert pf.fill_race(conn, _cache(), RID, j) == "filled"
    rows = dict(conn.execute("select horse_number, passing_order from entries where race_id=?", (RID,)))
    assert rows[15] is None  # 着順の無い馬は埋めない
    assert all(v and all(x.isdigit() for x in v.split("-")) for n, v in rows.items() if n != 15)
    assert rows[12] == "1-1" and rows[14] == "2-2"  # 表の (*12, 14): * の 12 が 1 番手、14 はその次(nar.corner_ranks の決まり)
    rec = pf.journal(j)[-1]
    assert rec["result"] == "filled" and rec["values"]["12"] == "1-1"
    assert pf.fill_race(conn, _cache(), RID, j) == "skip:not_missing"  # 2 回目は何もしない


def test_fill_does_not_overwrite_and_skips_without_table(tmp_path):
    conn = _db()
    conn.execute("update entries set passing_order='9-9' where race_id=? and horse_number=1", (RID,))
    assert pf.fill_race(conn, _cache(), RID, tmp_path / "j.jsonl") == "skip:not_missing"  # 一部でも値があるレースは触らない
    conn = _db()
    no_table = HTML.replace("Corner_Num", "Corner_X")
    r = pf.fill_race(conn, _Cache({cli.NETKEIBA_RESULT_URL.format(race_id=RID): no_table}), RID, tmp_path / "j.jsonl")
    assert r.startswith("skip:") and conn.execute("select count(*) from entries where passing_order is not null").fetchone()[0] == 0


def test_verify_counts_agreement(tmp_path):
    conn = _db()
    j = tmp_path / "j.jsonl"
    pf.fill_race(conn, _cache(), RID, j)
    vals = pf.to_verify("2026-10-17", j)[RID] if RID in pf.to_verify("2026-10-17", j) else None
    vals = vals or pf.journal(j)[-1]["values"]
    assert pf.verify_race(conn, RID, vals, j) == f"{len(vals)}/{len(vals)}"  # 列(ここでは埋めた値)と一致
    assert RID not in pf.to_verify("2026-10-17", j)  # 照合済みは対象から外れる
    conn2 = _db()
    assert pf.verify_race(conn2, RID, vals, j) is None  # 列がまだ空なら照合しない


def test_fill_dates_isolates_errors(tmp_path, monkeypatch):
    conn = _db()
    monkeypatch.setattr(pf, "fill_race", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    out = pf.fill_dates(conn, _cache(), "2026-10-03", "2026-10-12", tmp_path / "j.jsonl")
    assert out["failed"] == [RID]  # 例外は受け止める(一括処理を止めない)


def test_fill_dates_respects_fill_from(tmp_path):
    conn = _db()
    conn.execute("update races set date='2026-09-27' where race_id=?", (RID,))
    out = pf.fill_dates(conn, _cache(), "2026-09-01", "2026-10-12", tmp_path / "j.jsonl")
    assert out["filled"] == []  # 確認期間より前は埋めない
