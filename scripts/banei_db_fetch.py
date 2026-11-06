"""ばんえいの障害ごとの通過順位と上りの取得(reports/phase210_banei_passing_design.md)。

使い方:
  python scripts/banei_db_fetch.py run [--max-pages 150]   まだ取っていないばんえいのレース(2023-10-01〜前日)の db のページを取る
  python scripts/banei_db_fetch.py counts                  取った数・失敗・残り
  python scripts/banei_db_fetch.py check                   2023-10〜2025-12 だけで、タイムの一致と「タイム − 上り」の順と通過の一致(件数だけ)
- 取得先は db.netkeiba.com/race/<race_id>/ だけ(LiveRunner、3 秒以上)。live_launcher が夜だけ 10 分ごとに起こす。1 夜 6,000 ページ・
  1 回 150 ページ・1 回 6 分まで。
- 保存は D:\\keiba_banei\\banei_db.db(ユーザーの許可 11/04)。keiba_nar.db は race_id・日付(check ではタイム)を読み取り専用で読むだけ。
- 通過 = 第1障害を越えたとき・第2障害の手前に着いたとき・第2障害の頂上を越えたときの順位(例 7-3-1)。上り = 第2障害の頂上から
  ゴールまでの秒数と見ている(check で確かめる)。

終了コード: 0 成功 / 1 一部の失敗 / 13 lock / 14 1日の上限 / 15 保存先(D)が無い / 20+n 取得の停止(28 = 通信の不調)
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import time
import zlib
from datetime import date as _date, datetime, timedelta
from pathlib import Path

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import nar_predict as npd  # noqa: E402
from banei_odds import Budget, BudgetExceeded  # noqa: E402
from keiba_ai import nar  # noqa: E402

JST = npd.JST
DB = Path(r"D:\keiba_banei\banei_db.db")
NAR_DB = ROOT / "keiba_nar.db"
LOG_DIR = ROOT / "logs" / "banei_db"
STOP_FILE = ROOT / "logs" / "banei_db.stop"
START = "2023-10-01"
CHECK_END = "2025-12-31"  # check はここまで(phase207・209 で読んだ範囲)
NIGHT_PAGES = 6000  # 1 夜(正午〜翌日の正午)の上限
MAX_SECONDS = 360.0  # 1 回の実時間の上限(launcher の 10 分の刻みの中で終える)
MAX_TRIES = 3
RETRY_AFTER = timedelta(hours=20)
EXIT_OK, EXIT_PARTIAL, EXIT_LOCK, EXIT_BUDGET, EXIT_NO_DRIVE, EXIT_STOP_BASE = 0, 1, 13, 14, 15, 20
_PASS = re.compile(r"^(\d{1,2})-(\d{1,2})-(\d{1,2})$")
_TIME = re.compile(r"^(\d{1,2}):(\d{2}(?:\.\d)?)$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS page (race_id TEXT PRIMARY KEY, fetched_at TEXT NOT NULL, sha256 TEXT NOT NULL, body BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS pass (
  race_id TEXT NOT NULL, horse_number INTEGER NOT NULL, finish TEXT, pass1 INTEGER, pass2 INTEGER, pass3 INTEGER,
  agari REAL, time_s REAL, PRIMARY KEY (race_id, horse_number));
CREATE TABLE IF NOT EXISTS fail (race_id TEXT PRIMARY KEY, tries INTEGER NOT NULL, at TEXT NOT NULL, why TEXT NOT NULL);
"""


def _f(s: str) -> float | None:
    try:
        return float(s)
    except ValueError:
        return None


def to_seconds(s: str) -> float | None:
    m = _TIME.match(s.strip())
    return int(m.group(1)) * 60 + float(m.group(2)) if m else None


def parse_db_page(html: str) -> list[dict]:
    """db のレースページ → [{horse_number, finish, pass1, pass2, pass3, agari, time_s}]。表が無ければ []。読めない値は None。"""
    soup = BeautifulSoup(html or "", "lxml")
    t = soup.find("table", class_=re.compile("race_table"))
    if t is None:
        return []
    heads = [th.get_text(strip=True) for th in t.find_all("th")]
    need = ("着順", "馬番", "タイム", "通過", "上り")
    if not all(h in heads for h in need):
        return []
    idx = {h: heads.index(h) for h in need}
    out = []
    for tr in t.find_all("tr")[1:]:
        td = [x.get_text(strip=True) for x in tr.find_all("td")]
        if len(td) < len(heads) or not td[idx["馬番"]].isdigit():
            continue
        m = _PASS.match(td[idx["通過"]])
        out.append({"horse_number": int(td[idx["馬番"]]), "finish": td[idx["着順"]] or None,
                    "pass1": int(m.group(1)) if m else None, "pass2": int(m.group(2)) if m else None, "pass3": int(m.group(3)) if m else None,
                    "agari": _f(td[idx["上り"]]), "time_s": to_seconds(td[idx["タイム"]])})
    return out


