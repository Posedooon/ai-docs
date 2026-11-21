"""phase325 気象庁の 10 分ごとの風の取得と読み解き(設計 `reports/phase325_wind_design.md` 2 章・7 章)。

出典: 気象庁ホームページ(過去の気象データ検索)。公共データ利用規約 第 1.0 版。私的利用。

- 取るのは窓 W(中央 2014-06-07〜2019-12-28)の場 × 開催日だけ(台帳 6 章の W の用途の行、commit 53530231)。
  窓 A は台帳に A の用途の行が出来るまで断る。
- 1 本ずつ 10 秒あけ、夜 20:00〜24:00 だけ、1 晩 1,000 ページまで。保存済みの日は要求しない。
- 429・503 は打ち直さない(max_retries=0)。HTTP のエラー・Bot 対策・robots の不許可・ページの形の違いは、
  `data/wind/FETCH_STOP` を置いて全体を止める(消すのは原因を見てユーザーに伝えてから)。
- 通信の不調は phase225 のとおり待って取り直すが、待ちの合計は 600 秒まで・24:00 を過ぎたらその夜は終える。

使い方(出力はファイルに utf-8 で書く。`python -I` では画面の文字が化けるため):
  uv run python scripts/phase325_jma_fetch.py fetch           # 夜 20〜24 時だけ動く(--start-hour 17 で 17 時から)
  uv run python scripts/phase325_jma_fetch.py probe --venue 05 --date 2014-06-07   # 見本 1 ページ(data/wind/probe/)
  uv run python scripts/phase325_jma_fetch.py status
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import logging
import re
import sqlite3
import sys
import time
from dataclasses import dataclass
from datetime import date as Date
from datetime import datetime, timedelta, timezone
from pathlib import Path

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
NIGHT_CAP = 1000
NIGHT_START, NIGHT_END = 20, 24  # 時(24 = その日の終わり)
NET_MAX_WAIT = 600.0
WIN_W = ("2014-06-07", "2019-12-28")
EXPECTED_W_DAYS = 1606  # 許可の前の読みの数(設計 10 章)。違えば取らない
BASE = "https://www.data.jma.go.jp/stats/etrn/view/10min_{kind}1.php"

# 段 0 の表(reports/phase325_logs/stage0_stations.md)。場コード → (場, 型 a/s, prec_no, block_no)
STATIONS = {
    "01": ("札幌", "s", "14", "47412"),
    "02": ("函館", "a", "23", "1462"),
    "03": ("福島", "s", "36", "47595"),
    "04": ("新潟", "a", "54", "1469"),
    "05": ("東京", "a", "44", "1133"),
    "06": ("中山", "a", "45", "1236"),
    "07": ("中京", "a", "51", "1638"),
    "08": ("京都", "a", "61", "0598"),
    "09": ("阪神", "a", "62", "0602"),
    "10": ("小倉", "a", "82", "0780"),
}
# 観測所の名前(段 0 の表 = 地域気象観測所一覧)。ページの見出し「府中（東京都)　2014年6月7日（１０分ごとの値）」と照らす
STATION_NAMES = {"01": "札幌", "02": "高松", "03": "福島", "04": "松浜", "05": "府中", "06": "船橋", "07": "大府",
                 "08": "京田辺", "09": "豊中", "10": "八幡"}

log = logging.getLogger("phase325_jma")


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
    def wind(self) -> Path:
        return self.root / "data" / "wind"

    @property
    def stop(self) -> Path:
        return self.wind / "FETCH_STOP"

    @property
    def log(self) -> Path:
        return self.wind / "fetch_log.jsonl"

    @property
    def quarantine(self) -> Path:
        return self.wind / "quarantine"

    @property
    def probe(self) -> Path:
        return self.wind / "probe"

    def raw(self, block: str, day: str) -> Path:
        return self.root / "data" / "raw" / "jma_10min" / block / f"{day}.html.gz"


def page_url(venue: str, day: str) -> str:
    _, kind, prec, block = STATIONS[venue]
    d = Date.fromisoformat(day)
    return f"{BASE.format(kind=kind)}?prec_no={prec}&block_no={block}&year={d.year}&month={d.month}&day={d.day}&view="


def venue_days(db: Path, window: str) -> list[tuple[str, str]]:
    """窓の中の中央の場 × 開催日(日付の順)。W だけ。数が許可の前の読みと違えば止まる。"""
    if window != "W":
        raise SystemExit("窓 A は、台帳 6 章に A の用途の行が出来るまで取らない(設計 10 章)")
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "SELECT DISTINCT track_code, date FROM races WHERE date BETWEEN ? AND ? AND track_code BETWEEN '01' AND '10' "
            "ORDER BY date, track_code", WIN_W).fetchall()
    finally:
        conn.close()
    if len(rows) != EXPECTED_W_DAYS:
        raise SystemExit(f"W の場 × 開催日が {len(rows)}(許可の前の読みは {EXPECTED_W_DAYS})。取らない")
    return [(t, d) for t, d in rows]


# ---- 夜・上限・止め ---------------------------------------------------------------------------------------------
def night_of(now: datetime, start_hour: int = NIGHT_START) -> str | None:
    """その時刻が取得の夜(start_hour:00〜24:00、既定 20 時)なら夜の日付、外なら None。"""
    return now.date().isoformat() if start_hour <= now.hour < NIGHT_END else None


def night_end(night: str) -> datetime:
    return datetime.fromisoformat(night).replace(tzinfo=JST) + timedelta(hours=NIGHT_END)


def requests_in_night(paths: Paths, night: str) -> int:
    if not paths.log.exists():
        return 0
    n = 0
    for line in paths.log.read_text(encoding="utf-8").splitlines():
        if line.strip() and json.loads(line).get("night") == night:
            n += 1
    return n


def place_stop(paths: Paths, reason: str, now: datetime) -> None:
    paths.wind.mkdir(parents=True, exist_ok=True)
    paths.stop.write_text(json.dumps({"at": now.isoformat(timespec="seconds"), "reason": reason}, ensure_ascii=False),
                          encoding="utf-8")
    log.error("FETCH_STOP を置いた: %s", reason)


def write_log(paths: Paths, rec: dict) -> None:
    paths.wind.mkdir(parents=True, exist_ok=True)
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


def fetch_one(fetcher: PoliteFetcher, paths: Paths, venue: str, day: str, night: str | None, now_fn) -> str:
    """1 ページ取り、形を確かめてから保存する。止める理由は StopFetch、その夜を終える理由は EndNight で返す。"""
    name, kind, _, block = STATIONS[venue]
    url = page_url(venue, day)
    rec = {"at": now_fn().isoformat(timespec="seconds"), "night": night, "venue": venue, "block": block, "date": day}
    try:
        resp = fetcher.get(url)
    except requests.RequestException as exc:
        if is_net_failure(exc):  # 待ちの合計の上限・24:00・FETCH_STOP で諦めた通信の不調
            write_log(paths, {**rec, "result": "net", "error": type(exc).__name__})
            raise EndNight(f"通信の不調が続いた({type(exc).__name__})") from exc
        status = getattr(getattr(exc, "response", None), "status_code", None)
        write_log(paths, {**rec, "result": "error", "status": status, "error": type(exc).__name__})
        raise StopFetch(f"{name} {day}: HTTP {status} {type(exc).__name__}") from exc
    except Exception as exc:  # Bot 対策(403)・robots の不許可・1 日の上限など
        write_log(paths, {**rec, "result": "error", "error": type(exc).__name__})
        raise StopFetch(f"{name} {day}: {type(exc).__name__}: {exc}") from exc
    body = resp.content
    sha = hashlib.sha256(body).hexdigest()
    try:
        rows = parse_page(body, kind, STATION_NAMES[venue], day)
    except PageError as exc:
        paths.quarantine.mkdir(parents=True, exist_ok=True)
        (paths.quarantine / f"{block}_{day}.html.gz").write_bytes(gzip.compress(body))
        write_log(paths, {**rec, "result": "quarantine", "status": resp.status_code, "bytes": len(body), "sha256": sha,
                          "error": str(exc)})
        raise StopFetch(f"{name} {day}: ページの形が違う({exc})") from exc
    out = paths.raw(block, day)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(gzip.compress(body))
    write_log(paths, {**rec, "result": "saved", "status": resp.status_code, "bytes": len(body), "sha256": sha,
                      "rows": len(rows)})
    return "saved"


def run_night(targets: list[tuple[str, str]], fetcher: PoliteFetcher, paths: Paths, night: str, now_fn,
              cap: int = NIGHT_CAP) -> dict:
    """保存済みでない日を順に取る。FETCH_STOP・24:00・1 晩の上限で終える。"""
    done = requests_in_night(paths, night)
    saved, ended = 0, "all"
    for venue, day in targets:
        if paths.raw(STATIONS[venue][3], day).exists():
            continue
        if paths.stop.exists():
            ended = "FETCH_STOP"
            break
        if now_fn() >= night_end(night):
            ended = "24:00"
            break
        if done >= cap:
            ended = f"上限 {cap}"
            break
        try:
            fetch_one(fetcher, paths, venue, day, night, now_fn)
        except StopFetch as exc:
            place_stop(paths, str(exc), now_fn())
            ended = "FETCH_STOP"
            break
        except EndNight as exc:
            ended = str(exc)
            break
        finally:
            done += 1
        saved += 1
    left = sum(1 for v, d in targets if not paths.raw(STATIONS[v][3], d).exists())
    return {"night": night, "saved": saved, "requests_tonight": done, "ended": ended, "left": left}


# ---- 読み解き(11/21 の見本 3 ページ: 府中 2014-06-07・船橋 2019-12-28 の a 型、札幌 2014-06-07 の s 型) ------------
# 表は table#tablefix1。a 型は見出し 3 行(時分・降水量・気温・相対湿度・風向・風速[4]・日照時間 / 平均[2]・最大瞬間[2] /
# 風速・風向・風速・風向)、s 型は見出し 2 行(時分・気圧[2]・降水量・気温・相対湿度・風向・風速(m/s)[4]・日照時間 /
# 現地・海面・平均・風向・最大瞬間・風向)。風の 4 列は どちらも 平均風速・風向・最大瞬間風速・風向 の順。
DIRS = {n: i * 22.5 for i, n in enumerate(
    ["北", "北北東", "北東", "東北東", "東", "東南東", "南東", "南南東", "南", "南南西", "南西", "西南西", "西", "西北西", "北西", "北北西"])}
CALM = "静穏"
LABELS = [f"{m // 60:02d}:{m % 60:02d}" for m in range(10, 24 * 60 + 1, 10)]  # 00:10〜24:00 の 144 行(区間の終わりの札)
_NUM = re.compile(r"^(\d+(?:\.\d+)?)\s*\)?$")  # 「)」= 準正常値は使う
_DIR = re.compile(r"^(\S+?)\s*\)?$")


def read_speed(tok: str) -> float | None:
    """風速の札。数(「)」つき可)だけを値にし、ほか(]・×・///・空白・#・--)は「確認できない」= None。0 と読まない。"""
    m = _NUM.match(tok.strip())
    return float(m.group(1)) if m else None


