"""phase85 地方の隊列予想(表示だけ)のテスト。"""

import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from keiba_ai import nar_formation as nf  # noqa: E402


def _db(races):
    """races = [(race_id, date, track, [(horse_id, 馬番, 騎手, 着順, 通過)])]"""
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE races (race_id, date, track_code, distance_m, surface)")
    c.execute("CREATE TABLE entries (race_id, horse_id, horse_number, jockey_id, jockey_name, finish_position, passing_order, win_odds,"
              " time, final_3f)")
    for rid, d, tc, ents in races:
        c.execute("INSERT INTO races (race_id, date, track_code, distance_m) VALUES (?,?,?,?)", (rid, d, tc, 1400))
        for hid, num, jid, fin, po in ents:
            c.execute("INSERT INTO entries VALUES (?,?,?,?,?,?,?,?,?,?)", (rid, hid, num, jid, None, fin, po, 5.0, None, None))
    return c


def test_front_runner_ranked_first_and_no_same_day_leak():
    c = _db([
        ("r1", "2024-01-05", "44", [("h1", 1, "j1", 1, "1-1"), ("h2", 2, "j2", 2, "3-3"), ("h3", 3, "j3", 3, "2-2")]),
        ("r2", "2024-01-06", "44", [("h1", 1, "j1", 1, "3-3"), ("h2", 2, "j2", 2, "1-1"), ("h3", 3, "j3", 3, "2-2")]),
    ])
    t = {"race_id": "x", "date": "2024-01-06", "track_code": "44", "distance_m": 1400,
         "horses": [{"horse_number": n, "horse_id": h, "jockey_id": j} for h, n, j in (("h1", 1, "j1"), ("h2", 2, "j2"), ("h3", 3, "j3"))]}
    out = nf.predict_targets([t], c, jra_dbs=())
    assert out["x"]["rank3"][1] == 1  # 当日(r2)の逃げの h2 は使わない
    assert out["x"]["rank3"][2] == 3
    assert isinstance(out["x"]["n_front"], int)


def test_banei_excluded_and_no_history_unranked():
    c = _db([("r1", "2024-01-05", "65", [("h1", 1, "j1", 1, "1-1"), ("h2", 2, "j2", 2, "2-2")])])
    assert nf.load_nar(c) == {}
    t = {"race_id": "x", "date": "2024-01-06", "track_code": "44", "distance_m": 1400,
         "horses": [{"horse_number": 1, "horse_id": "h1"}, {"horse_number": 2, "horse_id": "h9"}]}
    assert nf.predict_targets([t], c, jra_dbs=())["x"]["rank3"] == {}


def test_history_fallback_uses_jra_only_without_nar_runs():
    days = {"2024-01-05": [(nf.course_race("r1", "44", 1400), [{"horse_id": "h1", "horse_number": 1, "jockey_name": "j",
                                                                  "finish_position": 1, "passing_order": "1-1"}], [(0.0, 0.0)])]}
    jra = {"h1": [nf.Run("2023-05-01", 1.0, 1.0, False)], "h2": [nf.Run("2023-05-01", 0.2, 0.2, False)]}
    eng = nf.Engine(days, jra)
    assert [r.nar for r in eng.history("h1", "2024-02-01")] == [True]
    assert len(eng.history("h1", "2024-02-01", use_jra=True)) == 2
    assert [r.pos3 for r in eng.history("h2", "2024-02-01")] == [0.2]
    assert eng.history("h2", "2024-02-01", use_jra=False) == []


def test_formation_acc_threshold(tmp_path):
    import site_nar
    p = tmp_path / "a.json"
    p.write_text(json.dumps({"rho3": 0.29, "umaban_rho3": -0.1}), encoding="utf-8")
    assert site_nar.formation_acc(p) is None
    p.write_text(json.dumps({"rho3": 0.5, "umaban_rho3": 0.6}), encoding="utf-8")
    assert site_nar.formation_acc(p) is None
    p.write_text(json.dumps({"rho3": 0.5, "umaban_rho3": -0.1}), encoding="utf-8")
    assert site_nar.formation_acc(p) is not None


