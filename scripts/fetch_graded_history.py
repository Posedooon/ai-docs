"""重賞の過去の回(2000〜2019)を keiba_graded.db に集める(phase82、reports/phase82_graded_history_fetch_design.md)。

- 段 1a: 開催の候補日(土日月・1/4〜7・祝日など)の db.netkeiba.com/race/list/YYYYMMDD/ から平地の G1〜G3 を選ぶ
  (レース名の検索のページは応答が遅く負荷が高いので使わない。段 0 の確認 2026-10-22)。
- 段 1b: 重賞の結果のページ db.netkeiba.com/race/{race_id}/(枠・馬番・騎手・着順・人気・単勝)。
- 段 2: 出走馬の成績のページ db.netkeiba.com/horse/result/{horse_id}/(前走の情報。各重賞の日付より前だけを後で使う)。
- 段 3: 血統 db.netkeiba.com/horse/ped/{horse_id}/(backfill_pedigree の読み取りを使い、この DB に保存)。
- 安全装置は backfill_nar の Runner(間隔の下限、robots.txt、403・Bot 対策で終了、通信の不調は再試行)。
  JRA の開催日の 8:30〜19:00 と一括処理の実行中は止まる。logs/fetch_graded.stop で区切りよく終了(再実行で続きから)。
- keiba.db・keiba_hist.db・keiba_extra.db には書かない。

使い方: python scripts/fetch_graded_history.py run [--interval=3] / status
"""
from __future__ import annotations

import logging
import re
import sqlite3
import sys
import time
import zlib
from datetime import date, datetime, timedelta
from pathlib import Path

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import backfill_nar as bn  # noqa: E402
import backfill_pedigree as bp  # noqa: E402

DB = ROOT / "keiba_graded.db"
FIRST_YEAR, LAST_YEAR = 2000, 2019
STOP_FILE = ROOT / "logs" / "fetch_graded.stop"
BATCH_LOCK = ROOT / "logs" / "weekend_batch.lock"
DAY_URL = "https://db.netkeiba.com/race/list/{d}/"
RACE_URL = "https://db.netkeiba.com/race/{rid}/"
HORSE_URL = "https://db.netkeiba.com/horse/result/{hid}/"
HOLIDAYS = ("0211", "0320", "0321", "0429", "0503", "0504", "0505", "0922", "0923", "1103", "1123", "1223", "1228")
GRADE = {"GI": "G1", "GII": "G2", "GIII": "G3", "G1": "G1", "G2": "G2", "G3": "G3"}
JRA_TRACKS = {f"{i:02d}" for i in range(1, 11)}

SCHEMA = """
CREATE TABLE IF NOT EXISTS days (date TEXT PRIMARY KEY, n_races INTEGER, n_graded INTEGER, fetched_at TEXT);
CREATE TABLE IF NOT EXISTS graded_races (race_id TEXT PRIMARY KEY, date TEXT, race_name TEXT, grade TEXT, surface TEXT,
    distance_m INTEGER, head_count INTEGER, status TEXT, fetched_at TEXT);
CREATE TABLE IF NOT EXISTS graded_entries (race_id TEXT, horse_id TEXT, post_position INTEGER, horse_number INTEGER,
    jockey_id TEXT, jockey_name TEXT, finish_position INTEGER, popularity INTEGER, win_odds REAL, PRIMARY KEY (race_id, horse_number));
CREATE TABLE IF NOT EXISTS horse_runs (horse_id TEXT, date TEXT, race_id TEXT, race_name TEXT, cls TEXT, surface TEXT,
    distance_m INTEGER, finish_position INTEGER, PRIMARY KEY (horse_id, race_id));
CREATE TABLE IF NOT EXISTS horses_done (horse_id TEXT PRIMARY KEY, n_runs INTEGER, status TEXT, fetched_at TEXT);
CREATE TABLE IF NOT EXISTS raw_pages (url TEXT PRIMARY KEY, html BLOB, fetched_at TEXT);
CREATE TABLE IF NOT EXISTS graded_races_ext (race_id TEXT PRIMARY KEY, track_condition TEXT);
CREATE TABLE IF NOT EXISTS graded_entries_ext (race_id TEXT, horse_number INTEGER, sex TEXT, age INTEGER, weight_carried REAL,
    trainer_id TEXT, trainer_name TEXT, affiliation TEXT, body_weight INTEGER, body_weight_diff INTEGER, passing TEXT,
    last_3f REAL, margin TEXT, PRIMARY KEY (race_id, horse_number));
CREATE TABLE IF NOT EXISTS horse_runs_ext (horse_id TEXT, race_id TEXT, head_count INTEGER, post_position INTEGER,
    horse_number INTEGER, win_odds REAL, popularity INTEGER, jockey_id TEXT, jockey_name TEXT, weight_carried REAL,
    track_condition TEXT, margin TEXT, passing TEXT, last_3f REAL, body_weight INTEGER, PRIMARY KEY (horse_id, race_id));
"""

