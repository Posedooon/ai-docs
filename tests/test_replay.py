"""隊列リプレイ(replay.py)のテスト。データはテスト専用の合成値。"""

import json
import sqlite3

import pytest

from keiba_ai import storage
from keiba_ai.replay import build_replay_data, margin_to_lengths, render_html


@pytest.mark.parametrize("text, expected", [
    ("ハナ", 0.1), ("アタマ", 0.2), ("クビ", 0.3), ("1/2", 0.5), ("3/4", 0.75), ("1", 1.0),
    ("1.1/4", 1.25), ("2.1/2", 2.5), ("大", 10.0), ("同着", 0.0), (None, None), ("??", None),
])
def test_margin_to_lengths(text, expected):
    assert margin_to_lengths(text) == expected


def _db():
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    storage.insert_race(conn, {"race_id": "R1", "race_name": "テストS", "date": "2026-01-01", "surface": "芝", "distance_m": 1200})
    rows = [(1, 1, "A", "1-1", 1, None), (2, 1, "B", "3-2", 2, "クビ"), (3, 2, "C", "2-3", 3, "1/2"), (4, 2, "D", "4-4", 3, "同着"),
            (5, 3, "E", None, None, None)]  # E は取消(通過順・着順なし)
    for num, frame, name, po, pos, margin in rows:
        storage.insert_entry(conn, {"race_id": "R1", "horse_number": num, "post_position": frame, "horse_name": name,
                                    "passing_order": po, "finish_position": pos, "margin": margin})
    return conn


def test_build_replay_data_corners_and_cumulative_gaps():
    d = build_replay_data(_db(), "R1")
    assert d["corner_labels"] == ["3コーナー", "4コーナー"]
    by = {h["num"]: h for h in d["horses"]}
    assert by[1]["finish_gap"] == 0.0
    assert by[2]["finish_gap"] == pytest.approx(0.3)
    assert by[3]["finish_gap"] == pytest.approx(0.8)
    assert by[4]["finish_gap"] == pytest.approx(0.8)  # 同着は同じ位置
    assert by[2]["corners"] == [3, 2]
    assert by[5]["corners"] == [] and by[5]["finish_gap"] is None


def test_render_html_embeds_data_and_title():
    html = render_html(build_replay_data(_db(), "R1"))
    assert "<title>テストS 隊列リプレイ</title>" in html
    start = html.index("const DATA = ") + len("const DATA = ")
    data = json.loads(html[start:html.index(";\n", start)])
    assert data["race"]["name"] == "テストS"


def test_missing_race_raises():
    with pytest.raises(ValueError):
        build_replay_data(_db(), "NOPE")
