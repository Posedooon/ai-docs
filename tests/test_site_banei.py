"""phase229 ばんえいのサイトの表示(scripts/site_banei.py)と launcher の作り直しの時点。"""
from __future__ import annotations

import json
import re
import sqlite3
import zlib
from pathlib import Path

import banei_odds as bo
import build_site
import live_launcher as ll
import site_banei as sb

DATA = Path(__file__).parent / "phase229_data"
RID = "202665110612"  # 2026-11-06 帯広 12R(記録した出馬表 1 ページ、9 頭)
HTML = (DATA / f"shutuba_{RID}.html").read_text(encoding="utf-8")


def _odds_db(path: Path, rows60: dict, rows5: dict, rid: str = RID) -> Path:
    conn = sqlite3.connect(path)
    conn.executescript(bo.SCHEMA)
    for i, (label, rows) in enumerate((("m60", rows60), ("m5", rows5))):
        cur = conn.execute("INSERT INTO snap (race_id, label, target_at, fetched_at, page_post_time, sale_state, sha256, body) "
                           "VALUES (?,?,?,?,?,?,?,?)", (rid, label, None, f"2026-11-06T20:{35 if i else 0:02d}:00+09:00", f"20:4{i}",
                                                        "不明", "x", zlib.compress(HTML.encode("utf-8"))))
        conn.executemany("INSERT INTO snap_win VALUES (?,?,?,?,?,?,?)",
                         [(cur.lastrowid, n, o, p, 1000 + n, n % 3 - 1, 0) for n, (o, p) in rows.items()])
    conn.commit()
    conn.close()
    return path


def _nar_db(path: Path, horse_id: str, day: str = "2026-11-06") -> Path:
    conn = sqlite3.connect(path)
    conn.executescript("CREATE TABLE races (race_id TEXT, date TEXT, track_code TEXT);"
                       "CREATE TABLE entries (race_id TEXT, horse_id TEXT, horse_number INT, finish_position INT, post_position INT,"
                       " win_odds REAL, passing_order TEXT);")
    past = [("202665103001", "2026-10-30", 2), ("202665103101", "2026-10-31", 1), ("202665110601", day, 5)]  # 最後は同じ日(使わない)
    for rid, d, fin in past:
        conn.execute("INSERT INTO races VALUES (?,?,?)", (rid, d, "65"))
        conn.execute("INSERT INTO entries VALUES (?,?,?,?,?,?,?)", (rid, horse_id, 3, fin, 3, 2.0, None))
        for k in range(1, 9):  # 頭数 9
            conn.execute("INSERT INTO entries VALUES (?,?,?,?,?,?,?)", (rid, f"other{k}", 3 + k, 6, 1, 9.0, None))
    conn.commit()
    conn.close()
    return path


def _pass_db(path: Path) -> Path:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE pass (race_id TEXT, horse_number INT, finish TEXT, pass1 INT, pass2 INT, pass3 INT, agari REAL, time_s REAL)")
    conn.executemany("INSERT INTO pass VALUES (?,?,?,?,?,?,?,?)",
                     [("202665103001", 3, "2", 1, 2, 1, 30.0, 100.0), ("202665103101", 3, "1", 1, 1, 1, 32.0, 101.0),
                      ("202665110601", 3, "5", 9, 9, 9, 50.0, 120.0)])
    conn.commit()
    conn.close()
    return path


def test_parse_snap_reads_ids_weight_and_water():
    p = sb.parse_snap(HTML, RID)
    assert p["post"] == "20:40" and p["water"] == 2.5
    e0 = p["entries"][0]
    assert e0["horse_id"] and e0["horse_id"].startswith("B") and e0["weight_carried"] == 680.0
    assert len(p["entries"]) == 9