log = logging.getLogger("fetch_graded")


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    bp.init_db(conn)  # 血統の表(keiba_extra と同じ形)をこの DB に作る


def candidate_dates(y0: int = FIRST_YEAR, y1: int = LAST_YEAR) -> list[str]:
    """土日月・1/4〜7・主な祝日(と 12/28)。平地の重賞はほぼこの日に行われる。"""
    out = []
    d = date(y0, 1, 1)
    while d.year <= y1:
        md = d.strftime("%m%d")
        if d.weekday() >= 5 or d.weekday() == 0 or "0104" <= md <= "0107" or md in HOLIDAYS:
            out.append(d.strftime("%Y%m%d"))
        d += timedelta(days=1)
    return out


def _surface(s: str) -> str | None:
    return {"芝": "芝", "ダ": "ダート", "障": "障害"}.get(s[:1]) if s else None


def split_grade(title: str) -> tuple[str, str | None]:
    """'NHKマイルC(GI)' → ('NHKマイルC', 'G1')。G1〜G3 以外は (名前, None)。障害の J・G は None。"""
    m = re.match(r"^(.*?)\((J・)?(GIII|GII|GI|G3|G2|G1)\)\s*$", title.strip())
    if not m:
        return re.sub(r"\((L|OP|L\)|J・G\w+)\)\s*$", "", title.strip()), None
    return m.group(1), None if m.group(2) else GRADE[m.group(3)]


def parse_day(html: str) -> tuple[int, list[tuple[str, str, str | None]]]:
    """日付のレース一覧 → (レースの数, [(race_id, レース名(格付きの表題), コースの文字)])。平地の G1〜G3 だけ返す。"""
    soup = BeautifulSoup(html, "lxml")
    races, graded = set(), []
    for a in soup.find_all("a", href=re.compile(r"db\.netkeiba\.com/race/\d{12}/$")):
        rid = re.search(r"/race/(\d{12})/", a["href"]).group(1)
        title = a.get("title") or a.get_text(strip=True)
        if not title:
            continue
        races.add(rid)
        name, grade = split_grade(title)
        div = a.find_next("div")
        course = div.get_text(" ", strip=True) if div else ""
        if grade and rid[4:6] in JRA_TRACKS and _surface(course) in ("芝", "ダート"):
            graded.append((rid, title, course.split(" ")[0]))
    return len(races), list(dict.fromkeys(graded))


def _int(s: str) -> int | None:
    s = (s or "").strip()
    return int(s) if s.isdigit() else None


def _float(s: str) -> float | None:
    try:
        return float((s or "").strip())
    except ValueError:
        return None


