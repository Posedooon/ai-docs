"""中央の開催日ごとに、発走前の予想の行(オッズを含む)の指紋を残す(reports/phase104_v3_forward_design.md 5.1、I)。

- keiba.db の predictions(race_date = その日)の各行の (prediction_id, race_id, predicted_at, model_kind, is_primary,
  odds_as_of, odds_source, odds_json の sha256) と、その並びの sha256 を reports/phase104_odds_digest.jsonl に 1 行で追記し、
  そのファイルだけをコミットする。2027-04 の段1 で、記録した prediction_id の行を作り直して照合する。
- 同じ日の行が既にあれば、同じ prediction_id の行を作り直して比べる。同じなら何もしない。違えば changed の行を足し、終了コード 3。
- 終了コード: 0 成功・何もしない、1 git の失敗(再試行)、3 前の記録と違う(印を残した)。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KEIBA_DB = ROOT / "keiba.db"
OUT = ROOT / "reports" / "phase104_odds_digest.jsonl"
JST = timezone(timedelta(hours=9))
SPEC = "1"
COLS = ("prediction_id", "race_id", "predicted_at", "model_kind", "is_primary", "odds_as_of", "odds_source")


def _sha(s: str | None) -> str | None:
    return None if s is None else hashlib.sha256(s.encode("utf-8")).hexdigest()


def rows_for(conn: sqlite3.Connection, day: str, ids: list[int] | None = None) -> list[list]:
    """(COLS…, odds_json の sha256) の並び。ids があればその prediction_id だけ(無い行は欠けとして [id, None])。"""
    sql = f"SELECT {', '.join(COLS)}, odds_json FROM predictions "
    if ids is None:
        got = conn.execute(sql + "WHERE race_date = ? ORDER BY prediction_id", (day,)).fetchall()
        return [[*r[:-1], _sha(r[-1])] for r in got]
    found = {r[0]: [*r[:-1], _sha(r[-1])] for r in conn.execute(
        sql + f"WHERE prediction_id IN ({','.join('?' * len(ids))})", ids)} if ids else {}
    return [found.get(i, [i, None]) for i in ids]


def digest(rows: list[list]) -> str:
    return hashlib.sha256(json.dumps(rows, ensure_ascii=True, separators=(",", ":")).encode("ascii")).hexdigest()


def read_lines(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def git_commit(path: Path, msg: str, root: Path = ROOT) -> bool:
    rel = path.relative_to(root).as_posix()
    for args in (["git", "add", "--", rel], ["git", "commit", "-m", msg, "--", rel]):
        r = subprocess.run(args, cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0 and "nothing to commit" not in (r.stdout + r.stderr):
            print(f"git の失敗: {' '.join(args[:2])}: {(r.stdout + r.stderr).strip()[:300]}", file=sys.stderr)
            return False
    return True


def run(day: str, db: Path = KEIBA_DB, out: Path = OUT, now=lambda: datetime.now(JST), commit=git_commit) -> int:
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        prev = [x for x in read_lines(out) if x["date"] == day and x["status"] == "recorded"]
        if prev:
            first = prev[0]
            ids = [r[0] for r in first["rows"]]
            again = digest(rows_for(conn, day, ids))
            if again == first["digest"]:  # 前の回で追記の後に git が落ちていれば、ここでコミットし直す
                if not commit(out, f"phase104 発走前の予想のオッズの指紋 {day}(recorded)"):
                    return 1
                print(json.dumps({"date": day, "result": "same"}, ensure_ascii=False))
                return 0
            line = {"date": day, "status": "changed", "spec": SPEC, "at": now().isoformat(timespec="seconds"),
                    "digest": again, "recorded_digest": first["digest"], "rows": rows_for(conn, day, ids)}
            code = 3
        else:
            rows = rows_for(conn, day)
            line = {"date": day, "status": "recorded", "spec": SPEC, "at": now().isoformat(timespec="seconds"),
                    "n_rows": len(rows), "digest": digest(rows), "rows": rows}
            code = 0
    finally:
        conn.close()
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(line, ensure_ascii=False, separators=(",", ":")) + "\n")
    if not commit(out, f"phase104 発走前の予想のオッズの指紋 {day}({line['status']})"):
        return 1
    print(json.dumps({"date": day, "result": line["status"], "rows": len(line["rows"])}, ensure_ascii=False))
    return code


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="発走前の予想のオッズの指紋(phase104)")
    ap.add_argument("--date", required=True)
    a = ap.parse_args(argv)
    datetime.strptime(a.date, "%Y-%m-%d")
    return run(a.date)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