def read_wind(speed_tok: str, dir_tok: str) -> tuple[float | None, float | None, bool]:
    """(風速, 風の来る向きの度, 静穏か)。静穏は 0 m/s・向き無し。向きが読めなければ風速も使わない(向かい風の成分が作れない)。"""
    d = dir_tok.strip()
    if d.rstrip(")").strip() == CALM:
        return 0.0, None, True
    m = _DIR.match(d)
    deg = DIRS.get(m.group(1)) if m else None
    speed = read_speed(speed_tok)
    if deg is None or speed is None:
        return None, None, False
    return speed, deg, False


def _header_cols(table) -> tuple[int, str]:
    """風の 4 列の始まりの列と型を見出しの名前で決める。思っていた形でなければ PageError。"""
    heads = [[c.get_text(strip=True) for c in tr.find_all("th")] for tr in table.find_all("tr") if tr.find("th")]
    if not heads or heads[0][:1] != ["時分"]:
        raise PageError(f"見出しの始まりが時分でない: {heads[:1]}")
    col = 0
    for tr in table.find_all("tr")[:1]:
        for c in tr.find_all("th"):
            if c.get_text(strip=True).startswith("風向・風速"):
                if c.get("colspan") != "4":
                    raise PageError("風向・風速が 4 列でない")
                break
            col += int(c.get("colspan") or 1)
        else:
            raise PageError("見出しに風向・風速が無い")
    if len(heads) == 3 and heads[1] == ["平均", "最大瞬間"] and heads[2] == ["風速(m/s)", "風向", "風速(m/s)", "風向"]:
        return col, "a"
    if len(heads) == 2 and heads[1][-4:] == ["平均", "風向", "最大瞬間", "風向"]:
        return col, "s"
    raise PageError(f"風の見出しが思っていた形でない: {heads[1:]}")


