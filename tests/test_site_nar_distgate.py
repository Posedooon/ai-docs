"""phase227 地方の札「距離を大きく縮めて外枠」(scripts/site_nar_distgate.py・site_nar.distgate_tag)。作った値だけ。"""
from __future__ import annotations

import html
import json

import site_nar
import site_nar_distgate as dg

NAMES = ["no_history", "dist_change_km"]


def _race(rows: list[tuple[int, float]], dist=1400, rid="202648110705") -> dict:
    """rows = [(馬番, dist_change_km)]。"""
    fj = {"names": NAMES, "horse_numbers": [n for n, _ in rows], "X": [[0.0, x] for _, x in rows]}
    return {"race_id": rid, "race": {"distance_m": dist}, "features_json": json.dumps(fj)}


def test_pick_conditions():
    # 12 頭: 外 = (n − 0.5) / 12 > 2/3 → 9〜12 番
    rows = [(n, 0.0) for n in range(1, 13)]
    rows[11] = (12, -0.4)   # 外・ちょうど 400m 短い → 付く
    rows[8] = (9, -0.6)     # 外の端 → 付く
    rows[7] = (8, -0.6)     # 中 → 付かない
    rows[0] = (1, -0.8)     # 内 → 付かない
    rows[10] = (11, -0.2)   # 外でも 200m → 付かない
    assert dg.pick(_race(rows)) == {9, 12}
    assert dg.pick(_race(rows, dist=1600)) == set()        # 今走 1501m 以上は出さない
    assert dg.pick(_race(rows, rid="202665110705")) == set()  # ばんえい
    assert dg.pick(_race(rows[:7])) == set()                # 8 頭未満
    assert dg.pick({"race_id": "202648110705", "race": {"distance_m": 1400}}) == set()  # features_json が無い
    assert dg.pick({**_race(rows), "features_json": "壊れた"}) == set()


def test_tag_and_cap():
    r = _race([(n, -0.5 if n == 10 else 0.0) for n in range(1, 11)])
    t = dg.tag_html(dg.pick(r), 10, html.escape)
    assert "tag blue" in t and dg.LABEL in t and "title=" in t
    assert dg.tag_html(dg.pick(r), 3, html.escape) == "" and dg.tag_html(set(), None, html.escape) == ""
    assert len(site_nar.distgate_tag(r, {"horse_number": 10}, [])) == 1
    five = ["<span class='tag'>a</span>"] * 5
    assert site_nar.distgate_tag(r, {"horse_number": 10}, five) == []
    assert site_nar.distgate_tag(r, {"horse_number": 2}, []) == []
