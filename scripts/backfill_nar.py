"""地方競馬(NAR)の結果を keiba_nar.db に集める(reports/phase14_nar_design.md 4章 v2.1、ユーザー許可 2026-10-02)。

使い方:
  python scripts/backfill_nar.py validate   … 照合用の小さな取得(2026-04〜06 から約30R)。通過順位を db.netkeiba と照合する
  python scripts/backfill_nar.py run        … 全件の取得(2025-10-01〜2026-09-30)。再実行すれば続きから再開する

運用(4.2):
- 間隔6秒。JRA の開催日の 8:30〜19:00(日本時間)は自動で止まる(開催日は起動時に JRA のカレンダーから取得。失敗したら始めない)。
- logs/backfill_nar.pause がある間は待つ。logs/backfill_nar.stop があれば区切りのよいところで終了する。
- 403・Bot 対策 → 終了コード2。429・503 は 60/120/240 秒待って再試行し、だめなら 429 は終了コード5。連続10件の失敗 → 3。上限 → 4。
- サイトの一時的な不調(500・502・503・504)→ 7(常駐の子は 27。logs/site_trouble/<日>.jsonl に 1 行足す)、404 → 6(26)。
  launcher は 27 を回数に数えず間をあけて取り直し、26 はその子の普通の取り直しにする(phase250 R1・R2)。
- 通信の不調(名前解決の失敗・接続断・タイムアウト)は失敗に数えず、60〜300 秒あけて上限なしで取り直す(停止ファイルで止まる。phase225)。
- カレンダー・過去の一覧ページは keiba_nar.db の page_cache に保存して使い回す。page_cache は消さない(ばんえい等の読み直し用)。
"""

from __future__ import annotations

import json
import logging
import os
import random
import re
import sqlite3
import sys
import time
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai import nar, storage  # noqa: E402
from keiba_ai.cache import TwoStageCache  # noqa: E402
from keiba_ai.cli import DEFAULT_USER_AGENT  # noqa: E402
from keiba_ai.fetcher import (  # noqa: E402
    LIVE_NET_MAX_WAIT, NET_FAIL_ENV, NET_WAIT, BotBlockedError, PoliteFetcher, RateLimiter, RobotsChecker, is_dns_failure,
    is_net_failure, write_net_fail,
)

DB_PATH = ROOT / "keiba_nar.db"
FROM, TO = "2025-10-01", "2026-09-30"
VALIDATE_FROM, VALIDATE_TO = "2026-04-01", "2026-06-30"  # 検証用に取っておく 2026-07〜09 は使わない(4.6 軽微6)
INTERVAL = 6.0  # 既定。--interval=秒 で変更できる(3秒未満は不可。ユーザー許可 2026-10-03「3秒に一回」)
MIN_INTERVAL = 2.0  # ユーザー許可 2026-10-04「2秒で試してみましょう。一度でも弾かれたら3秒に戻す」(chain_nar_after_hist.py が戻す)
# 1日の回数の上限は設けない(ユーザー指示 2026-10-04「いらない」)。間隔3秒以上の制限だけで、1日あたり最大 28,800 回になる
MAX_REQUESTS = 10**9
PAUSE_FILE = ROOT / "logs" / "backfill_nar.pause"
STOP_FILE = ROOT / "logs" / "backfill_nar.stop"
JRA_CALENDAR_URL = "https://race.netkeiba.com/top/calendar.html?year={y}&month={m}"
JST = timezone(timedelta(hours=9))
PAUSE_START, PAUSE_END = (8, 30), (19, 0)
# 通信の不調(名前解決の失敗・接続断・タイムアウト)の取り直しは PoliteFetcher が行う(phase225 v1.1。前は Runner が 12 回 × 5 分)。
# NET_FAIL_ENV・write_net_fail・NET_WAIT・LIVE_NET_MAX_WAIT は keiba_ai.fetcher にある(名前はここからも使える)

log = logging.getLogger("backfill_nar")

