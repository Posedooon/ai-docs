"""phase104 の発走前の予想のオッズの指紋(scripts/phase104_odds_digest.py)。"""
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import phase104_odds_digest as od  # noqa: E402


def _db(path: Path) -> Path:
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE predictions (prediction_id INTEGER PRIMARY KEY, race_id TEXT, race_date TEXT, predicted_at TEXT, "
              "model_kind TEXT, is_primary INTEGER, odds_as_of TEXT, odds_source TEXT, odds_json TEXT)")
    c.executemany("INSERT INTO predictions VALUES (?,?,?,?,?,?,?,?,?)", [
        (1, "202605040101", "2026-10-31", "2026-10-31T09:40:00+09:00", "a1:general", 1, "09:39", "netkeiba", '{"A": 2.1}'),
        (2, "202605040101", "2026-10-31", "2026-10-31T09:40:01+09:00", "v2", 0, "09:39", "netkeiba", '{"A": 2.1}'),
        (3, "202605040102", "2026-11-01", "2026-11-01T09:40:00+09:00", "a1:general", 1, None, "none", None),
    ])
    c.commit()
    c.close()
    return path


def _run(db, out, commits):
    return od.run("2026-10-31", db=db, out=out, commit=lambda p, m: commits.append(m) or True)


def test_record_then_same_then_changed(tmp_path):
    db, out, commits = _db(tmp_path / "k.db"), tmp_path / "d.jsonl", []
    assert _run(db, out, commits) == 0
    line = json.loads(out.read_text(encoding="utf-8"))
    assert line["status"] == "recorded" and line["n_rows"] == 2 and [r[0] for r in line["rows"]] == [1, 2]  # その日の行だけ
    assert _run(db, out, commits) == 0 and len(out.read_text(encoding="utf-8").splitlines()) == 1  # 同じなら足さない
    c = sqlite3.connect(db)
    c.execute("INSERT INTO predictions VALUES (4,'202605040103','2026-10-31','2026-10-31T23:00:00+09:00','v2',0,NULL,'none',NULL)")
    c.commit()
    assert _run(db, out, commits) == 0  # 後から足された行は、記録した prediction_id の照合に入らない
    c.execute("UPDATE predictions SET odds_json='{\"A\": 3.0}' WHERE prediction_id=2")
    c.commit()
    c.close()
    assert _run(db, out, commits) == 3  # 書き換えは changed として残る
    last = json.loads(out.read_text(encoding="utf-8").splitlines()[-1])
    assert last["status"] == "changed" and last["recorded_digest"] == line["digest"] and last["digest"] != line["digest"]
    assert len(commits) == 4


def test_deleted_row_is_changed(tmp_path):
    db, out, commits = _db(tmp_path / "k.db"), tmp_path / "d.jsonl", []
    _run(db, out, commits)
    c = sqlite3.connect(db)
    c.execute("DELETE FROM predictions WHERE prediction_id=1")
    c.commit()
    c.close()
    assert _run(db, out, commits) == 3
    assert json.loads(out.read_text(encoding="utf-8").splitlines()[-1])["rows"][0] == [1, None]


def test_git_failure_returns_retry_and_commits_later(tmp_path):
    db, out = _db(tmp_path / "k.db"), tmp_path / "d.jsonl"
    assert od.run("2026-10-31", db=db, out=out, commit=lambda p, m: False) == 1
    commits = []
    assert _run(db, out, commits) == 0 and commits  # 再試行でコミットし直す
    assert len(out.read_text(encoding="utf-8").splitlines()) == 1
