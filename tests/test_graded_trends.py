import html
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import graded_master as gm  # noqa: E402
import graded_trends as gt  # noqa: E402

PAGE = "<div class='RaceName'>菊花賞<span class='Icon_GradeType Icon_GradeType{}'></span></div>"


def test_grade_icon_and_class():
    assert gm.grade_of_page(PAGE.format(1)) == "G1" and gm.grade_of_page(PAGE.format(15)) == "L"
    assert gm.grade_of_page(PAGE.format(17)) == "" and gm.grade_of_page(None) == ""
    assert gm.class_of("G2", "") == "G2" and gm.class_of("", "サラ系３歳以上 オープン") == "L・OP"
    assert gm.class_of("", "２勝クラス") == "条件" and gm.class_of("JG1", "") == "障害"


def test_update_reads_cache_only_once(tmp_path):
    c = sqlite3.connect(":memory:")
    c.execute("create table page_cache (cache_key, content, status, stored_at)")
    c.execute("insert into page_cache values (?,?,?,?)", ("https://race.netkeiba.com/race/result.html?race_id=202008070611", PAGE.format(1), "ok", 0))
    out = tmp_path / "g.json"
    assert gm.update([c], out) == {"202008070611": "G1"}
    c.execute("update page_cache set content=?", (PAGE.format(3),))
    assert gm.update([c], out)["202008070611"] == "G1"  # 読んだ回は読み直さない


def _db():
    """菊花賞を 2020・2021(場が違う)・2023・2024・2025・2026-10(Forward)・2026-05(取り置き)に置く。"""
    c = sqlite3.connect(":memory:")
    c.execute("create table races (race_id, date, race_name, surface, distance_m, conditions)")
    c.execute("create table entries (race_id, horse_id, post_position, jockey_id, jockey_name, finish_position, popularity, horse_number)")
    grades = {}
    runs = [("2020", "08", "2020-10-25"), ("2021", "09", "2021-10-24"), ("2023", "08", "2023-10-22"), ("2024", "08", "2024-10-20"),
            ("2025", "08", "2025-10-26"), ("2026", "08", "2026-10-18"), ("2026", "08", "2026-05-01")]
    for i, (y, tc, d) in enumerate(runs):
        rid = f"{y}{tc}0{i}0611"
        c.execute("insert into races values (?,?,?,?,?,?)", (rid, d, "菊花賞", "芝", 3000, "オープン"))
        grades[rid] = "G1"
        for n in range(1, 9):  # 外の枠(7・8)が 1〜2 着、もう 1 頭は内
            fin = {8: 1, 7: 2, 1: 3}.get(n, n + 2)
            c.execute("insert into entries values (?,?,?,?,?,?,?,?)", (rid, f"h{i}{n}", n, "j1" if n == 8 else "j2", "ルメー" if n == 8 else "ホカ", fin, n, n))
    return c, grades


def test_info_periods_track_and_trends():
    c, grades = _db()
    idx = gt.Index([c], None, grades)
    info = idx.info("菊花賞", "2026-10-25", "08", "芝", 3000)
    assert info.grade == "G1"
    assert [r[0] for r in info.runs] == ["2020", "2023", "2024", "2025"]  # 2026(取り置き・Forward)は入れない
    assert len(info.other) == 1  # 2021 は場が違う
    labels = {gt.label(t) for t in info.trends}
    assert "7〜8枠↑" in labels and "ルメー↑" in labels
    early = idx.info("菊花賞", "2023-10-22", "08", "芝", 3000)
    assert [r[0] for r in early.runs] == ["2020"]  # 対象の日付より前の回だけ(その日の回も入れない)
    assert idx.info("3歳以上1勝クラス", "2026-10-25", "05", "芝", 1600) is None
    assert idx.info("菊花賞", "2026-10-25", "08", "障害", 3000) is None


def test_hits_and_section():
    c, grades = _db()
    idx = gt.Index([c], None, grades)
    info = idx.info("菊花賞", "2026-10-25", "08", "芝", 3000)
    info.hits = idx.hits(info, [("x1", 8, "j1"), ("x2", 2, "j2")], "2026-10-25", "芝", 3000)
    assert "x1" in info.hits and all(t.factor != "jockey" for t in info.hits.get("x2", []))
    s = gt.section_html(info, {"x1": "ソトノウマ"}, html.escape)
    assert "重賞の傾向(参考・G1)" in s and "ソトノウマ" in s and "検定はしていない" in s and "人気を考えると差は小さい" in s and "2020〜2025 の 4 回" in s


def test_build_site_section_does_not_change_probs(tmp_path):
    import build_site as bs
    c, grades = _db()
    idx = gt.Index([c], None, grades)
    info = idx.info("菊花賞", "2026-10-25", "08", "芝", 3000)
    probs = {"x1": {"name": "ソトノウマ", "win": 0.2, "top3": 0.4}}
    before = json.dumps(probs)
    info.hits = {"x1": [t for t in info.trends if gt.site_visible(t)][:1]}
    assert "重賞の傾向" in bs.graded_section(info, probs) and "<span" in bs.graded_tags(info, "x1")
    assert bs.graded_section(None, probs) == "" and bs.graded_tags(info, "x9") == ""
    assert json.dumps(probs) == before
