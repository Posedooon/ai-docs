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
