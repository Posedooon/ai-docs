import logging
from pathlib import Path

import pytest

from keiba_ai import parser

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def _load_fixture(name: str) -> str:
    return (FIXTURES_DIR / name).read_text(encoding="utf-8")


# --- parse_race_result: race情報 -----------------------------------------


def test_parse_race_result_extracts_race_info():
    html = _load_fixture("race_result_sample.html")
    result = parser.parse_race_result(html, race_id="R001")

    race = result["race"]
    assert race["race_id"] == "R001"
    assert race["race_name"] == "架空杯(テスト3歳未勝利)"
    assert race["surface"] == "芝"
    assert race["distance_m"] == 1600
    assert race["direction"] == "左"
    assert race["weather"] == "晴"
    assert race["track_condition"] == "良"
    assert race["head_count"] == 16
    assert race["date"] == "2024-05-01"


def test_parse_race_result_extracts_entries():
    html = _load_fixture("race_result_sample.html")
    result = parser.parse_race_result(html, race_id="R001")

    entries = result["entries"]
    assert len(entries) == 2

    first = entries[0]
    assert first["race_id"] == "R001"
    assert first["finish_position"] == 1
    assert first["post_position"] == 1
    assert first["horse_number"] == 3
    assert first["horse_name"] == "テストホースアルファ"
    assert first["horse_id"] == "2021999001"
    assert first["sex_age"] == "牡3"
    assert first["weight_carried"] == 55.0
    assert first["jockey_name"] == "架空一郎"
    assert first["jockey_id"] == "00901"
    assert first["time"] == pytest.approx(95.2)
    assert first["margin"] is None  # 1着は着差なし
    assert first["passing_order"] == "3-3-2-1"
    assert first["final_3f"] == 33.5
    assert first["win_odds"] == 3.5
    assert first["popularity"] == 1
    assert first["body_weight"] == 480
    assert first["body_weight_diff"] == 2
    assert first["trainer_name"] == "架空太郎"
    assert first["affiliation"] == "東"


def test_parse_race_result_treats_double_asterisk_as_missing():
    """`**`マスクされた値は欠損(None)として扱う(data_spec.md 3節)。"""
    html = _load_fixture("race_result_sample.html")
    result = parser.parse_race_result(html, race_id="R001")

    second = result["entries"][1]
    assert second["body_weight"] == 446
    assert second["body_weight_diff"] is None
    assert second["margin"] == "クビ"


def test_parse_race_result_handles_missing_key_field_defensively(caplog):
    """finish_position列自体が欠けていても例外を投げずNoneを設定し、警告を出す。"""
    html = _load_fixture("race_result_missing_fields.html")
    with caplog.at_level(logging.WARNING):
        result = parser.parse_race_result(html, race_id="R002")

    entries = result["entries"]
    assert len(entries) == 1
    assert entries[0]["finish_position"] is None
    assert entries[0]["horse_name"] == "テストホースチャーリー"
    assert any("finish_position" in message for message in caplog.messages)


def test_parse_race_result_race_info_defensive_when_header_missing(caplog):
    with caplog.at_level(logging.WARNING):
        result = parser.parse_race_result("<html><body></body></html>", race_id="R003")

    assert result["race"]["race_id"] == "R003"
    assert result["race"]["race_name"] is None
    assert result["entries"] == []


def test_parse_race_result_real_site_dirt_race_surface_is_recognized():
    """実サイト(netkeiba)はダート戦を「ダート」ではなく省略形「ダ」で表示する
    (例: "09:45発走 / ダ1200m (右) / 天候:雨 / 馬場:重")。これを認識できないと
    ダート戦全てでsurface/distance_m/directionがNoneになるバグが過去にあった
    (2026-10-01、実データ診断で発見)。"""
    html = """
    <html><body>
      <div class="RaceName">テストダート戦</div>
      <div class="RaceData01">09:45発走 / ダ1200m (右) / 天候:雨 / 馬場:重</div>
      <div class="RaceData02">1回テスト1日目 3歳未勝利 サラ系 16頭</div>
    </body></html>
    """
    result = parser.parse_race_result(html, race_id="R004")

    race = result["race"]
    assert race["surface"] == "ダート"
    assert race["distance_m"] == 1200
    assert race["direction"] == "右"
    assert race["weather"] == "雨"
    assert race["track_condition"] == "重"
    assert race["head_count"] == 16


