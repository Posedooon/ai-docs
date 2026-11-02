"""地方競馬(NAR)の結果を keiba_nar.db に集める(reports/phase14_nar_design.md 4章 v2.1、ユーザー許可 2026-10-02)。

使い方:
  python scripts/backfill_nar.py validate   … 照合用の小さな取得(2026-04〜06 から約30R)。通過順位を db.netkeiba と照合する
  python scripts/backfill_nar.py run        … 全件の取得(2025-10-01〜2026-09-30)。再実行すれば続きから再開する

運用(4.2):
- 間隔6秒。JRA の開催日の 8:30〜19:00(日本時間)は自動で止まる(開催日は起動時に JRA のカレンダーから取得。失敗したら始めない)。
- logs/backfill_nar.pause がある間は待つ。logs/backfill_nar.stop があれば区切りのよいところで終了する。
- 403・Bot 対策 → 終了コード2。429・503 は 60/120/240 秒待って再試行し、だめなら終了コード5。連続10件の失敗 → 3。上限 → 4。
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
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai import nar, storage  # noqa: E402
from keiba_ai.cache import TwoStageCache  # noqa: E402
from keiba_ai.cli import DEFAULT_USER_AGENT  # noqa: E402
from keiba_ai.fetcher import BotBlockedError, PoliteFetcher, RateLimiter, RobotsChecker  # noqa: E402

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
NET_RETRIES, NET_WAIT = 12, 300
LIVE_NET_RETRIES = 2  # 常駐の子は 10 分で諦めて終了コード 28(live_launcher はその日だけ止める。phase132 O-3)
LIVE_DNS_WAIT = 60  # 常駐の子の名前解決の失敗の待ち(要求は netkeiba に届かない。phase147 N-2)
NET_FAIL_ENV = "KEIBA_NET_FAIL_FILE"  # live_launcher が子ごとに渡す、通信の不調の種類を書く場所(phase147 N-1・N-6)
_DNS_TEXT = ("getaddrinfo failed", "[Errno 11001]", "Name or service not known", "nodename nor servname",
             "Temporary failure in name resolution", "No address associated with hostname")

log = logging.getLogger("backfill_nar")


class Stop(Exception):
    def __init__(self, code: int, msg: str, kind: str | None = None):
        super().__init__(msg)
        self.code = code
        self.kind = kind  # 通信の不調(8)の種類 dns / conn / timeout(phase147)


def net_fail_kind(exc: BaseException) -> str:
    """通信の不調の種類。判定の順は dns(名前解決の失敗)→ conn(接続断)→ timeout(phase147 N-1)。
    urllib3 2.x は NameResolutionError、1.x の Windows は NewConnectionError の「getaddrinfo failed」で出るので、
    例外の入れ子(reason・__cause__・__context__・args)をたどって名前と文で見る。"""
    seen, stack = set(), [exc]
    while stack:
        e = stack.pop()
        if e is None or id(e) in seen:
            continue
        seen.add(id(e))
        if type(e).__name__ == "NameResolutionError" or any(t in str(e) for t in _DNS_TEXT):
            return "dns"
        stack += [getattr(e, "reason", None), e.__cause__, e.__context__,
                  *(a for a in getattr(e, "args", ()) if isinstance(a, BaseException))]
    return "timeout" if isinstance(exc, requests.Timeout) else "conn"


def write_net_fail(kind: str, kinds: list[str]) -> None:
    """launcher から場所を渡された子だけ、通信の不調の種類を書く(launcher の外の取得は書かない。失敗しても止めない)。"""
    path = os.environ.get(NET_FAIL_ENV)
    if not path:
        return
    try:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"at": datetime.now(JST).isoformat(timespec="seconds"), "kind": kind, "kinds": kinds,
                                 "pid": os.getpid()}), encoding="utf-8")
    except OSError as exc:
        log.warning("通信の不調の種類を書けなかった: %s", exc)


def months(start: str, end: str):
    y, m = int(start[:4]), int(start[5:7])
    while (y, m) <= (int(end[:4]), int(end[5:7])):
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


class Runner:
    net_retries = NET_RETRIES  # 常駐の子(nar_pre・nar_bias_live)は LIVE_NET_RETRIES に下げる(phase132 O-3)
    dns_wait = NET_WAIT  # 常駐の子は LIVE_DNS_WAIT に下げる(phase147 N-2)

    def __init__(self, conn: sqlite3.Connection, interval: float = INTERVAL, pause_window=(PAUSE_START, PAUSE_END)):
        self.pause_window = pause_window
        self.conn = conn
        self.cache = TwoStageCache(conn)
        session = requests.Session()
        self.fetcher = PoliteFetcher(user_agent=DEFAULT_USER_AGENT, rate_limiter=RateLimiter(min_interval=interval),
                                     robots_checker=RobotsChecker(session=session), session=session,
                                     max_requests_per_day=MAX_REQUESTS, backoff_base=60.0)
        self.jra_days: set[str] = set()
        self.jra_loaded_on: str | None = None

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
            raise Stop(5, f"HTTP エラーが続いたため停止します: {url} ({exc})") from exc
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
        """名前解決の失敗・接続断・タイムアウト(サイト側の拒否ではない一時的な通信の不調)は、失敗に数えず
        5分ごとに最大12回(1時間)再試行する。続けば終了コード8(2026-10-02 実行時に DNS の一時的な失敗で発見)。
        名前解決の失敗の待ちは dns_wait。全部の試行が dns のときだけ種類を dns にする(phase147 N-1・N-2)。"""
        retries = self.net_retries
        kinds: list[str] = []
        waited = 0
        for attempt in range(retries + 1):
            try:
                return call()
            except (requests.ConnectionError, requests.Timeout) as exc:
                kinds.append(net_fail_kind(exc))
                if attempt >= retries:
                    kind = "dns" if all(k == "dns" for k in kinds) else "conn" if "conn" in kinds else "timeout"
                    write_net_fail(kind, kinds)
                    raise Stop(8, f"通信の不調({kind})が {waited // 60} 分続いたため停止します(再実行で続きから再開): {exc}",
                               kind=kind) from exc
                wait = self.dns_wait if kinds[-1] == "dns" else NET_WAIT
                waited += wait
                log.warning("通信の不調(%s・%s)。%d秒後に再試行します(%d/%d)", type(exc).__name__, kinds[-1], wait, attempt + 1, retries)
                for _ in range(max(1, wait // 10)):
                    if STOP_FILE.exists():
                        raise Stop(0, "停止ファイルがあるため終了します(再実行で続きから再開)") from exc
                    time.sleep(10)

    def get_bytes(self, url: str) -> bytes:
        """照合用(db.netkeiba は EUC-JP なのでバイト列で受け取る)。"""
        self.wait_if_paused()
        try:
            return self._with_network_retry(lambda: self.fetcher.get(url)).content
        except BotBlockedError as exc:
            raise Stop(2, f"Bot 対策・403 を検知したため停止します: {url}") from exc
        except requests.HTTPError as exc:
            raise Stop(5, f"HTTP エラーが続いたため停止します: {url} ({exc})") from exc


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
