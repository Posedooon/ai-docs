"""phase269 ばんえいの第2障害の姿勢の試し: 地方競馬ライブの過去映像(2000kbps)を取る。

設計 reports/phase269_banei_slope_pose_design.md 3 章。私的利用(2026-11-11 ユーザーの決定)、公開しない。

  python scripts/banei_video/fetch.py fetch --date 2025-10-19 --races 1,11 --max-videos 2
  python scripts/banei_video/fetch.py counts

- URL は再生ページの `var urls = {...}` の hls5 から取り、組み立てて推測しない。
- 配信のホストが *.keiba-racing.jp でなければ、そのホストへは要求を出さない。
- robots.txt は 200 なら解釈、404 なら許可、それ以外(読めない)なら取らない。
- どの要求の間も 3 秒以上(2 つのホストを 1 つの組として数える)。
- 403・429 は 1 回、5xx・通信の失敗は合わせて 3 回で止めの印 data/banei_video/STOP(消すのはユーザー)。
- 13:00〜21:00 は毎日動かさない(帯広の発売中を広めに取る。配信のホストは他の地方競馬場と共有の見込み)。
- 転送(3xx)は追わない(転送先のホストを確かめずに要求を出さない)。
- 2026-01〜06(phase207 の取り置き)と 2026-11-04 以降(ばんえいの前向きの記録)の日は取らない(reviewer 1)。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from keiba_ai.fetcher import RateLimiter, RobotsChecker  # noqa: E402

PLAYER = "https://keiba-lv-st.jp/movie/player?date={ymd}&race={race}&track=obihiro"
PLAYER_HOST = "keiba-lv-st.jp"
VIDEO_HOST_SUFFIX = ".keiba-racing.jp"
VIDEO_DIR = Path(r"D:\keiba_banei\video")
DATA = ROOT / "data" / "banei_video"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) personal-research/1.0"
GROUP = "banei_video"
INTERVAL = 3.0
MAX_SERVER_ERRORS = 3
QUIET_HOURS = (13, 21)
MAX_SEGMENTS = 60  # 1 本 4〜4.5 分 = 8 秒の区間 約 34 個。これを大きく越える物は取らない

BLOCKED = (("2026-01-01", "2026-06-30"), ("2026-11-04", "9999-12-31"))  # 両端を含む

EXIT_OK, EXIT_STOP, EXIT_HOURS, EXIT_NO_DRIVE, EXIT_ROBOTS, EXIT_DATE = 0, 20, 11, 12, 13, 14


def date_blocked(date: str) -> bool:
    return any(lo <= date <= hi for lo, hi in BLOCKED)


class Stop(Exception):
    """止めの印を立てて終わる。"""


class Fetcher:
    def __init__(self, session: requests.Session, data: Path, limiter: RateLimiter | None = None):
        self.s = session
        self.data = data
        self.limiter = limiter or RateLimiter(INTERVAL)
        self.server_errors = 0
        self.robots_ok: set[str] = set()

    def _stop(self, why: str) -> None:
        self.data.mkdir(parents=True, exist_ok=True)
        (self.data / "STOP").write_text(f"{datetime.now():%Y-%m-%d %H:%M:%S} {why}\n", encoding="utf-8")
        raise Stop(why)

    def get(self, url: str) -> requests.Response:
        self.limiter.wait(GROUP)
        try:
            r = self.s.get(url, timeout=30, allow_redirects=False)
        except requests.RequestException as e:
            self.server_errors += 1
            if self.server_errors >= MAX_SERVER_ERRORS:
                self._stop(f"通信の失敗 {self.server_errors} 回: {type(e).__name__}")
            raise
        if r.status_code in (403, 429):
            self._stop(f"{r.status_code} {urlsplit(url).netloc}")
        if r.status_code >= 500:
            self.server_errors += 1
            if self.server_errors >= MAX_SERVER_ERRORS:
                self._stop(f"5xx {self.server_errors} 回 {urlsplit(url).netloc}")
        return r

    def check_robots(self, url: str) -> None:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin in self.robots_ok:
            return
        r = self.get(f"{origin}/robots.txt")
        if r.status_code == 404:
            self.robots_ok.add(origin)
            return
        if r.status_code != 200:
            raise RobotsBlocked(f"{parts.netloc} の robots.txt が読めない({r.status_code})")
        for path in RobotsChecker._parse(r.text):
            if (parts.path or "/").startswith(path):
                raise RobotsBlocked(f"{parts.netloc} の robots.txt が {path} を不許可")
        self.robots_ok.add(origin)


class RobotsBlocked(Exception):
    pass


def parse_urls(html: str) -> dict:
    m = re.search(r"var\s+urls\s*=\s*(\{.*?\})\s*;", html, re.S)
    if not m:
        return {}
    try:
        return json.loads(m.group(1))
    except json.JSONDecodeError:
        return {}


def video_url_ok(url: str) -> bool:
    p = urlsplit(url or "")
    return p.scheme == "https" and p.netloc.lower().endswith(VIDEO_HOST_SUFFIX)


def segments(m3u8: str, base: str) -> list[str]:
    return [urljoin(base, ln.strip()) for ln in m3u8.splitlines() if ln.strip() and not ln.startswith("#")]


def _done(data: Path) -> set[tuple[str, int]]:
    f = data / "manifest.jsonl"
    if not f.exists():
        return set()
    out = set()
    for ln in f.read_text(encoding="utf-8").splitlines():
        row = json.loads(ln)
        if row.get("status") == "ok":
            out.add((row["date"], row["race"]))
    return out


def _record(data: Path, row: dict) -> None:
    data.mkdir(parents=True, exist_ok=True)
    with (data / "manifest.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def fetch_one(fx: Fetcher, date: str, race: int, out_dir: Path) -> dict:
    ymd = date.replace("-", "")
    row = {"date": date, "race": race, "at": f"{datetime.now():%Y-%m-%d %H:%M:%S}"}
    page = PLAYER.format(ymd=ymd, race=race)
    fx.check_robots(page)
    r = fx.get(page)
    if r.status_code != 200:
        return {**row, "status": f"page_{r.status_code}"}
    urls = parse_urls(r.text)
    if str(urls.get("status")) != "1" or not urls.get("hls5"):
        return {**row, "status": "unavailable"}
    hls = urls["hls5"]
    if not video_url_ok(hls):
        return {**row, "status": "bad_host", "host": urlsplit(hls).netloc}
    fx.check_robots(hls)
    r = fx.get(hls)
    if r.status_code != 200:
        return {**row, "status": f"m3u8_{r.status_code}"}
    segs = segments(r.text, hls)
    if not 0 < len(segs) <= MAX_SEGMENTS or not all(video_url_ok(u) for u in segs):
        return {**row, "status": "bad_playlist", "segments": len(segs)}
    out_dir.mkdir(parents=True, exist_ok=True)
    dst = out_dir / f"{ymd}_obihiro_{race:02d}_2000k.ts"
    tmp = dst.with_suffix(".part")
    h = hashlib.sha256()
    n = 0
    try:
        with tmp.open("wb") as f:
            for u in segs:
                rs = fx.get(u)
                if rs.status_code != 200:
                    f.close()
                    tmp.unlink(missing_ok=True)
                    return {**row, "status": f"seg_{rs.status_code}", "segments": len(segs)}
                f.write(rs.content)
                h.update(rs.content)
                n += len(rs.content)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    tmp.replace(dst)
    return {**row, "status": "ok", "host": urlsplit(hls).netloc, "segments": len(segs), "bytes": n,
            "sha256": h.hexdigest(), "file": dst.name}


def cmd_fetch(args, session: requests.Session | None = None, data: Path = DATA, video_dir: Path = VIDEO_DIR,
              now: datetime | None = None, limiter: RateLimiter | None = None) -> int:
    now = now or datetime.now()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.date) or date_blocked(args.date):
        print(json.dumps({"error": f"{args.date} は取らない日(取り置き・前向きの記録の期間)"}, ensure_ascii=False))
        return EXIT_DATE
    if (data / "STOP").exists():
        print(json.dumps({"note": "止めの印があるので何もしない"}, ensure_ascii=False))
        return EXIT_STOP
    if QUIET_HOURS[0] <= now.hour < QUIET_HOURS[1]:
        print(json.dumps({"note": "13:00〜21:00 は動かさない"}, ensure_ascii=False))
        return EXIT_HOURS
    if not video_dir.parent.exists():
        print(json.dumps({"error": f"{video_dir.parent} が無い(D が外れている?)"}, ensure_ascii=False))
        return EXIT_NO_DRIVE
    s = session or requests.Session()
    s.headers["User-Agent"] = UA
    fx = Fetcher(s, data, limiter)
    done = _done(data)
    races = [int(x) for x in str(args.races).split(",") if x.strip()]
    todo = [r for r in races if (args.date, r) not in done][: args.max_videos]
    rows = []
    try:
        for race in todo:
            try:
                row = fetch_one(fx, args.date, race, video_dir)
            except requests.RequestException as e:  # 3 回に届く前の通信の失敗はその 1 本だけ諦める
                row = {"date": args.date, "race": race, "status": "net_error", "why": type(e).__name__}
            _record(data, row)
            rows.append(row)
    except RobotsBlocked as e:
        print(json.dumps({"error": str(e)}, ensure_ascii=False))
        return EXIT_ROBOTS
    except Stop as e:
        print(json.dumps({"error": f"止めの印: {e}", "done": rows}, ensure_ascii=False))
        return EXIT_STOP
    print(json.dumps({"done": rows}, ensure_ascii=False))
    return EXIT_OK


def cmd_counts(_args, data: Path = DATA) -> int:
    f = data / "manifest.jsonl"
    rows = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []
    by = {}
    for r in rows:
        by[r["status"]] = by.get(r["status"], 0) + 1
    print(json.dumps({"rows": len(rows), "by_status": by, "stop": (data / "STOP").exists()}, ensure_ascii=False))
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--date", required=True)
    f.add_argument("--races", required=True)
    f.add_argument("--max-videos", type=int, required=True)
    sub.add_parser("counts")
    a = ap.parse_args(argv)
    return cmd_fetch(a) if a.cmd == "fetch" else cmd_counts(a)


if __name__ == "__main__":
    sys.exit(main())
