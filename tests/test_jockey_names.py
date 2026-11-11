"""phase265: 出馬表の騎手名を DB の書き方にそろえる部品。"""
import sqlite3
from pathlib import Path

import pytest

from keiba_ai import storage
from keiba_ai.jockey_names import calc_entries, db_jockey_name, unmatched_jockeys

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("raw, want", [
    ("ルメール", "ルメー"), ("Ｃデムーロ", "Ｃデム"), ("Ｍデムーロ", "Ｍデム"), ("プーシャン", "プーシ"),
    ("武豊", "武豊"), ("横山武", "横山武"), ("森", "森"),
    ("▲小林美", "▲小林美"), ("☆ルメール", "☆ルメー"), ("◇藤田菜", "◇藤田菜"), ("△★佐々木大", "△★佐々木"),
    (" ルメール ", "ルメー"), ("", ""), (None, None),
])
def test_db_jockey_name(raw, want):
    assert db_jockey_name(raw) == want


def test_db_jockey_name_is_idempotent():
    for raw in ("ルメール", "▲小林美咲", "Ｃデムーロ", "武豊"):
        once = db_jockey_name(raw)
        assert db_jockey_name(once) == once


def test_calc_entries_copies_and_keeps_original():
    src = [{"horse_number": 1, "jockey_name": "ルメール", "jockey_id": "05339", "trainer_name": "美浦木村"},
           {"horse_number": 2, "jockey_name": None}]
    out = calc_entries(src)
    assert [e["jockey_name"] for e in out] == ["ルメー", None]
    assert src[0]["jockey_name"] == "ルメール"  # 画面と記録に出す側は変えない
    assert out[0] is not src[0] and out[0]["trainer_name"] == "美浦木村" and out[0]["jockey_id"] == "05339"


def _db(rows):
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    for i, (jid, name) in enumerate(rows):
        conn.execute("INSERT INTO entries (race_id, horse_number, jockey_name, jockey_id) VALUES (?,?,?,?)",
                     (f"2026050101{i // 18 + 1:02d}", i % 18 + 1, name, jid))
    return conn


def test_unmatched_jockeys_reports_only_real_mismatch():
    conn = _db([("05339", "ルメー"), ("05339", "ルメー"), ("05339", "Ｃ．ル"), ("01234", "長浜"), ("01234", "長浜")])
    table = {"ルメー": [1, 2], "長浜": [0, 2]}
    entries = [
        {"jockey_name": "ルメール", "jockey_id": "05339"},   # そろえれば表にある → 出さない
        {"jockey_name": "長浜鴻", "jockey_id": "01234"},     # 表に無く、DB では別の名前 → 出す
        {"jockey_name": "長浜鴻", "jockey_id": "01234"},     # 同じ騎手は 1 回だけ
        {"jockey_name": "新人太", "jockey_id": "09999"},     # DB に騎乗なし(初騎乗)→ 出さない
        {"jockey_name": "名無し", "jockey_id": None},        # ID が無い → 出さない
        {"jockey_name": None, "jockey_id": "05339"},
    ]
    assert unmatched_jockeys(conn, entries, table) == [("長浜鴻", "長浜")]


def test_unmatched_jockeys_empty_when_all_found():
    conn = _db([("05339", "ルメー")])
    assert unmatched_jockeys(conn, [{"jockey_name": "ルメール", "jockey_id": "05339"}], {"ルメー": [1, 1]}) == []


# --- cli.predict_race の段: 予想2 で計算する回だけそろえた名前が渡り、A1 の回は出馬表の名前のまま ---

_NAMES = ["ルメール", "Ｃデムーロ", "武豊", "▲小林美咲", "横山武", "長浜鴻太"]


def _shutuba(conditions="4回 東京 2日目 サラ系３歳以上 オープン"):
    rows = "".join(f"""
    <tr class="HorseList">
      <td class="Waku Txt_C"></td><td class="Umaban Txt_C"></td>
      <td class="HorseInfo"><a href="https://db.netkeiba.com/horse/20230000{i:02d}">馬{chr(64 + i)}</a></td>
      <td class="Barei Txt_C">牡3</td><td class="Txt_C">55.0</td>
      <td class="Jockey"><a href="https://db.netkeiba.com/jockey/result/recent/0000{i}/">{name}</a></td>
      <td class="Trainer"><span class="Label2">栗東</span><a href="x">調教師</a></td>
      <td class="Weight"></td><td class="Txt_R Popular">---.-</td><td class="Popular Popular_Ninki Txt_C">**</td>
    </tr>""" for i, name in enumerate(_NAMES, 1))
    return f"""<html><head><title>テスト特別 出馬表 | 2026年10月4日 東京11R</title></head><body>
  <div class="RaceName">テスト特別</div>
  <div class="RaceData01">15:45発走 / 芝1800m (左 A)</div>
  <div class="RaceData02">{conditions} {len(_NAMES)}頭</div>
  <table class="Shutuba_Table">{rows}</table></body></html>"""


class _Fetcher:
    def __init__(self, pages):
        self.pages = pages

    def get(self, url):
        return type("R", (), {"text": self.pages[url]})()