def test_market_top3_sums_to_three_and_skips_missing():
    mt = sb.market_top3({1: 2.0, 2: 4.0, 3: 8.0, 4: 16.0, 5: None})
    assert 5 not in mt
    assert abs(sum(mt.values()) - 3.0) < 1e-9
    assert mt[1] > mt[2] > mt[3] > mt[4]
    assert sb.market_top3({1: None}) == {}


def test_past_runs_only_before_the_day_and_dash_under_two(tmp_path):
    nar = sqlite3.connect(_nar_db(tmp_path / "nar.db", "H1"))
    pdb = sqlite3.connect(_pass_db(tmp_path / "pass.db"))
    runs = sb.past_runs(nar, pdb, "H1", "2026-11-06")
    assert [r["race_id"] for r in runs] == ["202665103101", "202665103001"]  # 同じ日の走りは入れない、新しい順
    assert sb._recent(runs) == "1-2"
    assert sb._pos(runs, "pass2") == "前(1.5)" and sb._agari(runs) == "31.0"
    assert sb._pos(runs[:1], "pass2") == "—" and sb._agari(runs[:1]) == "—"
    assert sb.past_runs(nar, None, "H1", "2026-11-06")[0]["pass2"] is None  # 通過の DB が無ければ None


def test_most_bought_needs_twenty_percent():
    hs = [{"num": 1, "scr": False, "o5": 2.1, "o60": 2.6}, {"num": 7, "scr": False, "o5": 5.2, "o60": 8.4},
          {"num": 8, "scr": True, "o5": 3.0, "o60": 30.0}]
    assert sb.most_bought({"horses": hs})["num"] == 7  # 取消の馬は入れない
    assert sb.most_bought({"horses": [{"num": 1, "scr": False, "o5": 2.4, "o60": 2.6}]}) is None
    assert sb._move_cls({"o5": 5.2, "o60": 8.4}) == " up" and sb._move_cls({"o5": 9.0, "o60": 6.0}) == " down"


def test_build_writes_pages_and_card_without_prediction(tmp_path):
    p = sb.parse_snap(HTML, RID)
    nums = [e["horse_number"] for e in p["entries"]]
    rows5 = {n: (2.0 + i, i + 1) for i, n in enumerate(nums)}
    rows60 = {**rows5, nums[-1]: (40.0, 9)}
    rows5[nums[-1]] = (12.0, 5)
    out = tmp_path / "site"
    out.mkdir()
    hid = p["entries"][0]["horse_id"]
    st = sb.build_banei(out, today="2026-11-06", odds_db=_odds_db(tmp_path / "o.db", rows60, rows5),
                        nar_db=_nar_db(tmp_path / "nar.db", hid), pass_db=_pass_db(tmp_path / "pass.db"))
    assert st["races"] == 1 and st["days"] == 1 and st["error"] is None
    html = (out / f"banei_race_{RID}.html").read_text(encoding="utf-8")
    assert "AI の予想はなし" in html and "第2障害 1.6m" in html and "2.5%" in html
    rest = html.replace(html[html.index("<div class='bn-note'>"):html.index("<div class='stats'>")], "")
    rest = re.sub(r"<script>.*?</script>", "", rest, flags=re.S)  # 自分の馬券のフォームの JS の文言は除く
    if "data-bet=" in rest:  # 自分の馬券のカード(記録の説明に「買い目」の語がある)から後ろは除く
        rest = rest[:rest.rfind("<section", 0, rest.index("data-bet="))]
    assert "◎" not in rest and "推定勝率" not in rest and "買い目" not in rest  # 注記の外に予想の印は無い
    assert "前(1.5)" in html  # 通過は前の日までの 2 走
    assert (out / "banei_day_20261106.html").exists() and (out / "banei_today.html").exists()
    c = st["cards"][0]
    assert c["region"] == "banei" and c["rec"] is False and c["state_key"] == "結果待ち"
    card = build_site.race_card(c, "")
    assert "予想なし" in card and "売れている" in card and "水分 2.5%" in card and "◎" not in card
    assert card.count("予想なし") == 1 and "class='bn-move'" in card  # 11/07 予想なしは右上だけ、売れた馬は 2 行目


