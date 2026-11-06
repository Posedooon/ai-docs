"""JRA 公式のレース結果から、ブリンカー着用の印を取る(reports/phase35_blinker_design.md v2、5章を優先)。

- https://www.jra.go.jp/JRADB/accessS.html への POST(cname)。cname の末尾の検査用の2文字は作らず、ページ内の
  doAction の引数をたどる(jra_odds.py と同じ)。文字コードは cp932(errors="replace")。HTML は保存しない。
- 過去レース結果検索(月のページ)→ 開催のレース一覧 → レース結果。結果の馬名の横の <div class="icon blinker"> で着用。
- 保存先は keiba_extra.db の表 blinker(1頭1行)・blinker_races(レース単位の状態)・blinker_links・blinker_kaisai。
  1レースを1トランザクションで書く。status='ok' のレースは飛ばして再開できる。keiba.db は変えない。
- 間隔3秒。止まる条件: logs/backfill_blinker.stop。一時停止: logs/weekend_batch.lock、土日の 9:00〜17:00。
  403・Bot 対策の文言 → 即停止(終了コード2)。429・503(再試行の後)→ 1時間待って5秒間隔、再び出たら停止。
  想定外のページ・失敗が連続20回 → 停止。

使い方:
  python scripts/backfill_blinker.py sample   各年(2020〜2026)の開催1日から3レースずつ取り、印の形と着用率を確かめる
  python scripts/backfill_blinker.py run      本取得(2020-01〜今日)
"""
from __future__ import annotations

import logging
import re
import sqlite3
import sys
import time
import unicodedata
from datetime import datetime
from pathlib import Path

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai.cli import DEFAULT_USER_AGENT  # noqa: E402
from keiba_ai.fetcher import BotBlockedError, PoliteFetcher, RateLimiter, RobotsChecker  # noqa: E402

URL = "https://www.jra.go.jp/JRADB/accessS.html"
START_CNAME = "pw01skl00999999/B3"  # 過去レース結果検索(最新の月)
EXTRA_DB = ROOT / "keiba_extra.db"
RESULT_DBS = (ROOT / "keiba_hist.db", ROOT / "keiba.db")
STOP_FILE = ROOT / "logs" / "backfill_blinker.stop"
BATCH_LOCK = ROOT / "logs" / "weekend_batch.lock"
LOG_FILE = ROOT / "logs" / "backfill_blinker.log"
FROM_MONTH = "202001"
INTERVAL = 2.0  # ユーザー指示(2026-10-04)「2秒一回でいいよ、はじかれたら3秒に戻す」
SLOW_INTERVAL = 3.0
MAX_CONSECUTIVE_FAIL = 20
BOT_MARKERS = ("アクセスが制限", "Access Denied", "captcha", "CAPTCHA", "Too Many Requests")

_DOACTION = re.compile(r"doAction\('/JRADB/accessS\.html',\s*'([^']+)'\)")
MONTH_RE = re.compile(r"pw01skl10(\d{6})/[0-9A-F]{2}")
KAISAI_RE = re.compile(r"pw01srl\d{2}(\d{2})(\d{4})(\d{2})(\d{2})(\d{8})/[0-9A-F]{2}")
RACE_RE = re.compile(r"pw01sde\d{2}(\d{2})(\d{4})(\d{2})(\d{2})(\d{2})(\d{8})/[0-9A-F]{2}")

log = logging.getLogger("backfill_blinker")


class Stop(Exception):
    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code = code


# ---- 解析(ネットワークなし) -----------------------------------------------------------
_HREF = re.compile(r"accessS\.html\?CNAME=(pw01s[^\"'&\s]+)")


def cnames_in(html: str) -> list[str]:
    """doAction('/JRADB/accessS.html', '...') の引数と、href の accessS.html?CNAME=...(レース結果へのリンクはこの形)。"""
    return list(dict.fromkeys(_DOACTION.findall(html) + _HREF.findall(html)))