def test_diagram_surface_colors_and_no_direction_labels():
    import build_site as bs
    args = ([1, 2, 3], {1: 1, 2: 2, 3: 3}, {1: 1, 2: 2}, 2, [], None, False)
    dirt = bs.bias_diagram(*args, surface="ダート")
    turf = bs.bias_diagram(*args, surface="芝")
    assert bs.LANE_PLAIN["ダート"] in dirt and bs.LANE_PLAIN["芝"] in turf  # 色は定数で見る(2026-10-26 暗い配色)
    assert bs.LANE_PLAIN["ダート"] not in turf
    for svg in (dirt, turf):  # 回り・進行方向・先頭の向きの表記は出さない(2026-11-01)
        assert not any(w in svg for w in ("回り", "進行方向", "先頭", "←", "→"))
    assert bs.course_direction("芝1600m(右 外)") == "右" and bs.course_direction("ダ1200m") is None


def test_course_info_falls_back_to_track_distance_majority():
    import site_nar
    site_nar._COURSE_MAJ.clear()
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE races (race_id, track_code, distance_m, surface, direction)")
    c.executemany("INSERT INTO races VALUES (?,?,?,?,?)", [("a", "45", 1500, "ダート", "左"), ("b", "45", 1500, "ダート", "左"),
                                                          ("c", "35", 1700, "芝", "左")])
    r = {"race_id": "x", "race": {"track_code": "45", "distance_m": 1500}}
    assert site_nar.course_info(c, r, None) == ("ダート", "左")
    assert site_nar.course_info(c, {"race_id": "c", "race": {}}, None) == ("芝", "左")
    site_nar._COURSE_MAJ.clear()


def test_bias_figure_uses_rank_when_present():
    import site_nar
    r = {"horses": [{"horse_number": n, "post_position": n} for n in (1, 2, 3)]}
    assert "横の位置に意味はない" in site_nar.bias_figure(r, None)
    r["formation"] = {"rank3": {3: 1, 1: 2}}
    svg = site_nar.bias_figure(r, None)
    assert "進行方向" not in svg and "stroke-dasharray='2 2'" in svg  # 2 番は予想なし(点線)
    assert "<b>前</b>" in svg and "<b>前</b>" not in site_nar.formation_lines(r, r["horses"])  # 前・中・後は図の下
    assert "逃げ候補" not in svg  # n_front が無ければ出さない
    r["formation"]["n_front"] = 2
    assert "逃げ候補" in site_nar.bias_figure(r, None) and "2頭" in site_nar.bias_figure(r, None)
    assert "来にくい" not in site_nar.bias_figure(r, None) and site_nar.front_extra(r) == []  # 2 頭は今のまま


def test_front_battle_display_phase125():
    import site_nar
    r = {"horses": [{"horse_number": n, "post_position": n} for n in range(1, 7)],
         "formation": {"rank3": {1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6}, "n_front": 3},
         "signals": {"info": {1: {"pop": 1}, 2: {"pop": 5}, 5: {"pop": 2}, 6: {"pop": None}}}}
    assert site_nar.front_many(r) == 3 and site_nar.popular_nums(r) == {1, 5}
    svg = site_nar.bias_figure(r, None)
    assert "来にくい傾向(探索)" in svg and "tag warn" in svg
    front_row = svg.split("<b>前</b>")[1].split("</div>")[0]
    assert front_row.count(">人気<") == 1  # 前の 1〜3 番人気は 1 番だけ(5 番は後ろ、2 番は 5 番人気)
    assert "人気" not in svg.split("<b>後</b>")[1].split("</div>")[0]
    tag = site_nar.front_extra(r)
    assert len(tag) == 1 and "逃げ候補 3頭" in tag[0] and "荒れるとは言えない" in tag[0]
    r["signals"] = None  # 人気が取れなければ「人気」のタグは出さない
    assert ">人気<" not in site_nar.bias_figure(r, None)
