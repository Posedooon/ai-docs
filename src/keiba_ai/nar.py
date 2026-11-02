"""地方競馬(nar.netkeiba.com)の結果の取得・パース・保存 (reports/phase14_nar_design.md 4章 v2.1)。

JRA の経路(parser.parse_race_result、cli.fetch_and_store_race_result)は変更しない。地方のページは
JRA 用のパーサでほぼ読めるため、それを呼んだ後に地方特有の後処理をする:
- 通過順位: 結果表に「通過」列がないので、表「コーナー通過順位」(Corner_Num)から作る(4.3 の規則)
- 騎手・馬・調教師の ID: 英字を含む(例: a06c2、B202300327)ので、パスを限定した正規表現で取り直す
- 所属: 調教師の欄の LabelGray を所属に分ける(JRA 用のパーサでは調教師名に混ざる)
保存先は keiba_nar.db(JRA の keiba.db には書かない)。
"""

from __future__ import annotations

import logging
import re
import sqlite3
from contextlib import contextmanager

from bs4 import BeautifulSoup

from keiba_ai import parser, storage

logger = logging.getLogger(__name__)

NAR_RESULT_URL = "https://nar.netkeiba.com/race/result.html?race_id={race_id}"
NAR_RACE_LIST_URL = "https://nar.netkeiba.com/top/race_list_sub.html?kaisai_date={date}"
NAR_CALENDAR_URL = "https://nar.netkeiba.com/top/calendar.html?year={y}&month={m}"
NAR_DB_RACE_URL = "https://db.netkeiba.com/race/{race_id}/"  # 照合用(「通過」列がある。EUC-JP)
BANEI_TRACK_CODE = "65"
JRA_TRACK_CODES = frozenset(f"{i:02d}" for i in range(1, 11))

_ID_PATTERN = re.compile(r"/(?:horse|jockey/result/recent|trainer/result/recent)/([0-9A-Za-z]*\d[0-9A-Za-z]*)/?$")
_RACE_ID_PATTERN = re.compile(r"race_id=(\d{12})")
_CORNER_HEAD = re.compile(r"^\s*(?:\d+周目\s*)?(\d)\s*コーナー\s*$")  # 長距離は「2周目 3コーナー」(照合で確認)
_GROUP = re.compile(r"\([^)]*\)|\*?\d+")


class NarPageError(Exception):
    """パースはできたが、結果ページとして異常(出走馬0頭など)。キャッシュ・DB に保存しない。"""


def is_banei(track_code: str | None) -> bool:
    return track_code == BANEI_TRACK_CODE


def is_nar_race_id(race_id: str) -> bool:
    return len(race_id) == 12 and race_id.isdigit() and race_id[4:6] not in JRA_TRACK_CODES


# --- 通過順位(4.3) ---------------------------------------------------------------------------


def corner_ranks(seq: str) -> dict[int, int]:
    """1コーナー分の表記 → {馬番: 順位}。

    各グループの順位 = それより前のグループの頭数 + 1。カッコ内は同じ順位。ただしカッコ内の「*」付きの馬だけがその
    順位で、残りは +1。カッコ外の「*」は無視する。区切り記号(, - = 空白)は順位に使わない。
    """
    ranks: dict[int, int] = {}
    pos = 1
    for token in _GROUP.findall(seq):
        nums = [int(x) for x in re.findall(r"\d+", token)]
        star = re.search(r"\*(\d+)", token) if token.startswith("(") else None
        for n in nums:
            ranks[n] = pos + (1 if star is not None and n != int(star.group(1)) else 0)
        pos += len(nums)
    return ranks


def corner_table(soup: BeautifulSoup) -> list[tuple[str, str]] | None:
    """表 Corner_Num の (見出し, 表記) の並び。表がなければ None。"""
    table = soup.find("table", class_="Corner_Num")
    if table is None:
        return None
    rows = []
    for tr in table.find_all("tr"):
        th, td = tr.find("th"), tr.find("td")
        if th is None or td is None:
            continue
        rows.append((th.get_text(strip=True), td.get_text(strip=True)))
    return rows


def passing_orders(rows: list[tuple[str, str]], horse_numbers: list[int]) -> tuple[dict[int, str | None], str | None]:
    """各馬の passing_order("3-2" など)。見出しが「Nコーナー」でない行があれば全頭 None と理由を返す。"""
    if any(_CORNER_HEAD.match(h) is None for h, _ in rows):
        return {n: None for n in horse_numbers}, "コーナー以外の見出しがある"
    corners = [corner_ranks(s) for _, s in rows if s.strip()]
    if not corners:
        return {n: None for n in horse_numbers}, "通過順位の記載がない"
    out: dict[int, str | None] = {}
    for n in horse_numbers:
        vals = [c.get(n) for c in corners]
        out[n] = None if any(v is None for v in vals) else "-".join(str(v) for v in vals)  # 一部だけの値は作らない
    return out, None


# --- パース -----------------------------------------------------------------------------------