def race_id_of(cname: str) -> tuple[str, str] | None:
    """レース結果の cname → (netkeiba の race_id = 年+場+回+日+R, 日付 YYYY-MM-DD)。"""
    m = RACE_RE.fullmatch(cname)
    if not m:
        return None
    track, year, kai, day, r, ymd = m.groups()
    return f"{year}{track}{kai}{day}{r}", f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:]}"


def kaisai_date(cname: str) -> str | None:
    m = KAISAI_RE.fullmatch(cname)
    return f"{m.group(5)[:4]}-{m.group(5)[4:6]}-{m.group(5)[6:]}" if m else None


def month_links(html: str) -> dict[str, str]:
    return {m.group(1): c for c in cnames_in(html) if (m := MONTH_RE.fullmatch(c))}


def parse_result(html: str) -> list[dict]:
    """結果の表の各行: 馬番・馬名・着順の文字・ブリンカー(0/1)。"""
    soup = BeautifulSoup(html, "lxml")
    rows = []
    for tr in soup.find_all("tr"):
        horse_td, num_td = tr.find("td", class_="horse"), tr.find("td", class_="num")
        if horse_td is None or num_td is None:
            continue
        num = num_td.get_text(strip=True)
        if not num.isdigit():
            continue
        a = horse_td.find("a")
        name = (a.get_text(strip=True) if a else horse_td.get_text(strip=True))
        place_td = tr.find("td", class_="place")
        rows.append({"num": int(num), "name": name, "place": place_td.get_text(strip=True) if place_td else "",
                     "blinker": int(horse_td.select_one("div.icon.blinker") is not None)})
    return rows


def norm_name(s: str | None) -> str:
    s = unicodedata.normalize("NFKC", s or "")
    return re.sub(r"[\s\(\)\[\]（）［］外地父市○□]", "", s)


