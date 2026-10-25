"""phase110 前走の大敗(探索)の純粋な関数のテスト。手で作った値だけ。"""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import phase110_big_loss as p110  # noqa: E402


def pv(pos="前", fin="4+", margin=2.0, dist=1600, side="不利"):
    return {"date": "2024-01-01", "pos": pos, "fin": fin, "margin": margin, "dist": dist, "side": side}


MISS = {"missing": True}


def test_margins_winner_zero_ties_and_missing():
    ents = [{"horse_id": "a", "time": 95.0, "finish_position": 1},
            {"horse_id": "b", "time": 95.2, "finish_position": 1},   # 同着の 1着は最も速いタイム
            {"horse_id": "c", "time": 96.5, "finish_position": 5},
            {"horse_id": "d", "time": None, "finish_position": 6},   # タイムなし → 入れない
            {"horse_id": "e", "time": 90.0, "finish_position": None}]  # 着順なし → 入れない
    m = p110.margins(ents)
    assert m["a"] == 0.0 and m["b"] == pytest.approx(0.2) and m["c"] == pytest.approx(1.5)
    assert "d" not in m and "e" not in m
    assert p110.margins([{"horse_id": "c", "time": 96.5, "finish_position": 2}]) == {}  # 1着のタイムが無い


def test_day_bias_excludes_own_race():
    fb = [{"race_id": "r1", "date": "d", "track": "t", "surface": "芝", "resid": 1.0},
          {"race_id": "r2", "date": "d", "track": "t", "surface": "芝", "resid": 3.0},
          {"race_id": "r3", "date": "d", "track": "t", "surface": "ダート", "resid": 5.0},
          {"race_id": "r4", "date": "d", "track": "t", "surface": "芝", "resid": None}]
    b = p110.day_bias(fb)
    assert b["r1"] == pytest.approx(3.0 / (1 + p110.tb.K))
    assert b["r2"] == pytest.approx(1.0 / (1 + p110.tb.K))
    assert b["r3"] is None                                   # 他に resid が無い
    assert b["r4"] == pytest.approx(4.0 / (2 + p110.tb.K))   # 自分は resid なしでも他の 2 つ


def test_side():
    assert p110.side("前", 0.1) == "不利" and p110.side("前", -0.1) == "有利"
    assert p110.side("後", -0.1) == "不利" and p110.side("後", 0.1) == "有利"
    assert p110.side("中", 0.1) is None and p110.side("前", None) is None and p110.side("前", 0) is None


def test_enrich_missing_rules():
    bias = {"R": 0.2}
    res = {("h", "2024-01-01"): ("R", 7, 1.3, 1600), ("h", "2024-02-01"): ("R", 7, None, 1600),
           ("h", "2024-03-01"): ("R", None, 1.3, 1600), ("h", "2024-04-01"): ("R", 7, -0.1, 1600)}
    base = {"date": "2024-01-01", "pos4": 0.0, "hid": "h", "nar": True}
    assert p110.enrich(base, res, bias) == {"date": "2024-01-01", "pos": "前", "fin": "4+", "margin": 1.3, "dist": 1600, "side": "不利"}
    for d in ("2024-02-01", "2024-03-01", "2024-04-01"):          # 着差なし・着順なし・負の着差
        assert p110.enrich({**base, "date": d}, res, bias) == MISS
    assert p110.enrich({**base, "nar": False}, res, bias) == MISS  # 中央の走(転入馬)
    assert p110.enrich(MISS, res, bias) == MISS and p110.enrich(None, res, bias) is None


def test_main_distance_scaled():
    assert p110.j_main(pv(margin=2.0, dist=1600), 9, "D1") is True and p110.j_main(pv(margin=0.99), 9, "D1") is False
    assert p110.j_main(pv(margin=1.0), 9, "D1") is None and p110.j_main(pv(margin=1.99), 9, "D1") is None  # 間は外す
    assert p110.j_main(pv(margin=2.5, dist=2400), 9, "D1") is None    # 2400m: 大敗 ≥ 3.0・小差 < 1.5
    assert p110.j_main(pv(margin=1.4, dist=2400), 9, "D1") is False
    assert p110.j_main(pv(margin=2.5, dist=2400), 9, "D1", scaled=False) is True
    assert p110.j_main(pv(margin=1.5, dist=1200), 9, "D1") is True    # 1200m: 大敗 ≥ 1.5
    assert p110.j_main(pv(margin=2.0), 9, "D1", big=3.0) is None and p110.j_main(pv(margin=3.0), 9, "D1", big=3.0) is True
    assert p110.j_main(pv(fin="2-3"), 9, "D1") is None and p110.j_main(MISS, 9, "D1") is None


def test_d2_and_pop():
    assert p110.j_main(pv(side="不利"), 9, "D2") is True and p110.j_main(pv(side="有利"), 9, "D2") is False
    assert p110.j_main(pv(side=None), 9, "D2") is None and p110.j_main(pv(margin=0.5), 9, "D2") is None
    assert p110.j_main(pv(margin=1.5), 9, "D2") is None   # 間の馬は D2 にも入らない
    assert p110.j_main(pv(), 4, "D1", max_pop=3) is None and p110.j_main(pv(), 3, "D1", max_pop=3) is True


def test_bands():
    assert [p110.margin_band(m) for m in (0.0, 0.49, 0.5, 1.0, 2.0)] == ["<0.5", "<0.5", "0.5-1.0", "1.0-2.0", ">=2.0"]
    assert p110.j_band(pv(fin="1", margin=0.0), 9, "top3") is True and p110.j_band(pv(margin=0.3), 9, "top3") is False
    assert p110.j_band(pv(margin=0.7), 9, "top3") is None
    assert [p110.dist_band(d) for d in (1400, 1401, 2000, 2001)] == ["<=1400", "1401-2000", "1401-2000", ">=2001"]


def test_check_dates_stops_outside():
    with pytest.raises(SystemExit):
        p110.p109.check_dates({"jra_races": "2026-01-05"}, {"jra_races": "2024-12-31"})