@contextmanager
def _quiet_parser():
    """地方のページでは「通過」列がないことの警告が全頭で出るので、パース中だけ抑える(4.4)。"""
    plog = logging.getLogger(parser.__name__)
    level = plog.level
    plog.setLevel(logging.ERROR)
    try:
        yield
    finally:
        plog.setLevel(level)


def _row_extras(soup: BeautifulSoup) -> dict[int, dict]:
    """結果表の各行から、馬番 → {horse_id, jockey_id, trainer_id, affiliation, trainer_name}。"""
    table = soup.find("table", id="All_Result_Table")
    out: dict[int, dict] = {}
    if table is None:
        return out
    for tr in table.find_all("tr"):
        tds = tr.find_all("td")
        if len(tds) < 3:
            continue
        num_text = tds[2].get_text(strip=True)
        if not num_text.isdigit():
            continue

        def anchor_id(cell):
            a = cell.find("a", href=True) if cell is not None else None
            m = _ID_PATTERN.search(a["href"]) if a is not None else None
            return m.group(1) if m else None

        trainer = tr.find("td", class_="Trainer")
        label = trainer.find(class_="LabelGray") if trainer is not None else None
        t_anchor = trainer.find("a") if trainer is not None else None
        out[int(num_text)] = {
            "horse_id": anchor_id(tr.find(class_="Horse_Name")),
            "jockey_id": anchor_id(tr.find("td", class_="Jockey")),
            "affiliation": label.get_text(strip=True) if label is not None else None,
            "trainer_name": t_anchor.get_text(strip=True) if t_anchor is not None else None,
        }
    return out


def is_cancelled_page(html: str, entries: list[dict]) -> bool:
    """開催・競走の中止: 着順が全頭空で、ページに「中止」の表示がある(4.6 中-A。文字列は照合用の取得で確認する)。"""
    return all(e.get("finish_position") is None for e in entries) and "中止" in html


def parse_nar_race_result(html: str, race_id: str) -> dict:
    """地方の結果ページ → {"race", "entries", "notes"}。JRA 用のパーサの行の読み取りを使い、地方の後処理を加える。

    行の選び方だけは地方用: 地方のページは通常の行にクラスがなく、競走中止・取消の行だけに "HorseList" が付く。
    JRA 用の parse_race_result は HorseList の行を優先するため中止の馬しか読めない(照合で発見)。
    そこで、結果表の見出し以外の全行を、JRA と同じ行パーサ(_parse_entry_row)で読む。
    """
    lsoup = BeautifulSoup(html, "lxml")
    with _quiet_parser():
        race = parser._parse_race_header(lsoup, race_id)
        table = lsoup.find("table", id="All_Result_Table")
        rows = [r for r in table.find_all("tr") if r.find("th") is None and r.find_all("td")] if table is not None else []
        result = {"race": race, "entries": [parser._parse_entry_row(r, race_id) for r in rows]}
    soup = BeautifulSoup(html, "html.parser")
    notes: list[str] = []
    extras = _row_extras(soup)
    for e in result["entries"]:
        x = extras.get(e.get("horse_number"))
        if x is None:
            continue
        for key in ("horse_id", "jockey_id"):
            if x[key] is not None:
                e[key] = x[key]
        if x["trainer_name"] is not None:
            e["trainer_name"] = x["trainer_name"]
            e["affiliation"] = x["affiliation"]
    if all(e.get("passing_order") is None for e in result["entries"]):
        rows = corner_table(soup)
        if rows is not None:
            nums = [e["horse_number"] for e in result["entries"] if e.get("horse_number")]
            orders, reason = passing_orders(rows, nums)
            if reason:
                notes.append(f"通過順位: {reason}")
            for e in result["entries"]:
                e["passing_order"] = orders.get(e.get("horse_number"))
    result["race"]["track_code"] = race_id[4:6]
    result["notes"] = notes
    return result


# --- 出馬表(phase51 2.1) ----------------------------------------------------------------------
NAR_SHUTUBA_URL = "https://nar.netkeiba.com/race/shutuba.html?race_id={race_id}"
_POST_TIME = re.compile(r"(\d{1,2}):(\d{2})発走")
_SCRATCH_WORDS = ("取消", "除外")