def connect(db: Path = DB) -> sqlite3.Connection:
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db, timeout=30)
    conn.executescript(SCHEMA)
    return conn


def banei_races(nar_db: Path, end: str) -> list[str]:
    """keiba_nar.db のばんえいの race_id(START〜end、日付と race_id の順)。race_id と日付だけを読む。"""
    c = sqlite3.connect(f"file:{nar_db.as_posix()}?mode=ro", uri=True, timeout=10)
    try:
        return [r for r, in c.execute("SELECT race_id FROM races WHERE substr(race_id,5,2) = ? AND date BETWEEN ? AND ? ORDER BY date, race_id",
                                      (nar.BANEI_TRACK_CODE, START, end))]
    finally:
        c.close()


def targets(conn: sqlite3.Connection, race_ids: list[str], now: datetime) -> list[str]:
    """まだ取っていない物。失敗は MAX_TRIES 回まで、前の失敗から RETRY_AFTER の後に取り直す。"""
    have = {r for r, in conn.execute("SELECT race_id FROM page")}
    fails = {r: (n, datetime.fromisoformat(at)) for r, n, at in conn.execute("SELECT race_id, tries, at FROM fail")}
    out = []
    for r in race_ids:
        if r in have:
            continue
        if r in fails and (fails[r][0] >= MAX_TRIES or now - fails[r][1] < RETRY_AFTER):
            continue
        out.append(r)
    return out


def night_key(now: datetime) -> str:
    """1 日の上限の区切り = 夜(正午から翌日の正午まで)。0 時をまたいでも同じ夜として数える(レビュー 1)。"""
    return (now - timedelta(hours=12)).date().isoformat()


def store(conn: sqlite3.Connection, rid: str, html: str, rows: list[dict], at: str | None = None) -> None:
    body = html.encode("utf-8")
    conn.execute("INSERT OR REPLACE INTO page VALUES (?,?,?,?)", (rid, at or npd.now_iso(), npd.sha256_bytes(body), zlib.compress(body)))
    conn.execute("DELETE FROM pass WHERE race_id = ?", (rid,))
    conn.executemany("INSERT INTO pass VALUES (?,?,?,?,?,?,?,?)",
                     [(rid, r["horse_number"], r["finish"], r["pass1"], r["pass2"], r["pass3"], r["agari"], r["time_s"]) for r in rows])
    conn.execute("DELETE FROM fail WHERE race_id = ?", (rid,))
    conn.commit()


def record_fail(conn: sqlite3.Connection, rid: str, why: str, at: str | None = None) -> None:
    conn.execute("INSERT INTO fail VALUES (?, 1, ?, ?) ON CONFLICT(race_id) DO UPDATE SET tries = tries + 1, at = excluded.at, why = excluded.why",
                 (rid, at or npd.now_iso(), why))
    conn.commit()


def run(max_pages: int, db: Path = DB, nar_db: Path = NAR_DB, runner_factory=npd.LiveRunner, clock=lambda: datetime.now(JST),
        log_dir: Path = LOG_DIR, budget: Budget | None = None, max_seconds: float = MAX_SECONDS, timer=time.monotonic) -> tuple[int, dict]:
    summary = {"stored": 0, "failed": 0, "remaining": None, "stopped_by_time": False}
    if not Path(db.anchor).exists():
        return EXIT_NO_DRIVE, {**summary, "error": f"保存先のドライブが無い({db.anchor})"}
    now = clock()
    yesterday = (now.date() - timedelta(days=1)).isoformat()
    race_ids = banei_races(nar_db, yesterday)  # keiba_nar.db は最初に読んで閉じる(取得の間は持たない)
    conn = connect(db)
    t0 = timer()
    try:
        todo = targets(conn, race_ids, now)
        summary["remaining"] = len(todo)
        if not todo:
            return EXIT_OK, summary
        budget = budget or Budget(night_key(now), limit=NIGHT_PAGES, log_dir=log_dir)
        runner = runner_factory(conn)
        runner.net_retries = npd.bf.LIVE_NET_RETRIES
        runner.dns_max_wait = npd.bf.LIVE_DNS_MAX_WAIT  # 名前解決の失敗は 5 分で諦める(回数に数えない。phase225)
        for rid in todo[:max_pages]:
            if timer() - t0 > max_seconds:  # 1 回の実時間の上限(レビュー 5。429・503 の待ちで刻みを越えない)
                summary["stopped_by_time"] = True
                break
            budget.take()
            html = runner.get(nar.NAR_DB_RACE_URL.format(race_id=rid), cache=False)
            rows = parse_db_page(html)
            at = clock().isoformat(timespec="seconds")
            if rows:
                store(conn, rid, html, rows, at)
                summary["stored"] += 1
            else:
                record_fail(conn, rid, "表が無い・見出しが違う", at)
                summary["failed"] += 1
        summary["remaining"] = len(todo) - summary["stored"] - summary["failed"]
    except npd.bf.Stop as stop:
        return EXIT_STOP_BASE + stop.code, {**summary, "error": f"取得の停止: {stop}"}
    except BudgetExceeded as exc:
        return EXIT_BUDGET, {**summary, "error": str(exc)}
    finally:
        conn.close()
    return (EXIT_PARTIAL if summary["failed"] else EXIT_OK), summary


