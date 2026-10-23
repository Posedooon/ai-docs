import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import fetch_graded_history as fg  # noqa: E402
import graded_trends as gt  # noqa: E402

F = ROOT / "tests" / "fixtures" / "graded"


def _rd(name):
    return (F / name).read_bytes().decode("euc-jp", errors="replace")


def test_split_grade_and_class():
    assert fg.split_grade("NHKマイルC(GI)") == ("NHKマイルC", "G1")
    assert fg.split_grade("富士S(GIII)") == ("富士S", "G3")
    assert fg.split_grade("中山大障害(J・GI)")[1] is None
    assert fg.cls_of_name("毎日王冠(GII)") == "G2" and fg.cls_of_name("オーロC(OP)") == "L・OP"
    assert fg.cls_of_name("3歳未勝利") == "条件" and fg.cls_of_name("中山大障害(J・GI)") == "障害"


def test_candidate_dates():
    d = fg.candidate_dates(2000, 2000)
    assert "20000507" in d and "20000105" in d and "20000108" in d  # 日曜・金杯の頃・土曜
    assert "20000510" not in d  # 水曜


def test_parse_fixtures():
    n, graded = fg.parse_day(_rd("day_20000507.html"))
    assert n > 20 and graded == [("200005020611", "NHKマイルC(GI)", "芝1600m")]
    race, ents = fg.parse_race(_rd("race_200005020611.html"))
    assert race == {"race_name": "NHKマイルC", "grade": "G1", "date": "2000-05-07", "surface": "芝", "distance_m": 1600, "head_count": 18}
    first = next(e for e in ents if e["finish_position"] == 1)
    assert first["horse_id"] == "1997110118" and first["post_position"] == 6 and first["popularity"] == 2 and first["jockey_id"] == "00140"
    runs = fg.parse_horse_runs(_rd("horse_result_1997110118.html"))
    assert all(r["race_id"][4:6] in fg.JRA_TRACKS for r in runs)  # 地方・海外は除く
    assert {"date": "2004-10-23", "race_id": "200405040511", "race_name": "富士S", "cls": "G3", "surface": "芝",
            "distance_m": 1600, "finish_position": 13} in runs


def test_parse_detail_fixtures():
    cond, rows = fg.parse_race_detail(_rd("race_200005020611.html"))
    assert cond == "良" and len(rows) == 18
    w = next(x for x in rows if x["horse_number"] == 12)
    assert (w["sex"], w["age"], w["weight_carried"], w["affiliation"], w["trainer_name"]) == ("牡", 4, 57.0, "美浦", "小島太")
    assert (w["body_weight"], w["body_weight_diff"], w["passing"], w["last_3f"]) == (460, -6, "12-10", 35.0)
    runs = fg.parse_horse_detail(_rd("horse_result_1997110118.html"))
    jcd = next(x for x in runs if x["race_id"] == "200405050810")
    assert (jcd["head_count"], jcd["popularity"], jcd["jockey_name"], jcd["passing"], jcd["last_3f"], jcd["body_weight"]) == \
        (16, 10, "田中勝春", "11-13-15-11", 39.3, 476)


def _graded_db():
    g = sqlite3.connect(":memory:")
    fg.init_db(g)
    # 2018・2019 の菊花賞(京都)と、2020 の行(既存の DB と重なるので使わない)
    for rid, d in (("201808040611", "2018-10-21"), ("201908040611", "2019-10-20"), ("202008040611", "2020-10-25")):
        g.execute("insert into graded_races values (?,?,?,?,?,?,?,?,?)", (rid, d, "菊花賞", "G1", "芝", 3000, 2, "ok", ""))
        g.execute("insert into graded_entries values (?,?,?,?,?,?,?,?,?)", (rid, f"a{rid[:4]}", 8, 15, "j9", "古い騎手", 1, 1, 2.0))
        g.execute("insert into graded_entries values (?,?,?,?,?,?,?,?,?)", (rid, f"b{rid[:4]}", 1, 1, "j8", "別", 2, 2, 3.0))
    # a2019 の成績: 同じ日の行(本走)・前の行・後の行
    g.executemany("insert into horse_runs values (?,?,?,?,?,?,?,?)", [
        ("a2019", "2019-10-20", "201908040611", "菊花賞", "G1", "芝", 3000, 1),
        ("a2019", "2019-09-22", "201909040611", "神戸新聞杯", "G2", "芝", 2400, 3),
        ("a2019", "2019-12-22", "201906050811", "有馬記念", "G1", "芝", 2500, 5)])
    return g


def test_index_with_graded_db_prev_is_strictly_before():
    g = _graded_db()
    idx = gt.Index([], None, {}, g)
    assert "202008040611" not in idx.races  # 2020 以降は新しい DB から読まない
    f = idx.factors("a2019", "2019-10-20", "芝", 3000, 8, "j9")
    assert f["prev_class"] == "G2" and f["prev_race"] == "神戸新聞杯" and f["prev_finish"] == "1〜3着"
    assert f["dist_change"] == "延長" and f["interval"] == "中3週以内" and f["jockey"] == "古い騎手"
    info = idx.info("菊花賞", "2026-10-25", "08", "芝", 3000)
    assert [r[0] for r in info.runs] == ["2018", "2019"] and info.recent is None


