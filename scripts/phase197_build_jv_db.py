"""phase197 段 1: TARGET の手元の JV-Data(SE_DATA・ES_DATA)から keiba_jv.db を作る(reports/phase197_jv_central_db_design.md)。

使い方:
  uv run python scripts/phase197_build_jv_db.py list    読むファイルの一覧と大きさだけ(中身は読まない)
  uv run python scripts/phase197_build_jv_db.py build   keiba_jv.db を作る(既にあれば止まる。作り直しは --replace)

守り(設計 D4): TARGET の手元は読むだけ・TFJV.EXE が動いていれば始めない・サーバーには行かない。
読む前と後でファイルのサイズ・更新時刻が同じことを確かめ、違えば作りかけを捨てて止まる。読めない行が 1 つでもあれば止まる。
要約(reports/phase197_logs/build_*.json)は件数・区分・年だけ(着順・払戻は出さない)。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import subprocess
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai import jvdata as J  # noqa: E402

SRC = {"se": Path(r"C:\TFJV\SE_DATA"), "es": Path(r"C:\TFJV\ES_DATA")}
PREFIXES = {"se": ("SR", "SU", "SH"), "es": ("LR", "FS", "LU")}  # RA → SE → HR の順(phase163 D8・D8')
YEARS = tuple(range(2020, 2027))
DB = ROOT / "keiba_jv.db"
LOG = ROOT / "reports" / "phase197_logs"


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def target_running(run=subprocess.run) -> bool | None:
    """TARGET(TFJV.EXE)が動いているか(読み取りだけ、止めない)。確かめられなければ None。"""
    try:
        out = run(["tasklist", "/FI", "IMAGENAME eq TFJV.EXE", "/NH"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return "TFJV.EXE" in (out or "").upper()


def files_for(years=YEARS, src=SRC) -> list[tuple[str, Path]]:
    out = []
    for part, base in src.items():
        for y in years:
            d = base / str(y)
            if not d.is_dir():
                raise SystemExit(f"{y} のフォルダが無い: {d}")
            pre = PREFIXES[part]
            out += [(part, p) for p in sorted((p for x in pre for p in d.glob(f"{x}*.DAT")), key=lambda p: (pre.index(p.name[:2]), p.name))]
    return out


def stat_of(p: Path) -> tuple[int, float]:
    s = p.stat()
    return s.st_size, s.st_mtime


def read_records(p: Path, data: bytes, st: Counter):
    """行(CRLF 抜き)を返す。空白行は数えて捨てる。"""
    lines = data.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    for i, line in enumerate(lines):
        line = line.rstrip(b"\r")
        st["lines"] += 1
        if not line.strip(b" "):
            st["blank"] += 1
            continue
        yield i + 1, line


def build(db: Path, files: list[tuple[str, Path]]) -> dict:
    tmp = db.with_suffix(".db.tmp")
    if tmp.exists():
        tmp.unlink()
    conn = sqlite3.connect(tmp)
    J.init_jv_db(conn)
    started, counts, st, srcs = now(), Counter(), Counter(), []
    try:
        for part, p in files:
            before = stat_of(p)
            data = p.read_bytes()
            srcs.append({"part": part, "path": str(p), "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                         "mtime": datetime.fromtimestamp(before[1]).astimezone().isoformat(timespec="seconds")})
            c: dict[str, int] = {}
            for n, rec in read_records(p, data, st):
                try:
                    J.load_record(conn, rec, p.name, c)
                except J.ParseError as exc:
                    raise SystemExit(f"読めない行 {p}:{n}: {exc}")
            counts.update(c)
            if stat_of(p) != before:
                raise SystemExit(f"読んでいる間にファイルが変わった(TARGET の更新中?): {p}")
            conn.commit()
        counts["finalize_dead_heat_margin"] = J.finalize(conn)
        max_date = conn.execute("SELECT MAX(date) FROM races").fetchone()[0]
        summary = {
            "started_at": started, "ended_at": now(), "files": len(srcs), "lines": st["lines"], "blank": st["blank"],
            "by_type": dict(sorted(counts.items())), "max_race_date": max_date,
            "tables": {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                       for t in ("races", "entries", "payouts", "races_jv", "entries_jv", "payout_heads", "races_ext", "runs_ext")},
            "races_by_year": dict(conn.execute("SELECT substr(date,1,4), COUNT(*) FROM races GROUP BY 1").fetchall()),
            "holdout": {"races_jv": conn.execute("SELECT COUNT(*) FROM races_jv WHERE holdout=1").fetchone()[0],
                        "runs_ext": conn.execute("SELECT COUNT(*) FROM runs_ext WHERE holdout=1").fetchone()[0]},
        }
        conn.execute("INSERT INTO load_log (source, started_at, ended_at, files, counts, max_race_date, ok) VALUES (?,?,?,?,?,?,1)",
                     ("target", started, summary["ended_at"], json.dumps(srcs, ensure_ascii=False),
                      json.dumps(summary["by_type"]), max_date))
        conn.commit()
    except BaseException:
        conn.close()
        tmp.unlink(missing_ok=True)
        raise
    conn.close()
    if db.exists():  # 作り直し: 前の版と、表ごとの件数・前からある列の値が同じことを確かめてから差し替える(phase202 reviewer 2)
        diff = compare(db, tmp)
        summary["compare_with_previous"] = diff
        if diff["mismatch"]:
            tmp.unlink(missing_ok=True)
            raise SystemExit(f"前の版と合わない(差し替えない): {diff['mismatch']}")
        db.replace(db.with_suffix(".prev.db"))  # 前の版は残す(確かめが済むまで)
    tmp.replace(db)
    summary["sources"] = srcs
    return summary


SKIP_COMPARE = {"load_log", "sqlite_sequence"}


def table_digest(conn: sqlite3.Connection, table: str, cols: list[str]) -> tuple[int, str]:
    rows = sorted(repr(r) for r in conn.execute(f"SELECT {', '.join(cols)} FROM {table}"))
    return len(rows), hashlib.sha256("\n".join(rows).encode()).hexdigest()


def compare(old: Path, new: Path) -> dict:
    """前の版にある表ごとに、件数と前からある列(新しく足した列は除く)の値のハッシュを比べる。"""
    a = sqlite3.connect(f"file:{old.as_posix()}?mode=ro", uri=True)
    b = sqlite3.connect(f"file:{new.as_posix()}?mode=ro", uri=True)
    out: dict = {"tables": {}, "mismatch": []}
    try:
        for (t,) in a.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
            if t in SKIP_COMPARE:
                continue
            ca = [r[1] for r in a.execute(f"PRAGMA table_info({t})")]
            cb = {r[1] for r in b.execute(f"PRAGMA table_info({t})")}
            # 前の版で全部が空の列(後から足しただけの列)は比べない
            cols = [c for c in ca if c in cb and a.execute(f"SELECT 1 FROM {t} WHERE {c} IS NOT NULL LIMIT 1").fetchone()]
            if not cols and a.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0:
                cols = [c for c in ca if c in cb]  # 空の表は件数だけ比べる
            if not cols:
                out["mismatch"].append(f"{t} が新しい版に無い")
                continue
            da, db_ = table_digest(a, t, cols), table_digest(b, t, cols)
            out["tables"][t] = {"rows": da[0], "same": da == db_}
            if da != db_:
                out["mismatch"].append(f"{t}({da[0]} 行 → {db_[0]} 行)")
    finally:
        a.close()
        b.close()
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cmd", choices=("list", "build"))
    ap.add_argument("--replace", action="store_true", help="既にある keiba_jv.db を作り直す")
    a = ap.parse_args(argv)
    files = files_for()
    if a.cmd == "list":
        total = 0
        for part, p in files:
            size, mtime = stat_of(p)
            total += size
            print(f"{part}\t{p}\t{size:,}\t{datetime.fromtimestamp(mtime):%Y-%m-%d %H:%M}")
        print(f"{len(files)} ファイル、合計 {total / 1e6:,.1f} MB")
        return 0
    if DB.exists() and not a.replace:
        raise SystemExit(f"{DB.name} が既にある(作り直しは --replace)")
    running = target_running()
    if running is not False:
        raise SystemExit("TARGET(TFJV.EXE)が動いている、または確かめられない。止まってから")
    with J.DbLock(who="phase197_build"):
        summary = build(DB, files)
    LOG.mkdir(parents=True, exist_ok=True)
    out = LOG / f"build_{datetime.now():%Y%m%d%H%M%S}.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: summary.get(k) for k in ("files", "lines", "max_race_date", "tables", "races_by_year", "holdout",
                                                  "compare_with_previous")}, ensure_ascii=False))
    print(f"要約: {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