# ---- DB -----------------------------------------------------------------------------
def open_extra(path: Path = EXTRA_DB) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=60)  # 血統の取得と同じファイルに書くため待つ(journal_mode は変えない)
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS blinker (race_id TEXT, horse_number INTEGER, horse_name TEXT, blinker INTEGER, place TEXT,
        fetched_at TEXT, PRIMARY KEY (race_id, horse_number));
    CREATE TABLE IF NOT EXISTS blinker_races (race_id TEXT PRIMARY KEY, date TEXT, status TEXT, n_rows INTEGER,
        n_blinker INTEGER, n_name_mismatch INTEGER, fetched_at TEXT);
    CREATE TABLE IF NOT EXISTS blinker_links (race_id TEXT PRIMARY KEY, date TEXT, cname TEXT, kaisai_cname TEXT);
    CREATE TABLE IF NOT EXISTS blinker_kaisai (kaisai_cname TEXT PRIMARY KEY, date TEXT, n_races INTEGER, fetched_at TEXT);
    """)
    return conn


def db_races() -> dict[str, tuple[str, dict]]:
    """race_id → (日付, {馬番: 馬名})。過去 DB を優先。読み取りのみ。"""
    out: dict[str, tuple[str, dict]] = {}
    for p in RESULT_DBS:
        if not p.exists():
            continue
        c = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)
        dates = dict(c.execute("SELECT race_id, date FROM races"))
        names: dict[str, dict] = {}
        for rid, num, name in c.execute("SELECT race_id, horse_number, horse_name FROM entries"):
            names.setdefault(rid, {})[num] = name
        for rid, d in dates.items():
            out.setdefault(rid, (d, names.get(rid, {})))
        c.close()
    return out


def save_race(extra, race_id: str, date: str, rows: list[dict], known) -> str:
    """1レースを1トランザクションで。races の日付と照合し、合わなければ馬の行は保存しない。"""
    now = datetime.now().isoformat(timespec="seconds")
    info = known.get(race_id)
    if info is None:
        status, mismatch = "not_in_db", 0
    elif info[0] != date:
        status, mismatch = "date_mismatch", 0
    elif not rows:
        status, mismatch = "no_rows", 0
    else:
        status = "ok"
        mismatch = sum(1 for r in rows if r["num"] in info[1] and norm_name(info[1][r["num"]]) != norm_name(r["name"]))
    with extra:
        if status == "ok":
            extra.executemany("INSERT OR REPLACE INTO blinker VALUES (?,?,?,?,?,?)",
                              [(race_id, r["num"], r["name"], r["blinker"], r["place"], now) for r in rows])
        extra.execute("INSERT OR REPLACE INTO blinker_races VALUES (?,?,?,?,?,?,?)",
                      (race_id, date, status, len(rows), sum(r["blinker"] for r in rows), mismatch, now))
    return status


# ---- 取得 -----------------------------------------------------------------------------
class Crawler:
    def __init__(self, interval: float = INTERVAL):
        session = requests.Session()
        self.fetcher = PoliteFetcher(user_agent=DEFAULT_USER_AGENT, rate_limiter=RateLimiter(min_interval=interval),
                                     robots_checker=RobotsChecker(session=session), session=session, backoff_base=60.0,
                                     dns_stop=STOP_FILE.exists)  # 名前解決の失敗は上限なしで取り直す(停止ファイルで止まる。phase225)
        self.slowed = False
        self.fail = 0

    def wait_if_needed(self) -> None:
        while True:
            if STOP_FILE.exists():
                raise Stop(0, "停止ファイルにより停止します")
            now = datetime.now()
            weekend = now.weekday() >= 5 and 9 <= now.hour < 17
            if not BATCH_LOCK.exists() and not weekend:
                return
            time.sleep(60)

    def post(self, cname: str) -> str:
        self.wait_if_needed()
        try:
            html = self.fetcher.post(URL, {"cname": cname}).content.decode("cp932", errors="replace")
        except BotBlockedError as exc:
            return self.blocked(cname, f"403({exc})")
        except requests.HTTPError as exc:
            code = getattr(exc.response, "status_code", None)
            if code in (429, 503):
                return self.blocked(cname, f"HTTP {code}")
            raise
        except requests.RequestException as exc:  # 接続の切断・タイムアウトなど: 1分待って同じページを取り直す
            self.failed(f"通信の失敗 {type(exc).__name__}")
            time.sleep(60)
            return self.post(cname)
        if "doAction" not in html and any(mk in html for mk in BOT_MARKERS):
            return self.blocked(cname, "Bot 対策のページの疑い")
        return html

    def blocked(self, cname: str, why: str) -> str:
        """弾かれたら1時間待って3秒間隔に戻す。3秒でも弾かれたら停止(地方の取得と同じ規則)。"""
        if self.slowed:
            raise Stop(2, f"{SLOW_INTERVAL} 秒間隔でも弾かれたため停止します({why})")
        log.warning("弾かれました(%s)。1時間待って %s 秒間隔で再開します", why, SLOW_INTERVAL)
        end = time.time() + 3600
        while time.time() < end:
            if STOP_FILE.exists():
                raise Stop(0, "停止ファイルにより停止します")
            time.sleep(30)
        self.slowed = True
        self.fetcher._rate_limiter._min_interval = SLOW_INTERVAL  # noqa: SLF001
        return self.post(cname)

    def failed(self, what: str) -> None:
        self.fail += 1
        log.warning("想定外のページ・失敗: %s(連続 %d 回)", what, self.fail)
        if self.fail >= MAX_CONSECUTIVE_FAIL:
            raise Stop(3, f"想定外のページ・失敗が連続 {MAX_CONSECUTIVE_FAIL} 回のため停止します(ページの形式の変化の疑い)")

    def months(self, step: str = "month"):
        """最新の月から FROM_MONTH まで、(年月, 月のページの HTML) を順に返す。step='year' なら前年ずつ。"""
        html = self.post(START_CNAME)
        dates = [kaisai_date(c) for c in cnames_in(html) if kaisai_date(c)]
        cur = max(dates)[:7].replace("-", "") if dates else None
        while cur and cur >= FROM_MONTH:
            yield cur, html
            y, m = int(cur[:4]), int(cur[4:])
            prev = f"{y - 1}{m:02d}" if step == "year" else (f"{y}{m - 1:02d}" if m > 1 else f"{y - 1}12")
            link = month_links(html).get(prev)
            if link is None:
                self.failed(f"{prev} の月のリンクが無い")
                return
            html, cur = self.post(link), prev

    def kaisai_races(self, extra, kaisai_cname: str) -> list[tuple[str, str, str]]:
        done = extra.execute("SELECT 1 FROM blinker_kaisai WHERE kaisai_cname=?", (kaisai_cname,)).fetchone()
        if done:
            return [tuple(r) for r in extra.execute(
                "SELECT race_id, date, cname FROM blinker_links WHERE kaisai_cname=?", (kaisai_cname,))]
        html = self.post(kaisai_cname)
        races = [(rid, d, c) for c in cnames_in(html) if (x := race_id_of(c)) for rid, d in [x]]
        if not races:
            self.failed(f"開催 {kaisai_cname} にレースのリンクが無い")
            return []
        with extra:
            extra.executemany("INSERT OR REPLACE INTO blinker_links VALUES (?,?,?,?)", [(r, d, c, kaisai_cname) for r, d, c in races])
            extra.execute("INSERT OR REPLACE INTO blinker_kaisai VALUES (?,?,?,?)",
                          (kaisai_cname, kaisai_date(kaisai_cname), len(races), datetime.now().isoformat(timespec="seconds")))
        return races

    def fetch_race(self, extra, known, race_id: str, date: str, cname: str) -> str:
        html = self.post(cname)
        rows = parse_result(html)
        status = save_race(extra, race_id, date, rows, known)
        if status == "ok":
            self.fail = 0
        else:
            self.failed(f"{race_id} {status}")
        return status


def run(mode: str) -> int:
    LOG_FILE.parent.mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s",
                        handlers=[logging.FileHandler(LOG_FILE, encoding="utf-8"), logging.StreamHandler()])
    extra = open_extra()
    known = db_races()
    crawler = Crawler()
    today = datetime.now().strftime("%Y-%m-%d")
    try:
        if mode == "sample":
            summary = []
            for ym, html in crawler.months(step="year"):
                kaisai = sorted(c for c in cnames_in(html) if kaisai_date(c) and kaisai_date(c)[:7].replace("-", "") == ym)
                if not kaisai:
                    continue
                races = crawler.kaisai_races(extra, kaisai[0])[:3]
                n = b = 0
                for rid, d, c in races:
                    st = crawler.fetch_race(extra, known, rid, d, c)
                    if st == "ok":
                        r = extra.execute("SELECT n_rows, n_blinker FROM blinker_races WHERE race_id=?", (rid,)).fetchone()
                        n, b = n + r[0], b + r[1]
                summary.append((ym, len(races), n, b))
                log.info("見本 %s: %dレース、%d頭中 着用 %d頭(%.1f%%)", ym, len(races), n, b, 100 * b / n if n else 0)
            return 0
        done = {r[0] for r in extra.execute("SELECT race_id FROM blinker_races WHERE status='ok'")}
        for ym, html in crawler.months():
            for kc in sorted(c for c in cnames_in(html) if kaisai_date(c) and kaisai_date(c)[:7].replace("-", "") == ym):
                if kaisai_date(kc) > today:
                    continue
                for rid, d, c in crawler.kaisai_races(extra, kc):
                    if rid in done:
                        continue
                    st = crawler.fetch_race(extra, known, rid, d, c)
                    done.add(rid) if st == "ok" else None
            n_ok = extra.execute("SELECT count(*) FROM blinker_races WHERE status='ok'").fetchone()[0]
            log.info("月 %s を処理(取得済み %d レース)", ym, n_ok)
        log.info("完了")
        return 0
    except Stop as s:
        log.warning(str(s))
        return s.code
    except Exception:  # pythonw では標準エラーが見えないので、想定外の例外はログに残してから終わる
        log.exception("想定外のエラーで終了します")
        return 1


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    raise SystemExit(run(args[0] if args else "sample"))
