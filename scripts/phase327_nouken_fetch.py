"""phase327 北海道の能力検査の成績表 PDF の取得(設計 `reports/phase327_nouken_design.md` 2 章)。

出典: ホッカイドウ競馬 公式サイト(www.hokkaidokeiba.net)の「能力検査成績」と、能力検査の初日の記事。私的利用・公開しない。
- 取るのは、能力検査成績のページ(2026 年度の回の一覧)→ 日ごとのページ → 全 R の成績表 PDF(-00)と、
  2024-03・2025-03 の月のニュース一覧 →「能力検査初日…結果」の記事 → 記事の PDF だけ。URL を推して取らない。
- 段 0: 成績のページの日の数が 15〜40 の外なら PDF を取らずに止める。
- 1 本ずつ 10 秒あけ、夜 20:00〜24:00 だけ、1 晩 300 本まで。保存済みの PDF は要求しない。
- 429・503 は打ち直さない(max_retries=0)。HTTP のエラー・Bot 対策・robots の不許可・ページの形の違いは
  `data/raw/nouken/FETCH_STOP` を置いて全体を止める(消すのは原因を見てユーザーに伝えてから)。
- 通信の不調は phase225 のとおり待って取り直すが、待ちの合計は 600 秒まで・24:00 を過ぎたらその夜は終える。

使い方:
  uv run python scripts/phase327_nouken_fetch.py fetch     # 夜 20〜24 時だけ動く
  uv run python scripts/phase327_nouken_fetch.py status
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import logging
import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin

import requests

from keiba_ai.fetcher import (
    PoliteFetcher,
    RateLimiter,
    RobotsChecker,
    is_net_failure,
)

ROOT = Path(__file__).resolve().parents[1]
JST = timezone(timedelta(hours=9))
UA = "keiba-ai-research/0.1 (personal, non-commercial)"
INTERVAL = 10.0
NIGHT_CAP = 300
NIGHT_START, NIGHT_END = 20, 24
NET_MAX_WAIT = 600.0
BASE = "https://www.hokkaidokeiba.net"
INDEX_URL = f"{BASE}/racedata/noken/index.php"
DAY_URL = f"{BASE}/racedata/noken/index.php?p_day={{day}}"
MONTH_URL = f"{BASE}/topics/index.php?p_ym={{ym}}"
FIRST_DAY_MONTHS = ("202403", "202503")  # 2024・2025 は初日の記事の PDF だけ(設計 1 章)
SEASON = "2026"
DAYS_RANGE = (15, 40)  # 段 0: 成績のページの日の数

log = logging.getLogger("phase327_nouken")


class StopFetch(Exception):
    """全体を止める(FETCH_STOP を置く)理由。"""


class EndNight(Exception):
    """その夜を終える(FETCH_STOP は置かない): 24:00・上限・通信の不調が長い。"""


class PageError(ValueError):
    """ページの形が思っていた物と違う。"""


@dataclass(frozen=True)
class Paths:
    root: Path

    @property
    def base(self) -> Path:
        return self.root / "data" / "raw" / "nouken"

    @property
    def stop(self) -> Path:
        return self.base / "FETCH_STOP"

    @property
    def log(self) -> Path:
        return self.base / "fetch_log.jsonl"

    @property
    def quarantine(self) -> Path:
        return self.base / "quarantine"

    @property
    def pdf_dir(self) -> Path:
        return self.base / "hokkaido"

    def pdf(self, day: str) -> Path:
        return self.pdf_dir / f"{day}-00.pdf"


# ---- ページの読み解き(11/22 に見た形: 成績のページ・日のページ・月の一覧・初日の記事) -------------------------
def _soup(body: bytes):
    from bs4 import BeautifulSoup
    return BeautifulSoup(body, "lxml")


def parse_index(body: bytes) -> list[str]:
    """能力検査成績のページ → その年度の日(YYYYMMDD)の並び。形・年度・日の数が違えば PageError。"""
    soup = _soup(body)
    if "能力検査成績" not in soup.get_text():
        raise PageError("能力検査成績のページでない")
    days = sorted({m.group(1) for a in soup.find_all("a", href=True)
                   if (m := re.search(r"[?&]p_day=(\d{8})\b", a["href"]))})
    if not days:
        raise PageError("日のつながりが無い")
    if any(not d.startswith(SEASON) for d in days):
        raise PageError(f"{SEASON} 年度でない日がある: {days[0]}〜{days[-1]}")
    if not DAYS_RANGE[0] <= len(days) <= DAYS_RANGE[1]:
        raise PageError(f"段 0: 日の数が {len(days)}({DAYS_RANGE[0]}〜{DAYS_RANGE[1]} の外)")
    return days


def parse_day_page(body: bytes, day: str) -> str:
    """日のページ → 全 R の成績表 PDF(-00)の URL。その日の物が 1 つでなければ PageError。"""
    soup = _soup(body)
    m, d = int(day[4:6]), int(day[6:])
    if f"{m}月{d}日の能力検査成績" not in soup.get_text():
        raise PageError(f"{day} の日のページでない")
    hits = sorted({urljoin(BASE + "/", a["href"]) for a in soup.find_all("a", href=True)
                   if re.search(rf"/user-data/noken/{day}-00\.pdf$", a["href"])})
    if len(hits) != 1:
        raise PageError(f"{day} の全 R の成績表が {len(hits)} 個")
    return hits[0]


def parse_month_page(body: bytes, ym: str) -> str:
    """月のニュース一覧 →「能力検査初日…結果」の記事の URL。ちょうど 1 つでなければ PageError。"""
    soup = _soup(body)
    hits = sorted({urljoin(BASE + "/topics/", a["href"]) for a in soup.find_all("a", href=True)
                   if re.search(r"main\.php\?p_tcd=\d+", a["href"])
                   and "能力検査初日" in a.get_text() and "結果" in a.get_text()})
    if len(hits) != 1:
        raise PageError(f"{ym} の能力検査初日の記事が {len(hits)} 個")
    return hits[0]


def parse_article(body: bytes, ym: str) -> tuple[str, str]:
    """初日の記事 → (成績表 PDF の URL, 日 YYYYMMDD)。その月の物がちょうど 1 つでなければ PageError。"""
    soup = _soup(body)
    hits = sorted({(re.sub(r"^http://www\.hokkaidokeiba\.net/", BASE + "/", urljoin(BASE + "/", a["href"])), m.group(1))
                   for a in soup.find_all("a", href=True)
                   if (m := re.search(r"/hkj/etc/nouken/r\d+/(\d{8})-00\.pdf$", a["href"])) and m.group(1).startswith(ym)})
    if len(hits) != 1:
        raise PageError(f"{ym} の記事の成績表が {len(hits)} 個")
    return hits[0]


def check_pdf(body: bytes, content_type: str | None) -> None:
    if not body.startswith(b"%PDF") or "pdf" not in (content_type or "").lower():
        raise PageError(f"PDF でない({content_type}、先頭 {body[:8]!r})")


# ---- 夜・上限・止め -------------------------------------------------------------------------------------------
def night_of(now: datetime, start_hour: int = NIGHT_START) -> str | None:
    return now.date().isoformat() if start_hour <= now.hour < NIGHT_END else None


def night_end(night: str) -> datetime:
    return datetime.fromisoformat(night).replace(tzinfo=JST) + timedelta(hours=NIGHT_END)


def requests_in_night(paths: Paths, night: str) -> int:
    if not paths.log.exists():
        return 0
    return sum(1 for line in paths.log.read_text(encoding="utf-8").splitlines()
               if line.strip() and json.loads(line).get("night") == night)


def place_stop(paths: Paths, reason: str, now: datetime) -> None:
    paths.base.mkdir(parents=True, exist_ok=True)
    paths.stop.write_text(json.dumps({"at": now.isoformat(timespec="seconds"), "reason": reason}, ensure_ascii=False),
                          encoding="utf-8")
    log.error("FETCH_STOP を置いた: %s", reason)


def write_log(paths: Paths, rec: dict) -> None:
    paths.base.mkdir(parents=True, exist_ok=True)
    with paths.log.open("a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def make_fetcher(paths: Paths, now_fn, night: str | None, sleep=time.sleep) -> PoliteFetcher:
    """名乗りを持つ 1 つの Session(robots.txt の問い合わせも名乗る)。打ち直しなし・通信の不調の待ちは 600 秒まで。"""
    session = requests.Session()
    session.headers["User-Agent"] = UA

    def net_stop() -> bool:
        return paths.stop.exists() or (night is not None and now_fn() >= night_end(night))

    return PoliteFetcher(user_agent=UA, rate_limiter=RateLimiter(min_interval=INTERVAL, sleep=sleep),
                         robots_checker=RobotsChecker(session, ttl=6 * 3600.0), timeout=30.0, max_retries=0, sleep=sleep,
                         session=session, net_max_wait=NET_MAX_WAIT, net_stop=net_stop)


class Night:
    """1 晩の要求を数え、止め・24:00・上限を毎回見る。"""

    def __init__(self, fetcher: PoliteFetcher, paths: Paths, night: str, now_fn, cap: int):
        self.fetcher, self.paths, self.night, self.now_fn, self.cap = fetcher, paths, night, now_fn, cap
        self.done = requests_in_night(paths, night)

    def get(self, url: str, kind: str, parse=None) -> tuple[requests.Response, object]:
        """1 本取り、parse(body) で形を確かめる。止める理由は StopFetch、その夜を終える理由は EndNight。"""
        if self.paths.stop.exists():
            raise EndNight("FETCH_STOP")
        if self.now_fn() >= night_end(self.night):
            raise EndNight("24:00")
        if self.done >= self.cap:
            raise EndNight(f"上限 {self.cap}")
        rec = {"at": self.now_fn().isoformat(timespec="seconds"), "night": self.night, "kind": kind, "url": url}
        self.done += 1
        try:
            resp = self.fetcher.get(url)
        except requests.RequestException as exc:
            if is_net_failure(exc):
                write_log(self.paths, {**rec, "result": "net", "error": type(exc).__name__})
                raise EndNight(f"通信の不調が続いた({type(exc).__name__})") from exc
            status = getattr(getattr(exc, "response", None), "status_code", None)
            write_log(self.paths, {**rec, "result": "error", "status": status, "error": type(exc).__name__})
            raise StopFetch(f"{kind} {url}: HTTP {status} {type(exc).__name__}") from exc
        except Exception as exc:  # Bot 対策(403)・robots の不許可など
            write_log(self.paths, {**rec, "result": "error", "error": type(exc).__name__})
            raise StopFetch(f"{kind} {url}: {type(exc).__name__}: {exc}") from exc
        body = resp.content
        sha = hashlib.sha256(body).hexdigest()
        try:
            out = parse(body) if parse else None
        except PageError as exc:
            self.paths.quarantine.mkdir(parents=True, exist_ok=True)
            (self.paths.quarantine / f"{kind}_{sha[:12]}.bin.gz").write_bytes(gzip.compress(body))
            write_log(self.paths, {**rec, "result": "quarantine", "status": resp.status_code, "bytes": len(body),
                                   "sha256": sha, "error": str(exc)})
            raise StopFetch(f"{kind} {url}: ページの形が違う({exc})") from exc
        write_log(self.paths, {**rec, "result": "ok", "status": resp.status_code, "bytes": len(body), "sha256": sha})
        return resp, out

    def save_pdf(self, url: str, day: str) -> None:
        resp, _ = self.get(url, "pdf")
        try:
            check_pdf(resp.content, resp.headers.get("content-type"))
        except PageError as exc:
            raise StopFetch(f"pdf {url}: {exc}") from exc
        out = self.paths.pdf(day)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".part")
        tmp.write_bytes(resp.content)
        tmp.replace(out)
        write_log(self.paths, {"at": self.now_fn().isoformat(timespec="seconds"), "night": None, "kind": "saved",
                               "url": url, "day": day, "bytes": len(resp.content),
                               "sha256": hashlib.sha256(resp.content).hexdigest()})


def run_night(fetcher: PoliteFetcher, paths: Paths, night: str, now_fn, cap: int = NIGHT_CAP) -> dict:
    """成績のページ → 日ごとの PDF → 2024・2025 の初日の PDF の順に、保存済みでない物だけ取る。"""
    saved, ended = 0, "all"
    nt = Night(fetcher, paths, night, now_fn, cap)
    try:
        if paths.stop.exists():
            raise EndNight("FETCH_STOP")
        _, days = nt.get(INDEX_URL, "index", parse_index)
        for day in days:
            if paths.pdf(day).exists():
                continue
            _, url = nt.get(DAY_URL.format(day=day), "day", lambda b, d=day: parse_day_page(b, d))
            nt.save_pdf(url, day)
            saved += 1
        for ym in FIRST_DAY_MONTHS:
            if any(paths.pdf_dir.glob(f"{ym}??-00.pdf")):
                continue
            _, art = nt.get(MONTH_URL.format(ym=ym), "month", lambda b, y=ym: parse_month_page(b, y))
            _, (url, day) = nt.get(art, "article", lambda b, y=ym: parse_article(b, y))
            nt.save_pdf(url, day)
            saved += 1
    except StopFetch as exc:
        place_stop(paths, str(exc), now_fn())
        ended = "FETCH_STOP"
    except EndNight as exc:
        ended = str(exc)
    left = expected_left(paths)
    return {"night": night, "saved": saved, "requests_tonight": nt.done, "ended": ended, "left": left}


def expected_left(paths: Paths) -> dict:
    have = sorted(p.name for p in paths.pdf_dir.glob("*-00.pdf")) if paths.pdf_dir.exists() else []
    return {"pdfs": len(have), "first_days": {ym: any(n.startswith(ym) for n in have) for ym in FIRST_DAY_MONTHS}}


# ---- 入口 -----------------------------------------------------------------------------------------------------
def take_lock(paths: Paths):
    """同時に 2 つ動かない。鍵はプロセスが終われば外れる。取れなければ None。"""
    paths.base.mkdir(parents=True, exist_ok=True)
    fh = open(paths.base / "fetch.lock", "a+b")
    try:
        if sys.platform == "win32":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    return fh


def _now() -> datetime:
    return datetime.now(JST)


def _setup_log(paths: Paths) -> None:
    paths.base.mkdir(parents=True, exist_ok=True)
    h = logging.FileHandler(paths.base / "fetch.log", encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.addHandler(h)
    root.setLevel(logging.INFO)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--cap", type=int, default=NIGHT_CAP)
    f.add_argument("--start-hour", type=int, default=NIGHT_START,
                   help="その日に始めてよい時(12〜20。11/22 ユーザー「動かせるなら今でもいい」の 1 回だけ早める。終わりは 24:00 のまま)")
    sub.add_parser("status")
    a = ap.parse_args(argv)
    paths = Paths(ROOT)
    _setup_log(paths)
    if a.cmd == "status":
        out = {**expected_left(paths), "FETCH_STOP": paths.stop.read_text(encoding="utf-8") if paths.stop.exists() else None}
        (paths.base / "status.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        return 0
    if paths.stop.exists():
        log.error("FETCH_STOP がある。取らない")
        return 2
    lock = take_lock(paths)
    if lock is None:
        log.error("ほかの取得が動いている(fetch.lock)。取らない")
        return 2
    if not 12 <= a.start_hour <= NIGHT_START:
        log.error("--start-hour は 12〜20")
        return 2
    night = night_of(_now(), a.start_hour)
    if night is None:
        log.error("取得の時間(%d:00〜24:00)の外。取らない", a.start_hour)
        return 2
    summary = run_night(make_fetcher(paths, _now, night), paths, night, _now, cap=a.cap)
    log.info("夜の終わり: %s", summary)
    (paths.base / "last_night.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0 if summary["ended"] != "FETCH_STOP" else 3


if __name__ == "__main__":
    import no_window  # タスク(pythonw)から黒い窓を出さない

    no_window.install()
    sys.exit(main())