def parse_race(html: str) -> tuple[dict, list[dict]] | None:
    """重賞の結果のページ → (レース, 出走馬)。表が無ければ None。"""
    soup = BeautifulSoup(html, "lxml")
    table = soup.find("table", class_=re.compile("race_table_01"))
    intro = soup.select_one("div.data_intro")
    if table is None or intro is None:
        return None
    h1 = intro.find("h1")
    title = h1.get_text(strip=True) if h1 else ""
    name, grade = split_grade(re.sub(r"^第\d+回", "", title))
    text = intro.get_text(" ", strip=True)
    md = re.search(r"(\d{4})年(\d{2})月(\d{2})日", text)
    mc = re.search(r"(芝|ダ|障)[^/]{0,8}?(\d{4}|\d{3})m", text)  # 「芝内2周3600m」も読む
    race = {"race_name": name, "grade": grade, "date": f"{md.group(1)}-{md.group(2)}-{md.group(3)}" if md else None,
            "surface": _surface(mc.group(1)) if mc else None, "distance_m": int(mc.group(2)) if mc else None}
    head = [th.get_text(strip=True) for th in table.find("tr").find_all("th")]
    col = {k: head.index(k) for k in ("着順", "枠番", "馬番", "馬名", "騎手", "単勝", "人気") if k in head}
    entries = []
    for tr in table.find_all("tr")[1:]:
        td = tr.find_all("td")
        if len(td) < len(col):
            continue
        ha = td[col["馬名"]].find("a", href=re.compile(r"/horse/\w+"))
        ja = td[col["騎手"]].find("a", href=re.compile(r"/jockey/"))
        entries.append({
            "horse_id": re.search(r"/horse/(\w+)", ha["href"]).group(1) if ha else None,
            "finish_position": _int(td[col["着順"]].get_text()),  # 取消・除外・中止・失格は None
            "post_position": _int(td[col["枠番"]].get_text()), "horse_number": _int(td[col["馬番"]].get_text()),
            "jockey_id": re.search(r"/(\d{5})/?$", ja["href"]).group(1) if ja and re.search(r"/(\d{5})/?$", ja["href"]) else None,
            "jockey_name": td[col["騎手"]].get_text(strip=True) or None,
            "win_odds": _float(td[col["単勝"]].get_text()) if "単勝" in col else None,
            "popularity": _int(td[col["人気"]].get_text()) if "人気" in col else None})
    race["head_count"] = len(entries)
    return race, entries


def cls_of_name(title: str) -> str:
    """馬の成績の表のレース名 → 前走の格(graded_master.class_of と同じ区分)。"""
    t = title.strip()
    if re.search(r"\(J・G", t):
        return "障害"
    _n, g = split_grade(t)
    if g:
        return g
    if re.search(r"\((L|OP)\)\s*$", t) or "オープン" in t:
        return "L・OP"
    return "条件"


def parse_horse_runs(html: str) -> list[dict] | None:
    """馬の成績のページ → 中央の出走の一覧(地方・海外は除く。既存の DB と同じく中央だけを前走に使う)。表が無ければ None。"""
    soup = BeautifulSoup(html, "lxml")
    table = soup.find("table", class_=re.compile("db_h_race_results"))
    if table is None:
        return None
    head = [th.get_text(strip=True) for th in table.find("tr").find_all("th")]
    col = {k: head.index(k) for k in ("日付", "レース名", "着順", "距離") if k in head}
    out = []
    for tr in table.find_all("tr")[1:]:
        td = tr.find_all("td")
        if len(td) < len(head) - 2:
            continue
        ra = td[col["レース名"]].find("a", href=re.compile(r"/race/\d{12}/"))
        if ra is None:
            continue
        rid = re.search(r"/race/(\d{12})/", ra["href"]).group(1)
        if rid[4:6] not in JRA_TRACKS:
            continue
        title = ra.get("title") or ra.get_text(strip=True)
        dist = td[col["距離"]].get_text(strip=True)
        md = re.match(r"(\d{4})/(\d{2})/(\d{2})", td[col["日付"]].get_text(strip=True))
        mdist = re.match(r"(芝|ダ|障)(\d+)", dist)
        out.append({"date": "-".join(md.groups()) if md else None, "race_id": rid, "race_name": split_grade(title)[0],
                    "cls": cls_of_name(title), "surface": _surface(mdist.group(1)) if mdist else None,
                    "distance_m": int(mdist.group(2)) if mdist else None, "finish_position": _int(td[col["着順"]].get_text())})
    return out


