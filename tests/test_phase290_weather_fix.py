"""phase290: keiba.db の中央の天候を JRA-VAN の記録で直す(reports/phase290_weather_fix_design.md 3 章のテスト 5 本)。"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import weather_fix as W  # noqa: E402

from keiba_ai import jvdata as J  # noqa: E402
from keiba_ai import storage  # noqa: E402


def _dbs(tmp_path: Path, main_rows, jv_rows) -> tuple[Path, Path]:
    """(race_id, date, weather) の行で keiba.db と keiba_jv.db を作る。track_code は race_id の 5・6 桁目。"""
    paths = (tmp_path / "keiba.db", tmp_path / "keiba_jv.db")
    for p, rows, init in ((paths[0], main_rows, storage.init_db), (paths[1], jv_rows, J.init_jv_db)):
        c = sqlite3.connect(p)
        init(c)
        c.executemany("INSERT INTO races (race_id, date, track_code, weather) VALUES (?,?,?,?)",
                      [(rid, d, rid[4:6], w) for rid, d, w in rows])
        c.commit()
        c.close()
    return paths


def _weather(p: Path) -> dict:
    c = sqlite3.connect(p)
    try:
        return dict(c.execute("SELECT race_id, weather FROM races"))
    finally:
        c.close()


def _lines(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def test_floor_boundary_keeps_rows_below(tmp_path):
    """下限の比較(date >= 2026-10-24)を変えて、指紋・取り置きの側(10-23 より前)の行まで書いたら落ちる。"""
    m, j = _dbs(tmp_path, [("202605040801", "2026-10-23", "曇"), ("202605040901", "2026-10-24", "曇")],
                [("202605040801", "2026-10-23", "晴"), ("202605040901", "2026-10-24", "晴")])
    r = W.apply("test", m, j, tmp_path / "out", locks=())
    assert _weather(m) == {"202605040801": "曇", "202605040901": "晴"}
    assert (r["changed"], r["below_floor_diff"]) == (1, 1)


def test_malformed_date_is_not_written_by_string_compare(tmp_path):
    """書く前の日付の読み直しを外すと、形の違う日付(2026/05/01 は文字の比べで 2026-10-24 より後になる)の取り置きのレースを書いて落ちる。"""
    out = tmp_path / "out"
    m, j = _dbs(tmp_path, [("202605010101", "2026/05/01", "曇")], [("202605010101", "2026/05/01", "晴")])
    r = W.apply("test", m, j, out, locks=())
    assert _weather(m) == {"202605010101": "曇"}
    assert (r["ok"], r.get("error"), _lines(out / "changes.jsonl")) == (False, "date_guard", [])


def test_not_in_jv_or_invalid_is_left_as_is(tmp_path):
    """JRA-VAN に無いレース・値が 6 つの外のレースの天候を、空(NULL)や別の値で上書きしたら落ちる。"""
    m, j = _dbs(tmp_path, [("202605050101", "2026-11-14", "曇"), ("202605040201", "2026-11-08", "曇")],
                [("202605040201", "2026-11-08", None)])
    r = W.apply("test", m, j, tmp_path / "out", locks=())
    assert _weather(m) == {"202605050101": "曇", "202605040201": "曇"}
    assert (r["changed"], r["counts"]) == (0, {"no_jv": 1, "jv_invalid": 1})


def test_reverted_value_is_fixed_again_and_journaled_once(tmp_path):
    """取り直しでアイコンの値に戻ったのを直さない・前の値を記録に残さない・同じ値を書き続ける(冪等でない)と落ちる。"""
    out = tmp_path / "out"
    m, j = _dbs(tmp_path, [("202608041005", "2026-10-31", "曇")], [("202608041005", "2026-10-31", "晴")])
    first = W.apply("test", m, j, out, locks=())
    c = sqlite3.connect(m)
    c.execute("UPDATE races SET weather='曇' WHERE race_id='202608041005'")  # 翌週の取り直しで戻った形
    c.commit()
    c.close()
    second = W.apply("test", m, j, out, locks=())
    third = W.apply("test", m, j, out, locks=())
    assert [first["changed"], second["changed"], third["changed"]] == [1, 1, 0]
    assert _weather(m) == {"202608041005": "晴"}
    log = _lines(out / "changes.jsonl")
    assert [(x["before"], x["after"], x["run_id"]) for x in log] == [("曇", "晴", first["run_id"]), ("曇", "晴", second["run_id"])]


def test_lock_before_or_after_read_writes_nothing(tmp_path, monkeypatch):
    """一括処理・keiba_jv.db の書き手の lock を、始めに見ない・読んだ後に始まったのを書く直前に見直さないと落ちる。"""
    lock = tmp_path / "weekend_batch.lock"
    lock.write_text("", encoding="utf-8")
    m, j = _dbs(tmp_path, [("202605041101", "2026-11-01", "曇")], [("202605041101", "2026-11-01", "晴")])
    r1 = W.apply("test", m, j, tmp_path / "out1", locks=(lock,))
    seen = iter([[], [{"lock": lock.name, "age_h": 0.0}]])  # 始めは無く、読んだ後に現れる
    monkeypatch.setattr(W, "_busy", lambda locks: next(seen))
    r2 = W.apply("test", m, j, tmp_path / "out2", locks=(lock,))
    assert _weather(m) == {"202605041101": "曇"}
    assert [(r["changed"], r["committed"], r.get("skipped")) for r in (r1, r2)] == [(0, False, "lock"), (0, False, "lock_after_begin")]
    assert _lines(tmp_path / "out1" / "changes.jsonl") == []
