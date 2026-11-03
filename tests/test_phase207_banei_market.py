"""phase207 ばんえいの市場の物差し(scripts/phase207_banei_market.py)。合成のデータと合成の DB だけ。"""
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import phase207_banei_market as p207  # noqa: E402
from db_window_nar import NAR_LIMIT  # noqa: E402


def test_window_keeps_2026_unread():
    assert p207.WIN == ("2023-10-01", "2025-12-31")
    assert p207.WIN[1] < "2026-01-01" < NAR_LIMIT


@pytest.mark.parametrize("html,want", [
    ('<span class="Item04">/ 水分量:1.6</span>', 1.6),
    ("水分量：10.2", 10.2),
    ("水分量: 3", 3.0),
    ("天候:曇", None),
    (None, None),
])
def test_parse_moisture(html, want):
    assert p207.parse_moisture(html) == want


def test_bands():
    assert p207.odds_band(1.0) == "1.0-1.9"
    assert p207.odds_band(1.99) == "1.0-1.9"
    assert p207.odds_band(2.0) == "2.0-2.9"
    assert p207.odds_band(49.9) == "20-49.9"
    assert p207.odds_band(50.0) == "50+"
    cuts = [1.0, 2.0, 3.0]
    assert [p207.moisture_band(m, cuts) for m in (0.5, 1.0, 1.5, 2.0, 2.5, 3.5)] == ["Q1", "Q1", "Q2", "Q2", "Q3", "Q4"]
    assert p207.pop_group(3) == "1-3" and p207.pop_group(4) == "4+"


def test_harville_uniform():
    w, t3 = p207.harville_fav(np.full(5, 0.2))
    assert w == pytest.approx(0.2)
    assert t3 == pytest.approx(0.6)


def _race(rid: str, d: str):
    # (馬番, 着順, 単勝オッズ, 人気)。1 番人気(馬番 3)が勝ち、2 着 1、3 着 5
    rows = [(1, 2, 3.0, 2), (2, 4, 5.0, 3), (3, 1, 1.8, 1), (4, 5, 12.0, 4), (5, 3, 30.0, 5)]
    pay = {"単勝": {"3": 180}, "複勝": {"3": 110, "1": 130, "5": 400}, "ワイド": {"1-3": 220, "3-5": 900, "1-5": 1500},
           "馬連": {"1-3": 300}, "馬単": {"3-1": 450}, "3連複": {"1-3-5": 2500}, "3連単": {"3-1-5": 8000}}
    return (rid, d, rows, pay)


def test_tally_toy():
    races = [_race("202365100101", "2023-10-01"), _race("202365100102", "2023-10-01"),
             ("202365100103", "2023-10-01", [(1, 1, 2.0, 1)], {"単勝": {"1": 200}, "複勝": {"1": 100}})]  # 5 頭未満は除く
    out = p207.tally(races, {"202365100101": 1.6, "202365100102": None}, [1.0, 2.0, 3.0])
    assert out["races_used"] == 2 and out["races_skipped"] == 1
    assert out["max_date"] == "2023-10-01"
    # 1 番人気の単勝 1 点: 2 レースとも 180 円
    assert out["forms"]["win1"]["roi"] == pytest.approx(1.8)
    assert out["forms"]["wide12"]["roi"] == pytest.approx(2.2)
    assert out["forms"]["quin1_234"]["roi"] == pytest.approx(1.0)  # 3 点で 300 円
    assert out["forms"]["tri123"]["roi"] == pytest.approx(0.0)  # 人気の順は 3→1→2 で外れ
    assert out["forms"]["trio1_2345"]["roi"] == pytest.approx(2500 / 600, abs=1e-4)  # 6 点の中に 1-3-5(summarize は 4 桁に丸める)
    # 単勝オッズの帯 1.0-1.9 は 2 頭 2 勝
    assert out["odds_bands"]["1.0-1.9"]["actual_over_market"]["actual"] == 2
    assert out["odds_bands"]["1.0-1.9"]["win_roi"]["roi"] == pytest.approx(1.8)
    assert out["pop_bands"]["1"]["place_roi"]["roi"] == pytest.approx(1.1)
    assert out["fav_vs_harville"]["win"]["actual"] == 2
    # 水分: 1 レースだけ値があり Q2、もう 1 レースは値なし
    assert out["moisture"]["races_without_moisture"] == 1
    assert list(out["moisture"]["bands"]) == ["Q2"]
    assert out["moisture"]["bands"]["Q2"]["1-3_win"]["n"] == 3


def test_tally_without_moisture_has_no_section():
    out = p207.tally([_race("202630100101", "2024-01-01")])
    assert "moisture" not in out


def test_read_moisture_only_given_ids(tmp_path):
    db = tmp_path / "nar.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE page_cache (cache_key TEXT PRIMARY KEY, content TEXT, status TEXT NOT NULL, stored_at TEXT)")
    for rid, html in (("202365100101", "水分量:1.6"), ("202365100102", "なし"), ("202665010101", "水分量:9.9")):
        con.execute("INSERT INTO page_cache VALUES (?, ?, 'confirmed', '')", (p207.NAR_RESULT_URL.format(race_id=rid), html))
    con.commit()
    con.close()
    got = p207.read_moisture(["202365100101", "202365100102", "202365100103"], nar_db=db)
    assert got == {"202365100101": 1.6, "202365100102": None, "202365100103": None}


def test_refuses_existing_output(tmp_path, monkeypatch):
    out = tmp_path / "market.json"
    out.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(p207, "OUT", out)
    with pytest.raises(SystemExit):
        p207.main([])
