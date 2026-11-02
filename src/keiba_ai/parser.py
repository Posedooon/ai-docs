"""レース結果ページ・馬プロフィールページのパーサ (docs/scraping_design.md 3.3節)。

tests/fixtures/ 配下の合成(架空)フィクスチャに対して検証している
(docs/scraping_design.md 6節: 実データを複製しない合成フィクスチャ方針)。
加えて、実際のnetkeiba結果ページを1件のみ取得し構造検証を行った結果
(2026-09-30、リポジトリメモリ参照)、実サイトはclass名が重複・動的
(例: 同じ"Time"クラスがタイム/着差/上がり3Fの3列で使い回される、
枠番は"Waku8"のような動的トークン)であることが判明した。そのため、
各フィールドは「合成フィクスチャの一意なclass名」を最優先で探し、
見つからない場合は「実サイトの共有class名+出現順インデックス」に
フォールバックする二段構えで抽出する。

防御的パース: 想定フィールドが見つからない場合は例外を投げずNoneを設定し、
警告ログを出す。バッチ全体でのサーキットブレーカー判定は
`check_missing_field_rate` を呼び出し元(スクレイピングバッチ処理)で利用する。
"""

from __future__ import annotations

import logging
import re

from bs4 import BeautifulSoup, Tag

logger = logging.getLogger(__name__)

MASKED_VALUE = "**"

_RACE_DATA_PATTERN = re.compile(
    r"(?P<surface>芝|ダート)(?P<distance>\d+)m\s*\((?P<direction>[左右直線]+)\)\s*/\s*"
    r"天候[:：](?P<weather>[^/]+?)\s*/\s*馬場[:：](?P<condition>[^/]+?)\s*/\s*(?P<head_count>\d+)頭"
)
# 実サイト(netkeiba)のRaceData01は "15:40発走 / 芝1200m (右 外 C) / 天候:曇 / 馬場:稍"
# のような形式(頭数はRaceData02側に別途記載)。
# **重要**: ダート戦は「ダート」ではなく省略形「ダ」で表示される(例: "09:45発走 / ダ1200m (右)
# / 天候:雨 / 馬場:重")。これを見落とすと全ダートレースでsurface/distance_m/directionが
# 常にNoneになる(2026-10-01、実データ診断で発見・修正)。
# 2026-10-31 から出馬表は括弧なし("14:55発走 / 芝1600m 左 B / 予報 良")。括弧は有っても無くても読む。
_REAL_SURFACE_PATTERN = re.compile(r"(?P<surface>芝|ダート|ダ)(?P<distance>\d+)m\s*[\(（]?\s*(?P<direction>[右左直])")
# 実サイトの省略形「ダ」はDB格納時に正式表記「ダート」へ正規化する(芝/ダートの2値に統一)。
_REAL_SURFACE_NORMALIZATION: dict[str, str] = {"ダ": "ダート"}
_REAL_WEATHER_PATTERN = re.compile(r"天候[:：]\s*(?P<weather>\S+?)(?:\s|/|$)")
_REAL_CONDITION_PATTERN = re.compile(r"馬場[:：]\s*(?P<condition>\S+?)\s*$")
_REAL_CONDITION_NEW_PATTERN = re.compile(r"/\s*(?:予報\s*)?(?P<condition>不良|稍重|良|重|稍|不)\s*(?:/|$)")
_REAL_HEAD_COUNT_PATTERN = re.compile(r"(?P<head_count>\d+)頭")
# netkeibaは馬場状態を1文字に省略表示することがある(稍重→稍、不良→不 等)
_TRACK_CONDITION_EXPANSION: dict[str, str] = {"稍": "稍重", "不": "不良"}

