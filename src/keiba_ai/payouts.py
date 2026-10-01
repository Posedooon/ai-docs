"""結果ページ(result.html)の払戻表パーサと、payoutsテーブルの構築
(reports/phase3b_design.md 5節・8節 R8)。

払戻表の実構造(2026-10-02、キャッシュ済み実ページで確認):
- <table class="Payout_Detail_Table"> の各 <tr class="Tansho|Fukusho|Wakuren|Umaren|Wide|Umatan|Fuku3|Tan3">
- 単勝・複勝: td.Result 内の <div><span>馬番</span></div>(空spanは無視)。1馬番=1組
- その他: td.Result 内の <ul> 1つが1組(<li><span>番号</span></li>)
- td.Payout: "810円<br/>390円<br/>800円" のように組の順に並ぶ
- td.Ninki: <span>12人気</span> が組の順に並ぶ
"""

from __future__ import annotations

import html
import logging
import re
import sqlite3

from bs4 import BeautifulSoup, Tag

logger = logging.getLogger(__name__)

# netkeibaの行class → 券種名(payouts.bet_type に保存する値)
BET_TYPE_BY_ROW_CLASS: dict[str, str] = {
    "Tansho": "単勝",
    "Fukusho": "複勝",
    "Wakuren": "枠連",
    "Umaren": "馬連",
    "Wide": "ワイド",
    "Umatan": "馬単",
    "Fuku3": "3連複",
    "Tan3": "3連単",
}
# 着順の順序に意味がある券種(組番を並べ替えない)
ORDERED_BET_TYPES = frozenset({"馬単", "3連単"})

_YEN_PATTERN = re.compile(r"([\d,]+)円")
_NINKI_PATTERN = re.compile(r"([\d,]+)人気")


def combination_key(numbers: list[int], bet_type: str) -> str:
    """組番の正規表現: 馬単・3連単はその順、それ以外は昇順で '-' 連結。"""
    ordered = numbers if bet_type in ORDERED_BET_TYPES else sorted(numbers)
    return "-".join(str(n) for n in ordered)


def _combinations_in_cell(cell: Tag) -> list[list[int]]:
    uls = cell.find_all("ul")
    if uls:
        combos = []
        for ul in uls:
            numbers = [int(s.get_text(strip=True)) for s in ul.find_all("span") if s.get_text(strip=True).isdigit()]
            if numbers:
                combos.append(numbers)
        return combos
    return [[int(s.get_text(strip=True))] for s in cell.find_all("span") if s.get_text(strip=True).isdigit()]


def parse_payouts(html: str, race_id: str) -> list[dict]:
    """払戻表から payouts 行(dict)のリストを返す。表が無ければ空リスト。"""
    soup = BeautifulSoup(html, "lxml")
    rows: list[dict] = []
    for table in soup.find_all("table", class_="Payout_Detail_Table"):
        for tr in table.find_all("tr"):
            classes = tr.get("class") or []
            bet_type = next((BET_TYPE_BY_ROW_CLASS[c] for c in classes if c in BET_TYPE_BY_ROW_CLASS), None)
            if bet_type is None:
                continue
            result_cell = tr.find("td", class_="Result")
            payout_cell = tr.find("td", class_="Payout")
            ninki_cell = tr.find("td", class_="Ninki")
            if result_cell is None or payout_cell is None:
                continue
            combos = _combinations_in_cell(result_cell)
            yens = [int(m.replace(",", "")) for m in _YEN_PATTERN.findall(payout_cell.get_text(" "))]
            ninkis = [int(m.replace(",", "")) for m in _NINKI_PATTERN.findall(ninki_cell.get_text(" "))] if ninki_cell else []
            if len(combos) != len(yens):
                logger.warning(
                    "race_id=%s %s: 組数(%d)と払戻額の数(%d)が一致しません。この券種は保存しません。",
                    race_id, bet_type, len(combos), len(yens),
                )
                continue
            for i, (numbers, yen) in enumerate(zip(combos, yens)):
                rows.append(
                    {
                        "race_id": race_id,
                        "bet_type": bet_type,
                        "combination": combination_key(numbers, bet_type),
                        "payout_yen": yen,
                        "popularity_rank": ninkis[i] if i < len(ninkis) else None,
                    }
                )
    return rows


def replace_payouts_for_race(conn: sqlite3.Connection, race_id: str, rows: list[dict]) -> None:
    """レース単位で DELETE → INSERT を1トランザクションで行う(冪等、R8)。"""
    with conn:
        conn.execute("DELETE FROM payouts WHERE race_id = ?", (race_id,))
        conn.executemany(
            "INSERT OR REPLACE INTO payouts (race_id, bet_type, combination, payout_yen, popularity_rank) "
            "VALUES (:race_id, :bet_type, :combination, :payout_yen, :popularity_rank)",
            rows,
        )


_DATA02_PATTERN = re.compile(r'class="RaceData02"[^>]*>(.*?)</div>', re.S)


def extract_conditions(page: str) -> str | None:
    """RaceData02 の文字列(年齢・クラス条件)を正規表現で軽量に取り出す。"""
    match = _DATA02_PATTERN.search(page)
    if not match:
        return None
    text = html.unescape(re.sub(r"<[^>]+>", " ", match.group(1)))  # &nbsp; 等を文字に戻す
    text = re.sub(r"\s+", " ", text).strip()
    return text or None


def build_payouts_from_cache(conn: sqlite3.Connection, url_template: str) -> dict[str, int]:
    """page_cache 内の result.html から、races に存在する全レースの payouts と
    races.conditions(未設定の場合のみ)を構築する(ネットワーク不要)。"""
    stats = {"races": 0, "rows": 0, "no_cache": 0, "no_table": 0, "conditions_filled": 0}
    race_ids = [r[0] for r in conn.execute("SELECT race_id FROM races ORDER BY race_id").fetchall()]
    for race_id in race_ids:
        row = conn.execute(
            "SELECT content FROM page_cache WHERE cache_key = ?", (url_template.format(race_id=race_id),)
        ).fetchone()
        if row is None:
            stats["no_cache"] += 1
            continue
        conditions = extract_conditions(row[0])
        if conditions:
            with conn:
                cur = conn.execute(
                    "UPDATE races SET conditions = ? WHERE race_id = ? AND (conditions IS NULL OR conditions != ?)",
                    (conditions, race_id, conditions),
                )
            stats["conditions_filled"] += cur.rowcount
        rows = parse_payouts(row[0], race_id)
        if not rows:
            # 払戻表が無い/パースできない場合も古い行を残さない(レビュー指摘7)
            replace_payouts_for_race(conn, race_id, [])
            stats["no_table"] += 1
            continue
        replace_payouts_for_race(conn, race_id, rows)
        stats["races"] += 1
        stats["rows"] += len(rows)
    logger.info("payouts構築: %s", stats)
    return stats