def counts(db: Path = DB, nar_db: Path = NAR_DB) -> dict:
    if not db.exists():
        return {"note": "まだ記録が無い"}
    c = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=5)
    try:
        pages = c.execute("SELECT count(*), min(race_id), max(race_id) FROM page").fetchone()
        rows = c.execute("SELECT count(*), count(pass1), count(agari), count(time_s) FROM pass").fetchone()
        fails = c.execute("SELECT count(*), sum(tries >= ?) FROM fail", (MAX_TRIES,)).fetchone()
        have = {r for r, in c.execute("SELECT race_id FROM page")}
    finally:
        c.close()
    yesterday = (datetime.now(JST).date() - timedelta(days=1)).isoformat()
    return {"pages": pages[0], "first": pages[1], "last": pages[2], "pass_rows": rows[0], "with_pass": rows[1], "with_agari": rows[2],
            "with_time": rows[3], "fail": fails[0], "fail_given_up": fails[1] or 0,
            "remaining": len([r for r in banei_races(nar_db, yesterday) if r not in have])}


def check(db: Path = DB, nar_db: Path = NAR_DB, end: str = CHECK_END) -> dict:
    """end までのレースだけ: db と手元のタイムの不一致、「タイム − 上り」の順と通過の 3 つ目の一致。件数だけ。"""
    c = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=5)
    try:
        c.execute(f"ATTACH DATABASE 'file:{nar_db.as_posix()}?mode=ro' AS n")
        rows = c.execute("SELECT p.race_id, p.horse_number, p.pass3, p.agari, p.time_s, e.time FROM pass p "
                         "JOIN n.races r ON r.race_id = p.race_id LEFT JOIN n.entries e ON e.race_id = p.race_id AND e.horse_number = p.horse_number "
                         "WHERE r.date BETWEEN ? AND ?", (START, end)).fetchall()
    finally:
        c.close()
    by_race: dict[str, list] = {}
    mism = both = 0
    for rid, hn, p3, ag, ts, mine in rows:
        if ts is not None and mine is not None:
            both += 1
            mism += abs(ts - mine) > 0.05
        if p3 is not None and ag is not None and ts is not None:
            by_race.setdefault(rid, []).append((ts - ag, p3))
    agree = total = 0
    for v in by_race.values():
        order = [p for _t, p in sorted(v)]
        agree += sum(a == b for a, b in zip(order, sorted(order)))
        total += len(v)
    return {"rows": len(rows), "races": len(by_race), "time_compared": both, "time_mismatch": mism,
            "crest_order_agree": agree, "crest_order_total": total, "crest_order_rate": round(agree / total, 4) if total else None}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="ばんえいの通過順位と上りの取得(phase210)")
    ap.add_argument("cmd", choices=("run", "counts", "check"))
    ap.add_argument("--max-pages", type=int, default=150)
    ap.add_argument("--max-seconds", type=float, default=MAX_SECONDS, help="1 回の実時間の上限(秒)。0 なら上限なし(手で一括に取るとき)")
    a = ap.parse_args(argv)
    if a.cmd == "counts":
        print(json.dumps(counts(), ensure_ascii=False, indent=1))
        return EXIT_OK
    if a.cmd == "check":
        print(json.dumps(check(), ensure_ascii=False, indent=1))
        return EXIT_OK
    if STOP_FILE.exists():
        print(json.dumps({"note": f"停止ファイル {STOP_FILE.name} があるので何もしない"}, ensure_ascii=False))
        return EXIT_OK
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    lock = LOG_DIR / "banei_db.lock"
    try:
        lock.open("x").close()
    except FileExistsError:
        print(json.dumps({"error": f"lock が取れない({lock.name})"}, ensure_ascii=False))
        return EXIT_LOCK
    try:
        code, summary = run(a.max_pages, max_seconds=a.max_seconds if a.max_seconds > 0 else float("inf"))
    finally:
        lock.unlink(missing_ok=True)
    print(json.dumps(summary, ensure_ascii=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