def _cells(table) -> tuple[list[str], list]:
    head = [th.get_text(strip=True) for th in table.find("tr").find_all("th")]
    return head, [tr.find_all("td") for tr in table.find_all("tr")[1:]]


def _bw(s: str) -> tuple[int | None, int | None]:
    m = re.match(r"(\d+)\(([+-]?\d+)\)", (s or "").strip())
    return (int(m.group(1)), int(m.group(2))) if m else (None, None)


def parse_race_detail(html: str) -> tuple[str | None, list[dict]] | None:
    """結果のページの詳しい列(phase82 5.3): 馬場・性齢・斤量・調教師(東西)・馬体重・通過・上り・着差。"""
    soup = BeautifulSoup(html, "lxml")
    table = soup.find("table", class_=re.compile("race_table_01"))
    intro = soup.select_one("div.data_intro")
    if table is None:
        return None
    mc = re.search(r"(?:芝|ダート)\s*:\s*(良|稍重|重|不良)", intro.get_text(" ", strip=True) if intro else "")
    head, rows = _cells(table)
    col = {k: head.index(k) for k in ("馬番", "性齢", "斤量", "着差", "通過", "上り", "馬体重", "調教師") if k in head}
    out = []
    for td in rows:
        if len(td) < len(head) - 2:
            continue
        get = lambda k: td[col[k]].get_text(" ", strip=True) if k in col else ""  # noqa: E731
        sa = re.match(r"(牡|牝|セ)(\d+)", get("性齢"))
        tr = get("調教師")
        ta = td[col["調教師"]].find("a", href=re.compile(r"/trainer/")) if "調教師" in col else None
        bw, bwd = _bw(get("馬体重"))
        out.append({"horse_number": _int(get("馬番")), "sex": sa.group(1) if sa else None, "age": int(sa.group(2)) if sa else None,
                    "weight_carried": _float(get("斤量")), "trainer_id": (re.search(r"/(\w{5})/?$", ta["href"]) or [None, None])[1] if ta else None,
                    "trainer_name": re.sub(r"^\[.\]\s*", "", tr) or None,
                    "affiliation": {"東": "美浦", "西": "栗東"}.get((re.match(r"\[(.)\]", tr) or [None, None])[1]),
                    "body_weight": bw, "body_weight_diff": bwd, "passing": get("通過") or None, "last_3f": _float(get("上り")),
                    "margin": get("着差") or None})
    return (mc.group(1) if mc else None), out


def parse_horse_detail(html: str) -> list[dict] | None:
    """馬の成績の詳しい列: 頭数・枠・馬番・単勝・人気・騎手・斤量・馬場・着差・通過・上り・馬体重(中央だけ)。"""
    soup = BeautifulSoup(html, "lxml")
    table = soup.find("table", class_=re.compile("db_h_race_results"))
    if table is None:
        return None
    head, rows = _cells(table)
    col = {k: head.index(k) for k in ("レース名", "頭数", "枠番", "馬番", "オッズ", "人気", "騎手", "斤量", "馬場", "着差", "通過", "上り", "馬体重")
           if k in head}
    out = []
    for td in rows:
        if len(td) < len(head) - 2:
            continue
        ra = td[col["レース名"]].find("a", href=re.compile(r"/race/\d{12}/"))
        if ra is None:
            continue
        rid = re.search(r"/race/(\d{12})/", ra["href"]).group(1)
        if rid[4:6] not in JRA_TRACKS:
            continue
        get = lambda k: td[col[k]].get_text(" ", strip=True) if k in col else ""  # noqa: E731
        ja = td[col["騎手"]].find("a", href=re.compile(r"/jockey/")) if "騎手" in col else None
        jm = re.search(r"/(\d{5})/?$", ja["href"]) if ja else None
        out.append({"race_id": rid, "head_count": _int(get("頭数")), "post_position": _int(get("枠番")), "horse_number": _int(get("馬番")),
                    "win_odds": _float(get("オッズ")), "popularity": _int(get("人気")), "jockey_id": jm.group(1) if jm else None,
                    "jockey_name": get("騎手") or None, "weight_carried": _float(get("斤量")), "track_condition": get("馬場") or None,
                    "margin": get("着差") or None, "passing": get("通過") or None, "last_3f": _float(get("上り")),
                    "body_weight": _bw(get("馬体重"))[0]})
    return out


