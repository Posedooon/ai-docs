"""phase130 時系列オッズ(0B41)の取得と取り込み(設計 3・4 章)。

使い方:
  python scripts/jvodds/fetch.py probe RACE_ID            段 0: 1 レースだけ取り、刻み・行数・区分を報告(値は読むが着順は読まない)
  python scripts/jvodds/fetch.py backfill --from D --to D 段 1: 期間の中央の全レースを古い日から順に(1 レース 1 回・3 秒・1 日 1 回の再試行)
  python scripts/jvodds/fetch.py weekly                   段 2: 直近 8 日の中央のレース
  python scripts/jvodds/fetch.py counts                   件数だけ(レース数・区分・欠け)

守り: JV-Link の排他(data/raw/jravan/jvlink.lock)、調教の毎日の取得の枠(08:00・11:00・14:00・18:00・23:30 の後 15 分)は待つ、
STOP ファイル(data/raw/jravan/odds_ts/STOP)で止まる、着順・払戻の表は開かない、同じレースの失敗は 1 日 1 回まで。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from jvodds import db as jdb  # noqa: E402
from jvodds import o1  # noqa: E402

JST = timezone(timedelta(hours=9))
BASE = ROOT / "data" / "raw" / "jravan" / "odds_ts"
LOCK = ROOT / "data" / "raw" / "jravan" / "jvlink.lock"
STOP = BASE / "STOP"
PS32 = r"C:\Windows\SysWOW64\WindowsPowerShell\v1.0\powershell.exe"
PS_SCRIPT = ROOT / "scripts" / "jvodds" / "jv_rt_fetch.ps1"
MAIN_DB = ROOT / "keiba.db"
HIST_DB = ROOT / "keiba_hist.db"  # 2020-01〜2023-09 の中央(races の race_id・date だけ読む)
INTERVAL_SEC = 3.0
TRAINING_SLOTS = ("08:00", "11:00", "14:00", "18:00", "23:30")  # scripts/training/trial_launcher.SLOTS
SLOT_GUARD_MIN = 15
JRA_TRACKS = {f"{i:02d}" for i in range(1, 11)}


def now_iso() -> str:
    return datetime.now(JST).isoformat(timespec="seconds")


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# ---- レースの一覧(keiba.db は races の race_id・date だけ読む。着順・払戻は開かない)----
def list_races(d_from: str, d_to: str) -> list[tuple[str, str]]:
    """期間の中央のレース(古い日から)。keiba.db と keiba_hist.db の races の race_id・date だけを読む(着順・払戻は開かない)。"""
    seen: dict[str, str] = {}
    for db in (HIST_DB, MAIN_DB):
        if not db.exists():
            continue
        conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        for r, d in conn.execute("SELECT race_id, date FROM races WHERE date BETWEEN ? AND ?", (d_from, d_to)):
            if len(r) == 12 and r[4:6] in JRA_TRACKS:
                seen.setdefault(r, d)
        conn.close()
    return sorted(seen.items(), key=lambda x: (x[1], x[0]))


def race_date(race_id: str) -> str | None:
    for db in (MAIN_DB, HIST_DB):
        if not db.exists():
            continue
        conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        row = conn.execute("SELECT date FROM races WHERE race_id=?", (race_id,)).fetchone()
        conn.close()
        if row:
            return row[0]
    return None


# ---- 守り ----
def wait_for_training_slot(now: datetime | None = None, sleep=time.sleep) -> float:
    """調教の取得の枠の直後(15 分)なら待つ。待った秒数を返す。"""
    now = now or datetime.now().astimezone()
    for s in TRAINING_SLOTS:
        t = datetime.combine(now.date(), datetime.strptime(s, "%H:%M").time()).astimezone()
        if t <= now < t + timedelta(minutes=SLOT_GUARD_MIN):
            wait = (t + timedelta(minutes=SLOT_GUARD_MIN) - now).total_seconds()
            sleep(wait)
            return wait
    return 0.0


class Lock:
    def __init__(self, path: Path = LOCK):
        self.path = path
        self.fd = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(self.fd, f"jvodds {os.getpid()} {now_iso()}".encode())
        except FileExistsError:
            raise SystemExit(f"JV-Link の lock がある({self.path})。他の取得が動いているか、前回の残り。確かめてから消す")
        return self

    def __exit__(self, *exc):
        if self.fd is not None:
            os.close(self.fd)
            try:
                self.path.unlink()
            except OSError:
                pass


# ---- 1 レースの取得 ----
def run_ps(key: str, raw: Path, summary: Path, run=subprocess.run) -> dict:
    raw.parent.mkdir(parents=True, exist_ok=True)
    cmd = [PS32, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(PS_SCRIPT),
           "-Key", key, "-RawPath", str(raw), "-SummaryPath", str(summary)]
    run(cmd, capture_output=True, text=True, timeout=600)
    if not summary.exists():
        return {"exception": "summary が無い(PowerShell が落ちた)"}
    return json.loads(summary.read_text(encoding="utf-8"))


def ingest_file(conn: sqlite3.Connection, raw: Path, fetched_at: str) -> dict:
    """生のファイル(1 行 = filename<TAB>レコード)を odds_ts に追記。重複は無視して数える。"""
    sha = sha256_file(raw)
    parsed = inserted = dup = bad = 0
    kinds: dict[str, int] = {}
    ats: set[str] = set()
    for line in raw.read_text(encoding="cp932", errors="replace").splitlines():
        if "\t" not in line:
            continue
        _fname, rec = line.split("\t", 1)
        if not rec.startswith("O1"):
            continue
        try:
            r = o1.parse_o1(rec)
        except o1.ParseError:
            bad += 1
            continue
        parsed += 1
        kinds[r.data_kind] = kinds.get(r.data_kind, 0) + 1
        at = r.announced_at or f"{r.made_on}T00:00:00+09:00"
        ats.add(at)
        place = {p[0]: p for p in r.place}
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            for num, w, pop in r.win:
                pl = place.get(num)
                cur = conn.execute(
                    "INSERT OR IGNORE INTO odds_ts (race_id, data_kind, announced_at, fetched_at, horse_number, win_odds, win_flag, win_pop, "
                    "place_low, place_high, place_flag, place_pop, n_entries, n_runners, win_sold, place_sold, src_file, src_sha256) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (r.race_id, r.data_kind, at, fetched_at, num, w.value, w.flag, pop,
                     pl[1].value if pl else None, pl[2].value if pl else None, pl[1].flag if pl else None, pl[3] if pl else None,
                     r.n_entries, r.n_runners, r.win_sold, r.place_sold, str(raw.relative_to(ROOT)), sha))
                if cur.rowcount:
                    inserted += 1
                else:
                    dup += 1
    return {"parsed": parsed, "inserted": inserted, "dup_ignored": dup, "bad": bad, "kinds": kinds,
            "announced": sorted(ats), "file_sha256": sha}


def fetch_race(conn: sqlite3.Connection, race_id: str, race_date: str, mode: str) -> dict:
    key = o1.rt_key(race_id, race_date)
    started = now_iso()
    stamp = datetime.now(JST).strftime("%Y%m%d%H%M%S")
    day_dir = BASE / race_date.replace("-", "")
    raw = day_dir / f"{race_id}_{stamp}.txt"
    summary = day_dir / f"{race_id}_{stamp}.summary.json"
    s = run_ps(key, raw, summary)
    ing = {"parsed": 0, "inserted": 0, "dup_ignored": 0, "bad": 0, "kinds": {}, "announced": [], "file_sha256": None}
    ok = s.get("exception") is None and s.get("init_rc") == 0 and s.get("open_rc") == 0 and s.get("read_rc") == 0 and (s.get("records") or 0) > 0
    if raw.exists() and (s.get("records") or 0) > 0:
        ing = ingest_file(conn, raw, started)
    conn.execute("INSERT INTO fetch_log (race_id, key, mode, started_at, ended_at, init_rc, open_rc, read_rc, records, parsed, inserted, "
                 "dup_ignored, bad, file, file_sha256, error, ok) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (race_id, key, mode, started, now_iso(), s.get("init_rc"), s.get("open_rc"), s.get("read_rc"), s.get("records"),
                  ing["parsed"], ing["inserted"], ing["dup_ignored"], ing["bad"], str(raw.relative_to(ROOT)) if raw.exists() else None,
                  ing["file_sha256"], s.get("exception"), int(ok)))
    return {"race_id": race_id, "key": key, "ok": ok, "summary": s, **ing}


def already_ok(conn: sqlite3.Connection, race_id: str) -> bool:
    return bool(conn.execute("SELECT 1 FROM fetch_log WHERE race_id=? AND ok=1 LIMIT 1", (race_id,)).fetchone())


def failed_today(conn: sqlite3.Connection, race_id: str, today: str) -> bool:
    return bool(conn.execute("SELECT 1 FROM fetch_log WHERE race_id=? AND ok=0 AND substr(started_at,1,10)=? LIMIT 1", (race_id, today)).fetchone())


def run_many(races: list[tuple[str, str]], mode: str, limit: int | None = None) -> dict:
    conn = jdb.connect()
    out = {"planned": len(races), "attempted": 0, "ok": 0, "skipped_ok": 0, "skipped_failed_today": 0, "failed": 0, "stopped": None}
    today = date.today().isoformat()
    try:
        with Lock():
            for race_id, d in races:
                if STOP.exists():
                    out["stopped"] = "STOP ファイル"
                    break
                if already_ok(conn, race_id):
                    out["skipped_ok"] += 1
                    continue
                if failed_today(conn, race_id, today):
                    out["skipped_failed_today"] += 1
                    continue
                wait_for_training_slot()
                res = fetch_race(conn, race_id, d, mode)
                out["attempted"] += 1
                out["ok" if res["ok"] else "failed"] += 1
                if res["ok"]:
                    print(f"{race_id} ok records={res['summary'].get('records')} kinds={res['kinds']} ins={res['inserted']} dup={res['dup_ignored']}", flush=True)
                else:
                    print(f"{race_id} NG {json.dumps(res['summary'], ensure_ascii=False)}", flush=True)
                    if res["summary"].get("init_rc") not in (0, None) or res["summary"].get("exception"):
                        out["stopped"] = "JVInit の失敗か例外(恒久的な失敗の疑い)"
                        break
                if limit and out["attempted"] >= limit:
                    out["stopped"] = f"limit {limit}"
                    break
                time.sleep(INTERVAL_SEC)
    finally:
        conn.close()
    return out


def probe(race_id: str) -> dict:
    d = race_date(race_id)
    if not d:
        raise SystemExit(f"keiba.db・keiba_hist.db に無い race_id: {race_id}")
    row = (d,)
    conn = jdb.connect()
    try:
        with Lock():
            wait_for_training_slot()
            res = fetch_race(conn, race_id, row[0], "probe")
        ats = res["announced"]
        gaps = []
        for a, b in zip(ats, ats[1:]):
            gaps.append(round((datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds() / 60))
        n_h = conn.execute("SELECT count(DISTINCT horse_number) FROM odds_ts WHERE race_id=?", (race_id,)).fetchone()[0]
        rep = {"race_id": race_id, "date": row[0], "ok": res["ok"], "summary": res["summary"], "parsed": res["parsed"], "bad": res["bad"],
               "kinds": res["kinds"], "n_time_points": len(ats), "first": ats[0] if ats else None, "last": ats[-1] if ats else None,
               "gap_minutes_min_median_max": (min(gaps), sorted(gaps)[len(gaps) // 2], max(gaps)) if gaps else None,
               "horses": n_h, "file": res["summary"].get("key")}
    finally:
        conn.close()
    return rep


def counts() -> dict:
    conn = jdb.connect_ro()
    out = {
        "races_with_rows": conn.execute("SELECT count(DISTINCT race_id) FROM odds_ts").fetchone()[0],
        "rows": conn.execute("SELECT count(*) FROM odds_ts").fetchone()[0],
        "by_kind": dict(conn.execute("SELECT data_kind, count(DISTINCT race_id) FROM odds_ts GROUP BY 1").fetchall()),
        "date_range": conn.execute("SELECT min(substr(announced_at,1,10)), max(substr(announced_at,1,10)) FROM odds_ts").fetchone(),
        "fetch_log": dict(conn.execute("SELECT ok, count(*) FROM fetch_log GROUP BY ok").fetchall()),
        "failed_races_not_ok": conn.execute("SELECT count(DISTINCT race_id) FROM fetch_log f WHERE ok=0 AND NOT EXISTS "
                                            "(SELECT 1 FROM fetch_log g WHERE g.race_id=f.race_id AND g.ok=1)").fetchone()[0],
    }
    conn.close()
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("probe"); p.add_argument("race_id")
    b = sub.add_parser("backfill"); b.add_argument("--from", dest="d_from", required=True); b.add_argument("--to", dest="d_to", required=True)
    b.add_argument("--limit", type=int)
    sub.add_parser("weekly")
    sub.add_parser("counts")
    a = ap.parse_args(argv)
    if a.cmd == "probe":
        print(json.dumps(probe(a.race_id), ensure_ascii=False, indent=1))
    elif a.cmd == "backfill":
        print(json.dumps(run_many(list_races(a.d_from, a.d_to), "backfill", a.limit), ensure_ascii=False))
    elif a.cmd == "weekly":
        d_to = date.today().isoformat()
        d_from = (date.today() - timedelta(days=8)).isoformat()
        print(json.dumps(run_many(list_races(d_from, d_to), "weekly"), ensure_ascii=False))
    elif a.cmd == "counts":
        print(json.dumps(counts(), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