# ---- サイトの一時的な不調(phase250 R1) ----------------------------------------------------------
SERVER_TROUBLE = (500, 502, 503, 504)  # 回数に数えず間をあけて取り直す側(ユーザー 11/09「503 は取り直す側に入れる」)
SITE_TROUBLE_DIR = ROOT / "logs" / "site_trouble"  # live_launcher が日のファイルを読む(待ちの長さ・503 が 2 日続いたか)


class Stop(Exception):
    def __init__(self, code: int, msg: str, kind: str | None = None):
        super().__init__(msg)
        self.code = code
        self.kind = kind  # 通信の不調(8)の種類 dns / conn / timeout(phase147)


def retry_after_seconds(resp) -> int | None:
    """応答の Retry-After(秒)。秒の数でも日時でもよい。無い・読めなければ None。"""
    v = (getattr(resp, "headers", None) or {}).get("Retry-After")
    if v is None:
        return None
    try:
        return max(0, int(float(v)))
    except (TypeError, ValueError):
        pass
    try:
        return max(0, int((parsedate_to_datetime(v) - datetime.now(timezone.utc)).total_seconds()))
    except (TypeError, ValueError):
        return None


def site_trouble_job() -> str:
    """記録に書く子の名前。launcher から起こされたときは launcher の子の名前(NET_FAIL_ENV のファイル名)、無ければスクリプトの名前。"""
    p = os.environ.get(NET_FAIL_ENV)
    return Path(p).stem if p else Path(sys.argv[0] or "unknown").stem


def write_site_trouble(url: str, status: int, retry_after: int | None, job: str | None = None, d: Path | None = None,
                       now: datetime | None = None) -> None:
    """logs/site_trouble/<日>.jsonl に 1 行足す({"at","job","host","status","retry_after"})。書けなくても止めない。"""
    now = now or datetime.now(JST)
    d = d or SITE_TROUBLE_DIR
    rec = {"at": now.isoformat(timespec="seconds"), "job": job or site_trouble_job(), "host": urlsplit(url or "").hostname,
           "status": status, "retry_after": retry_after}
    try:
        d.mkdir(parents=True, exist_ok=True)
        with (d / f"{now.date().isoformat()}.jsonl").open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        log.warning("サイトの不調の記録を書けなかった: %s", rec, exc_info=True)


def http_stop(url: str, exc: requests.HTTPError) -> Stop:
    """HTTP エラーの Stop。5xx → 7(サイトの一時的な不調。記録を 1 行書く)、404 → 6、429 とその他 → 5(全体の停止)。"""
    resp = getattr(exc, "response", None)
    status = getattr(resp, "status_code", None)
    if status in SERVER_TROUBLE:
        write_site_trouble(url, status, retry_after_seconds(resp))
        return Stop(7, f"サイトの一時的な不調(HTTP {status})のため、この起動を終えます(回数に数えず、間をあけて取り直す): {url}")
    if status == 404:
        return Stop(6, f"ページが無い(HTTP 404)ため、この起動を終えます(次の取り直しで): {url}")
    return Stop(5, f"HTTP エラーが続いたため停止します: {url} ({exc})")


def net_fail_kind(exc: BaseException) -> str:
    """通信の不調の種類。判定の順は dns(名前解決の失敗、keiba_ai.fetcher.is_dns_failure)→ conn(接続断)→ timeout(phase147 N-1)。"""
    if is_dns_failure(exc):
        return "dns"
    return "timeout" if isinstance(exc, requests.Timeout) else "conn"


def months(start: str, end: str):
    y, m = int(start[:4]), int(start[5:7])
    while (y, m) <= (int(end[:4]), int(end[5:7])):
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