def test_recent_block_when_many_runs():
    g = sqlite3.connect(":memory:")
    fg.init_db(g)
    for y in range(2000, 2010):
        rid = f"{y}08040611"
        g.execute("insert into graded_races values (?,?,?,?,?,?,?,?,?)", (rid, f"{y}-10-20", "菊花賞", "G1", "芝", 3000, 3, "ok", ""))
        for n in range(1, 9):
            g.execute("insert into graded_entries values (?,?,?,?,?,?,?,?,?)", (rid, f"h{y}{n}", n, n, "j1", "x", n, n, 2.0))
    idx = gt.Index([], None, {}, g)
    info = idx.info("菊花賞", "2026-10-25", "08", "芝", 3000)
    assert len(info.runs) == 10 and info.recent is not None
    import html
    s = gt.section_html(info, {}, html.escape)
    assert "全期間(10 回)" in s and "直近 6 回" in s


def test_aliases_and_month():
    assert gt.canon("優駿牝馬") == "オークス" and gt.canon("日刊スポ賞中山金杯") == "中山金杯" and gt.canon("菊花賞") == "菊花賞"
    assert gt._month_near("2019-12-28", "2026-01-05") and not gt._month_near("2019-06-22", "2026-10-11")
    g = sqlite3.connect(":memory:")
    fg.init_db(g)
    for rid, d, name in (("201805020811", "2018-05-20", "優駿牝馬"), ("201905040411", "2019-10-12", "府中牝馬S")):
        g.execute("insert into graded_races values (?,?,?,?,?,?,?,?,?)", (rid, d, name, "G1", "芝", 2400 if name == "優駿牝馬" else 1800, 1, "ok", ""))
        g.execute("insert into graded_entries values (?,?,?,?,?,?,?,?,?)", (rid, "h" + rid, 1, 1, "j", "x", 1, 1, 2.0))
    idx = gt.Index([], None, {}, g)
    assert [r[0] for r in idx.info("オークス", "2026-05-24", "05", "芝", 2400).runs] == ["2018"]
    june = idx.info("府中牝馬S", "2026-06-21", "05", "芝", 1800)  # 時期が変わった回は主に数えない
    assert june.runs == [] and len(june.other) == 1


def test_new_factors():
    g = _graded_db()
    idx = gt.Index([], None, {}, g)
    f = idx.factors("a2019", "2019-10-20", "芝", 3000, 8, "j9", name="菊花賞", tcode="08", num=15, n=16, pop=1)
    assert f["pop"] == "1番人気" and f["umaban"] == "大外2頭" and f["career"] == "キャリア1〜5戦"
    assert f["layoff"] == "休み明け2戦目" or f["layoff"] in ("休み明け初戦", "休み明け3戦目以降")
    assert f["repeat"] == "このレースは初めて"  # 同じ日の本走・後の有馬記念は数えない
    later = idx.factors("a2019", "2020-10-25", "芝", 3000, 8, "j9", name="菊花賞", tcode="08")
    assert later["repeat"] == "このレースで3着内あり" and later["course"] == "同じコースで勝ちあり"
    assert gt._layoff(["2019-01-01", "2019-06-01"], "2019-06-20") == "休み明け2戦目"
    assert gt._layoff(["2019-05-01", "2019-06-01"], "2019-06-20") == "休み明け3戦目以降"
    assert gt._layoff(["2019-01-01"], "2019-06-20") == "休み明け初戦"


def test_detail_factors():
    g = _graded_db()
    # 2019 の本走の詳しい列(a2019 は馬番 15)と、前走(神戸新聞杯)の詳しい列
    g.execute("insert into graded_entries_ext values (?,?,?,?,?,?,?,?,?,?,?,?,?)",
              ("201908040611", 15, "牝", 3, 57.0, "t1", "調教師", "栗東", 486, 12, "1-1", 35.0, None))
    g.execute("insert into graded_entries_ext values (?,?,?,?,?,?,?,?,?,?,?,?,?)",
              ("201908040611", 1, "牡", 4, 54.0, "t2", "別", "美浦", 430, -2, "9-9", 34.0, None))
    g.execute("insert into horse_runs_ext values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
              ("a2019", "201909040611", 16, 1, 2, 3.0, 8, "j1", "前の騎手", 56.0, "良", "0.0", "2-2-2", 34.0, 480))
    idx = gt.Index([], None, {}, g)
    info = idx.info("菊花賞", "2019-10-20", "08", "芝", 3000)
    h = idx.hits(info, [("a2019", 8, "j9", 15, 1)], "2019-10-20", "芝", 3000, rid="201908040611")  # 当たりの有無ではなく区分を見る
    f = idx.factors("a2019", "2019-10-20", "芝", 3000, 8, "j9", num=15, rid="201908040611", mean_wc=55.5)
    assert (f["sex"], f["age"], f["weight"], f["affiliation"]) == ("牝馬", "3歳", "斤量が重い(平均+1.5kg以上)", "栗東")
    assert (f["body_weight"], f["bw_diff"]) == ("馬体重480kg以上", "馬体重+10kg以上")
    assert f["prev_style"] == "前走 先行" and f["jockey_change"] == "乗り替わり"
    assert f["prev_pop_gap"] == "前走 人気より3着以上よい"  # 8 番人気で 3 着
    assert "prev_margin" not in f  # 3 着内は着差の区分を作らない
    assert isinstance(h, dict)


def test_site_shows_only_original_factors():
    t_new = gt.Trend("career", "キャリア1〜5戦", "多", 5, 10, 20, 100)
    t_sire_down = gt.Trend("sire", "X", "少", 0, 20, 20, 100)
    t_waku = gt.Trend("waku", "1〜3枠", "多", 5, 10, 20, 100)
    assert not gt.site_visible(t_new) and not gt.site_visible(t_sire_down) and gt.site_visible(t_waku)


def test_index_tolerates_empty_graded_db():
    g = sqlite3.connect(":memory:")
    idx = gt.Index([], None, {}, g)
    assert idx.races == {}
