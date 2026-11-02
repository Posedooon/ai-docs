"""TARGET の CK_DATA(坂路 HC・ウッド WC)→ keiba_training.db(設計 phase49 3章)。C:\\TFJV は読むだけ。

使い方: python scripts/training/ingest.py [--src C:\\TFJV\\CK_DATA] [--from 2019-01-01] [--to 9999-12-31] [--db keiba_training.db]
- 同じファイル(sha256 が同じ)は飛ばす(やり直しても同じ結果)。中身が変わったファイルは行ごとに比べ、同じキーで違う中身は
  training_conflict に記録して続け、最後に終了コード 1 を返す(衝突が 1 件でもあれば探索に進まない)。
- 不正な行(長さ・文字・範囲・ファイル名との食い違い)は取り込まず数える。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from training import jvdata  # noqa: E402

DEFAULT_SRC = Path(r"C:\TFJV\CK_DATA")
DEFAULT_DB = ROOT / "keiba_training.db"

SLOPE_COLS = ["center", "date", "time", "horse_id", "f4", "lap4_3", "f3", "lap3_2", "f2", "lap2_1", "lap1", "sum_mismatch", "src"]
WOOD_COLS = (["center", "date", "time", "horse_id", "course", "direction"]
             + [c for pair in zip(jvdata.WOOD_TOTALS, jvdata.WOOD_LAPS) for c in pair] + ["lap1", "over", "sum_mismatch", "src"])
KEY = ("center", "date", "time", "horse_id")

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS training_slope ({", ".join(c + (" TEXT" if c in ("date", "time", "horse_id", "src") else " REAL" if c not in ("center", "sum_mismatch") else " INTEGER") for c in SLOPE_COLS)},
    PRIMARY KEY (center, date, time, horse_id));
CREATE TABLE IF NOT EXISTS training_wood ({", ".join(c + (" TEXT" if c in ("date", "time", "horse_id", "src", "course", "direction") else " INTEGER" if c in ("center", "over", "sum_mismatch") else " REAL") for c in WOOD_COLS)},
    PRIMARY KEY (center, date, time, horse_id));
CREATE TABLE IF NOT EXISTS training_ingest_log (
    file TEXT NOT NULL, sha256 TEXT NOT NULL, ingested_at TEXT NOT NULL, lines INTEGER, inserted INTEGER, same INTEGER,
    bad INTEGER, conflicts INTEGER, bad_reasons TEXT, code_commit TEXT, PRIMARY KEY (file, sha256));
CREATE TABLE IF NOT EXISTS training_conflict (
    kind TEXT, center INTEGER, date TEXT, time TEXT, horse_id TEXT, existing TEXT, incoming TEXT, file TEXT, found_at TEXT);
CREATE INDEX IF NOT EXISTS idx_slope_horse ON training_slope (horse_id, date);
CREATE INDEX IF NOT EXISTS idx_wood_horse ON training_wood (horse_id, date);
CREATE INDEX IF NOT EXISTS idx_slope_day ON training_slope (date, center);
CREATE INDEX IF NOT EXISTS idx_wood_day ON training_wood (date, center, course, direction);
"""


def connect(path: Path | str = DEFAULT_DB) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    return conn


def commit_hash() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip() or None
    except OSError:
        return None


def parse_file(path: Path) -> tuple[str, list[dict], dict]:
    """1 ファイル → (種類, 行の辞書, 不正な行の理由ごとの数)。"""
    kind, center, date = jvdata.file_meta(path.name)
    rows, bad = [], {}
    for raw in path.read_bytes().decode("cp932").splitlines():
        if not raw:
            continue
        try:
            r = jvdata.parse_line(kind, raw)
        except jvdata.ParseError as exc:
            key = str(exc).split("(")[0].split(":")[0]
            bad[key] = bad.get(key, 0) + 1
            continue
        if r["center"] != center or r["date"] != date:
            bad["ファイル名とトレセン・日付の食い違い"] = bad.get("ファイル名とトレセン・日付の食い違い", 0) + 1
            continue
        r["src"] = path.name
        rows.append(r)
    return kind, rows, bad


def ingest_file(conn, path: Path, now: str, commit: str | None) -> dict:
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    if conn.execute("SELECT 1 FROM training_ingest_log WHERE file=? AND sha256=?", (path.name, sha)).fetchone():
        return {"skipped_file": 1}
    kind, rows, bad = parse_file(path)
    table, cols = ("training_slope", SLOPE_COLS) if kind == "HC" else ("training_wood", WOOD_COLS)
    inserted = same = conflicts = 0
    seen = set()
    for r in rows:
        key = tuple(r[k] for k in KEY)
        if key in seen:
            bad["ファイルの中の同じキー"] = bad.get("ファイルの中の同じキー", 0) + 1
            continue
        seen.add(key)
        vals = [r[c] for c in cols]
        cur = conn.execute(f"INSERT OR IGNORE INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", vals)
        if cur.rowcount == 1:
            inserted += 1
            continue
        old = conn.execute(f"SELECT {', '.join(cols)} FROM {table} WHERE center=? AND date=? AND time=? AND horse_id=?", key).fetchone()
        if list(old[:-1]) == vals[:-1]:  # src(ファイル名)以外が同じなら同じ中身
            same += 1
        else:
            conflicts += 1
            conn.execute("INSERT INTO training_conflict VALUES (?,?,?,?,?,?,?,?,?)",
                         (kind, *key, json.dumps(old, ensure_ascii=False), json.dumps(vals, ensure_ascii=False), path.name, now))
    n_bad = sum(bad.values())
    conn.execute("INSERT INTO training_ingest_log VALUES (?,?,?,?,?,?,?,?,?,?)",
                 (path.name, sha, now, len(rows) + n_bad, inserted, same, n_bad, conflicts, json.dumps(bad, ensure_ascii=False), commit))
    return {"files": 1, "inserted": inserted, "same": same, "bad": n_bad, "conflicts": conflicts}


def iter_files(src: Path, date_from: str, date_to: str = "9999-12-31"):
    for p in sorted(src.glob("*/*/*.DAT")):
        try:
            _kind, _c, date = jvdata.file_meta(p.name)
        except jvdata.ParseError:
            continue
        if date_from <= date <= date_to:
            yield p


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=str(DEFAULT_SRC))
    ap.add_argument("--from", dest="date_from", default="2019-01-01")
    ap.add_argument("--to", dest="date_to", default="9999-12-31")
    ap.add_argument("--db", default=str(DEFAULT_DB))
    a = ap.parse_args(argv)
    conn = connect(a.db)
    now = datetime.now().isoformat(timespec="seconds")
    commit = commit_hash()
    total = {"files": 0, "skipped_file": 0, "inserted": 0, "same": 0, "bad": 0, "conflicts": 0}
    for i, p in enumerate(iter_files(Path(a.src), a.date_from, a.date_to), 1):
        res = ingest_file(conn, p, now, commit)
        for k, v in res.items():
            total[k] += v
        if i % 500 == 0:
            conn.commit()
            print(f"{i} ファイル: {json.dumps(total, ensure_ascii=False)}", flush=True)
    conn.commit()
    print(json.dumps(total, ensure_ascii=False))
    return 1 if total["conflicts"] else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