class Runner:
    net_wait = NET_WAIT  # 通信の不調の最初の待ち(秒)。失敗に数えない(phase225)
    net_max_wait: float | None = None  # 通信の不調の待ちの合計の上限(秒)。一括は None = 上限なし、常駐の子は LIVE_NET_MAX_WAIT(phase225)
    stop_file = STOP_FILE  # 通信の不調の待ちの間に見る停止ファイル(backfill_hist 等の子は自分の物に差し替える)

    def __init__(self, conn: sqlite3.Connection, interval: float = INTERVAL, pause_window=(PAUSE_START, PAUSE_END)):
        self.pause_window = pause_window
        self.conn = conn
        self.cache = TwoStageCache(conn)
        session = requests.Session()
        self.fetcher = PoliteFetcher(user_agent=DEFAULT_USER_AGENT, rate_limiter=RateLimiter(min_interval=interval),
                                     robots_checker=RobotsChecker(session=session), session=session,
                                     max_requests_per_day=MAX_REQUESTS, backoff_base=60.0,
                                     net_wait=self.net_wait, net_max_wait=self.net_max_wait, net_stop=self._net_stop)
        self.jra_days: set[str] = set()
        self.jra_loaded_on: str | None = None

    def _net_stop(self) -> bool:
        return self.stop_file.exists()

    # --- 安全装置 ---
    def refresh_jra_days_daily(self) -> None:
        """JRA のカレンダーは数日先までしか載らないので、日付が変わったら取り直す(照合時に確認)。"""
        today = datetime.now(JST).strftime("%Y%m%d")
        if self.jra_loaded_on != today:
            self.load_jra_days()

    def load_jra_days(self) -> None:
        today = datetime.now(JST).date()
        nxt = (today.replace(day=1) + timedelta(days=32)).replace(day=1)
        for d in (today, nxt):
            html = self.get(JRA_CALENDAR_URL.format(y=d.year, m=d.month), cache=False, check_pause=False)
            self.jra_days |= set(re.findall(r"kaisai_date=(\d{8})", html))
        if not self.jra_days:
            raise Stop(6, "JRA の開催日を確認できないため、取得を始めません")
        self.jra_loaded_on = today.strftime("%Y%m%d")
        log.info("JRA の開催日(自動停止の対象): %s", sorted(self.jra_days))

    def wait_if_paused(self) -> None:
        announced = False
        while True:
            self.refresh_jra_days_daily()
            if STOP_FILE.exists():
                raise Stop(0, "停止ファイルがあるため終了します(再実行で続きから再開)")
            now = datetime.now(JST)
            start, end = self.pause_window
            in_jra = now.strftime("%Y%m%d") in self.jra_days and start <= (now.hour, now.minute) < end
            if not (in_jra or PAUSE_FILE.exists()):
                return
            if not announced:
                log.info("一時停止中(%s)", "JRA の開催時間帯" if in_jra else "一時停止ファイル")
                announced = True
            time.sleep(60)

    def get(self, url: str, cache: bool, check_pause: bool = True) -> str:
        if cache:
            hit = self.cache.get(url)
            if hit is not None:
                return hit
        if check_pause:
            self.wait_if_paused()
        try:
            text = self._with_network_retry(lambda: self.fetcher.get(url)).text
        except BotBlockedError as exc:
            raise Stop(2, f"Bot 対策・403 を検知したため停止します: {url}") from exc
        except requests.HTTPError as exc:
            raise http_stop(url, exc) from exc  # 5xx → 7・404 → 6・429 とその他 → 5(phase250)
        except RuntimeError as exc:
            if "request limit" in str(exc):
                raise Stop(4, f"リクエスト上限({MAX_REQUESTS}件)に達したため停止します。再実行で続きから再開します") from exc
            raise
        if cache:
            self.cache.put_provisional(url, text)
        return text

    # --- 一覧 ---
    def nar_days(self, start: str, end: str) -> list[str]:
        days: set[str] = set()
        today = datetime.now(JST).date()
        for y, m in months(start, end):
            past = date(y, m, 1) + timedelta(days=31) < today  # 月が終わってから十分たったものだけキャッシュ
            days |= set(re.findall(r"kaisai_date=(\d{8})", self.get(nar.NAR_CALENDAR_URL.format(y=y, m=m), cache=past)))
        return sorted(d for d in days if start.replace("-", "") <= d <= end.replace("-", ""))

    def race_list(self, d: str) -> str:
        past = date(int(d[:4]), int(d[4:6]), int(d[6:])) < datetime.now(JST).date() - timedelta(days=1)
        return self.get(nar.NAR_RACE_LIST_URL.format(date=d), cache=past)

    def is_complete(self, race_id: str) -> bool:
        if storage.get_race(self.conn, race_id) is None:
            return False
        n_e = self.conn.execute("select count(*) from entries where race_id=?", (race_id,)).fetchone()[0]
        n_p = self.conn.execute("select count(*) from payouts where race_id=?", (race_id,)).fetchone()[0]
        return n_e > 0 and n_p > 0

    def _with_network_retry(self, call):
        """通信の不調(名前解決の失敗・接続断・タイムアウト、サイト側の拒否ではない)は PoliteFetcher が失敗に数えず取り直す
        (一括は上限なし、常駐の子は net_max_wait まで。phase225 v1.1。前は Runner が 5 分ごとに 12 回)。
        ここに届くのは上限で諦めた後(常駐の子)か停止ファイルがあるときだけで、回数に数えず即 8(種類 dns / conn / timeout)。"""
        if hasattr(self, "fetcher"):  # 子が後から属性で変えた値を取得の部品に渡す(テストの差し替えは fetcher を持たない)
            self.fetcher.net_wait = self.net_wait
            self.fetcher.net_max_wait = self.net_max_wait
        try:
            return call()
        except requests.RequestException as exc:
            if not is_net_failure(exc):
                raise
            if self.stop_file.exists():
                raise Stop(0, "停止ファイルがあるため終了します(再実行で続きから再開)") from exc
            kind = net_fail_kind(exc)
            write_net_fail(kind, [kind])
            raise Stop(8, f"通信の不調({kind})が {int(self.net_max_wait or 0) // 60} 分続いたため諦めます(次の刻み・再実行で取り直す。"
                          f"回数には数えない): {exc}", kind=kind) from exc

    def get_bytes(self, url: str) -> bytes:
        """照合用(db.netkeiba は EUC-JP なのでバイト列で受け取る)。"""
        self.wait_if_paused()
        try:
            return self._with_network_retry(lambda: self.fetcher.get(url)).content
        except BotBlockedError as exc:
            raise Stop(2, f"Bot 対策・403 を検知したため停止します: {url}") from exc
        except requests.HTTPError as exc:
            raise http_stop(url, exc) from exc


