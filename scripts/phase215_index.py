"""phase215: entries(horse_id) の索引(設計 reports/phase215_perf_size_design.md 2 章)。

  uv run python scripts/phase215_index.py check    --kind nar            前提(journal・索引の有無・件数・空き)
  uv run python scripts/phase215_index.py copy     --kind nar --dest D:\\keiba_backup\\phase215   backup API で写し + sha256
  uv run python scripts/phase215_index.py rehearse --kind nar --path <写し>                      写しに索引を作って時間・大きさ・計画
  uv run python scripts/phase215_index.py verify   --kind nar --other <写し> [--site]           12 の問い合わせ(と地方の印・消し候補)の出力を新旧で比べる
  uv run python scripts/phase215_index.py add      --kind nar            元に索引(logs/weekend_batch.lock が要る)
  uv run python scripts/phase215_index.py drop     --kind nar            戻し

記録は reports/phase215_logs/<cmd>_<kind>_<時刻>.json(値は出さず、ハッシュ・件数・秒だけ)。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JST = timezone(timedelta(hours=9))
LOGS = ROOT / "reports" / "phase215_logs"
LOCK = ROOT / "logs" / "weekend_batch.lock"
INDEX = "idx_entries_horse_id"
INDEX_SQL = f"CREATE INDEX IF NOT EXISTS {INDEX} ON entries(horse_id)"
DBS = {"nar": ROOT / "keiba_nar.db", "keiba": ROOT / "keiba.db", "hist": ROOT / "keiba_hist.db"}
CHUNK = 400
DAYS = 7

# horse_id で絞る問い合わせ(設計 I2 の 12 か所の形)。{q} = IN の穴、date = 比べる日。全部に同じ馬の一覧を入れる
QUERIES = {
    "signals_prev": ("SELECT e.horse_id, r.date, e.race_id, e.passing_order, e.finish_position FROM entries e JOIN races r USING(race_id)"
                     " WHERE e.horse_id IN ({q}) AND r.date < ? AND r.track_code != '65' AND e.finish_position IS NOT NULL"
                     " ORDER BY r.date, e.race_id", "date"),
    "fade_hist": ("SELECT e.horse_id, r.date, e.race_id, e.passing_order, e.finish_position, e.time, r.distance_m, e.jockey_name"
                  " FROM entries e JOIN races r USING(race_id) WHERE e.horse_id IN ({q}) AND r.date < ? AND r.track_code != '65'"
                  " AND e.win_odds IS NOT NULL ORDER BY r.date, e.race_id", "date"),
    "fade_jra_sorted": ("SELECT e.horse_id, r.date, e.popularity, r.conditions, r.race_name FROM entries e JOIN races r USING(race_id)"
                        " WHERE e.horse_id IN ({q}) AND e.win_odds IS NOT NULL AND r.date < ? ORDER BY e.horse_id, r.date, e.race_id", "date"),
    "hana": ("SELECT e.horse_id, e.jockey_id, r.date, e.passing_order, r.distance_m FROM entries e JOIN races r USING(race_id)"
             " WHERE (e.horse_id IN ({q})) AND r.date >= ? AND r.date < ? AND e.finish_position IS NOT NULL ORDER BY r.date, r.race_id", "lo_date"),
    "pace": ("SELECT e.horse_id, r.race_id, r.date, r.track_code, r.surface, r.distance_m FROM entries e JOIN races r USING(race_id)"
             " WHERE e.horse_id IN ({q}) AND r.date >= ? AND r.date < ? AND e.finish_position IS NOT NULL ORDER BY r.date, r.race_id", "lo_date"),
    "lore_min": ("SELECT e.horse_id, min(r.date) FROM entries e JOIN races r USING(race_id) WHERE e.win_odds IS NOT NULL"
                 " AND e.horse_id IN ({q}) GROUP BY e.horse_id ORDER BY e.horse_id", ""),
    "h113_max": ("SELECT e.horse_id, max(r.date) FROM entries e JOIN races r ON r.race_id=e.race_id WHERE e.horse_id IN ({q})"
                 " AND r.date < ? AND (e.finish_position IS NOT NULL OR e.win_odds IS NOT NULL) GROUP BY e.horse_id ORDER BY e.horse_id", "date"),
}
K1_SQL = ("SELECT e.race_id, e.finish_position FROM entries e JOIN races r USING(race_id) WHERE e.horse_id = ? AND r.date < ?"
          " AND e.finish_position IS NOT NULL ORDER BY r.date DESC, e.race_id DESC LIMIT 1")


def ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True, timeout=60)


def rw(path: Path) -> sqlite3.Connection:
    c = sqlite3.connect(str(path), timeout=60, isolation_level=None)
    c.execute("PRAGMA busy_timeout=60000")
    return c


def now_s() -> str:
    return datetime.now(JST).isoformat(timespec="seconds")


def write_log(cmd: str, kind: str, obj: dict) -> Path:
    LOGS.mkdir(parents=True, exist_ok=True)
    p = LOGS / f"{cmd}_{kind}_{datetime.now(JST):%Y%m%d%H%M%S}.json"
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return p


def has_index(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name=?", (INDEX,)).fetchone() is not None


def counts(conn: sqlite3.Connection) -> dict:
    return {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("entries", "races")}


def plan(conn: sqlite3.Connection) -> list[str]:
    sql = QUERIES["signals_prev"][0].format(q="?,?")
    return [r[3] for r in conn.execute("EXPLAIN QUERY PLAN " + sql, ("x", "y", "2026-01-01"))]


def file_sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 22), b""):
            h.update(b)
    return h.hexdigest()


def check(kind: str, path: Path | None = None, free=shutil.disk_usage) -> dict:
    p = path or DBS[kind]
    out = {"kind": kind, "path": str(p), "at": now_s(), "exists": p.exists()}
    if not p.exists():
        return out
    c = ro(p)
    out.update({"journal_mode": c.execute("PRAGMA journal_mode").fetchone()[0], "has_index": has_index(c), "counts": counts(c),
                "plan": plan(c), "size_mb": round(p.stat().st_size / 2**20, 1), "free_gb": round(free(p.parent).free / 2**30, 1),
                "journal_file": (p.parent / (p.name + "-journal")).exists(), "wal_file": (p.parent / (p.name + "-wal")).exists(),
                "quick_check": c.execute("PRAGMA quick_check").fetchone()[0]})
    c.close()
    return out


def copy(kind: str, dest_dir: Path, path: Path | None = None) -> dict:
    """backup API で写す(書き手がいても整った写しになる)。写しの sha256 を記録。"""
    src = path or DBS[kind]
    dest_dir.mkdir(parents=True, exist_ok=True)
    dst = dest_dir / src.name
    if dst.exists():
        raise FileExistsError(dst)
    t = time.perf_counter()
    s, d = ro(src), sqlite3.connect(str(dst))
    s.backup(d, pages=4096)
    d.close()
    s.close()
    out = {"kind": kind, "src": str(src), "dst": str(dst), "at": now_s(), "seconds": round(time.perf_counter() - t, 1),
           "dst_sha256": file_sha(dst), "dst_size_mb": round(dst.stat().st_size / 2**20, 1)}
    c = ro(dst)
    out["dst_counts"] = counts(c)
    out["dst_quick_check"] = c.execute("PRAGMA quick_check").fetchone()[0]
    c.close()
    return out


def _create(path: Path) -> dict:
    c = rw(path)
    before = c.execute("PRAGMA page_count").fetchone()[0] * c.execute("PRAGMA page_size").fetchone()[0]
    t = time.perf_counter()
    c.execute(INDEX_SQL)
    sec = round(time.perf_counter() - t, 2)
    after = c.execute("PRAGMA page_count").fetchone()[0] * c.execute("PRAGMA page_size").fetchone()[0]
    out = {"seconds": sec, "index_mb": round((after - before) / 2**20, 1), "has_index": has_index(c), "plan": plan(c), "counts": counts(c),
           "integrity_check": c.execute("PRAGMA integrity_check").fetchone()[0]}
    c.close()
    return out


def rehearse(kind: str, path: Path) -> dict:
    """写しに索引を作る(元は触らない)。"""
    if Path(path).resolve() == DBS[kind].resolve():
        raise ValueError("rehearse は写しにだけ(元には add)")
    return {"kind": kind, "path": str(path), "at": now_s(), **_create(Path(path))}


def add(kind: str, path: Path | None = None, need_lock: bool = True) -> dict:
    p = path or DBS[kind]
    if need_lock and not LOCK.exists():
        raise RuntimeError(f"{LOCK} を先に置く(作り直しを止める)")
    pre = check(kind, p)
    if pre.get("journal_file"):
        raise RuntimeError("-journal が残っている(書き手が途中)")
    out = {"kind": kind, "path": str(p), "at": now_s(), "before": {k: pre[k] for k in ("counts", "has_index", "plan", "journal_mode", "size_mb")}}
    out["after"] = _create(p)
    out["counts_same"] = out["after"]["counts"] == pre["counts"]
    return out


def drop(kind: str, path: Path | None = None) -> dict:
    p = path or DBS[kind]
    c = rw(p)
    c.execute(f"DROP INDEX IF EXISTS {INDEX}")
    out = {"kind": kind, "path": str(p), "at": now_s(), "has_index": has_index(c), "counts": counts(c),
           "integrity_check": c.execute("PRAGMA integrity_check").fetchone()[0]}
    c.close()
    return out


def recent_horses(conn: sqlite3.Connection, date: str, days: int = DAYS) -> list[str]:
    lo = (datetime.fromisoformat(date) - timedelta(days=days)).date().isoformat()
    return sorted({r[0] for r in conn.execute("SELECT DISTINCT e.horse_id FROM entries e JOIN races r USING(race_id) WHERE r.date >= ? AND r.date <= ?"
                                              " AND e.horse_id IS NOT NULL", (lo, date))})


def query_hashes(conn: sqlite3.Connection, horses: list[str], date: str) -> dict:
    """QUERIES を馬の一覧(CHUNK ずつ)で流し、行の一覧の sha256 と行数。K1 の形は馬ごと。"""
    lo = (datetime.fromisoformat(date) - timedelta(days=365)).date().isoformat()
    out = {}
    for name, (sql, mode) in QUERIES.items():
        h, n = hashlib.sha256(), 0
        for i in range(0, len(horses), CHUNK):
            part = horses[i:i + CHUNK]
            args = (*part, *({"date": (date,), "lo_date": (lo, date), "": ()}[mode]))
            rows = conn.execute(sql.format(q=",".join("?" * len(part))), args).fetchall()
            n += len(rows)
            h.update(json.dumps(rows, ensure_ascii=False, default=str).encode("utf-8"))
        out[name] = {"sha256": h.hexdigest(), "rows": n}
    h, n = hashlib.sha256(), 0
    for hid in horses:
        row = conn.execute(K1_SQL, (hid, date)).fetchone()
        n += row is not None
        h.update(json.dumps([hid, row], default=str).encode("utf-8"))
    out["k1_last"] = {"sha256": h.hexdigest(), "rows": n}
    return out


def site_hashes(conn: sqlite3.Connection, today: str) -> dict:
    """地方の印の重なり・消し候補(scripts/site_signals・site_fade)の出力(記録は書かない)。"""
    sys.path.insert(0, str(ROOT / "scripts"))
    import site_fade
    import site_nar
    import site_signals
    rows, _c = site_nar._load(DBS["nar"])  # 予想の行は元から(索引と無関係)。履歴の問い合わせだけ conn を使う
    _c.close()
    targets = [r for r in rows if r["status"] in ("ok", "ok_stale") and r["race_date"] >= site_signals.START]
    jra_runs = site_signals.load_jra_runs(targets)
    h1, h2, n1, n2 = hashlib.sha256(), hashlib.sha256(), 0, 0
    for r in targets:
        try:
            sig = site_signals.nar(r, conn, jra_runs)
        except Exception as exc:  # noqa: BLE001
            sig = {"error": type(exc).__name__}
        h1.update(json.dumps([r["race_id"], sig], ensure_ascii=False, sort_keys=True, default=str).encode("utf-8"))
        n1 += 1
        if sig and "error" not in sig:
            try:
                fade = site_fade.nar(r, conn, sig)
            except Exception as exc:  # noqa: BLE001
                fade = {"error": type(exc).__name__}
            h2.update(json.dumps([r["race_id"], fade], ensure_ascii=False, sort_keys=True, default=str).encode("utf-8"))
            n2 += 1
    return {"signals": {"sha256": h1.hexdigest(), "races": n1}, "fade": {"sha256": h2.hexdigest(), "races": n2}}


def verify(kind: str, other: Path, path: Path | None = None, site: bool = False, date: str | None = None) -> dict:
    """元(path)と写し(other)で同じ問い合わせを流し、出力のハッシュを比べる。"""
    p = path or DBS[kind]
    date = date or datetime.now(JST).date().isoformat()
    a, b = ro(p), ro(other)
    horses = recent_horses(a, date)
    out = {"kind": kind, "a": str(p), "b": str(other), "at": now_s(), "date": date, "horses": len(horses),
           "a_has_index": has_index(a), "b_has_index": has_index(b), "a_plan": plan(a), "b_plan": plan(b)}
    t = time.perf_counter()
    ha = query_hashes(a, horses, date)
    out["a_seconds"] = round(time.perf_counter() - t, 1)
    t = time.perf_counter()
    hb = query_hashes(b, horses, date)
    out["b_seconds"] = round(time.perf_counter() - t, 1)
    out["queries"] = {k: {"same": ha[k] == hb[k], "rows": ha[k]["rows"]} for k in ha}
    if site:
        t = time.perf_counter()
        sa = site_hashes(a, date)
        out["site_a_seconds"] = round(time.perf_counter() - t, 1)
        t = time.perf_counter()
        sb = site_hashes(b, date)
        out["site_b_seconds"] = round(time.perf_counter() - t, 1)
        out["site"] = {k: {"same": sa[k] == sb[k], "n": sa[k]} for k in sa}
    out["all_same"] = all(v["same"] for v in out["queries"].values()) and all(v["same"] for v in out.get("site", {}).values())
    a.close()
    b.close()
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("check", "copy", "rehearse", "verify", "add", "drop"))
    ap.add_argument("--kind", choices=tuple(DBS), required=True)
    ap.add_argument("--path", type=Path, help="元の代わりのファイル(テスト用)")
    ap.add_argument("--dest", type=Path, help="copy の置き場")
    ap.add_argument("--other", type=Path, help="verify で比べる写し")
    ap.add_argument("--site", action="store_true", help="verify で地方の印・消し候補の出力も比べる(数分)")
    ap.add_argument("--date", help="verify の基準の日(既定は今日)")
    a = ap.parse_args(argv)
    if a.cmd == "check":
        out = check(a.kind, a.path)
    elif a.cmd == "copy":
        out = copy(a.kind, a.dest, a.path)
    elif a.cmd == "rehearse":
        out = rehearse(a.kind, a.path)
    elif a.cmd == "verify":
        out = verify(a.kind, a.other, a.path, a.site, a.date)
    elif a.cmd == "add":
        out = add(a.kind, a.path)
    else:
        out = drop(a.kind, a.path)
    out["log"] = str(write_log(a.cmd, a.kind, out))
    print(json.dumps(out, ensure_ascii=False, indent=1, default=str))
    if a.cmd == "verify" and not out["all_same"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