def check_identity(soup, name: str, day: str) -> None:
    """見出しが頼んだ観測所・日付のページか(prec・block の取り違えで、もっともらしい別のページを保存しないため)。"""
    h3 = soup.find("h3")
    text = h3.get_text(strip=True) if h3 else ""
    d = Date.fromisoformat(day)
    if not text.startswith(f"{name}（") or f"{d.year}年{d.month}月{d.day}日" not in text or "１０分ごとの値" not in text:
        raise PageError(f"見出しが {name} {day} の 10 分値でない: {text[:40]}")


def parse_page(body: bytes, kind: str, name: str | None = None, day: str | None = None) -> list[dict]:
    """1 日のページ → 144 行。観測所・日付(渡したとき)・型・見出し・時刻の札の並びが違えば PageError(保存しない)。"""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(body, "lxml")
    if name is not None and day is not None:
        check_identity(soup, name, day)
    table = soup.find("table", id="tablefix1")
    if table is None:
        raise PageError("表 tablefix1 が無い")
    col, got = _header_cols(table)
    if got != kind:
        raise PageError(f"型が {got}(思っていたのは {kind})")
    rows = []
    for tr in table.find_all("tr"):
        tds = tr.find_all("td")
        if not tds:
            continue
        cells = [td.get_text(strip=True) for td in tds]
        if len(cells) < col + 4:
            raise PageError(f"列が足りない行: {cells[:3]}")
        speed, deg, calm = read_wind(cells[col], cells[col + 1])
        gust, gdeg, gcalm = read_wind(cells[col + 2], cells[col + 3])
        rows.append({"label": cells[0], "speed": speed, "dir_deg": deg, "calm": calm, "gust": gust, "gust_dir_deg": gdeg,
                     "tok": cells[col:col + 4]})
    if [r["label"] for r in rows] != LABELS:
        raise PageError(f"時刻の札が 00:10〜24:00 の 144 行でない({len(rows)} 行)")
    return rows