def _v2_artifact(adopted=True):
    from keiba_ai.model_v2 import FEATURE_NAMES, ConditionalLogit, ModelV2Artifact

    model = ConditionalLogit(coef=[0.0] * len(FEATURE_NAMES), mean=[0.0] * len(FEATURE_NAMES),
                             std=[1.0] * len(FEATURE_NAMES), feature_names=list(FEATURE_NAMES), l2=0.1)
    return ModelV2Artifact(model=model.__dict__, adopted=adopted, train_period=("2024-01-01", "2025-01-01"),
                           test_period=("2025-01-02", "2025-06-01"), fitted_at="test")


def _predict(monkeypatch, art, conn=None, conditions=None):
    """predict_race を 1 回呼び、(予想2 の特徴量に渡った騎手名, A1 の特徴量に渡った騎手名, result, prediction) を返す。"""
    from keiba_ai import cli
    from keiba_ai.cache import TwoStageCache
    from keiba_ai.features import FeatureHistory
    from keiba_ai.model_v2 import HorseHistoryV2

    seen_v2: list[list] = []
    seen_a1: list = []
    orig_v2, orig_a1 = HorseHistoryV2.features_for_race, FeatureHistory.get_features

    def spy_v2(self, race, entries, keys):
        seen_v2.append([e.get("jockey_name") for e in entries])
        return orig_v2(self, race, entries, keys)

    def spy_a1(self, key, jockey_name, *args, **kwargs):
        seen_a1.append(jockey_name)
        return orig_a1(self, key, jockey_name, *args, **kwargs)

    monkeypatch.setattr(HorseHistoryV2, "features_for_race", spy_v2)
    monkeypatch.setattr(FeatureHistory, "get_features", spy_a1)
    race_id = "202605040211"
    if conn is None:
        conn = sqlite3.connect(":memory:")
        storage.init_db(conn)
    html = _shutuba(conditions) if conditions else _shutuba()
    result, prediction = cli.predict_race(
        race_id, _Fetcher({cli.NETKEIBA_SHUTUBA_URL.format(race_id=race_id): html}),
        TwoStageCache(sqlite3.connect(":memory:")), conn,
        auto_fetch_odds=False, calibration=None, rules=None, model_v2=art)
    return seen_v2, seen_a1, result, prediction


def test_cli_v2_race_gets_db_style_names(monkeypatch):
    seen_v2, _, result, prediction = _predict(monkeypatch, _v2_artifact(adopted=True))
    assert seen_v2 and all(names == ["ルメー", "Ｃデム", "武豊", "▲小林美", "横山武", "長浜鴻"] for names in seen_v2)
    assert [e["jockey_name"] for e in result["entries"]] == _NAMES  # 画面と記録に出す名前は出馬表のまま
    assert not any("名前の書き方" in n for n in prediction.notices)  # DB に騎乗が無い騎手(初騎乗)は知らせない


def test_cli_a1_race_keeps_shutuba_names(monkeypatch):
    seen_v2, seen_a1, result, _ = _predict(monkeypatch, _v2_artifact(adopted=False))
    assert seen_v2 == []
    assert seen_a1 == _NAMES  # A1 で計算する回は 1 文字も変えない
    assert [e["jockey_name"] for e in result["entries"]] == _NAMES


def test_cli_jump_race_keeps_shutuba_names(monkeypatch):
    """予想2 を採用していても、障害(A1 で参考計算)の回は出馬表の名前のまま。"""
    seen_v2, seen_a1, _, prediction = _predict(monkeypatch, _v2_artifact(adopted=True),
                                               conditions="3回 東京 1日目 障害３歳以上 未勝利")
    assert seen_v2 == []
    assert seen_a1 == _NAMES
    assert not any("名前の書き方" in n for n in prediction.notices)


def test_cli_v2_race_warns_on_real_mismatch(monkeypatch, caplog):
    conn = _db([("00006", "長浜"), ("00006", "長浜"), ("00003", "武豊")])
    with caplog.at_level("WARNING", logger="keiba_ai.cli"):
        _, _, _, prediction = _predict(monkeypatch, _v2_artifact(adopted=True), conn=conn)
    lines = [n for n in prediction.notices if "名前の書き方" in n]
    assert lines == ["騎手 長浜鴻太: 名前の書き方が過去の記録と違うため、騎手の成績を使えていない"]
    assert "確率モデル: v2" not in lines[0]  # jra_live はこの文字列で本命の種類を決める
    assert any("長浜鴻太" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("db_name", ["keiba.db", "keiba_hist.db"])
def test_db_names_do_not_change(db_name):
    """DB の騎手名は、そろえ直しても 1 件も変わらない(一括の予想・過去の再現が今回の直しで動かない前提)。"""
    path = ROOT / db_name
    if not path.exists():
        pytest.skip(f"{db_name} が無い")
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=5)
    try:
        names = [r[0] for r in conn.execute("SELECT DISTINCT jockey_name FROM entries WHERE jockey_name IS NOT NULL")]
    except sqlite3.OperationalError as ex:
        pytest.skip(f"{db_name} を読めない: {ex}")
    finally:
        conn.close()
    assert names
    changed = [n for n in names if db_jockey_name(n) != n]
    assert changed == []
