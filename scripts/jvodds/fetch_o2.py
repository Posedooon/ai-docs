"""phase155 時系列オッズ 馬連(0B42)の取得と取り込み(設計 3・4 章)。0B41 の fetch.py の部品(排他・枠の待ち・列挙・分類)を使い回す。

使い方:
  python scripts/jvodds/fetch_o2.py probe RACE_ID            段 0: 1 レースだけ取り、刻み・行数・組の数を報告(値は読むが着順は読まない)
  python scripts/jvodds/fetch_o2.py backfill --from D --to D 段 1: 期間の中央の全レースを古い日から順に(1 レース 1 回・5 秒・1 日 1 回の再試行)
  python scripts/jvodds/fetch_o2.py weekly                   段 2: 直近 8 日の中央のレース
  python scripts/jvodds/fetch_o2.py counts                   件数だけ

守り: JV-Link の排他(data/raw/jravan/jvlink.lock、0B41・調教と共有)、調教の枠の後 15 分は待つ、STOP(data/raw/jravan/umaren_ts/STOP)で止まる
(空きが 10 GB を切ったら自分で置き、週次の始めに C の空きが 15 GB 以上なら自分で置いた物だけ外す。phase250 R10)、
着順・払戻の表は開かない、同じレースの失敗は 1 日 1 回まで。DB は keiba_jv_umaren.db(0B41 の DB は開かない)。
生のファイルは取り込んだ直後に gzip(全時点)。DB は区分 1 を最後の中間 − 45 分以降だけ(間引き、db_umaren.THIN_MINUTES)。
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import shutil
import sqlite3
import subprocess
import sys
import time
from collections import deque
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from jvodds import db_umaren as udb  # noqa: E402
from jvodds import db_v2 as V  # noqa: E402
from jvodds import fetch as f0  # noqa: E402
from jvodds import o1, o2  # noqa: E402

SPEC = "0B42"
BUF_SIZE = 2200  # O2 は 2042 バイト
BASE = ROOT / "data" / "raw" / "jravan" / "umaren_ts"
STOP = BASE / "STOP"
MODE_PREFIX = "o2_"
MIN_FREE_GB = 10.0  # 空きがこれを切ったら STOP を置いて止まる(レビュー 5)
CLEAR_FREE_GB = f0.CLEAR_FREE_GB  # 週次の始めに、自分で置いた空き不足の STOP をこの空きがあれば外す(phase250 R10)
SELF_STOP_BY = "scripts/jvodds/fetch_o2.py"  # 自分で置いた STOP の印(中身の set_by)


def run_ps(key: str, raw: Path, summary: Path, run=subprocess.run) -> dict:
    raw.parent.mkdir(parents=True, exist_ok=True)
    cmd = [f0.PS32, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(f0.PS_SCRIPT),
           "-Key", key, "-RawPath", str(raw), "-SummaryPath", str(summary), "-DataSpec", SPEC, "-BufSize", str(BUF_SIZE)]
    run(cmd, capture_output=True, text=True, timeout=600)
    if not summary.exists():
        return {"exception": "summary が無い(PowerShell が落ちた)"}
    return json.loads(summary.read_text(encoding="utf-8"))


def read_records(text: str) -> tuple[list[o2.O2Record], int]:
    """生の本文(1 行 = filename<TAB>レコード)から O2 の行を読む。(レコード, 読めなかった行の数)。"""
    recs, bad = [], 0
    for line in text.splitlines():
        if "\t" not in line:
            continue
        _fname, rec = line.split("\t", 1)
        if not rec.startswith("O2"):
            continue
        try:
            recs.append(o2.parse_o2(rec))
        except o1.ParseError:
            bad += 1
    return recs, bad


def thin(recs: list[o2.O2Record], minutes: int = udb.THIN_MINUTES) -> tuple[list[o2.O2Record], int]:
    """区分 1 は最後の中間の発表 − minutes 分以降だけ残す。区分 2〜5 は全部。(残した物, 落とした数)。"""
    mids = [r.announced_at for r in recs if r.data_kind == "1" and r.announced_at]
    if not mids:
        return recs, 0
    cut = datetime.fromisoformat(max(mids)) - timedelta(minutes=minutes)
    keep, dropped = [], 0
    for r in recs:
        if r.data_kind == "1" and r.announced_at and datetime.fromisoformat(r.announced_at) < cut:
            dropped += 1
        else:
            keep.append(r)
    return keep, dropped


def ingest_text(conn: sqlite3.Connection, text: str, src_file: str, sha: str, fetched_at: str) -> dict:
    """トランザクションの中で呼ぶ(呼ぶ側が BEGIN IMMEDIATE … COMMIT を持つ。レビュー 5: 1 レース = 1 トランザクション)。
    特殊値(無投票・取消・登録なし)のオッズは NULL で flag に状態(レビュー 3)。区分 9・0 も行として残す(as_of は区分 1 だけ返す)。"""
    recs, bad = read_records(text)
    kept, thinned = thin(recs)
    v2 = V.is_v2(conn)  # phase198: v2 の形なら本体と src の表へ(VIEW umaren_ts から見える行は同じ)
    sid = V.src_id(conn, fetched_at, src_file, sha) if v2 and kept else None
    inserted = dup = 0
    kinds: dict[str, int] = {}
    flags: dict[str, int] = {}
    ats: set[str] = set()
    race_id = recs[0].race_id if recs else None
    for r in kept:
        kinds[r.data_kind] = kinds.get(r.data_kind, 0) + 1
        at = r.announced_at or f"{r.made_on}T00:00:00+09:00"
        ats.add(at)
        for pair, ov, pop in r.pairs:
            flags[ov.flag] = flags.get(ov.flag, 0) + 1
            vals = (ov.value, ov.flag, pop, r.n_entries, r.n_runners, r.sale_flag, r.sold)
            if v2:
                n = V.insert(conn, "umaren", sid, (r.race_id, r.data_kind, at, pair), vals)
            else:
                n = conn.execute(
                    "INSERT OR IGNORE INTO umaren_ts (race_id, data_kind, announced_at, fetched_at, pair, odds, flag, pop, "
                    "n_entries, n_runners, sale_flag, sold, src_file, src_sha256) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (r.race_id, r.data_kind, at, fetched_at, pair, *vals, src_file, sha)).rowcount
            if n:
                inserted += 1
            else:
                dup += 1
    mids = sorted(r.announced_at for r in recs if r.data_kind == "1" and r.announced_at)
    last_mid = mids[-1] if mids else None
    cut_at = (datetime.fromisoformat(last_mid) - timedelta(minutes=udb.THIN_MINUTES)).isoformat() if last_mid else None
    if race_id:
        conn.execute("INSERT OR IGNORE INTO race_thin (race_id, fetched_at, last_mid, cut_at, n_mid_total, n_mid_kept) VALUES (?,?,?,?,?,?)",
                     (race_id, fetched_at, last_mid, cut_at, len(mids), len(mids) - thinned))
    return {"parsed": len(recs), "inserted": inserted, "dup_ignored": dup, "bad": bad, "thinned": thinned, "kinds": kinds, "flags": flags,
            "announced": sorted(ats), "file_sha256": sha, "pairs_per_record": max((len(r.pairs) for r in recs), default=0),
            "last_mid": last_mid, "cut_at": cut_at}


def gzip_raw(raw: Path, sha: str) -> Path:
    """生のファイルを gzip し、gz を読み戻して sha256 が一致したら元を消す(レビュー 5)。既に gz があれば上書きしない。"""
    gz = raw.with_name(raw.name + ".gz")
    if not gz.exists():
        with raw.open("rb") as src, gzip.open(gz, "wb") as dst:
            dst.write(src.read())
    with gzip.open(gz, "rb") as g:
        back = hashlib.sha256(g.read()).hexdigest()
    if back != sha:
        raise RuntimeError(f"gz の読み戻しの sha256 が一致しない: {gz}")
    raw.unlink()
    return gz


def ingest_file(conn: sqlite3.Connection, raw: Path, fetched_at: str) -> dict:
    """生のファイルを umaren_ts に追記(間引き・重複は無視して数える)し、gzip する。src_file は gz の相対パス、sha256 は生の本文。
    1 ファイル = 1 トランザクション。途中で落ちたら何も入らない。"""
    data = raw.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    gz_rel = str((raw.with_name(raw.name + ".gz")).relative_to(ROOT))
    conn.execute("BEGIN IMMEDIATE")
    try:
        out = ingest_text(conn, data.decode("cp932", errors="replace"), gz_rel, sha, fetched_at)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    gzip_raw(raw, sha)
    return out


def free_gb(path: Path = ROOT) -> float:
    return shutil.disk_usage(str(path)).free / 1024 ** 3


def stop_if_low_space(min_free_gb: float = MIN_FREE_GB) -> bool:
    """空きが下限を切ったら STOP を置いて True(レビュー 5)。中身は自分で置いた印の JSON(phase250 R10、fetch.put_low_space_stop)。"""
    free = free_gb()
    if free < min_free_gb:
        f0.put_low_space_stop(STOP, SELF_STOP_BY, free, min_free_gb)
        return True
    return False


def fetch_race(conn: sqlite3.Connection, race_id: str, race_date: str, mode: str) -> dict:
    key = o1.rt_key(race_id, race_date)
    started = f0.now_iso()
    stamp = datetime.now(f0.JST).strftime("%Y%m%d%H%M%S")
    day_dir = BASE / race_date.replace("-", "")
    raw = day_dir / f"{race_id}_{stamp}.txt"
    summary = day_dir / f"{race_id}_{stamp}.summary.json"
    s = run_ps(key, raw, summary)
    ing = {"parsed": 0, "inserted": 0, "dup_ignored": 0, "bad": 0, "thinned": 0, "kinds": {}, "flags": {}, "announced": [], "file_sha256": None,
           "pairs_per_record": 0, "last_mid": None, "cut_at": None}
    ok = s.get("exception") is None and s.get("init_rc") == 0 and s.get("open_rc") == 0 and s.get("read_rc") == 0 and (s.get("records") or 0) > 0
    file_rel = None
    if raw.exists() and (s.get("records") or 0) > 0:
        ing = ingest_file(conn, raw, started)
        file_rel = str(raw.with_name(raw.name + ".gz").relative_to(ROOT))
    elif raw.exists():
        file_rel = str(raw.relative_to(ROOT))
    conn.execute("INSERT INTO fetch_log (race_id, key, mode, started_at, ended_at, init_rc, open_rc, read_rc, records, parsed, inserted, "
                 "dup_ignored, bad, thinned, file, file_sha256, error, ok) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (race_id, key, mode, started, f0.now_iso(), s.get("init_rc"), s.get("open_rc"), s.get("read_rc"), s.get("records"),
                  ing["parsed"], ing["inserted"], ing["dup_ignored"], ing["bad"], ing["thinned"], file_rel, ing["file_sha256"],
                  s.get("exception"), int(ok)))
    return {"race_id": race_id, "key": key, "ok": ok, "summary": s, **ing}


def already_ok(conn: sqlite3.Connection, race_id: str) -> bool:
    return bool(conn.execute("SELECT 1 FROM fetch_log WHERE race_id=? AND ok=1 LIMIT 1", (race_id,)).fetchone())


def failures_today(conn: sqlite3.Connection, race_id: str, today: str) -> tuple[int, int | None]:
    rows = conn.execute("SELECT open_rc FROM fetch_log WHERE race_id=? AND ok=0 AND substr(started_at,1,10)=? ORDER BY seq", (race_id, today)).fetchall()
    return len(rows), (rows[-1][0] if rows else None)


def open_db() -> sqlite3.Connection:
    conn = V.open_writer("umaren")  # phase198: ファイルの形を見て v2 か元の connect
    udb.record_meta(conn, "thin_rule", f"data_kind 1 は最後の中間の発表 − {udb.THIN_MINUTES} 分以降だけ。区分 2〜5 は全部。生の gz は全時点", "2026-10-29")
    return conn


def run_many(races: list[tuple[str, str]], mode: str, limit: int | None = None, sleep=time.sleep,
             interval: float = f0.INTERVAL_SEC) -> dict:
    """fetch.run_many と同じ規則(古い順・一時的な失敗は後回しで 1 日 3 回・該当なしは 1 日 1 回・恒久は止まる)。DB だけ違う。
    JV-Link の lock は 1 レースごとに取って放す(レビュー 4。調教の枠の待ちの間は持たない)。空きの下限で止まる(レビュー 5)。"""
    conn = open_db()
    out = {"planned": len(races), "attempted": 0, "ok": 0, "no_data": 0, "temp": 0, "skipped_ok": 0, "skipped_failed_today": 0,
           "requeued": 0, "stopped": None}
    today = date.today().isoformat()
    queue = deque(races)
    tries: dict[str, int] = {}
    try:
        while queue:
            race_id, d = queue.popleft()
            if STOP.exists():
                out["stopped"] = "STOP ファイル"
                break
            if stop_if_low_space():
                out["stopped"] = f"空きが {MIN_FREE_GB} GB 未満(STOP を置いた)"
                break
            if already_ok(conn, race_id):
                out["skipped_ok"] += 1
                continue
            n_fail, last_rc = failures_today(conn, race_id, today)
            if n_fail >= f0.TEMP_MAX_PER_DAY or (n_fail >= 1 and last_rc in f0.NO_DATA):
                out["skipped_failed_today"] += 1
                continue
            f0.wait_for_training_slot()
            with f0.Lock():
                res = fetch_race(conn, race_id, d, mode)
            out["attempted"] += 1
            cls = f0.classify(res["summary"])
            if cls == "ok":
                out["ok"] += 1
                print(f"{race_id} ok records={res['summary'].get('records')} kinds={res['kinds']} ins={res['inserted']} "
                      f"thin={res['thinned']} dup={res['dup_ignored']}", flush=True)
            else:
                print(f"{race_id} {cls} {json.dumps(res['summary'], ensure_ascii=False)}", flush=True)
                if cls == "perm":
                    out["stopped"] = f"恒久的な失敗の疑い({res['summary'].get('open_rc')}、{res['summary'].get('exception')})"
                    break
                if cls == "no_data":
                    out["no_data"] += 1
                else:
                    out["temp"] += 1
                    tries[race_id] = tries.get(race_id, 0) + 1
                    if tries[race_id] + n_fail < f0.TEMP_MAX_PER_DAY:
                        queue.append((race_id, d))
                        out["requeued"] += 1
                    sleep(f0.TEMP_BACKOFF_SEC)
            if limit and out["attempted"] >= limit:
                out["stopped"] = f"limit {limit}"
                break
            sleep(interval)
    finally:
        conn.close()
    return out


def probe(race_id: str) -> dict:
    d = f0.race_date(race_id)
    if not d:
        raise SystemExit(f"keiba.db・keiba_hist.db に無い race_id: {race_id}")
    conn = open_db()
    try:
        with f0.Lock():
            f0.wait_for_training_slot()
            res = fetch_race(conn, race_id, d, MODE_PREFIX + "probe")
        ats = res["announced"]
        gaps = [round((datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds() / 60) for a, b in zip(ats, ats[1:])]
        n_pairs = conn.execute("SELECT count(DISTINCT pair) FROM umaren_ts WHERE race_id=?", (race_id,)).fetchone()[0]
        rep = {"race_id": race_id, "date": d, "ok": res["ok"], "summary": res["summary"], "parsed": res["parsed"], "bad": res["bad"],
               "thinned": res["thinned"], "kinds": res["kinds"], "flags": res["flags"], "pairs_per_record": res["pairs_per_record"],
               "last_mid": res["last_mid"], "cut_at": res["cut_at"], "free_gb": round(free_gb(), 1),
               "n_time_points_kept": len(ats), "first_kept": ats[0] if ats else None, "last": ats[-1] if ats else None,
               "gap_minutes_min_median_max": (min(gaps), sorted(gaps)[len(gaps) // 2], max(gaps)) if gaps else None,
               "pairs_in_db": n_pairs}
    finally:
        conn.close()
    return rep


def counts() -> dict:
    conn = udb.connect_ro()
    out = {
        "races_with_rows": conn.execute("SELECT count(DISTINCT race_id) FROM umaren_ts").fetchone()[0],
        "rows": conn.execute("SELECT count(*) FROM umaren_ts").fetchone()[0],
        "by_kind": dict(conn.execute("SELECT data_kind, count(DISTINCT race_id) FROM umaren_ts GROUP BY 1").fetchall()),
        "date_range": conn.execute("SELECT min(substr(announced_at,1,10)), max(substr(announced_at,1,10)) FROM umaren_ts").fetchone(),
        "fetch_log": dict(conn.execute("SELECT ok, count(*) FROM fetch_log GROUP BY ok").fetchall()),
        "failed_races_not_ok": conn.execute("SELECT count(DISTINCT race_id) FROM fetch_log f WHERE ok=0 AND NOT EXISTS "
                                            "(SELECT 1 FROM fetch_log g WHERE g.race_id=f.race_id AND g.ok=1)").fetchone()[0],
        "thinned_total": conn.execute("SELECT coalesce(sum(thinned),0) FROM fetch_log").fetchone()[0],
    }
    conn.close()
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("probe"); p.add_argument("race_id")
    b = sub.add_parser("backfill"); b.add_argument("--from", dest="d_from", required=True); b.add_argument("--to", dest="d_to", required=True)
    b.add_argument("--limit", type=int)
    b.add_argument("--interval", type=float, default=f0.INTERVAL_SEC)
    sub.add_parser("weekly")
    sub.add_parser("counts")
    a = ap.parse_args(argv)
    if a.cmd == "probe":
        print(json.dumps(probe(a.race_id), ensure_ascii=False, indent=1))
    elif a.cmd == "backfill":
        if a.interval < 3.0:
            raise SystemExit("--interval は 3 秒以上")
        print(json.dumps(run_many(f0.list_races(a.d_from, a.d_to), MODE_PREFIX + "backfill", a.limit, interval=a.interval), ensure_ascii=False))
    elif a.cmd == "weekly":
        cleared = f0.clear_own_low_space_stop(STOP, SELF_STOP_BY, free_gb, CLEAR_FREE_GB)  # phase250 R10: 自分の印だけ外す
        d_to = date.today().isoformat()
        d_from = (date.today() - timedelta(days=8)).isoformat()
        out = run_many(f0.list_races(d_from, d_to), MODE_PREFIX + "weekly")
        print(json.dumps({**out, **({"stop_cleared": cleared} if cleared else {})}, ensure_ascii=False))
    elif a.cmd == "counts":
        print(json.dumps(counts(), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