class GradedRunner(bn.Runner):
    stop_file = STOP_FILE  # 名前解決の待ちの間もこの停止ファイルで止まる(phase225)

    def wait_if_paused(self) -> None:
        announced = False
        while True:
            if STOP_FILE.exists():
                raise bn.Stop(0, "停止ファイルがあるため終了します(再実行で続きから再開)")
            self.refresh_jra_days_daily()
            now = datetime.now(bn.JST)
            start, end = self.pause_window
            in_jra = now.strftime("%Y%m%d") in self.jra_days and start <= (now.hour, now.minute) < end
            reason = "JRA の開催時間帯" if in_jra else "一括処理の実行中" if BATCH_LOCK.exists() else None
            if reason is None:
                return
            if not announced:
                log.info("一時停止中(%s)", reason)
                announced = True
            time.sleep(60)

    def html(self, url: str) -> str:
        return self.get_bytes(url).decode("euc-jp", errors="replace")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def step_days(r: GradedRunner, conn) -> None:
    done = {d for (d,) in conn.execute("select date from days")}
    todo = [d for d in candidate_dates() if d not in done]
    log.info("段 1a: 候補日 %d 日(残り %d)", len(candidate_dates()), len(todo))
    for i, d in enumerate(todo, 1):
        r.wait_if_paused()
        n, graded = parse_day(r.html(DAY_URL.format(d=d)))
        for rid, title, _course in graded:
            name, grade = split_grade(title)
            conn.execute("insert or ignore into graded_races (race_id, date, race_name, grade, status) values (?,?,?,?, 'listed')",
                         (rid, f"{d[:4]}-{d[4:6]}-{d[6:]}", name, grade))
        conn.execute("insert or replace into days values (?,?,?,?)", (d, n, len(graded), _now()))
        conn.commit()
        if i % 200 == 0:
            log.info("段 1a 進捗 %d/%d 日 / 重賞 %d", i, len(todo), conn.execute("select count(*) from graded_races").fetchone()[0])


def step_races(r: GradedRunner, conn) -> None:
    todo = [x for (x,) in conn.execute("select race_id from graded_races where status='listed' order by race_id")]
    log.info("段 1b: 重賞の結果 %d レース", len(todo))
    bad = 0
    for i, rid in enumerate(todo, 1):
        r.wait_if_paused()
        parsed = parse_race(r.html(RACE_URL.format(rid=rid)))
        if parsed is None:
            conn.execute("update graded_races set status='no_table', fetched_at=? where race_id=?", (_now(), rid))
            bad += 1
            if bad >= 20:
                raise bn.Stop(3, "結果の表が 20 回読めないため停止します(ページの形式の変化の疑い)")
        else:
            race, entries = parsed
            conn.execute("update graded_races set race_name=?, grade=?, surface=?, distance_m=?, head_count=?, status='ok', fetched_at=? "
                         "where race_id=?", (race["race_name"], race["grade"], race["surface"], race["distance_m"], race["head_count"], _now(), rid))
            conn.execute("delete from graded_entries where race_id=?", (rid,))
            conn.executemany("insert or replace into graded_entries values (?,?,?,?,?,?,?,?,?)",
                             [(rid, e["horse_id"], e["post_position"], e["horse_number"], e["jockey_id"], e["jockey_name"],
                               e["finish_position"], e["popularity"], e["win_odds"]) for e in entries])
        conn.commit()
        if i % 200 == 0:
            log.info("段 1b 進捗 %d/%d", i, len(todo))