_DATE_PATTERN = re.compile(r"(?P<year>\d{4})年(?P<month>\d{1,2})月(?P<day>\d{1,2})日")
_AFFILIATION_PATTERN = re.compile(r"^[\(\uff08]([\u6771\u897f])[\)\uff09]\s*(.*)$")
_BODY_WEIGHT_PATTERN = re.compile(r"^(\d+)\(([+-]?\d+|\*\*)\)$")
# 実サイトのhref例: https://db.netkeiba.com/jockey/result/recent/01174/
# 合成フィクスチャのhref例: /horse/2021999001/
# → パス階層の深さに依らず、末尾の数値セグメントをIDとして抽出する
_ID_FROM_HREF_PATTERN = re.compile(r"/(\d+)/?$")

# フィールド名 → (合成フィクスチャ用の一意class名, 実サイト用の共有class名, 実サイトでの出現順index)
_FIELD_LOOKUP: dict[str, tuple[str, str, int]] = {
    "finish_position": ("finish_position", "Result_Num", 0),
    "post_position": ("post_position", "Num", 0),
    "horse_number": ("horse_number", "Num", 1),
    "sex_age": ("sex_age", "Horse_Info", 1),
    "weight_carried": ("weight_carried", "Jockey_Info", 0),
    "time": ("time", "Time", 0),
    "margin": ("margin", "Time", 1),
    "final_3f": ("final_3f", "Time", 2),
    "popularity": ("popularity", "Odds", 0),
    "win_odds": ("win_odds", "Odds", 1),
    "passing_order": ("passing_order", "PassageRate", 0),
}


def _extract_field_cell(row: Tag, field_name: str) -> Tag | None:
    synthetic_class, real_class, real_index = _FIELD_LOOKUP[field_name]
    cell = row.find(class_=synthetic_class)
    if cell is not None:
        return cell
    candidates = row.find_all(class_=real_class)
    if len(candidates) > real_index:
        return candidates[real_index]
    return None


def _field_text(row: Tag, field_name: str) -> str | None:
    cell = _extract_field_cell(row, field_name)
    if cell is None:
        logger.warning("列 %s が見つかりませんでした(防御的にNoneを設定)", field_name)
        return None
    return cell.get_text(strip=True) or None


def _find_horse_name_cell(row: Tag) -> Tag | None:
    cell = row.find(class_="horse_name")
    if cell is not None:
        return cell
    candidates = row.find_all(class_="Horse_Info")
    return candidates[0] if candidates else None


def _find_jockey_cell(row: Tag) -> Tag | None:
    return row.find(class_="jockey") or row.find(class_="Jockey")


def _find_trainer_cell(row: Tag) -> Tag | None:
    return row.find(class_="trainer") or row.find(class_="Trainer")


def _find_body_weight_cell(row: Tag) -> Tag | None:
    return row.find(class_="body_weight") or row.find(class_="Weight")


def _extract_id_from_anchor(cell: Tag | None) -> str | None:
    if cell is None:
        return None
    anchor = cell.find("a", href=True)
    if anchor is None:
        return None
    match = _ID_FROM_HREF_PATTERN.search(anchor["href"])
    return match.group(1) if match else None


