"""phase162: 地方の出馬表のオッズは遅れているか(同じ時刻の取得の試し、reports/phase162_nar_odds_lag_design.md v1.1)。

1 レースにつき発走 30 分前に、オッズのページ(前、Playwright で描画)→ 出馬表(描画しない HTTP、nar_pre と同じ URL・読み方)
→ オッズのページ(後)の 3 ページで挟む。生の HTML は data/odds_probe/nar_odds_probe.db(手元だけ)。keiba_nar.db は読むだけ。

使い方(起動の前にユーザーの承認を得る。設計 1 章):
  uv run python scripts/nar_odds_probe.py once <race_id>     段 0: 今すぐ 1 組(3 ページ)だけ取り、読めた単勝を出す
  uv run python scripts/nar_odds_probe.py run                今日の地方のレースで組を取る(合わせて 30 組で終わる)
  uv run python scripts/nar_odds_probe.py report             判定(設計 2 章)

止める: Bot 対策・HTTP 403/429/503 で即停止(logs/odds_probe.stop を書く。再試行しない)。logs/odds_probe.stop・
logs/backfill_nar.stop があれば始めない(途中なら次の組の前に止まる)。
終了コード: 0 済み / 1 取れない / 2 アクセスの制限で停止 / 3 停止ファイル / 4 1 日の上限
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import sqlite3
import sys
import time
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai import nar_shutuba_extra  # noqa: E402  読むだけ(v4 の固定のファイル。変えない)

JST = timezone(timedelta(hours=9))
DB = ROOT / "data" / "odds_probe" / "nar_odds_probe.db"
NAR_DB = ROOT / "keiba_nar.db"
STOP_FILE = ROOT / "logs" / "odds_probe.stop"
NAR_STOP_FILE = ROOT / "logs" / "backfill_nar.stop"
NAR_PRE_LOG = ROOT / "logs" / "nar_pre"
SHUTUBA_URL = "https://nar.netkeiba.com/race/shutuba.html?race_id={rid}"
ODDS_URL = "https://nar.netkeiba.com/odds/index.html?type=b1&race_id={rid}"
SLOT, SLOT_MIN = "T30", 30  # 発走 30 分前(v1.1 で 10 分前の組は外した)
KINDS = ("odds_pre", "shutuba", "odds_post")  # 挟む順
MIN_GAP = 10.0  # 自分のページの間の秒
NAR_PRE_QUIET = 10.0  # nar_pre の取得の記録がこの秒以内に更新されていたら待つ
MAX_RACES_DAY = 30
MAX_PAGES_DAY = 90
MAX_REQUESTS_DAY = 300  # 描画の中の要求も数える。CDN(cdnv2.netkeiba.com の固定のファイル)は数えず別に記録(v1.2)
CDN_HOSTS = ("cdnv2.netkeiba.com", "ajax.googleapis.com")
# 表示に要らない要求(段 0 の 10/30 の実測で、単勝の表は ajax_get_odds だけで描かれる): 会員・広告・検索・カート
_SKIP_PATHS = ("api_get_my_race", "api_post_social_cart", "ajax_gnavi_search", "monthly_goods_link", "ad_gam")
TARGET_PAIRS = 30
LATE_LIMIT = timedelta(minutes=4)  # 予定の時刻をこれ以上過ぎた組は取らない(記録だけ)
NET_RETRIES = 2
NET_WAIT = 30.0
MATCH_TOL = 0.1  # 前後の範囲 ±0.1(表示の丸め、設計 2 章)
_BLOCKED_TYPES = frozenset({"image", "font", "media", "stylesheet"})
log = logging.getLogger("nar_odds_probe")


class Blocked(Exception):
    """Bot 対策・403/429/503。再試行しない。"""


class StopRequested(Exception):
    pass


class DailyLimit(Exception):
    pass


SCHEMA = """
CREATE TABLE IF NOT EXISTS pages (
  race_id TEXT NOT NULL, slot TEXT NOT NULL, kind TEXT NOT NULL, post_time TEXT, planned_at TEXT,
  fetched_at TEXT NOT NULL, http_status INTEGER, requests INTEGER NOT NULL, sha256 TEXT, body BLOB,
  PRIMARY KEY (race_id, slot, kind));