def step_horses(r: GradedRunner, conn) -> None:
    todo = [h for (h,) in conn.execute(
        "select distinct horse_id from graded_entries where horse_id is not null and horse_id not in (select horse_id from horses_done) order by horse_id")]
    log.info("段 2: 馬の成績 %d 頭", len(todo))
    bad = 0
    for i, hid in enumerate(todo, 1):
        r.wait_if_paused()
        runs = parse_horse_runs(r.html(HORSE_URL.format(hid=hid)))
        if runs is None:
            bad += 1
            if bad >= 20:
                raise bn.Stop(3, "成績の表が 20 頭読めないため停止します(ページの形式の変化の疑い)")
        else:
            bad = 0
            conn.executemany("insert or replace into horse_runs values (?,?,?,?,?,?,?,?)",
                             [(hid, x["date"], x["race_id"], x["race_name"], x["cls"], x["surface"], x["distance_m"], x["finish_position"])
                              for x in runs])
        conn.execute("insert or replace into horses_done values (?,?,?,?)", (hid, len(runs or []), "ok" if runs is not None else "no_table", _now()))
        conn.commit()
        if i % 500 == 0:
            log.info("段 2 進捗 %d/%d", i, len(todo))


def step_pedigree(r: GradedRunner, conn) -> None:
    todo = [h for (h,) in conn.execute(
        "select distinct horse_id from graded_entries where horse_id is not null and horse_id not in (select horse_id from pedigree) order by horse_id")]
    log.info("段 3: 血統 %d 頭", len(todo))
    consecutive = 0
    for i, hid in enumerate(todo, 1):
        r.wait_if_paused()
        st = bp.fetch_one(r, conn, hid)
        consecutive = 0 if st == "ok" else consecutive + 1
        if consecutive >= 20:
            raise bn.Stop(3, "連続20頭で血統表が読めないため停止します(ページの形式の変化の疑い)")
        if i % 500 == 0:
            log.info("段 3 進捗 %d/%d", i, len(todo))


def _save_raw(conn, url: str, html: str) -> None:
    conn.execute("insert or replace into raw_pages values (?,?,?)", (url, zlib.compress(html.encode("utf-8"), 6), _now()))


def step_race_detail(r: GradedRunner, conn) -> None:
    todo = [x for (x,) in conn.execute(
        "select race_id from graded_races where status='ok' and race_id not in (select race_id from graded_races_ext) order by race_id")]
    log.info("段 4a: 結果のページの詳しい列 %d レース", len(todo))
    bad = 0
    for i, rid in enumerate(todo, 1):
        r.wait_if_paused()
        url = RACE_URL.format(rid=rid)
        html = r.html(url)
        parsed = parse_race_detail(html)
        if parsed is None:
            bad += 1
            if bad >= 20:
                raise bn.Stop(3, "結果の表が 20 回読めないため停止します(ページの形式の変化の疑い)")
            continue
        cond, rows = parsed
        _save_raw(conn, url, html)
        conn.execute("insert or replace into graded_races_ext values (?,?)", (rid, cond))
        conn.executemany("insert or replace into graded_entries_ext values (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         [(rid, x["horse_number"], x["sex"], x["age"], x["weight_carried"], x["trainer_id"], x["trainer_name"],
                           x["affiliation"], x["body_weight"], x["body_weight_diff"], x["passing"], x["last_3f"], x["margin"]) for x in rows])
        conn.commit()
        if i % 200 == 0:
            log.info("段 4a 進捗 %d/%d", i, len(todo))