class _FetchAdapter:
    def __init__(self, runner: Runner):
        self.runner = runner

    def get(self, url: str):
        text = self.runner.get(url, cache=False)
        return type("R", (), {"text": text})()


def run_all(runner: Runner, start: str = FROM, end: str = TO) -> int:
    days = runner.nar_days(start, end)
    if not days:  # phase51 12章 中5: 開催日が無ければ何もせず終わる
        log.info("開催日なし(%s〜%s)", start, end)
        return 0
    log.info("開催日 %d 日(%s〜%s)", len(days), days[0], days[-1])
    adapter = _FetchAdapter(runner)
    added = skipped = failed = cancelled = consecutive = no_result = no_result_streak = 0
    excluded: dict[str, int] = {}
    for i, d in enumerate(days, start=1):
        iso = f"{d[:4]}-{d[4:6]}-{d[6:]}"
        keep, skip = nar.discover_nar_race_ids(runner.race_list(d), d)
        for rid in skip:
            excluded[rid[4:6]] = excluded.get(rid[4:6], 0) + 1
        for rid in keep:
            if runner.is_complete(rid):
                skipped += 1
                continue
            runner.wait_if_paused()
            try:
                out = nar.fetch_and_store_nar_race(rid, adapter, runner.cache, runner.conn, known_date=iso)
                if out["status"] == "cancelled":
                    cancelled += 1
                    log.info("中止: race_id=%s", rid)
                else:
                    added += 1
                    for note in out["notes"]:
                        log.info("race_id=%s %s", rid, note)
                consecutive = 0
                no_result_streak = 0
            except Stop:
                raise
            except nar.NarPageError as exc:
                # 結果の表がない(開催中止で表示がない等)。設計 4.6 中-A: 保存せず飛ばし、停止の判定には数えない。
                # ただしサイトの構造変化に備え、結果なしが200件続いたら止める
                no_result += 1
                no_result_streak += 1
                log.warning("結果なし(保存しない): %s", exc)
                if no_result_streak >= 200:
                    raise Stop(3, "結果なしのページが200件続いたため停止します(サイトの構造変化の疑い)") from exc
                continue
            except Exception:  # noqa: BLE001
                failed += 1
                consecutive += 1
                log.exception("race_id=%s の取得に失敗", rid)
            if consecutive >= 10:
                raise Stop(3, "連続10件失敗したため停止します")
        log.info("進捗 %d/%d日 (%s): 追加%d 既存%d 中止%d 結果なし%d 失敗%d 一覧で除外%s", i, len(days), d, added, skipped, cancelled, no_result, failed, excluded)
    total = runner.conn.execute("select count(*) from races").fetchone()[0]
    log.info("完了: 追加%d 既存%d 中止%d 結果なし%d 失敗%d / races総数=%d", added, skipped, cancelled, no_result, failed, total)
    return 0