def _to_int(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _to_float(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _parse_time_to_seconds(value: str | None) -> float | None:
    if value is None:
        return None
    match = re.match(r"^(?:(\d+):)?(\d+(?:\.\d+)?)$", value)
    if not match:
        return None
    minutes_str, seconds_str = match.groups()
    minutes = int(minutes_str) if minutes_str else 0
    return minutes * 60 + float(seconds_str)


def _split_trainer(value: str | None) -> tuple[str | None, str | None]:
    if value is None:
        return None, None
    match = _AFFILIATION_PATTERN.match(value)
    if match:
        affiliation, name = match.groups()
        return affiliation, name or None
    return None, value


def _extract_trainer_fields(cell: Tag | None) -> tuple[str | None, str | None]:
    """affiliation(所属)・trainer_name を抽出する。

    実サイトは所属(栗東/美浦等)がclass="Label2"の別要素、調教師名がアンカー内に
    分離されている。合成フィクスチャは"(東)名前"のようなプレーンテキスト1つに
    まとまっているため、Label2要素の有無で経路を切り替える。
    """
    if cell is None:
        return None, None
    label_el = cell.find(class_="Label2")
    if label_el is not None:
        affiliation = label_el.get_text(strip=True) or None
        anchor = cell.find("a")
        name = anchor.get_text(strip=True) if anchor else None
        return affiliation, (name or None)
    text = cell.get_text(strip=True)
    return _split_trainer(text or None)


def _split_body_weight(value: str | None) -> tuple[int | None, int | None]:
    if value is None:
        return None, None
    match = _BODY_WEIGHT_PATTERN.match(value)
    if not match:
        return _to_int(value), None
    weight, diff = match.groups()
    return int(weight), (None if diff == MASKED_VALUE else int(diff))


def _to_iso_date(value: str | None) -> str | None:
    if value is None:
        return None
    match = _DATE_PATTERN.search(value)
    if not match:
        return value
    return "{}-{:02d}-{:02d}".format(
        int(match.group("year")), int(match.group("month")), int(match.group("day"))
    )


def _parse_race_header(soup: BeautifulSoup, race_id: str) -> dict[str, object]:
    race: dict[str, object] = {
        "race_id": race_id,
        "race_name": None,
        "surface": None,
        "distance_m": None,
        "direction": None,
        "weather": None,
        "track_condition": None,
        "head_count": None,
        "date": None,
        "conditions": None,
    }

    header = soup.find(class_="race_header")
    if header is not None:
        _fill_race_header_from_synthetic(race, header, race_id)
        return race

    _fill_race_header_from_real_site(race, soup, race_id)
    return race


def _fill_race_header_from_synthetic(race: dict[str, object], header: Tag, race_id: str) -> None:
    name_cell = header.find(class_="race_name")
    race["race_name"] = name_cell.get_text(strip=True) if name_cell else None

    data_cell = header.find(class_="race_data")
    if data_cell is not None:
        match = _RACE_DATA_PATTERN.search(data_cell.get_text())
        if match:
            race["surface"] = match.group("surface")
            race["distance_m"] = int(match.group("distance"))
            race["direction"] = match.group("direction")
            race["weather"] = match.group("weather")
            race["track_condition"] = match.group("condition")
            race["head_count"] = int(match.group("head_count"))
        else:
            logger.warning("race_data の形式を解析できませんでした(race_id=%s)", race_id)

    date_cell = header.find(class_="race_date")
    if date_cell is not None:
        race["date"] = _to_iso_date(date_cell.get_text())


def _fill_race_header_from_real_site(race: dict[str, object], soup: BeautifulSoup, race_id: str) -> None:
    """実サイト(netkeiba)のRaceName/RaceData01/RaceData02構造からレース情報を抽出する。

    2026-09-30に実ページ1件を検証した結果に基づく。日付情報はこれらの要素には
    含まれないため、呼び出し元(CLI等)が別途補完する必要がある(既知の制約)。
    """
    name_el = soup.find(class_="RaceName")
    if name_el is None:
        logger.warning(
            "race_header/RaceName のいずれも見つかりませんでした(race_id=%s)", race_id
        )
        return
    race["race_name"] = name_el.get_text(strip=True) or None

    data01 = soup.find(class_="RaceData01")
    if data01 is not None:
        text = data01.get_text(" ", strip=True).replace("\xa0", " ")
        text = re.sub(r"\s+", " ", text)

        surface_match = _REAL_SURFACE_PATTERN.search(text)
        if surface_match:
            surface = surface_match.group("surface")
            race["surface"] = _REAL_SURFACE_NORMALIZATION.get(surface, surface)
            race["distance_m"] = int(surface_match.group("distance"))
            race["direction"] = surface_match.group("direction")

        weather_match = _REAL_WEATHER_PATTERN.search(text)
        if weather_match:
            race["weather"] = weather_match.group("weather")
        elif "予報" not in text:
            # 2026-10-31 からの結果のページ: 天候はアイコンの title だけ。出馬表の「予報」の天候は読まない
            icon = data01.find(class_=re.compile(r"Icon_Weather"))
            title = (icon.get("title") or icon.get("aria-label")) if icon is not None else None
            if title:
                race["weather"] = title.strip()
                weather_match = True

        # 旧 "馬場:良"、2026-10-31 からの "/ 良 /"(結果)・"/ 予報 良 /"(出馬表。予報も馬場として使う、ユーザー 10/31)
        condition_match = _REAL_CONDITION_PATTERN.search(text) or _REAL_CONDITION_NEW_PATTERN.search(text)
        if condition_match:
            condition = condition_match.group("condition")
            race["track_condition"] = _TRACK_CONDITION_EXPANSION.get(condition, condition)

        if not (surface_match and weather_match and condition_match):
            logger.warning("RaceData01 の形式を一部解析できませんでした(race_id=%s)", race_id)

    data02 = soup.find(class_="RaceData02")
    if data02 is not None:
        # 年齢・クラス条件(例: "4回 中山 9日目 サラ系３歳以上 オープン ...")。若駒戦・新馬戦の判定用
        race["conditions"] = re.sub(r"\s+", " ", data02.get_text(" ", strip=True)) or None
        head_count_match = _REAL_HEAD_COUNT_PATTERN.search(data02.get_text())
        if head_count_match:
            race["head_count"] = int(head_count_match.group("head_count"))


def _parse_entry_row(row: Tag, race_id: str) -> dict[str, object]:
    horse_name_cell = _find_horse_name_cell(row)
    jockey_cell = _find_jockey_cell(row)
    trainer_cell = _find_trainer_cell(row)

    if horse_name_cell is None:
        logger.warning("horse_name が見つかりませんでした(race_id=%s)", race_id)
    if jockey_cell is None:
        logger.warning("jockey が見つかりませんでした(race_id=%s)", race_id)

    entry: dict[str, object] = {
        "race_id": race_id,
        "finish_position": _to_int(_field_text(row, "finish_position")),
        "post_position": _to_int(_field_text(row, "post_position")),
        "horse_number": _to_int(_field_text(row, "horse_number")),
        "horse_name": horse_name_cell.get_text(strip=True) if horse_name_cell else None,
        "horse_id": _extract_id_from_anchor(horse_name_cell),
        "sex_age": _field_text(row, "sex_age"),
        "weight_carried": _to_float(_field_text(row, "weight_carried")),
        "jockey_name": jockey_cell.get_text(strip=True) if jockey_cell else None,
        "jockey_id": _extract_id_from_anchor(jockey_cell),
        "time": _parse_time_to_seconds(_field_text(row, "time")),
        "margin": _field_text(row, "margin"),
        "passing_order": _field_text(row, "passing_order"),
        "final_3f": _to_float(_field_text(row, "final_3f")),
        "win_odds": _to_float(_field_text(row, "win_odds")),
        "popularity": _to_int(_field_text(row, "popularity")),
    }

    body_weight_cell = _find_body_weight_cell(row)
    body_weight_text = body_weight_cell.get_text(strip=True) if body_weight_cell else None
    body_weight, body_weight_diff = _split_body_weight(body_weight_text)
    entry["body_weight"] = body_weight
    entry["body_weight_diff"] = body_weight_diff

    affiliation, trainer_name = _extract_trainer_fields(trainer_cell)
    entry["affiliation"] = affiliation
    entry["trainer_name"] = trainer_name

    return entry


def _find_data_rows(table: Tag) -> list[Tag]:
    rows = table.find_all("tr", class_="result_row")
    if rows:
        return rows
    rows = table.find_all("tr", class_="HorseList")
    if rows:
        return rows
    # 最終フォールバック: th(見出し)を含まずtdを持つ行をデータ行とみなす
    return [r for r in table.find_all("tr") if r.find("th") is None and r.find_all("td")]


def parse_race_result(html: str, race_id: str) -> dict[str, object]:
    """レース結果ページのHTMLからレース情報と出走馬明細を抽出する。

    戻り値: {"race": {...}, "entries": [...]}
    """
    soup = BeautifulSoup(html, "lxml")
    race = _parse_race_header(soup, race_id)

    table = (
        soup.find("table", id="All_Result_Table")
        or soup.find("table", class_="race_result_table")
        or soup.find("table")
    )
    entries: list[dict[str, object]] = []
    if table is not None:
        rows = _find_data_rows(table)
        entries = [_parse_entry_row(row, race_id) for row in rows]

    return {"race": race, "entries": entries}


# --- shutuba.html(出馬表、発走前)用のパーサ --------------------------------
# result.html(確定済み結果)とはテーブルのclass名が大きく異なるため、
# _FIELD_LOOKUP/_parse_entry_rowとは独立した専用ロジックで抽出する
# (2026-10-02、実ページ1件のみ取得し構造検証済み)。


def _find_shutuba_data_rows(table: Tag) -> list[Tag]:
    return table.find_all("tr", class_="HorseList")


def _shutuba_cell_text(row: Tag, class_name: str) -> str | None:
    cell = row.find(class_=class_name)
    if cell is None:
        return None
    return cell.get_text(strip=True) or None


_SHUTUBA_NUMBERED_CLASS = {"Waku": re.compile(r"^Waku([1-8])$"), "Umaban": re.compile(r"^Umaban([1-8])$")}


def _shutuba_numbered_td(row: Tag, prefix: str) -> tuple[Tag, int] | None:
    """クラス名が `^Waku[1-8]$` / `^Umaban[1-8]$` に完全一致する td と、その数字(前方一致はしない)。"""
    pattern = _SHUTUBA_NUMBERED_CLASS[prefix]
    for cell in row.find_all("td"):
        for cls in cell.get("class") or []:
            m = pattern.match(cls)
            if m is not None:
                return cell, int(m.group(1))
    return None


def _shutuba_frame_and_number(row: Tag) -> tuple[int | None, int | None]:
    """枠番・馬番(phase8 設計 3.1)。

    実サイト(2025年有馬記念の出馬表で確認): 枠番セルは class="Waku3 Txt_C"(文字=枠番)、
    馬番セルは class="Umaban3 Txt_C"(クラスの数字=枠番、文字=馬番)。
    合成フィクスチャ用の完全一致 "Waku"/"Umaban" を優先する。実サイト形式では、
    枠番セルの文字・枠番セルのクラスの数字・馬番セルのクラスの数字がすべて一致した場合のみ枠番を採用する
    (一致しなければ枠番だけ None。馬番は残す)。枠番を馬番から推定することはしない。
    """
    exact_waku, exact_umaban = row.find(class_="Waku"), row.find(class_="Umaban")
    if exact_waku is not None or exact_umaban is not None:
        return (_to_int(exact_waku.get_text(strip=True) or None) if exact_waku is not None else None,
                _to_int(exact_umaban.get_text(strip=True) or None) if exact_umaban is not None else None)
    waku, umaban = _shutuba_numbered_td(row, "Waku"), _shutuba_numbered_td(row, "Umaban")
    number = _to_int(umaban[0].get_text(strip=True) or None) if umaban is not None else None
    frame = None
    if waku is not None:
        text = _to_int(waku[0].get_text(strip=True) or None)
        if text is not None and text == waku[1] and (umaban is None or umaban[1] == text):
            frame = text
        elif text is not None:
            logger.warning("枠番の表示(%r)とクラス名が一致しないため、枠番を使いません", waku[0].get_text(strip=True))
    return frame, number


def _validate_shutuba_frames(entries: list[dict[str, object]], race_id: str) -> None:
    """枠番の検証(推定はしない): 1〜8、馬番順で単調非減少。違反なら全頭の枠番を None に戻す。"""
    numbered = sorted((e for e in entries if e.get("horse_number") is not None), key=lambda e: e["horse_number"])
    frames = [e.get("post_position") for e in numbered]
    known = [f for f in frames if f is not None]
    if not known:
        return
    ok = all(1 <= f <= 8 for f in known) and all(a <= b for a, b in zip(known, known[1:]))
    if ok and len(known) == len(entries):
        return
    if not ok:
        logger.warning("race_id=%s: 枠番が馬番順に並んでいない・範囲外のため、枠番を使いません", race_id)
    else:
        logger.warning("race_id=%s: 枠番が一部の馬でしか取れていないため、枠番を使いません", race_id)
    for e in entries:
        e["post_position"] = None


def _parse_shutuba_entry_row(row: Tag, race_id: str) -> dict[str, object]:
    horse_cell = row.find(class_="HorseInfo")
    jockey_cell = _find_jockey_cell(row)
    trainer_cell = _find_trainer_cell(row)

    if horse_cell is None:
        logger.warning("horse_name が見つかりませんでした(race_id=%s, shutuba)", race_id)
    if jockey_cell is None:
        logger.warning("jockey が見つかりませんでした(race_id=%s, shutuba)", race_id)

    barei_cell = row.find(class_="Barei")
    sex_age = barei_cell.get_text(strip=True) or None if barei_cell else None
    # 斤量セルは専用class名が無く、性齢(Barei)セルの直後の列として位置特定する
    weight_cell = barei_cell.find_next_sibling("td") if barei_cell is not None else None
    weight_carried_text = weight_cell.get_text(strip=True) if weight_cell else None

    affiliation, trainer_name = _extract_trainer_fields(trainer_cell)
    body_weight_cell = _find_body_weight_cell(row)
    body_weight_text = body_weight_cell.get_text(strip=True) if body_weight_cell else None
    body_weight, body_weight_diff = _split_body_weight(body_weight_text or None)
    frame, number = _shutuba_frame_and_number(row)

    return {
        "race_id": race_id,
        "finish_position": None,
        "post_position": frame,
        "horse_number": number,
        "horse_name": horse_cell.get_text(strip=True) if horse_cell else None,
        "horse_id": _extract_id_from_anchor(horse_cell),
        "sex_age": sex_age,
        "weight_carried": _to_float(weight_carried_text),
        "jockey_name": jockey_cell.get_text(strip=True) if jockey_cell else None,
        "jockey_id": _extract_id_from_anchor(jockey_cell),
        "time": None,
        "margin": None,
        "passing_order": None,
        "final_3f": None,
        # 発走前は単勝オッズ・人気がJS/APIによる後差し込みのためマスク("**")や
        # プレースホルダ("---.-")表示のことが多く、_to_float/_to_intが自動的に
        # Noneへフォールバックする。
        # **注意**: この値は取得元・取得時刻・種類(予想/実)が不明のため、predictの
        # EV計算には使わない(reports/phase2_design.md RV-01)。
        "win_odds": _to_float(_shutuba_cell_text(row, "Popular")),
        "popularity": _to_int(_shutuba_cell_text(row, "Popular_Ninki")),
        "affiliation": affiliation,
        "trainer_name": trainer_name,
        "body_weight": body_weight,
        "body_weight_diff": body_weight_diff,
    }


def parse_shutuba(html: str, race_id: str) -> dict[str, object]:
    """出馬表(shutuba.html、発走前)のHTMLからレース情報と出走馬明細を抽出する。

    戻り値: {"race": {...}, "entries": [...]} (parse_race_resultと同じ形)。

    **既知の制約**(2026-10-02、実ページ1件を取得し検証済み): 枠番
    (post_position)・馬番(horse_number)・馬体重(body_weight)・単勝オッズ
    (win_odds)・人気(popularity)は、枠順抽選や当日計量、オッズ変動を
    JavaScript/APIで後から差し込んで表示する設計のページのため、静的HTMLの
    取得時点では値が確定しておらずNoneになることが多い(発走が近づき
    ページが更新されれば値が入る可能性はあるが未検証)。馬名・馬ID・騎手・
    調教師・性齢・斤量は事前に確定しているため取得できる。
    features.FeatureHistory側はpost_position等がNoneでも該当特徴量が中立値
    (DEFAULT_SCORE)にフォールバックする設計のため、本制約があっても予想自体は
    可能(track_bias等の精度は多少落ちる)。
    """
    soup = BeautifulSoup(html, "lxml")
    race = _parse_race_header(soup, race_id)

    # 開催日: 実ページの<title>に「毎日王冠(G2) 出馬表 | 2026年10月4日 東京11R ...」の
    # 形で含まれる(2026-10-02、実ページのキャッシュで確認)。取れなければNoneのまま
    # (呼び出し側で「確認できない」として扱う。今日の日付で代用しない)。
    if race.get("date") is None and soup.title is not None:
        title_text = soup.title.get_text()
        if _DATE_PATTERN.search(title_text):
            race["date"] = _to_iso_date(title_text)

    table = soup.find("table", class_="Shutuba_Table") or soup.find("table")
    entries: list[dict[str, object]] = []
    if table is not None:
        rows = _find_shutuba_data_rows(table)
        entries = [_parse_shutuba_entry_row(row, race_id) for row in rows]
        _validate_shutuba_frames(entries, race_id)

    return {"race": race, "entries": entries}


PROFILE_LABEL_MAP: dict[str, str] = {
    "生年月日": "birth_date",
    "性別": "sex",
    "調教師": "trainer_name",
    "馬主": "owner_name",
    "生産者": "breeder_name",
    "産地": "origin",
    "通算成績": "career_record",
    "父": "sire",
    "母": "dam",
}


def parse_horse_profile(html: str, horse_id: str) -> dict[str, object]:
    """馬プロフィールページのkey-value表からプロフィール情報を抽出する。"""
    soup = BeautifulSoup(html, "lxml")
    profile: dict[str, object] = {
        "horse_id": horse_id,
        "horse_name": None,
        "birth_date": None,
        "sex": None,
        "trainer_id": None,
        "trainer_name": None,
        "owner_name": None,
        "breeder_name": None,
        "origin": None,
        "career_record": None,
        "sire": None,
        "dam": None,
    }

    name_el = soup.find(class_="horse_name")
    if name_el is not None:
        profile["horse_name"] = name_el.get_text(strip=True)
    else:
        logger.warning("horse_name が見つかりませんでした(horse_id=%s)", horse_id)

    for row in soup.find_all("tr"):
        cells = row.find_all(["th", "td"])
        if len(cells) < 2:
            continue
        label = cells[0].get_text(strip=True)
        field_name = PROFILE_LABEL_MAP.get(label)
        if not field_name:
            continue

        value_cell = cells[1]
        text = value_cell.get_text(strip=True)
        value: str | None = None if text == MASKED_VALUE else text
        if field_name == "birth_date":
            value = _to_iso_date(value)
        profile[field_name] = value

        if field_name == "trainer_name":
            trainer_id = _extract_id_from_anchor(value_cell)
            if trainer_id:
                profile["trainer_id"] = trainer_id

    return profile


def check_missing_field_rate(records: list[dict], field_name: str, threshold: float) -> bool:
    """フィールドの欠損率が閾値を超えているかを判定する(scraping_design.md 5節)。

    バッチ処理側でこの結果がTrueの場合、サイト構造変化の疑いとして処理を
    中断しアラートすることを想定する。
    """
    if not records:
        return False
    missing = sum(1 for record in records if record.get(field_name) is None)
    return (missing / len(records)) > threshold