def test_parse_real_site_racedata01_without_parentheses():
    """2026-10-31 からの出馬表の表記(括弧なし・天候はアイコン・「予報」)。芝/ダ・距離・回りと、
    予報の馬場は読む(ユーザー 10/31)。予報の天候は読まない。"""
    html = """
    <html><body>
      <div class="RaceName">テスト戦</div>
      <div class="RaceData01">
      14:55発走 /<!-- <span class="Turf"> --><span> 芝1600m</span> 左 B
      / <span>予報</span><span class="Icon_Weather02 Icon_W01" title="晴"></span>
      <span class="Item03"> 良</span>
      <span class="Item05">/ 直線：弱横風</span>
      </div>
      <div class="RaceData02">4回東京9日目 3歳以上1勝クラス 11頭</div>
    </body></html>
    """
    race = parser.parse_shutuba(html, race_id="R010")["race"]
    assert (race["surface"], race["distance_m"], race["direction"]) == ("芝", 1600, "左")
    assert race["weather"] is None and race["track_condition"] == "良"
    dirt = parser.parse_shutuba(html.replace("芝1600m</span> 左 B", "ダ1400m</span> 左").replace("> 良<", "> 稍<"),
                                race_id="R011")["race"]
    assert (dirt["surface"], dirt["distance_m"], dirt["direction"], dirt["track_condition"]) == ("ダート", 1400, "左", "稍重")


def test_parse_real_site_result_page_new_format():
    """2026-10-31 からの結果のページ: 天候はアイコンの title、馬場は「/ 良 /」。"""
    html = """
    <html><body>
      <div class="RaceName">テスト戦</div>
      <div class="RaceData01">
      09:50発走 /<!-- <span class="Turf"> --><span> ダ1600m</span> 左

      / <span class="Icon_Weather02 Icon_W01" role="img" aria-label="晴" title="晴"></span>
      <span class="Item04"> 不</span>
      <span class="Item05">/ 直線：弱横風</span>
      </div>
      <div class="RaceData02">4回東京9日目 2歳未勝利 16頭</div>
    </body></html>
    """
    race = parser.parse_race_result(html, race_id="R012")["race"]
    assert (race["surface"], race["distance_m"], race["direction"]) == ("ダート", 1600, "左")
    assert (race["weather"], race["track_condition"]) == ("晴", "不良")


# --- parse_shutuba(出馬表、発走前) -----------------------------------------


_SHUTUBA_HTML = """
<html><body>
  <div class="RaceName">テストオープン特別</div>
  <div class="RaceData01">15:45発走 / 芝1800m (左 A)</div>
  <div class="RaceData02">4回 東京 2日目 サラ系3歳以上 17頭</div>
  <table class="Shutuba_Table RaceTable01 ShutubaTable">
    <tr><th class="Waku">枠</th><th class="Umaban">馬番</th></tr>
    <tr class="HorseList" id="tr_1">
      <td class="Waku Txt_C"></td>
      <td class="Umaban Txt_C"></td>
      <td class="HorseInfo"><a href="https://db.netkeiba.com/horse/2023105311">テストホース</a></td>
      <td class="Barei Txt_C">牡3</td>
      <td class="Txt_C">55.0</td>
      <td class="Jockey"><a href="https://db.netkeiba.com/jockey/result/recent/01163/">坂井</a></td>
      <td class="Trainer"><span class="Label2">栗東</span><a href="https://db.netkeiba.com/trainer/result/recent/01061/">友道</a></td>
      <td class="Weight"></td>
      <td class="Txt_R Popular">---.-</td>
      <td class="Popular Popular_Ninki Txt_C">**</td>
    </tr>
  </table>
</body></html>
"""


def _shutuba_with_rows(rows: list[tuple[str, str, str, str]]) -> str:
    """実サイト形式(枠確定後): 枠番セル class="Waku{n}"、馬番セル class="Umaban{枠}"(文字=馬番)。"""
    body = "".join(
        f'<tr class="HorseList"><td class="{wc} Txt_C"><span>{wt}</span></td><td class="{uc} Txt_C">{ut}</td>'
        f'<td class="HorseInfo"><a href="https://db.netkeiba.com/horse/20231{i:05d}">馬{i}</a></td></tr>'
        for i, (wc, wt, uc, ut) in enumerate(rows)
    )
    return ('<html><body><div class="RaceData01">15:45発走 / 芝1800m (左 A)</div>'
            '<table class="Shutuba_Table"><tr><th class="Waku">枠</th><th class="Umaban">馬番</th></tr>'
            f"{body}</table></body></html>")


def test_parse_shutuba_numbered_frame_classes():
    """実サイトの数字付きクラス(Waku1 / Umaban1)から枠番・馬番が取れる(phase8 3.1)。"""
    html = _shutuba_with_rows([("Waku1", "1", "Umaban1", "1"), ("Waku1", "1", "Umaban1", "2"),
                               ("Waku2", "2", "Umaban2", "3")])
    entries = parser.parse_shutuba(html, race_id="S002")["entries"]
    assert [(e["post_position"], e["horse_number"]) for e in entries] == [(1, 1), (1, 2), (2, 3)]