CREATE TABLE IF NOT EXISTS events (at TEXT NOT NULL, race_id TEXT, slot TEXT, what TEXT NOT NULL, detail TEXT);
"""


def now() -> datetime:
    return datetime.now(JST)


def open_db(path: Path = DB) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(path, timeout=30)
    c.executescript(SCHEMA)
    return c


def event(c: sqlite3.Connection, what: str, rid: str | None = None, slot: str | None = None, detail: str = "") -> None:
    c.execute("INSERT INTO events VALUES (?,?,?,?,?)", (now().isoformat(timespec="seconds"), rid, slot, what, detail[:500]))
    c.commit()


def save_page(c, rid, slot, kind, post_time, planned_at, fetched_at, http_status, requests_n: int, html: str) -> None:
    raw = html.encode("utf-8")
    c.execute("INSERT OR REPLACE INTO pages VALUES (?,?,?,?,?,?,?,?,?,?)",
              (rid, slot, kind, post_time, planned_at, fetched_at, http_status, requests_n, hashlib.sha256(raw).hexdigest(),
               zlib.compress(raw)))
    c.commit()


def used_on(c, day: str) -> tuple[int, int]:
    """(ページ数, 要求数) その日に取った分。"""
    n, r = c.execute("SELECT COUNT(*), COALESCE(SUM(requests), 0) FROM pages WHERE substr(fetched_at, 1, 10) = ?", (day,)).fetchone()
    return n, r


def pairs_done(c) -> int:
    return c.execute(f"SELECT COUNT(*) FROM (SELECT race_id FROM pages WHERE slot=? GROUP BY race_id HAVING COUNT(DISTINCT kind) = {len(KINDS)})",
                     (SLOT,)).fetchone()[0]


def schedule(day: str, nar_db: Path = NAR_DB) -> list[tuple[str, str]]:
    """[(race_id, 発走時刻 ISO)](発走の順)。朝の予想の行の発走時刻(読むだけ)。"""
    c = sqlite3.connect(f"file:{nar_db.as_posix()}?mode=ro", uri=True)
    try:
        seen: dict[str, str] = {}
        for rid, pt in c.execute("SELECT race_id, post_time FROM nar_predictions WHERE race_date=? AND post_time IS NOT NULL "
                                 "ORDER BY prediction_id", (day,)):
            seen.setdefault(rid, pt)
    finally:
        c.close()
    return sorted(seen.items(), key=lambda kv: kv[1])


def plan(races: list[tuple[str, str]], start: datetime, done_races: set[str], max_races: int) -> list[tuple[datetime, str, str]]:
    """[(予定の時刻, race_id, 発走時刻)]。30 分前の時刻(+ 遅れの許し)がまだ過ぎていないレースを、発走の順に max_races まで。"""
    out = []
    for rid, pt in races:
        if rid in done_races or len(out) >= max_races:
            continue
        at = datetime.fromisoformat(pt) - timedelta(minutes=SLOT_MIN)
        if at + LATE_LIMIT < start:
            continue
        out.append((at, rid, pt))
    return sorted(out)


# ---- 取得 ----
def wait_nar_pre_quiet(day: str, sleep=time.sleep, clock=time.time, log_dir: Path = NAR_PRE_LOG, max_wait: float = 120.0) -> None:
    """nar_pre の取得の記録(budget)がこの数秒に更新されていたら、静かになるまで待つ(同じドメインへの同時の取得を避ける)。"""
    p = log_dir / f"budget_{day}.json"
    waited = 0.0
    while waited < max_wait:
        try:
            age = clock() - p.stat().st_mtime
        except OSError:
            return
        if age >= NAR_PRE_QUIET:
            return
        step = NAR_PRE_QUIET - age + 0.5
        sleep(step)
        waited += step


def allow_request(url: str, resource_type: str) -> tuple[bool, bool]:
    """(通すか, 上限に数えるか)。netkeiba と jQuery の CDN だけ通す。画像・フォント・スタイル・表示に要らない要求は遮断。
    CDN の固定のファイルは通すが上限には数えない(v1.2)。"""
    from urllib.parse import urlsplit
    h = (urlsplit(url).hostname or "").lower()
    if resource_type in _BLOCKED_TYPES or any(s in url for s in _SKIP_PATHS):
        return False, False
    if not any(h == s or h.endswith("." + s) for s in ("netkeiba.com", "ajax.googleapis.com")):
        return False, False
    return True, h not in CDN_HOSTS


def render_counting(url: str, user_agent: str, wait_seconds: float = 5.0, timeout_ms: float = 20000) -> tuple[int | None, str, int]:
    """オッズのページを描画する(odds_fetcher._render_with_playwright と同じ待ち)。上限に数える要求(CDN 以外)の数も返す。"""
    from playwright.sync_api import sync_playwright

    allowed = [0]

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page(user_agent=user_agent)

            def route(r):
                ok, count = allow_request(r.request.url, r.request.resource_type)
                if not ok:
                    r.abort()
                    return
                allowed[0] += count
                r.continue_()
            page.route("**/*", route)
            resp = page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            page.wait_for_timeout(int(wait_seconds * 1000))
            html = page.content()
            status = resp.status if resp is not None else None
        finally:
            browser.close()
    return status, html, allowed[0]


class Fetcher:
    """出馬表は PoliteFetcher(再試行 0 回 = 429/503 は即停止。nar_pre と同じ HTTP の取得)、オッズのページは描画。"""

    def __init__(self, day: str, sleep=time.sleep, clock=time.monotonic, renderer=render_counting):
        import requests

        from keiba_ai.cli import DEFAULT_USER_AGENT
        from keiba_ai.fetcher import PoliteFetcher, RateLimiter, RobotsChecker
        self.day, self.sleep, self.renderer = day, sleep, renderer
        self.ua = DEFAULT_USER_AGENT
        session = requests.Session()
        self.limiter = RateLimiter(min_interval=MIN_GAP, clock=clock, sleep=sleep)
        self.polite = PoliteFetcher(user_agent=self.ua, rate_limiter=self.limiter, robots_checker=RobotsChecker(session=session),
                                    session=session, max_retries=0, timeout=15.0)

    def static(self, url: str) -> tuple[int, str, int]:
        import requests

        from keiba_ai.fetcher import BotBlockedError
        from keiba_ai.odds import detect_bot_block
        wait_nar_pre_quiet(self.day, self.sleep)
        try:
            r = self.polite.get(url)
        except BotBlockedError as exc:
            raise Blocked(f"403: {url}") from exc
        except requests.HTTPError as exc:
            code = exc.response.status_code if exc.response is not None else None
            if code in (429, 503):
                raise Blocked(f"http_{code}: {url}") from exc
            raise
        why = detect_bot_block(r.text, r.status_code)
        if why and "HorseList" not in r.text:
            raise Blocked(f"{why}: {url}")
        return r.status_code, r.text, 1

    def render(self, url: str) -> tuple[int | None, str, int]:
        from keiba_ai.odds import detect_bot_block
        wait_nar_pre_quiet(self.day, self.sleep)
        self.limiter.wait("nar.netkeiba.com")
        status, html, n = self.renderer(url, self.ua)
        why = detect_bot_block(html, status)
        if why:
            raise Blocked(f"{why}: {url}")
        return status, html, n


def take_pair(c, f, rid: str, slot: str, post_time: str | None, planned_at: str | None, day: str, sleep=time.sleep) -> bool:
    """オッズ(前)→ 出馬表 → オッズ(後)。Blocked は上へ(停止)。通信の不調は 2 回まで再試行、だめなら記録して False。"""
    steps = {"odds_pre": (ODDS_URL, f.render), "shutuba": (SHUTUBA_URL, f.static), "odds_post": (ODDS_URL, f.render)}
    for kind in KINDS:
        url, get = steps[kind]
        pages, reqs = used_on(c, day)
        if pages >= MAX_PAGES_DAY or reqs >= MAX_REQUESTS_DAY:
            raise DailyLimit(f"1 日の上限(ページ {pages}/{MAX_PAGES_DAY}・要求 {reqs}/{MAX_REQUESTS_DAY})")
        for attempt in range(NET_RETRIES + 1):
            try:
                code, html, n = get(url.format(rid=rid))
                break
            except (Blocked, DailyLimit):
                raise
            except Exception as exc:  # noqa: BLE001 - 通信の不調・描画の失敗(Playwright の例外は型が多い)
                if attempt >= NET_RETRIES:
                    event(c, "failed", rid, slot, f"{kind}: {type(exc).__name__}: {exc}")
                    return False
                sleep(NET_WAIT)
        save_page(c, rid, slot, kind, post_time, planned_at, now().isoformat(timespec="seconds"), code, n, html)
    return True


def check_stop() -> None:
    for p in (STOP_FILE, NAR_STOP_FILE):
        if p.exists():
            raise StopRequested(str(p))


def _blocked(c, exc: Exception) -> int:
    STOP_FILE.parent.mkdir(parents=True, exist_ok=True)
    STOP_FILE.write_text(f"{now().isoformat()} {exc}\n", encoding="utf-8")
    event(c, "blocked", detail=str(exc))
    print(f"アクセスの制限の疑いで停止: {exc}(再試行しない。{STOP_FILE} を書いた。nar_pre の記録と launcher の blocked を確かめる)")
    return 2


def run(day: str, c=None, f=None, races=None, clock=now, sleep=time.sleep) -> int:
    c = c or open_db()
    try:
        check_stop()
    except StopRequested as exc:
        print(f"停止ファイルがあるので始めない: {exc}")
        return 3
    f = f or Fetcher(day)
    races = races if races is not None else schedule(day)
    started = {r for (r,) in c.execute("SELECT DISTINCT race_id FROM pages")}
    budget = max(0, min(MAX_RACES_DAY, TARGET_PAIRS - pairs_done(c)))
    todo = plan(races, clock(), started, budget)
    event(c, "start", detail=json.dumps({"day": day, "races": len(todo), "pairs_done": pairs_done(c)}))
    print(f"{day}: {len(todo)} レース(組は今 {pairs_done(c)}/{TARGET_PAIRS})")
    try:
        for at, rid, pt in todo:
            while clock() < at:
                check_stop()
                sleep(min(30.0, max(0.5, (at - clock()).total_seconds())))
            check_stop()
            if clock() > at + LATE_LIMIT:
                event(c, "late", rid, SLOT, f"予定 {at.isoformat(timespec='seconds')}")
                continue
            ok = take_pair(c, f, rid, SLOT, pt, at.isoformat(timespec="seconds"), day, sleep)
            print(f"{clock().strftime('%H:%M:%S')} {rid} {'ok' if ok else 'failed'}")
    except Blocked as exc:
        return _blocked(c, exc)
    except StopRequested as exc:
        event(c, "stopped", detail=str(exc))
        print(f"停止ファイルで止めた: {exc}")
        return 3
    except DailyLimit as exc:
        event(c, "daily_limit", detail=str(exc))
        print(str(exc))
        return 4
    event(c, "end", detail=json.dumps({"pairs_done": pairs_done(c)}))
    print(f"終わり: 組 {pairs_done(c)}/{TARGET_PAIRS}")
    return 0


# ---- 読み方と判定 ----
def odds_from_shutuba(html: str) -> dict[int, float]:
    """nar_pre・サイトと同じ読み方(nar_shutuba_extra.parse)。"""
    return {n: v["odds"] for n, v in nar_shutuba_extra.parse(html).items() if v.get("odds")}


def odds_from_page(html: str) -> dict[int, float]:
    """描画したオッズのページの単勝。中央と同じ表(build_snapshot)で読む。読めなければ空(段 0 で確かめる)。"""
    from keiba_ai.odds import BET_TYPE_WIN, build_snapshot
    try:
        snap = build_snapshot("000000000000", html, None, "", "")
    except Exception:  # noqa: BLE001 - 形が違えば空(確認できない)
        return {}
    out = {}
    for q in snap.quotes:
        if q.bet_type == BET_TYPE_WIN and q.horse_number and q.odds_low and q.odds_low == q.odds_high:
            out[int(q.horse_number)] = float(q.odds_low)
    return out


def matched(shutuba: dict[int, float], pre: dict[int, float], post: dict[int, float]) -> bool | None:
    """設計 2 章: 全馬で、出馬表の値が前後のオッズのページの範囲 ±0.1 に入れば一致。比べられなければ None。"""
    if len(shutuba) < 4 or not (set(shutuba) == set(pre) == set(post)):
        return None
    return all(min(pre[k], post[k]) - MATCH_TOL - 1e-9 <= shutuba[k] <= max(pre[k], post[k]) + MATCH_TOL + 1e-9 for k in shutuba)


def tv(a: dict[int, float], b: dict[int, float]) -> float | None:
    """勝つ確率(1/オッズを 1 に)の全変動距離(phase161 5 章と同じ)。"""
    ks = set(a) & set(b)
    if len(ks) < 4:
        return None
    sa, sb = (sum(1 / d[k] for k in ks) for d in (a, b))
    return sum(abs((1 / a[k]) / sa - (1 / b[k]) / sb) for k in ks) / 2


def verdict(share: float | None) -> str:
    if share is None:
        return "確認できない(比べられる組なし)"
    if share >= 0.9:
        return "遅れていない(ずれは 30 分前の売れ方)"
    if share < 0.5:
        return "遅れている(表示の材料を替える設計を別に)"
    return "確認できない(50% 以上 90% 未満)"


def report(c=None, nar_db: Path = NAR_DB) -> dict:
    c = c or open_db()
    rows: dict[str, dict] = {}
    for rid, kind, body in c.execute("SELECT race_id, kind, body FROM pages WHERE slot=?", (SLOT,)):
        html = zlib.decompress(body).decode("utf-8")
        rows.setdefault(rid, {})[kind] = odds_from_shutuba(html) if kind == "shutuba" else odds_from_page(html)
    full = {rid: v for rid, v in rows.items() if len(v) == len(KINDS)}
    res = {rid: matched(v["shutuba"], v["odds_pre"], v["odds_post"]) for rid, v in full.items()}
    comp = [x for x in res.values() if x is not None]
    share = sum(comp) / len(comp) if comp else None
    dist = {"shutuba": [], "odds_post": []}
    nar = sqlite3.connect(f"file:{nar_db.as_posix()}?mode=ro", uri=True)
    try:
        for rid, v in full.items():
            fin = {k: o for k, o in nar.execute("SELECT horse_number, win_odds FROM entries WHERE race_id=?", (rid,)) if o}
            for kind in dist:
                d = tv(v[kind], fin) if fin else None
                if d is not None:
                    dist[kind].append(d)
    finally:
        nar.close()
    med = lambda xs: round(sorted(xs)[len(xs) // 2], 4) if xs else None  # noqa: E731
    gaps = [max(abs(math.log(v["shutuba"][k] / v["odds_post"][k])) for k in v["shutuba"]) for rid, v in full.items() if res[rid] is not None]
    return {"pairs": len(full), "comparable": len(comp), "matched": sum(comp), "share": share, "verdict": verdict(share),
            "max_log_gap_median": med(gaps), "tv_to_final_median": {k: med(v) for k, v in dist.items()}, "tv_n": {k: len(v) for k, v in dist.items()},
            "unmatched": sorted(rid for rid, x in res.items() if x is False), "not_comparable": sorted(rid for rid, x in res.items() if x is None)}


def once(rid: str) -> int:
    """段 0: 今すぐ 1 組(3 ページ)。保存して、読めた単勝を出す。"""
    c = open_db()
    try:
        check_stop()
    except StopRequested as exc:
        print(f"停止ファイルがあるので始めない: {exc}")
        return 3
    day = now().date().isoformat()
    try:
        ok = take_pair(c, Fetcher(day), rid, "probe0", None, None, day)
    except Blocked as exc:
        return _blocked(c, exc)
    if not ok:
        print("取れなかった(events を見る)")
        return 1
    for kind, fa, n, body in c.execute("SELECT kind, fetched_at, requests, body FROM pages WHERE race_id=? AND slot='probe0'", (rid,)):
        html = zlib.decompress(body).decode("utf-8")
        od = odds_from_shutuba(html) if kind == "shutuba" else odds_from_page(html)
        print(kind, fa, f"要求 {n}", f"{len(html)} 文字", dict(sorted(od.items())))
    return 0


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("once").add_argument("race_id")
    sub.add_parser("run")
    sub.add_parser("report")
    a = ap.parse_args(argv)
    if a.cmd == "once":
        return once(a.race_id)
    if a.cmd == "run":
        return run(now().date().isoformat())
    print(json.dumps(report(), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
