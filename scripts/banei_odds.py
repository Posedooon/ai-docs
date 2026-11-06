"""ばんえいの発走前の単勝オッズの記録(reports/phase208_banei_odds_record_design.md v1.1)。記録だけ。予想・表示には使わない。

使い方:
  python scripts/banei_odds.py plan --date 今日    一覧からばんえいのレースを拾い、出馬表を 1 回ずつ取って計画を作る(朝の時点)
  python scripts/banei_odds.py snap --date 今日    目標の時刻(発走の 60・30・20・10・5 分前)を過ぎた未取得の時点を取る
  python scripts/banei_odds.py counts [--date 日]  件数・遅れ・miss の理由・ページ数だけ(オッズ・着順は見ない)
- 取得先は一覧と出馬表だけ(今の地方の取得と同じ、LiveRunner で 3 秒以上の間隔)。1 日 90 ページまで(ばんえい専用の budget)。
- 保存は data/banei_odds/banei_odds.db だけ。keiba_nar.db は開かない。nar.py・nar_shutuba_extra.py は呼ぶだけで変えない(登録の固定)。
- 計画 logs/banei_odds/plan_<日>.json は live_launcher が読む(次の目標の時刻を鍵に snap を起こす)。発走時刻が変われば snap が書き直す。
- 発売の状態の印は出馬表に見当たらない(11/04)。sale_state はオッズが無ければ「オッズなし」、それ以外は「不明」(発売中として扱わない)。

終了コード: 0 成功 / 1 一部の失敗 / 11 日付の拒否 / 13 lock / 14 1日の上限 / 20+n 取得の停止(28 = 通信の不調)
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import sqlite3
import statistics
import sys
import zlib
from collections import Counter, defaultdict
from datetime import date as _date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import nar_predict as npd  # noqa: E402
from keiba_ai import nar, nar_shutuba_extra  # noqa: E402

JST = npd.JST
DB = ROOT / "data" / "banei_odds" / "banei_odds.db"
LOG_DIR = ROOT / "logs" / "banei_odds"
STOP_FILE = ROOT / "logs" / "banei_odds.stop"
MORNING = "morning"
MOVED = "moved"  # 取った出馬表の発走時刻が計画と違った(計画を直し、この行は時点の名前を付けない)
LABELS = (("m60", 60), ("m30", 30), ("m20", 20), ("m10", 10), ("m5", 5))
LATE = {"m5": timedelta(minutes=3)}
LATE_DEFAULT = timedelta(minutes=4)
DAILY_PAGES = 90
EXIT_OK, EXIT_PARTIAL, EXIT_DATE, EXIT_LOCK, EXIT_BUDGET, EXIT_STOP_BASE = 0, 1, 11, 13, 14, 20
log = logging.getLogger("banei_odds")

SCHEMA = """
CREATE TABLE IF NOT EXISTS snap (
  id INTEGER PRIMARY KEY AUTOINCREMENT, race_id TEXT NOT NULL, label TEXT NOT NULL, target_at TEXT,
  fetched_at TEXT NOT NULL, page_post_time TEXT NOT NULL, sale_state TEXT NOT NULL, sha256 TEXT NOT NULL, body BLOB NOT NULL,
  UNIQUE (race_id, label, page_post_time));
CREATE TABLE IF NOT EXISTS snap_win (
  snap_id INTEGER NOT NULL, horse_number INTEGER NOT NULL, win_odds REAL, popularity INTEGER,
  body_weight INTEGER, body_weight_diff INTEGER, scratched INTEGER, PRIMARY KEY (snap_id, horse_number));
CREATE TABLE IF NOT EXISTS miss (
  race_id TEXT NOT NULL, label TEXT NOT NULL, target_at TEXT NOT NULL, why TEXT NOT NULL, at TEXT NOT NULL,
  PRIMARY KEY (race_id, label, target_at));
