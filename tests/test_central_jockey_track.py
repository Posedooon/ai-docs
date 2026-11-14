"""phase281 中央の騎手の札(設計 reports/phase281_central_jockey_track_design.md)。4 本。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import central_jockey_track as cjt  # noqa: E402
import site_central_jockey as scj  # noqa: E402
import site_race  # noqa: E402


def _rows(jid: str, n: int, top3: int, track: str = "05", date: str = "2024-05-01", surface: str = "芝"):
    """騎手 jid が 3 番人気で n 騎乗し、top3 回 3 着内。"""
    return [(date, track, surface, jid, jid, 1 if i < top3 else 9, 3) for i in range(n)]


def _field():
    """基準になる大勢の騎手: 3 番人気の 3着内率は 28〜32%、騎手ごとの差のばらつきは実際に近い約 1pt。"""
    rows = []
    for j in range(40):
        rows += _rows(f"B{j:02d}", 4000, 1120 + (j % 17) * 10)
    return rows


def test_few_rides_do_not_reach_tag_even_with_big_raw_gap():
    """縮め(shrink)を外して生の差で選ぶようにしたら落ちる: 20 騎乗で +30pt の組は札に届かず、3,000 騎乗で +5pt の組は届く。"""
    rows = _field() + _rows("FEW", 20, 12) + _rows("MANY", 3000, 1050)
    cs = cjt.cells(cjt.usable(rows))
    _, eb = cjt.shrink(cs)
    tags = cjt.tagged(cs, eb).get("05", {})
    assert cs[("05", "FEW")]["ex"] > 0.25 and "FEW" not in tags
    assert tags["MANY"]["sign"] == 1


def test_holdout_dates_and_jump_races_are_not_counted():
    """窓・面の絞りを外したら落ちる: 2026-01 以降(取り置き)と障害(surface が空)の行は数えに入らない。"""
    rows = (_rows("A", 5, 5) + _rows("A", 7, 7, date="2026-01-05") + _rows("A", 11, 11, date="2019-12-28")
            + _rows("A", 13, 13, surface=None))
    assert cjt.cells(cjt.usable(rows))[("05", "A")]["n"] == 5


def _row(date: str, tcode: str = "05"):
    probs = json.dumps({"h1": {"name": "ウマA"}, "h2": {"name": "ウマB"}})
    return {"rid": "202605050301", "date": date, "tcode": tcode, "a1": ({"probs_json": probs}, "pre"), "v2": None,
            "db_jockeys": {"h2": "J2"}}


def test_tag_only_from_start_date_and_only_at_that_track(tmp_path):
    """start の比べ・場の鍵を外したら落ちる: 始める日より前のレースと別の場では出ない。出馬表の番号が無い馬は DB の番号で引く。"""
    cfg = {"enabled": True, "start": "2026-11-21", "tags": {"05": {"J1": {"sign": 1}, "J2": {"sign": -1}}}}
    (tmp_path / "202605050301.json").write_text(json.dumps({"horses": [{"name": "ウマA", "jockey_id": "J1"}, {"name": "ウマB"}]}), encoding="utf-8")
    assert scj.central(_row("2026-11-21"), tmp_path, cfg) == {"by_key": {"h1": 1, "h2": -1}}
    assert scj.central(_row("2026-11-15"), tmp_path, cfg) is None
    assert scj.central(_row("日付不明"), tmp_path, cfg) is None  # 文字の比べでは start より後ろになる
    assert scj.central(_row("2026-11-21", tcode="06"), tmp_path, cfg) is None


def test_no_tag_when_row_already_has_five():
    """1 頭 5 つまでの上限を外したら落ちる: すでに 5 つ並んだ行には足さず、4 つなら足す。"""
    res = {"by_key": {"h1": 1}}
    four = " <span class='tag warn'>x</span>" * 4
    assert "人気以上に来る騎手" in site_race.jockey_track_tags(res, "h1", four)
    assert site_race.jockey_track_tags(res, "h1", four + " <span class='tag blue'>y</span>") == ""
