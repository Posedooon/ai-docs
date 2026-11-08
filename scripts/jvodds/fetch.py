"""phase130 時系列オッズ(0B41)の取得と取り込み(設計 3・4 章)。

使い方:
  python scripts/jvodds/fetch.py probe RACE_ID            段 0: 1 レースだけ取り、刻み・行数・区分を報告(値は読むが着順は読まない)
  python scripts/jvodds/fetch.py backfill --from D --to D 段 1: 期間の中央の全レースを古い日から順に(1 レース 1 回・3 秒・1 日 1 回の再試行)
  python scripts/jvodds/fetch.py weekly                   段 2: 直近 8 日の中央のレース
  python scripts/jvodds/fetch.py counts                   件数だけ(レース数・区分・欠け)

守り: JV-Link の排他(data/raw/jravan/jvlink.lock)、調教の毎日の取得の枠(08:00・11:00・14:00・18:00・23:30 の後 15 分)は待つ、
STOP ファイル(data/raw/jravan/odds_ts/STOP)で止まる(空きが 10 GB を切ったら自分で置く。週次の始めに C の空きが 15 GB 以上なら
自分で置いた物だけ STOP.cleared.<時刻> へ移す。phase250 R10)、着順・払戻の表は開かない、同じレースの失敗は 1 日 1 回まで。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from jvodds import db as jdb  # noqa: E402
from jvodds import db_v2 as V  # noqa: E402
from jvodds import o1  # noqa: E402

JST = timezone(timedelta(hours=9))
BASE = ROOT / "data" / "raw" / "jravan" / "odds_ts"
LOCK = ROOT / "data" / "raw" / "jravan" / "jvlink.lock"
STOP = BASE / "STOP"
PS32 = r"C:\Windows\SysWOW64\WindowsPowerShell\v1.0\powershell.exe"
PS_SCRIPT = ROOT / "scripts" / "jvodds" / "jv_rt_fetch.ps1"
MAIN_DB = ROOT / "keiba.db"
HIST_DB = ROOT / "keiba_hist.db"  # 2020-01〜2023-09 の中央(races の race_id・date だけ読む)
JV_HIST_DB = ROOT / "keiba_jv_hist.db"  # phase163 の過去ブロック 2012〜2019(JV-Data の RA。race_id・date だけ読む。設計 D6「race_id は D5 の RA から列挙」)
INTERVAL_SEC = 5.0  # 3 秒では -413(サーバーの一時的な失敗)が時間帯で固まって出た(2026-10-27 12:50〜14:30)。負荷に配慮して広げた
TRAINING_SLOTS = ("08:00", "11:00", "14:00", "18:00", "23:30")  # scripts/training/trial_launcher.SLOTS
SLOT_GUARD_MIN = 15
JRA_TRACKS = {f"{i:02d}" for i in range(1, 11)}
# JVOpen/JVRTOpen の戻り値の分類(scripts/training/daily.py と同じ表)。一時的な失敗は待って後回し、恒久的な失敗は止める
OPEN_TEMP = {-411, -413, -421, -431, -504, -301}  # -301(認証)は同時使用で出ることがあるので一時的として扱う
NO_DATA = {-1}
TEMP_BACKOFF_SEC = 90.0
TEMP_MAX_PER_DAY = 3
MIN_FREE_GB = 10.0  # 空きがこれを切ったら STOP を置いて止まる(phase198 設計 4 の 2。fetch_o2 と同じ)
CLEAR_FREE_GB = 15.0  # 週次の始めに、自分で置いた空き不足の STOP をこの空きがあれば外す(phase250 R10。fetch_o2 と同じ)
SELF_STOP_BY = "scripts/jvodds/fetch.py"  # 自分で置いた STOP の印(中身の set_by)


def now_iso() -> str:
    return datetime.now(JST).isoformat(timespec="seconds")


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# ---- レースの一覧(keiba.db は races の race_id・date だけ読む。着順・払戻は開かない)----
def list_races(d_from: str, d_to: str) -> list[tuple[str, str]]:
    """期間の中央のレース(古い日から)。keiba.db・keiba_hist.db・keiba_jv_hist.db(phase163、中央の成績版だけ)の races の
    race_id・date だけを読む(着順・払戻は開かない)。"""
    seen: dict[str, str] = {}
    for db in (HIST_DB, MAIN_DB, JV_HIST_DB):
        if not db.exists():
            continue
        conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        sql = "SELECT race_id, date FROM races WHERE date BETWEEN ? AND ?" + (" AND kind NOT IN ('A','B')" if db == JV_HIST_DB else "")
        for r, d in conn.execute(sql, (d_from, d_to)):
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
    src_rel = str(raw.relative_to(ROOT))
    v2, sid = V.is_v2(conn), None  # phase198: v2 の形なら本体と src の表へ(VIEW odds_ts から見える行は同じ)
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
            if v2 and sid is None:
                sid = V.src_id(conn, fetched_at, src_rel, sha)
            for num, w, pop in r.win:
                pl = place.get(num)
                vals = (w.value, w.flag, pop, pl[1].value if pl else None, pl[2].value if pl else None, pl[1].flag if pl else None,
                        pl[3] if pl else None, r.n_entries, r.n_runners, r.win_sold, r.place_sold)
                if v2:
                    n = V.insert(conn, "odds", sid, (r.race_id, r.data_kind, at, num), vals)
                else:
                    n = conn.execute(
                        "INSERT OR IGNORE INTO odds_ts (race_id, data_kind, announced_at, fetched_at, horse_number, win_odds, win_flag, win_pop, "
                        "place_low, place_high, place_flag, place_pop, n_entries, n_runners, win_sold, place_sold, src_file, src_sha256) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (r.race_id, r.data_kind, at, fetched_at, num, *vals, src_rel, sha)).rowcount
                if n:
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


def failures_today(conn: sqlite3.Connection, race_id: str, today: str) -> tuple[int, int | None]:
    """(今日の失敗の数, 最後の open_rc)。"""
    rows = conn.execute("SELECT open_rc FROM fetch_log WHERE race_id=? AND ok=0 AND substr(started_at,1,10)=? ORDER BY seq", (race_id, today)).fetchall()
    return len(rows), (rows[-1][0] if rows else None)


def classify(summary: dict) -> str:
    """'ok' / 'no_data' / 'temp' / 'perm'(daily.classify と同じ考え方)。"""
    if summary.get("exception") or summary.get("init_rc") not in (0,):
        return "perm"
    rc = summary.get("open_rc")
    if rc in NO_DATA:
        return "no_data"
    if rc in OPEN_TEMP:
        return "temp"
    if rc != 0:
        return "perm"
    if summary.get("read_retry_exceeded") or summary.get("read_rc") != 0:
        return "temp"
    return "ok" if (summary.get("records") or 0) > 0 else "no_data"


def free_gb(path: Path = ROOT) -> float:
    return shutil.disk_usage(str(path)).free / 1024 ** 3


def put_low_space_stop(stop: Path, by: str, free: float, min_free_gb: float) -> None:
    """空き不足の STOP を置く。中身は「自分で置いた・理由・時刻・そのときの空き」の JSON(phase250 R10。週次の始めに
    clear_own_low_space_stop が見る)。既に STOP があれば書き換えない(ユーザーの置いた物を自分の印にしない)。"""
    stop.parent.mkdir(parents=True, exist_ok=True)
    body = {"set_by": by, "self_placed": True, "reason": "low_disk_space", "reason_ja": "空き不足", "at": now_iso(),
            "free_gb": round(free, 1), "min_free_gb": min_free_gb}
    try:
        with stop.open("x", encoding="utf-8") as f:
            f.write(json.dumps(body, ensure_ascii=False))
    except FileExistsError:
        pass


def clear_own_low_space_stop(stop: Path, by: str, free_fn, min_clear_gb: float = CLEAR_FREE_GB) -> str | None:
    """週次の始め(phase250 R10): STOP が自分(by)で置いた空き不足の印で、今の C の空きが min_clear_gb 以上なら
    STOP.cleared.<YYYYmmddHHMMSS> へ移し、ログの 1 行を返す。印が無い・中身が違う・読めない(ユーザーの置いた物)・
    空きが足りないなら触らずに None(今のまま止まる)。"""
    if not stop.exists():
        return None
    try:
        d = json.loads(stop.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not (isinstance(d, dict) and d.get("self_placed") is True and d.get("reason") == "low_disk_space" and d.get("set_by") == by):
        return None
    free = free_fn()
    if free < min_clear_gb:
        print(f"自分で置いた空き不足の STOP は残す(空き {free:.1f} GB < {min_clear_gb} GB)", flush=True)
        return None
    dst = stop.with_name(f"{stop.name}.cleared.{datetime.now():%Y%m%d%H%M%S}")
    if dst.exists():
        return None
    try:
        os.rename(stop, dst)
    except OSError:
        return None
    msg = f"自分で置いた空き不足の STOP({d.get('at')}、空き {d.get('free_gb')} GB)を {dst.name} へ移して続ける(空き {free:.1f} GB)"
    print(msg, flush=True)
    return msg


def stop_if_low_space(min_free_gb: float = MIN_FREE_GB) -> bool:
    """空きが下限を切ったら STOP を置いて True(phase198 設計 4 の 2。fetch_o2 と同じ)。"""
    free = free_gb()
    if free < min_free_gb:
        put_low_space_stop(STOP, SELF_STOP_BY, free, min_free_gb)
        return True
    return False


def run_many(races: list[tuple[str, str]], mode: str, limit: int | None = None, sleep=time.sleep,
             interval: float = INTERVAL_SEC) -> dict:
    """古い順に 1 レースずつ。一時的な失敗(-413 など)は TEMP_BACKOFF_SEC 待って列の最後に回す(1 日 TEMP_MAX_PER_DAY 回まで)。
    恒久的な失敗(JVInit の失敗・例外・表に無いコード)は止める。該当データなし(-1)は 1 日 1 回で諦める。"""
    from collections import deque

    conn = V.open_writer("odds")  # phase198: ファイルの形を見て v2 か元の connect
    out = {"planned": len(races), "attempted": 0, "ok": 0, "no_data": 0, "temp": 0, "skipped_ok": 0, "skipped_failed_today": 0,
           "requeued": 0, "stopped": None}
    today = date.today().isoformat()
    queue = deque(races)
    tries: dict[str, int] = {}
    try:
        with Lock():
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
                if n_fail >= TEMP_MAX_PER_DAY or (n_fail >= 1 and last_rc in NO_DATA):
                    out["skipped_failed_today"] += 1
                    continue
                wait_for_training_slot()
                res = fetch_race(conn, race_id, d, mode)
                out["attempted"] += 1
                cls = classify(res["summary"])
                if cls == "ok":
                    out["ok"] += 1
                    print(f"{race_id} ok records={res['summary'].get('records')} kinds={res['kinds']} ins={res['inserted']} dup={res['dup_ignored']}", flush=True)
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
                        if tries[race_id] + n_fail < TEMP_MAX_PER_DAY:
                            queue.append((race_id, d))
                            out["requeued"] += 1
                        sleep(TEMP_BACKOFF_SEC)
                if limit and out["attempted"] >= limit:
                    out["stopped"] = f"limit {limit}"
                    break
                sleep(interval)
    finally:
        conn.close()
    return out


def probe(race_id: str) -> dict:
    d = race_date(race_id)
    if not d:
        raise SystemExit(f"keiba.db・keiba_hist.db に無い race_id: {race_id}")
    row = (d,)
    conn = V.open_writer("odds")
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
    b.add_argument("--interval", type=float, default=INTERVAL_SEC)  # 試しに詰めるときだけ(3 未満は受け付けない)
    sub.add_parser("weekly")
    sub.add_parser("counts")
    a = ap.parse_args(argv)
    if a.cmd == "probe":
        print(json.dumps(probe(a.race_id), ensure_ascii=False, indent=1))
    elif a.cmd == "backfill":
        if a.interval < 3.0:
            raise SystemExit("--interval は 3 秒以上")
        print(json.dumps(run_many(list_races(a.d_from, a.d_to), "backfill", a.limit, interval=a.interval), ensure_ascii=False))
    elif a.cmd == "weekly":
        cleared = clear_own_low_space_stop(STOP, SELF_STOP_BY, free_gb)  # phase250 R10: 自分で置いた空き不足の印だけ外す
        d_to = date.today().isoformat()
        d_from = (date.today() - timedelta(days=8)).isoformat()
        out = run_many(list_races(d_from, d_to), "weekly")
        print(json.dumps({**out, **({"stop_cleared": cleared} if cleared else {})}, ensure_ascii=False))
    elif a.cmd == "counts":
        print(json.dumps(counts(), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