def step_horse_detail(r: GradedRunner, conn) -> None:
    done = {u for (u,) in conn.execute("select url from raw_pages where url like '%/horse/result/%'")}
    todo = [h for (h,) in conn.execute("select horse_id from horses_done where status='ok' order by horse_id")
            if HORSE_URL.format(hid=h) not in done]
    log.info("段 4b: 馬の成績の詳しい列 %d 頭", len(todo))
    bad = 0
    for i, hid in enumerate(todo, 1):
        r.wait_if_paused()
        url = HORSE_URL.format(hid=hid)
        html = r.html(url)
        rows = parse_horse_detail(html)
        if rows is None:
            bad += 1
            if bad >= 20:
                raise bn.Stop(3, "成績の表が 20 頭読めないため停止します(ページの形式の変化の疑い)")
            continue
        bad = 0
        _save_raw(conn, url, html)
        conn.executemany("insert or replace into horse_runs_ext values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         [(hid, x["race_id"], x["head_count"], x["post_position"], x["horse_number"], x["win_odds"], x["popularity"],
                           x["jockey_id"], x["jockey_name"], x["weight_carried"], x["track_condition"], x["margin"], x["passing"],
                           x["last_3f"], x["body_weight"]) for x in rows])
        conn.commit()
        if i % 500 == 0:
            log.info("段 4b 進捗 %d/%d", i, len(todo))


def status(conn) -> dict:
    q = lambda s: conn.execute(s).fetchone()[0]  # noqa: E731
    return {"days": q("select count(*) from days"), "days_total": len(candidate_dates()),
            "graded_listed": q("select count(*) from graded_races"), "graded_ok": q("select count(*) from graded_races where status='ok'"),
            "horses": q("select count(distinct horse_id) from graded_entries"), "horses_done": q("select count(*) from horses_done"),
            "pedigree": q("select count(*) from pedigree"), "race_detail": q("select count(*) from graded_races_ext"),
            "horse_detail": q("select count(*) from raw_pages where url like '%/horse/result/%'")}


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    mode = args[0] if args else "status"
    interval = 3.0
    for a in sys.argv[1:]:
        if a.startswith("--interval="):
            interval = float(a.split("=", 1)[1])
    if interval < bn.MIN_INTERVAL:  # 2 秒(ユーザー指示 2026-10-23。弾かれたら 3 秒に戻す)
        print(f"間隔は {bn.MIN_INTERVAL} 秒以上にしてください")
        return 1
    (ROOT / "logs").mkdir(exist_ok=True)
    handlers: list[logging.Handler] = [logging.FileHandler(ROOT / "logs" / "fetch_graded.log", encoding="utf-8")]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", handlers=handlers)
    conn = sqlite3.connect(DB, timeout=120)  # 集計の読み取りと重なっても待つ
    init_db(conn)
    if mode == "status":
        print(status(conn))
        return 0
    if mode == "refetch_missing":  # 距離が読めなかった回(ステイヤーズS など)を読み直す
        n = conn.execute("update graded_races set status='listed' where status='ok' and (surface is null or distance_m is null)").rowcount
        conn.commit()
        log.info("読み直しの対象 %d レース", n)
    runner = GradedRunner(conn, interval)
    log.info("開始: 間隔 %.1f 秒 / %s", interval, status(conn))
    steps = (step_race_detail, step_horse_detail) if mode == "detail" else (step_days, step_races, step_horses, step_pedigree)
    try:
        for step in steps:
            step(runner, conn)
        log.info("完了: %s", status(conn))
        return 0
    except bn.Stop as stop:
        (log.info if stop.code == 0 else log.error)("%s / %s", stop, status(conn))
        return stop.code


if __name__ == "__main__":
    t0 = time.time()
    code = main()
    if {"run", "detail", "refetch_missing"} & set(sys.argv[1:]):
        log.info("終了コード %d / 所要 %.1f 時間", code, (time.time() - t0) / 3600)
    raise SystemExit(code)