"""
# 人気: nar_shutuba_extra の正規表現は 1 番人気の欄(class に BgYellow などが付く)を読めないので、ここで別に読む
_ROW = re.compile(r'<tr class="HorseList[^"]*"[^>]*>(.*?)(?=<tr class="HorseList|</table>)', re.S)
_NUM = re.compile(r'<td class="Umaban\d*"[^>]*>\s*(\d+)\s*<')
_NINKI = re.compile(r'<td class="Popular Txt_C[^"]*"[^>]*>\s*<span[^>]*>\s*(\d+)\s*</span>')
_POST = re.compile(r"(\d{1,2}):(\d{2})発走")


class BudgetExceeded(Exception):
    pass


class Budget:
    def __init__(self, day: str, limit: int = DAILY_PAGES, log_dir: Path = LOG_DIR):
        log_dir.mkdir(parents=True, exist_ok=True)
        self.path = log_dir / f"budget_{day}.json"
        self.limit = limit
        self.used = json.loads(self.path.read_text(encoding="utf-8")).get("pages", 0) if self.path.exists() else 0

    def take(self) -> None:
        if self.used >= self.limit:
            raise BudgetExceeded(f"1日の取得の上限({self.limit} ページ)に達した")
        self.used += 1
        self.path.write_text(json.dumps({"pages": self.used}), encoding="utf-8")


def connect(db: Path = DB) -> sqlite3.Connection:
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db, timeout=30)
    conn.executescript(SCHEMA)
    return conn


def plan_path(day: str, log_dir: Path = LOG_DIR) -> Path:
    return log_dir / f"plan_{day}.json"


def load_plan(day: str, log_dir: Path = LOG_DIR) -> dict | None:
    p = plan_path(day, log_dir)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def targets(day: str, post: str | None) -> list[list[str]]:
    """[[時点, 目標の時刻 ISO]]。発走時刻(HH:MM)が無ければ空。"""
    if not post:
        return []
    t = datetime.fromisoformat(f"{day}T{post}:00+09:00")
    return [[lab, (t - timedelta(minutes=m)).isoformat()] for lab, m in LABELS]


def save_plan(day: str, races: dict[str, str | None], made_at: str, log_dir: Path = LOG_DIR) -> dict:
    """races = {race_id: 発走時刻 HH:MM か None}。launcher が読むので一時ファイルから置き換える。"""
    log_dir.mkdir(parents=True, exist_ok=True)
    plan = {"date": day, "made_at": made_at, "updated_at": npd.now_iso(),
            "races": {rid: {"post": post, "targets": targets(day, post)} for rid, post in sorted(races.items())}}
    p = plan_path(day, log_dir)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)
    return plan


def parse_page(html: str, rid: str) -> dict:
    """出馬表 → {"post": HH:MM か None, "rows": {馬番: {...}}, "sale_state", "error"}。読めない値は None(推定で埋めない)。"""
    out = {"post": None, "rows": {}, "sale_state": "不明", "error": None}
    m = _POST.search(html or "")
    if m:
        out["post"] = f"{int(m.group(1)):02d}:{m.group(2)}"
    scratched: dict[int, bool] = {}
    try:
        p = nar.parse_nar_shutuba(html, rid)
        out["post"] = p["post_time"] or out["post"]
        scratched = {e["horse_number"]: bool(e["scratched"]) for e in p["entries"] if e.get("horse_number") is not None}
    except Exception as exc:  # noqa: BLE001 - 生の HTML は残すので、読み方は後で直せる
        out["error"] = f"{type(exc).__name__}: {exc}"[:200]
    ninki = {}
    for row in _ROW.findall(html or ""):
        n, k = _NUM.search(row), _NINKI.search(row)
        if n and k:
            ninki[int(n.group(1))] = int(k.group(1))
    for num, v in nar_shutuba_extra.parse(html).items():
        out["rows"][num] = {"win_odds": v["odds"], "popularity": ninki.get(num), "body_weight": v["body_weight"],
                            "body_weight_diff": v["body_weight_diff"], "scratched": scratched.get(num)}
    if not out["rows"] and out["error"] is None:
        out["error"] = "出走馬なし"
    if out["rows"] and all(r["win_odds"] is None for r in out["rows"].values()):
        out["sale_state"] = "オッズなし"
    return out


def store(conn: sqlite3.Connection, rid: str, label: str, target_at: str | None, html: str, parsed: dict) -> bool:
    """1 回の取得を保存。同じ (race_id, 時点, 発走時刻) が既にあれば False(保存しない)。"""
    body = html.encode("utf-8")
    cur = conn.execute("INSERT OR IGNORE INTO snap (race_id, label, target_at, fetched_at, page_post_time, sale_state, sha256, body) "
                       "VALUES (?,?,?,?,?,?,?,?)", (rid, label, target_at, npd.now_iso(), parsed["post"] or "", parsed["sale_state"],
                                                    npd.sha256_bytes(body), zlib.compress(body)))
    if cur.rowcount == 0:
        conn.commit()
        return False
    sid = cur.lastrowid
    conn.executemany("INSERT INTO snap_win VALUES (?,?,?,?,?,?,?)",
                     [(sid, num, r["win_odds"], r["popularity"], r["body_weight"], r["body_weight_diff"],
                       None if r["scratched"] is None else int(r["scratched"])) for num, r in sorted(parsed["rows"].items())])
    conn.commit()
    return True


def record_miss(conn: sqlite3.Connection, rid: str, label: str, target_at: str, why: str) -> None:
    conn.execute("INSERT OR IGNORE INTO miss VALUES (?,?,?,?,?)", (rid, label, target_at, why, npd.now_iso()))
    conn.commit()


def done_keys(conn: sqlite3.Connection, day: str) -> set[tuple[str, str, str]]:
    """取った・諦めた (race_id, 時点, 目標の時刻)。"""
    ymd = day.replace("-", "")
    like = f"{ymd[:4]}65{ymd[4:]}%"
    out = {(r, lab, t) for r, lab, t in conn.execute("SELECT race_id, label, target_at FROM snap WHERE race_id LIKE ?", (like,))}
    out |= {(r, lab, t) for r, lab, t in conn.execute("SELECT race_id, label, target_at FROM miss WHERE race_id LIKE ?", (like,))}
    return out


def due(plan: dict, done: set, now: datetime) -> tuple[list[tuple[str, str, str]], list[tuple[str, str, str]]]:
    """(取る [(race_id, 時点, 目標)], 遅れて諦める [...])。発走を過ぎたレースは対象外。"""
    take, late = [], []
    for rid, r in plan["races"].items():
        if not r["post"]:
            continue
        post = datetime.fromisoformat(f"{plan['date']}T{r['post']}:00+09:00")
        if now >= post:
            continue
        for lab, t in r["targets"]:
            key = (rid, lab, t)
            tt = datetime.fromisoformat(t)
            if key in done or now < tt:
                continue
            (late if now - tt > LATE.get(lab, LATE_DEFAULT) else take).append(key)
    return sorted(take, key=lambda k: (k[2], k[0])), late


def one_per_race(take: list[tuple[str, str, str]]) -> tuple[list[tuple[str, str, str]], list[tuple[str, str, str]]]:
    """同じレースの時点が重なったら(待たされた後など)、いちばん後の時点だけ取る。(取る, 重なって諦める)。"""
    last: dict[str, tuple[str, str, str]] = {}
    for k in take:
        if k[0] not in last or k[2] > last[k[0]][2]:
            last[k[0]] = k
    keep = set(last.values())
    return [k for k in take if k in keep], [k for k in take if k not in keep]


def is_today(day: str, now: datetime) -> bool:
    return day == now.date().isoformat()


def run_plan(day: str, db: Path = DB, runner_factory=npd.LiveRunner, clock=lambda: datetime.now(JST),
             log_dir: Path = LOG_DIR, budget: Budget | None = None) -> tuple[int, dict]:
    summary = {"date": day, "races": 0, "stored": 0, "failed": 0}
    if not is_today(day, clock()):
        return EXIT_DATE, {**summary, "error": "今日の日付だけ"}
    conn = connect(db)
    try:
        budget = budget or Budget(day, log_dir=log_dir)
        runner = runner_factory(conn)
        runner.net_retries = npd.bf.LIVE_NET_RETRIES
        runner.dns_max_wait = npd.bf.LIVE_DNS_MAX_WAIT  # 名前解決の失敗は 5 分で諦める(回数に数えない。phase225)
        ymd = day.replace("-", "")
        budget.take()
        keep, _skip = nar.discover_nar_race_ids(runner.get(nar.NAR_RACE_LIST_URL.format(date=ymd), cache=False), ymd)
        rids = [r for r in keep if nar.is_banei(r[4:6])]
        races: dict[str, str | None] = {}
        made_at = npd.now_iso()
        for rid in rids:
            budget.take()
            html = runner.get(nar.NAR_SHUTUBA_URL.format(race_id=rid), cache=False)
            p = parse_page(html, rid)
            store(conn, rid, MORNING, None, html, p)
            races[rid] = p["post"]
            summary["stored"] += 1
            if p["error"] or not p["post"]:
                record_miss(conn, rid, MORNING, "", p["error"] or "発走時刻が読めない")
                summary["failed"] += 1
        save_plan(day, races, made_at, log_dir)
        summary["races"] = len(races)
    except npd.bf.Stop as stop:
        return EXIT_STOP_BASE + stop.code, {**summary, "error": f"取得の停止: {stop}"}
    except BudgetExceeded as exc:
        return EXIT_BUDGET, {**summary, "error": str(exc)}
    finally:
        conn.close()
    return (EXIT_PARTIAL if summary["failed"] else EXIT_OK), summary


def run_snap(day: str, db: Path = DB, runner_factory=npd.LiveRunner, clock=lambda: datetime.now(JST),
             log_dir: Path = LOG_DIR, budget: Budget | None = None) -> tuple[int, dict]:
    summary = {"date": day, "taken": 0, "late": 0, "moved": 0, "failed": 0}
    if not is_today(day, clock()):
        return EXIT_DATE, {**summary, "error": "今日の日付だけ"}
    plan = load_plan(day, log_dir)
    if not plan or not plan["races"]:
        return EXIT_OK, {**summary, "note": "計画が無い・ばんえいが無い"}
    conn = connect(db)
    try:
        take, late = due(plan, done_keys(conn, day), clock())
        take, overlap = one_per_race(take)
        for rid, lab, t in late:
            record_miss(conn, rid, lab, t, "遅れ")
        for rid, lab, t in overlap:
            record_miss(conn, rid, lab, t, "後の時点と重なった")
        summary["late"] = len(late) + len(overlap)
        if not take:
            return EXIT_OK, summary
        budget = budget or Budget(day, log_dir=log_dir)
        runner = runner_factory(conn)
        runner.net_retries = npd.bf.LIVE_NET_RETRIES
        runner.dns_max_wait = npd.bf.LIVE_DNS_MAX_WAIT  # 名前解決の失敗は 5 分で諦める(回数に数えない。phase225)
        races = {rid: r["post"] for rid, r in plan["races"].items()}
        for rid, lab, t in take:
            if clock() >= datetime.fromisoformat(f"{day}T{races[rid]}:00+09:00"):
                record_miss(conn, rid, lab, t, "発走を過ぎた")
                continue
            budget.take()
            html = runner.get(nar.NAR_SHUTUBA_URL.format(race_id=rid), cache=False)
            p = parse_page(html, rid)
            if p["post"] and p["post"] != races[rid]:
                store(conn, rid, MOVED, t, html, p)  # 何分前かは fetched_at と page_post_time から出す
                races[rid] = p["post"]
                save_plan(day, races, plan["made_at"], log_dir)
                summary["moved"] += 1
                continue
            store(conn, rid, lab, t, html, p)
            summary["taken"] += 1
            if p["error"]:
                record_miss(conn, rid, lab, t, p["error"])
                summary["failed"] += 1
    except npd.bf.Stop as stop:
        return EXIT_STOP_BASE + stop.code, {**summary, "error": f"取得の停止: {stop}"}
    except BudgetExceeded as exc:
        return EXIT_BUDGET, {**summary, "error": str(exc)}
    finally:
        conn.close()
    return (EXIT_PARTIAL if summary["failed"] else EXIT_OK), summary


def counts(db: Path = DB, day: str | None = None, log_dir: Path = LOG_DIR) -> dict:
    """件数・遅れ(取得 − 目標、秒)・miss の理由・ページ数だけ。オッズ・着順は読まない。"""
    if not db.exists():
        return {"note": "まだ記録が無い"}
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=5)
    try:
        q = "SELECT substr(fetched_at,1,10), label, target_at, fetched_at, sale_state FROM snap" + (" WHERE fetched_at LIKE ?" if day else "")
        rows = conn.execute(q, (f"{day}%",) if day else ()).fetchall()
        mq = "SELECT label, why FROM miss" + (" WHERE at LIKE ?" if day else "")
        misses = conn.execute(mq, (f"{day}%",) if day else ()).fetchall()
    finally:
        conn.close()
    by_day = defaultdict(Counter)
    delay = defaultdict(list)
    sale = Counter()
    for d, lab, t, f, s in rows:
        by_day[d][lab] += 1
        sale[s] += 1
        if t:
            delay[lab].append((datetime.fromisoformat(f) - datetime.fromisoformat(t)).total_seconds())
    pages = {}
    for d in by_day:
        p = log_dir / f"budget_{d}.json"
        if p.exists():
            pages[d] = json.loads(p.read_text(encoding="utf-8")).get("pages")
    return {"days": {d: dict(c) for d, c in sorted(by_day.items())}, "pages": pages, "sale_state": dict(sale),
            "delay_median_sec": {lab: round(statistics.median(v)) for lab, v in sorted(delay.items())},
            "miss": {f"{lab}:{why}": n for (lab, why), n in Counter(misses).items()}}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="ばんえいの発走前の単勝オッズの記録(phase208)")
    ap.add_argument("cmd", choices=("plan", "snap", "counts"))
    ap.add_argument("--date", default=None)
    a = ap.parse_args(argv)
    if a.cmd == "counts":
        print(json.dumps(counts(day=a.date), ensure_ascii=False, indent=1))
        return EXIT_OK
    day = a.date or datetime.now(JST).date().isoformat()
    _date.fromisoformat(day)
    if STOP_FILE.exists():
        print(json.dumps({"note": f"停止ファイル {STOP_FILE.name} があるので何もしない"}, ensure_ascii=False))
        return EXIT_OK
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    lock = LOG_DIR / "banei_odds.lock"
    try:
        lock.open("x").close()
    except FileExistsError:
        print(json.dumps({"error": f"lock が取れない({lock.name})"}, ensure_ascii=False))
        return EXIT_LOCK
    try:
        code, summary = (run_plan if a.cmd == "plan" else run_snap)(day)
    finally:
        lock.unlink(missing_ok=True)
    log.info("要約: %s", json.dumps(summary, ensure_ascii=False))
    print(json.dumps(summary, ensure_ascii=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