def test_parse_shutuba_frame_mismatch_keeps_number():
    """枠番の表示とクラスが一致しない行は枠番を使わない(全頭の枠番を None)。馬番は残す。"""
    html = _shutuba_with_rows([("Waku1", "1", "Umaban1", "1"), ("Waku2", "3", "Umaban2", "2")])
    entries = parser.parse_shutuba(html, race_id="S003")["entries"]
    assert [e["post_position"] for e in entries] == [None, None]
    assert [e["horse_number"] for e in entries] == [1, 2]


def test_parse_shutuba_frame_not_monotonic_is_dropped():
    html = _shutuba_with_rows([("Waku2", "2", "Umaban2", "1"), ("Waku1", "1", "Umaban1", "2")])
    entries = parser.parse_shutuba(html, race_id="S004")["entries"]
    assert [e["post_position"] for e in entries] == [None, None]
    assert [e["horse_number"] for e in entries] == [1, 2]


def test_parse_shutuba_prefix_classes_not_matched():
    """前方一致はしない(Waku10 や WakuX のようなクラスは枠番として扱わない)。"""
    html = _shutuba_with_rows([("Waku10", "1", "UmabanX", "1")])
    entry = parser.parse_shutuba(html, race_id="S005")["entries"][0]
    assert entry["post_position"] is None
    assert entry["horse_number"] is None


def test_parse_shutuba_extracts_race_info():
    result = parser.parse_shutuba(_SHUTUBA_HTML, race_id="S001")

    race = result["race"]
    assert race["race_id"] == "S001"
    assert race["surface"] == "芝"
    assert race["distance_m"] == 1800
    assert race["direction"] == "左"
    assert race["head_count"] == 17


def test_parse_shutuba_extracts_known_pre_race_fields():
    """斤量・馬名・馬ID・騎手・調教師・性齢は発走前でも確定しているため取得できる。"""
    result = parser.parse_shutuba(_SHUTUBA_HTML, race_id="S001")

    entries = result["entries"]
    assert len(entries) == 1
    entry = entries[0]
    assert entry["horse_name"] == "テストホース"
    assert entry["horse_id"] == "2023105311"
    assert entry["sex_age"] == "牡3"
    assert entry["weight_carried"] == 55.0
    assert entry["jockey_name"] == "坂井"
    assert entry["jockey_id"] == "01163"
    assert entry["affiliation"] == "栗東"
    assert entry["trainer_name"] == "友道"


def test_parse_shutuba_unconfirmed_fields_become_none():
    """枠番・馬番・馬体重・単勝オッズ・人気は発走前は未確定(空欄/マスク表示)のため
    Noneになることを確認する(features.py側で中立値にフォールバックする設計)。"""
    result = parser.parse_shutuba(_SHUTUBA_HTML, race_id="S001")

    entry = result["entries"][0]
    assert entry["post_position"] is None
    assert entry["horse_number"] is None
    assert entry["body_weight"] is None
    assert entry["win_odds"] is None
    assert entry["popularity"] is None
    assert entry["finish_position"] is None


# --- parse_horse_profile ---------------------------------------------------


def test_parse_horse_profile_extracts_fields():
    html = _load_fixture("horse_profile_sample.html")
    horse = parser.parse_horse_profile(html, horse_id="2021999001")

    assert horse["horse_id"] == "2021999001"
    assert horse["horse_name"] == "テストホースアルファ"
    assert horse["birth_date"] == "2021-03-01"
    assert horse["sex"] == "牡"
    assert horse["trainer_id"] == "00501"
    assert horse["owner_name"] == "架空商事株式会社"
    assert horse["breeder_name"] == "架空牧場"
    assert horse["origin"] == "テスト地方"
    assert horse["career_record"] == "3戦2勝 [2-1-0-0]"
    assert horse["sire"] == "架空サンデー"
    assert horse["dam"] == "架空フラワー"


def test_parse_horse_profile_defensive_on_missing_fields(caplog):
    with caplog.at_level(logging.WARNING):
        horse = parser.parse_horse_profile("<html><body></body></html>", horse_id="X001")

    assert horse["horse_id"] == "X001"
    assert horse["horse_name"] is None
    assert horse["sire"] is None


# --- check_missing_field_rate ----------------------------------------------


def test_check_missing_field_rate_below_threshold_is_false():
    records = [{"finish_position": 1}, {"finish_position": 2}, {"finish_position": None}]
    assert parser.check_missing_field_rate(records, "finish_position", threshold=0.5) is False


def test_check_missing_field_rate_above_threshold_is_true():
    records = [{"finish_position": None}, {"finish_position": None}, {"finish_position": 1}]
    assert parser.check_missing_field_rate(records, "finish_position", threshold=0.5) is True


def test_check_missing_field_rate_empty_records_is_false():
    assert parser.check_missing_field_rate([], "finish_position", threshold=0.05) is False