def label_after(post_time: str) -> str:
    """発走時刻 t(HH:MM か HHMM)の後の最初の札。札は区間の終わりなので、15:40 発走は 15:50 の行(15:40 の行は 15:30〜15:40)。"""
    t = post_time.replace(":", "")
    if not re.fullmatch(r"\d{4}", t):
        raise ValueError(f"発走時刻が読めない: {post_time}")
    m = int(t[:2]) * 60 + int(t[2:])
    end = min((m // 10 + 1) * 10, 24 * 60)
    return f"{end // 60:02d}:{end % 60:02d}"


def build_table(paths: Paths, targets: list[tuple[str, str]]) -> dict:
    """保存済みの生のページ → data/wind/wind_10min.csv.gz と、確認できない札の数え(data/wind/parse_counts.json)。"""
    import csv
    import io
    from collections import Counter
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["venue", "block", "date", "label", "speed", "dir_deg", "calm", "gust", "gust_dir_deg"])
    bad: Counter = Counter()
    n_days = 0
    for venue, day in targets:
        _, kind, _, block = STATIONS[venue]
        p = paths.raw(block, day)
        if not p.exists():
            continue
        n_days += 1
        for r in parse_page(gzip.decompress(p.read_bytes()), kind, STATION_NAMES[venue], day):
            if r["speed"] is None and not r["calm"]:
                bad[f"{venue}:{r['tok'][0]}|{r['tok'][1]}"] += 1
            w.writerow([venue, block, day, r["label"], r["speed"], r["dir_deg"], int(r["calm"]), r["gust"], r["gust_dir_deg"]])
    out = paths.wind / "wind_10min.csv.gz"
    data = buf.getvalue().encode("utf-8")
    out.write_bytes(gzip.compress(data, mtime=0))
    summary = {"days": n_days, "sha256_csv": hashlib.sha256(data).hexdigest(), "unreadable": dict(bad.most_common())}
    (paths.wind / "parse_counts.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return summary


# ---- 入口 -----------------------------------------------------------------------------------------------------
def take_lock(paths: Paths):
    """同時に 2 つ動かない(タスクと手の起動が重なると 10 秒の間隔が半分になる)。鍵はプロセスが終われば外れる。取れなければ None。"""
    paths.wind.mkdir(parents=True, exist_ok=True)
    fh = open(paths.wind / "fetch.lock", "a+b")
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
    paths.wind.mkdir(parents=True, exist_ok=True)
    h = logging.FileHandler(paths.wind / "fetch.log", encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.addHandler(h)
    root.setLevel(logging.INFO)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--window", default="W")
    f.add_argument("--cap", type=int, default=NIGHT_CAP)
    f.add_argument("--start-hour", type=int, default=NIGHT_START,
                   help="その日に始めてよい時(12〜20。11/21 ユーザー「今から取り始めていい」の晩だけ早める。終わりは 24:00 のまま)")
    p = sub.add_parser("probe")
    p.add_argument("--venue", required=True, choices=sorted(STATIONS))
    p.add_argument("--date", required=True)
    sub.add_parser("status")
    sub.add_parser("build")
    a = ap.parse_args(argv)
    paths = Paths(ROOT)
    _setup_log(paths)
    if a.cmd == "build":
        log.info("読み解き: %s", {k: v for k, v in build_table(paths, venue_days(ROOT / "keiba_jv_old.db", "W")).items()
                                   if k != "unreadable"})
        return 0
    if a.cmd == "status":
        targets = venue_days(ROOT / "keiba_jv_old.db", "W")
        left = sum(1 for v, d in targets if not paths.raw(STATIONS[v][3], d).exists())
        out = {"W": len(targets), "left": left, "FETCH_STOP": paths.stop.read_text(encoding="utf-8") if paths.stop.exists() else None}
        (paths.wind / "status.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        return 0
    if paths.stop.exists():
        log.error("FETCH_STOP がある。取らない")
        return 2
    lock = take_lock(paths)
    if lock is None:
        log.error("ほかの取得が動いている(fetch.lock)。取らない")
        return 2
    if a.cmd == "probe":
        fetcher = make_fetcher(paths, _now, None)
        resp = fetcher.get(page_url(a.venue, a.date))
        paths.probe.mkdir(parents=True, exist_ok=True)
        (paths.probe / f"{STATIONS[a.venue][3]}_{a.date}.html").write_bytes(resp.content)
        write_log(paths, {"at": _now().isoformat(timespec="seconds"), "night": None, "venue": a.venue,
                          "block": STATIONS[a.venue][3], "date": a.date, "result": "probe", "status": resp.status_code,
                          "bytes": len(resp.content), "sha256": hashlib.sha256(resp.content).hexdigest()})
        return 0
    if not 12 <= a.start_hour <= NIGHT_START:
        log.error("--start-hour は 12〜20(パドックの夜の処理・朝の取得と重ねない)")
        return 2
    night = night_of(_now(), a.start_hour)
    if night is None:
        log.error("取得の時間(%d:00〜24:00)の外。取らない", a.start_hour)
        return 2
    targets = venue_days(ROOT / "keiba_jv_old.db", a.window)
    summary = run_night(targets, make_fetcher(paths, _now, night), paths, night, _now, cap=a.cap)
    log.info("夜の終わり: %s", summary)
    (paths.wind / "last_night.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0 if summary["ended"] != "FETCH_STOP" else 3


if __name__ == "__main__":
    import no_window  # タスク(pythonw)から黒い窓を出さない

    no_window.install()
    sys.exit(main())