def test_card_most_bought_same_as_favourite():
    def h(num, pop, o60, o5):
        return {"num": num, "frame": num, "name": f"テスト{num}", "pop": pop, "scr": False, "o60": o60, "o5": o5}
    r = {"rid": RID, "date": "2026-11-06", "r": 2, "post": "14:50", "race": {"race_name": "テスト"}, "water": 2.8,
         "horses": [h(10, 1, 13.8, 3.6), h(3, 2, 4.0, 4.2)]}
    c = sb.card(r, None)
    assert "class='bn-move'" in c["pick_html"] and c["pick_html"].count("テスト10") == 1  # 1 番人気と同じ馬なら名前を繰り返さない
    r["horses"] = [h(10, 1, 3.0, 3.1), h(3, 2, 13.8, 5.7)]
    c = sb.card(r, None)
    assert "売れている 3 テスト3 (13.8 → 5.7)" in c["pick_html"] and c["marks"] == ["<span class='tag blue'>水分 2.8%</span>"]


def test_build_without_pass_db_or_odds_db(tmp_path):
    out = tmp_path / "site"
    out.mkdir()
    assert sb.build_banei(out, odds_db=tmp_path / "none.db")["error"]  # 記録が無ければエラーの文だけ(例外にしない)
    p = sb.parse_snap(HTML, RID)
    rows = {e["horse_number"]: (3.0, 1) for e in p["entries"]}
    st = sb.build_banei(out, today="2026-11-06", odds_db=_odds_db(tmp_path / "o.db", rows, rows),
                        nar_db=tmp_path / "no_nar.db", pass_db=tmp_path / "no_pass.db")
    assert st["races"] == 1
    assert "通過の記録(D ドライブ)を読めない" in (out / f"banei_race_{RID}.html").read_text(encoding="utf-8")


def test_index_page_puts_banei_in_own_section():
    c = {"href": f"banei_race_{RID}.html", "date": "2026-11-06", "region": "banei", "track": "帯広", "r": 12, "rec": False,
         "state_key": "結果待ち", "post_time": "20:40", "name": "テスト", "course": "直線 200m", "heads": 9,
         "signal": "<span class='signal skip'>予想なし</span>", "pick_html": "<span class='note'>1番人気</span>", "marks": [], "result": ""}
    from datetime import datetime
    html = build_site.index_page({}, "", banei_cards=[c], now=datetime(2026, 11, 6, 12, 0, tzinfo=build_site.JST))
    assert "id='banei-sec'" in html and "data-filter='banei'" in html and "data-region='banei'" in html
    assert html.index("id='banei-sec'") > html.index("id='more'")  # 買い判定・見送りの欄には入れない
    none = build_site.index_page({}, "", now=datetime(2026, 11, 6, 12, 0, tzinfo=build_site.JST))
    assert "data-filter='banei'" not in none and "banei-sec" not in none.split("TOP_JS")[0].split("<script>")[0]


def test_launcher_builds_only_after_plan_m60_m5(tmp_path):
    day = "2026-11-07"
    (tmp_path / f"plan_{day}.json").write_text(json.dumps({"date": day, "races": {"r1": {"post": "14:30", "targets": bo.targets(day, "14:30")}}}),
                                               encoding="utf-8")
    assert ll.banei_builds("banei_plan", "once", day, tmp_path)
    assert ll.banei_builds("banei_snap", "13:30", day, tmp_path)  # 60 分前
    assert ll.banei_builds("banei_snap", "14:25", day, tmp_path)  # 5 分前
    assert not ll.banei_builds("banei_snap", "14:00", day, tmp_path)  # 30 分前
    assert not ll.banei_builds("banei_db", "x", day, tmp_path)
    assert not ll.banei_builds("banei_snap", "13:30", "2026-11-08", tmp_path)  # 計画が無い日