def _db_passing(html: str) -> dict[int, str]:
    """db.netkeiba のレースページ(EUC-JP で読んだもの)→ {馬番: 通過}。列は見出しの名前で探す(4.6 軽微2)。"""
    m = re.search(r"<table[^>]*race_table_01[^>]*>(.*?)</table>", html, re.S)
    if not m:
        return {}
    clean = lambda s: re.sub(r"\s+", "", re.sub(r"<[^>]+>", "", s))  # noqa: E731
    header = [clean(c) for c in re.findall(r"<th[^>]*>(.*?)</th>", m.group(1), re.S)]
    if "通過" not in header or "馬番" not in header:
        return {}
    ip, inum = header.index("通過"), header.index("馬番")
    out = {}
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", m.group(1), re.S)[1:]:
        cells = [clean(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        if len(cells) > max(ip, inum) and cells[inum].isdigit():
            out[int(cells[inum])] = cells[ip]
    return out


def _distance_by_race(list_html: str) -> dict[str, int]:
    out = {}
    for block in list_html.split("RaceList_DataItem")[1:]:
        rid = re.search(r"race_id=(\d{12})", block)
        dist = re.search(r"(?:ダ|芝)(\d{3,4})m", block)
        if rid and dist:
            out[rid.group(1)] = int(dist.group(1))
    return out


def validate(runner: Runner) -> int:
    rng = random.Random(20261002)
    days = runner.nar_days(VALIDATE_FROM, VALIDATE_TO)
    rng.shuffle(days)
    adapter = _FetchAdapter(runner)
    chosen: dict[str, list[tuple[str, str]]] = {}
    saturday_checked = None
    seen_days = 0
    for d in days:
        if all(len(v) >= 2 for v in chosen.values()) and len(chosen) >= 13 and saturday_checked:
            break
        if seen_days >= 25:
            break
        seen_days += 1
        html = runner.race_list(d)
        keep, skip = nar.discover_nar_race_ids(html, d)
        if date(int(d[:4]), int(d[4:6]), int(d[6:])).weekday() == 5 and saturday_checked is None:
            saturday_checked = {"date": d, "kept_tracks": sorted({r[4:6] for r in keep}), "excluded": skip}
        dist = _distance_by_race(html)
        by_track: dict[str, list[str]] = {}
        for rid in keep:
            by_track.setdefault(rid[4:6], []).append(rid)
        for tr, rids in by_track.items():
            if nar.is_banei(tr) or len(chosen.get(tr, [])) >= 2:
                continue
            longest = max(rids, key=lambda r: dist.get(r, 0))
            pick = [longest] + [r for r in rng.sample(rids, len(rids)) if r != longest][: 1]
            chosen.setdefault(tr, [])
            for r in pick[: 2 - len(chosen[tr])]:
                chosen[tr].append((r, d))
    results, total, match = [], 0, 0
    for tr, items in sorted(chosen.items()):
        for rid, d in items:
            iso = f"{d[:4]}-{d[4:6]}-{d[6:]}"
            try:
                out = nar.fetch_and_store_nar_race(rid, adapter, runner.cache, runner.conn, known_date=iso)
            except nar.NarPageError as exc:
                results.append({"race_id": rid, "track": tr, "status": "error", "notes": [str(exc)]})
                continue
            ours = {e["horse_number"]: e["passing_order"] for e in storage.get_entries_for_race(runner.conn, rid)}
            db_url = nar.NAR_DB_RACE_URL.format(race_id=rid)
            db_html = runner.cache.get(db_url)
            if db_html is None:
                db_html = runner.get_bytes(db_url).decode("euc-jp", errors="replace")
                runner.cache.put_provisional(db_url, db_html)
            truth = _db_passing(db_html)
            pairs = [(n, ours.get(n), t) for n, t in truth.items() if t]
            ok = sum(1 for _, a, b in pairs if a == b)
            total += len(pairs)
            match += ok
            results.append({"race_id": rid, "track": tr, "status": out["status"], "notes": out["notes"], "horses": len(pairs),
                            "match": ok, "mismatch": [(n, a, b) for n, a, b in pairs if a != b]})
            log.info("照合 %s: %d/%d", rid, ok, len(pairs))
    rate = match / total if total else 0.0
    report = {"races": len(results), "horses": total, "match": match, "rate": rate, "passed(>=0.99)": rate >= 0.99,
              "saturday_list": saturday_checked, "results": results}
    out_path = ROOT / "reports" / "phase14_logs" / "nar_validation.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    log.info("照合の結果: %d/%d頭 = %.4f(%dレース)→ %s", match, total, rate, len(results), "合格" if rate >= 0.99 else "不合格")
    return 0 if rate >= 0.99 else 7


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    mode = args[0] if args else "run"
    interval = INTERVAL
    window = (PAUSE_START, PAUSE_END)
    start, end = FROM, TO
    for a in sys.argv[1:]:
        if a.startswith("--from="):  # phase27: 過去への拡張(2023-10〜2025-09、ユーザー指示 2026-10-04)
            start = a.split("=", 1)[1]
        elif a.startswith("--to="):
            end = a.split("=", 1)[1]
        elif a.startswith("--interval="):
            interval = float(a.split("=", 1)[1])
        elif a.startswith("--jra-pause="):  # 例: --jra-pause=17:00-19:00(ユーザー指示 2026-10-03: JRA の処理は17時から)
            s, e = a.split("=", 1)[1].split("-")
            window = (tuple(int(x) for x in s.split(":")), tuple(int(x) for x in e.split(":")))
    if interval < MIN_INTERVAL:
        print(f"間隔は {MIN_INTERVAL} 秒以上にしてください")
        return 1
    (ROOT / "logs").mkdir(exist_ok=True)
    handlers: list[logging.Handler] = [logging.FileHandler(ROOT / "logs" / "backfill_nar.log", encoding="utf-8")]
    if sys.stderr is not None:  # pythonw(ウィンドウなし)で起動したときはファイルだけに書く
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", handlers=handlers)
    conn = sqlite3.connect(DB_PATH)
    storage.init_db(conn)
    runner = Runner(conn, interval, window)
    log.info("開始: モード %s / 間隔 %.1f 秒 / JRA の開催日に止まる時間帯 %02d:%02d〜%02d:%02d", mode, interval, *window[0], *window[1])
    try:
        runner.load_jra_days()
        return validate(runner) if mode == "validate" else run_all(runner, start, end)
    except Stop as stop:
        (log.info if stop.code == 0 else log.error)("%s", stop)
        return stop.code


if __name__ == "__main__":
    t = time.time()
    code = main()
    log.info("終了コード %d / 所要 %.1f 時間", code, (time.time() - t) / 3600)
    raise SystemExit(code)