def parse_nar_shutuba(html: str, race_id: str) -> dict:
    """地方の出馬表 → {"race", "entries", "post_time"(HH:MM か None), "has_chushi"}。中央の parse_shutuba は地方の表を読めないので別に作る。
    予想オッズ・人気は読まない(取得時点・種類が分からない)。取消・除外の馬は scratched = True(実際の取消のページでは未確認)。
    「中止」の表示は発走後の印として has_chushi で返す(取消には数えない、phase51 12章 中6c)。"""
    soup = BeautifulSoup(html, "lxml")
    race = parser._parse_race_header(soup, race_id)
    if race.get("date") is None and soup.title is not None and parser._DATE_PATTERN.search(soup.title.get_text()):
        race["date"] = parser._to_iso_date(soup.title.get_text())
    data01 = soup.find(class_="RaceData01")
    m = _POST_TIME.search(data01.get_text(" ", strip=True)) if data01 is not None else None
    table = soup.find("table", class_="ShutubaTable")
    if table is None:
        table = next((t for t in soup.find_all("table") if t.find("tr", class_="HorseList")), None)
    entries: list[dict] = []
    has_chushi = False
    for tr in (table.find_all("tr", class_="HorseList") if table is not None else []):
        text = tr.get_text(" ", strip=True)
        classes = " ".join(tr.get("class") or [])
        scratched = "Cancel" in classes or any(w in text for w in _SCRATCH_WORDS)
        has_chushi |= "中止" in text
        horse = tr.find(class_="HorseInfo")
        name_el = horse.find(class_="HorseName") if horse is not None else None
        age = tr.find(class_="Age") or tr.find(class_="Barei")
        age_td = age if age is None or age.name == "td" else age.find_parent("td")
        weight_td = age_td.find_next_sibling("td") if age_td is not None else None
        jockey = tr.find("td", class_="Jockey")
        trainer = tr.find("td", class_="Trainer")
        label = trainer.find(class_="LabelGray") if trainer is not None else None
        t_anchor = trainer.find("a") if trainer is not None else None
        j_anchor = jockey.find("a") if jockey is not None else None

        def anchor_id(cell):
            a = cell.find("a", href=True) if cell is not None else None
            mm = _ID_PATTERN.search(a["href"]) if a is not None else None
            return mm.group(1) if mm else None

        frame, number = parser._shutuba_frame_and_number(tr)
        entries.append({
            "race_id": race_id, "post_position": frame, "horse_number": number,
            "horse_name": (name_el or horse).get_text(strip=True) if (name_el or horse) is not None else None,
            "horse_id": anchor_id(horse),
            "sex_age": age.get_text(strip=True) or None if age is not None else None,
            "weight_carried": parser._to_float(weight_td.get_text(strip=True) or None) if weight_td is not None else None,
            "jockey_name": j_anchor.get_text(strip=True) if j_anchor is not None else None,
            "jockey_id": anchor_id(jockey),
            "affiliation": label.get_text(strip=True) if label is not None else None,
            "trainer_name": t_anchor.get_text(strip=True) if t_anchor is not None else None,
            "scratched": scratched,
        })
    active = [e for e in entries if not e["scratched"]]
    parser._validate_shutuba_frames(active, race_id)  # 取消の馬の枠の欠けで全頭の枠を消さないよう、取消を除いて検証する
    return {"race": race, "entries": entries, "post_time": f"{int(m.group(1)):02d}:{m.group(2)}" if m else None,
            "has_chushi": has_chushi}


# --- 取得と保存 -------------------------------------------------------------------------------


def discover_nar_race_ids(list_html: str, date: str) -> tuple[list[str], list[str]]:
    """一覧ページ → (対象の race_id, 除外した race_id)。地方の場で、月日が開催日と一致するものだけ(4.1 中5)。"""
    ids = list(dict.fromkeys(_RACE_ID_PATTERN.findall(list_html)))
    keep, skipped = [], []
    for rid in ids:
        (keep if (is_nar_race_id(rid) and rid[:4] == date[:4] and rid[6:10] == date[4:8]) else skipped).append(rid)
    return keep, skipped


def fetch_and_store_nar_race(race_id: str, fetcher, cache, conn: sqlite3.Connection, known_date: str) -> dict:
    """1レースを取得(キャッシュ優先)・検証・保存する。戻り値: {"status": "stored"|"cancelled", "entries": n, "notes": [...]}。

    判定の順序(4.6 中-A): 403・Bot 対策(fetcher が例外)→ 中止 → 出走馬1頭以上。異常なページは保存しない。
    """
    from keiba_ai.payouts import parse_payouts, replace_payouts_for_race

    url = NAR_RESULT_URL.format(race_id=race_id)
    html = cache.get(url)
    fresh = html is None
    if fresh:
        html = fetcher.get(url).text
    result = parse_nar_race_result(html, race_id)
    entries = result["entries"]
    if entries and is_cancelled_page(html, entries):
        if fresh:
            cache.put_provisional(url, html)
        return {"status": "cancelled", "entries": len(entries), "notes": result["notes"]}
    if not entries or all(e.get("finish_position") is None for e in entries):
        raise NarPageError(f"race_id={race_id}: 出走馬・着順を確認できない(保存しない)")
    if fresh:
        cache.put_provisional(url, html)
    result["race"]["date"] = known_date
    storage.insert_race(conn, result["race"])
    for e in entries:
        storage.insert_entry(conn, e)
    rows = parse_payouts(html, race_id)
    if rows:
        replace_payouts_for_race(conn, race_id, rows)
    conn.commit()
    return {"status": "stored", "entries": len(entries), "notes": result["notes"], "payouts": len(rows)}
