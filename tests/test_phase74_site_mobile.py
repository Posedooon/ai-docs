"""phase74 予想サイトのスマホ向けの調整(段階1: 馬番の箱・前後ナビ・組み合わせの馬名)。合成のデータはテスト専用。"""

import json
import re
import sqlite3

import build_site as bs
import site_nar


def _text(html: str) -> str:
    return re.sub(r"<[^>]+>", "", html)


def test_num_chip_same_box_for_one_and_two_digits():
    # 枠の有無・桁数に関係なく同じ class の箱(幅は CSS の .waku で固定)
    for chip in (bs.num_chip(3, 2), bs.num_chip(12, 8), bs.num_chip(5, None), bs.num_chip(15, None)):
        assert chip.startswith("<span class='waku")
    assert "width:26px" in bs.CSS.split(".waku{", 1)[1].split("}", 1)[0]


def test_combo_html_names_only_for_single_horse():
    one = bs.combo_html([(3, 3, "パワポ")])
    assert _text(one) == "3 パワポ"
    two = bs.combo_html([(3, 3, "パワポ"), (12, 8, "タケノ")])
    assert _text(two) == "3 - 12" and "パワポ" not in two and "タケノ" not in two
    assert _text(bs.combo_html([(1, 1, "a"), (2, 2, "b")], " → ")) == "1 → 2"
    assert "&lt;" in bs.combo_html([(1, 1, "<A>")])  # 馬名はエスケープ


def test_race_nav_three_cells_centered():
    nav = bs.race_nav({"rid": "a", "r": 8}, {"rid": "b", "r": 10}, "day.html", "2026-10-15")
    assert nav.startswith("<nav class='rnav'") and _text(nav) == "← 8R10/15 一覧10R →"
    css = bs.CSS.split(".rnav{", 1)[1].split("}", 1)[0]
    assert "grid-template-columns:1fr auto 1fr" in css and "margin-left:auto" not in css
    edge = bs.race_nav(None, None, "day.html", "2026-10-15")
    assert "'off'>最初<" in edge and "'off'>最後<" in edge


def _nar_card(**kw):
    c = {"date": "2026-10-15", "track": "川崎", "r": 3, "rid": "x", "href": "nar_race_x.html", "post_time": "15:30", "name": "C4",
         "course": "1000m", "heads": 11, "top_num": 12, "top_frame": 8, "top_name": "テスト", "top3": 0.70, "status_label": "予想あり",
         "status_warn": False, "state": {"key": "結果待ち", "label": "… 結果待ち", "cls": "st-wait", "note": ""},
         "signal": "<span class='signal buy'>買い判定 地方B</span>", "rec": True, "bets": 3}
    c.update(kw)
    return c


def test_race_card_has_five_items_without_bets_count():
    """買い目の点数は一覧に出さない(Issue #18)。"""
    t = _text(bs.nar_row(_nar_card(), ""))
    for want in ("川崎 3R", "15:30", "買い判定 地方B", "C4", "◎12 テスト", "1000m · 11頭"):
        assert want in t, want
    assert "買い目" not in t
    assert "予想なし" in _text(bs.nar_row(_nar_card(top_num=None, top_name=None), ""))


def test_upset_tag_boundaries():
    """Issue #20: 表示と同じ小数1桁の % で、30.0% 以下は大荒れ・40.0% 以下は荒れ・それより上と不明はなし。"""
    for p, want in ((0.25, "大荒れ"), (0.30, "大荒れ"), (0.3004, "大荒れ"), (0.3006, "荒れ"), (0.35, "荒れ"), (0.40, "荒れ"),
                    (0.4004, "荒れ"), (0.4006, ""), (0.45, ""), (None, ""), (float("nan"), ""), ("x", "")):
        assert _text(bs.upset_tag(p)) == want, p
    assert "大荒れ" in _text(bs.nar_row(_nar_card(top3=0.28), "")) and "荒れ" not in _text(bs.nar_row(_nar_card(), ""))
    assert "荒れ" not in _text(bs.nar_row(_nar_card(top_num=None, top_name=None, top3=None), ""))


def test_hon_finish_text_does_not_guess():
    """Issue #18: ◎の着順。結果の行に馬がいなければ確認できない、着順なしは取消・除外と中止などを分ける。"""
    assert bs.hon_finish_text(3, False, True) == "3着"
    assert bs.hon_finish_text(None, True, True) == "取消・除外"
    assert bs.hon_finish_text(None, False, True) == "競走中止など"
    assert bs.hon_finish_text(None, None, True) == "着順なし"
    assert bs.hon_finish_text(None, None, False) == "着順を確認できない"


def test_nar_result_line_official_and_live():
    import site_nar

    horses = [{"horse_number": n, "post_position": n} for n in range(1, 6)]
    off = {"source": "official", "finish": {1: 2, 2: 1, 3: 3, 4: None, 5: 4}, "cancelled": False, "full": True,
           "frames": {n: n for n in range(1, 6)}, "scratched": {4}}
    t = _text(site_nar.result_html(off, 1, horses))
    assert t.startswith("結果◎2着") and "1着2" in t and "3着3" in t
    assert "取消・除外" in _text(site_nar.result_html(off, 4, horses))
    live = {**off, "source": "live", "scratched": None}
    assert "◎2着(速報)" in _text(site_nar.result_html(live, 1, horses))
    assert "着順なし(速報)" in _text(site_nar.result_html(live, 4, horses))  # 速報では取消と中止を見分けない
    assert site_nar.result_html({**live, "full": False}, 1, horses) == ""  # 全頭そろっていなければ出さない(結果待ちなど)
    assert site_nar.result_html({**off, "cancelled": True}, 1, horses) == "" and site_nar.result_html(None, 1, horses) == ""
    card = _text(bs.nar_row(_nar_card(result=site_nar.result_html(off, 12, horses),
                                      state={"key": "結果あり", "label": "■ 結果あり", "cls": "", "note": "◎ 2着"}), ""))
    assert "着順を確認できない" in card and "◎ 2着" not in card  # 状態のタグの注記を重ねない


def test_bottom_nav_and_viewport():
    html = bs.page("t", "<p>x</p>", active="results")
    assert "<nav class=\"bnav\"" in html and "viewport-fit=cover" in html
    assert "class=active>自分用</a>" in html and html.count("class=active>") == 2  # 上のタブと下のナビの両方(phase229 で成績・馬券をまとめた)
    assert "class='on' aria-current=page>成績</a>" in html and "href='mybets.html' class=''>自分の馬券" in html  # 中の切り替え
    assert "class=active>自分用</a>" in bs.page("t", "", active="bets")
    assert "class=active>中央</a>" in bs.page("t", "", active="detail")  # 中央のレース詳細は「中央」の扱い


def test_nar_warning_folded():
    w = site_nar.warn_fold()
    assert w.startswith("<details") and "暫定版(未承認モデル)" in w and "<details open" not in w


def _pace_row(horses):
    data = json.dumps({"race": {"name": "x"}, "horses": horses}, ensure_ascii=False)
    meta = {"replay_html": f"<script>const DATA = {data};\n</script>", "replay": "../predict_x.html", "data_top3": {}}
    return {"meta": meta, "res": {}, "date": "2026-10-11"}


def test_pace_bias_section_lists_groups_without_judgement():
    hs = [{"num": i, "frame": i, "name": f"馬{i}", "corners": [i, i], "style": "逃げ" if i == 1 else "差し", "no_position": False}
          for i in range(1, 7)]
    hs.append({"num": 7, "frame": 7, "name": "馬7", "corners": [7, 7], "style": None, "no_position": True})
    t = _text(bs.pace_bias_section(_pace_row(hs), {}, None))
    assert "想定ペース: 確認できない" in t and "前12" in t and "後67" not in t  # 7頭を3等分、位置データなしは「不明」
    assert "不明7" in t and "「逃げ」の予想 1頭" in t and "順位相関" in t
    assert "当日の内外の偏り" in t and "展開利" not in t and "有利な馬" not in t  # 合わせた判定の言葉を出さない


def test_bias_diagram_lanes_and_positions():
    """2026-10-22: 予想の隊列 × 内・中・外の帯の図。帯の色は記録の有利・中・不利、先頭が右、位置の予想が無い馬は点線で左端。"""
    import re
    bh = [{"number": n, "c": c, "side": s, "delta_pt": 0.1} for n, c, s in
          ((1, -0.5, "有利"), (2, -0.25, "有利"), (3, 0.0, "中"), (4, 0.25, "不利"), (5, 0.5, "不利"))]
    svg = bs.bias_diagram([1, 2, 3, 4, 5], {1: 1, 2: 2, 3: 3, 4: 4, 5: 5}, {1: 3, 2: 1, 3: 2, 4: 4}, 5, bh, "内", True)
    t = _text(svg)
    assert "内有利" in t.replace(" ", "") and "中普通" in t.replace(" ", "") and "外不利" in t.replace(" ", "")
    assert bs.LANE_FILL["有利"][1] in svg  # 強なら有利の帯は濃い色
    cx = {int(m.group(3)): float(m.group(1)) for m in re.finditer(r"<circle cx='([\d.]+)' cy='([\d.]+)' r='9'.*?>(\d+)</text>", svg)}
    assert cx[2] > cx[3] > cx[1] > cx[4] and cx[5] < cx[4]  # 予想の3角の 1 番手が右、位置なし(5)は左端
    assert "stroke-dasharray='2 2'" in svg
    assert svg.count("#ffd23f") == 1 and "#e5484d" not in svg  # 予想で前(2・3)のうち有利な帯の 2 だけ黄色の輪(phase87 H053)
    assert svg.count("stroke='#ffffff' stroke-width='3'") == 1  # 隣で 2 頭とも前の 2-3 を線でつなぐ(phase93)
    apart = bs.bias_diagram([1, 2, 3, 4, 5], {}, {1: 1, 3: 2, 2: 3, 4: 4}, 5, [], None, False)
    assert "stroke='#ffffff' stroke-width='3'" not in apart  # 前は 1・3 で隣でない
    none = bs.bias_diagram([1, 2, 3], {}, {}, 3, [], None, False)
    assert bs.LANE_PLAIN["芝"] in none and "#ffd23f" not in none and bs.bias_diagram([], {}, {}, 0, [], None, False) == ""
    assert bs.lane_c([3, 1, 2]) == {1: -0.5, 2: 0.0, 3: 0.5}


def test_bias_diagram_lane_only_for_nar():
    """地方: 隊列の予想が無いので、帯の中に馬番の順で並べるだけ(点線の丸・進行方向の表示は出さない)。"""
    import re

    import site_nar
    bh = [{"number": n, "c": c, "side": s, "delta_pt": 0.1} for n, c, s in
          ((1, -0.5, "不利"), (2, -0.25, "不利"), (3, 0.0, "中"), (4, 0.25, "有利"), (5, 0.5, "有利"))]
    r = {"horses": [{"horse_number": i, "post_position": i, "scratched": i == 6} for i in range(1, 7)]}
    b = {"stage": "full", "excluded": None, "b_day": 0.05, "horses_json": json.dumps(bh), "lean": "外", "strong": 0}
    svg = site_nar.bias_figure(r, b)
    t = _text(svg)
    assert "横の位置に意味はない" in t and "#ffd23f" not in svg  # 隊列の予想が無いときは輪を付けない
    assert "stroke-dasharray='2 2'" not in svg and ">6<" not in svg  # 取消の馬は出さない
    cx = {int(m.group(2)): float(m.group(1)) for m in re.finditer(r"<circle cx='([\d.]+)'.*?>(\d+)</text>", svg)}
    assert cx[1] < cx[2] and cx[4] < cx[5]  # 同じ帯の中は馬番の順
    hidden = site_nar.bias_figure(r, {**b, "stage": "hidden"})
    assert bs.LANE_FILL["有利"][0] not in hidden  # 表示しない段階の記録は帯の色に使わない
    assert site_nar.bias_figure({"horses": r["horses"][:2]}, b) == ""


def test_pace_bias_section_no_data():
    row = {"meta": {"replay_html": None, "replay": None, "data_top3": {}}, "res": {}, "date": "2026-10-11"}
    t = _text(bs.pace_bias_section(row, {}, None))
    assert "予想の隊列データなし" in t.replace(" ", "") and "データなし" in t and "<iframe" not in bs.pace_bias_section(row, {}, None)


def test_bias_page_latest_record_per_track(tmp_path):
    db = tmp_path / "extra.db"
    c = sqlite3.connect(db)
    c.execute("create table track_bias_live (date, track, surface, computed_at, favored, strong, n_prior, b_day, excluded)")
    c.executemany("insert into track_bias_live values (?,?,?,?,?,?,?,?,?)",
                  [("2026-10-12", "05", "ダート", "2026-10-12T15:00:00+09:00", "内", 0, 2, -0.01, None),
                   ("2026-10-12", "05", "ダート", "2026-10-12T16:00:00+09:00", "外", 1, 5, 0.2, None),
                   ("2026-10-12", "08", "芝", "2026-10-12T16:00:00+09:00", None, 0, 0, None, None)])
    c.commit()
    c.close()
    rows = bs.bias_rows(db, None)
    assert len(rows) == 2 and next(r for r in rows if r["name"] == "東京")["lean"] == "外"
    t = _text(bs.trends_page("", None, None, db))
    assert "外有利" in t and "5R から" in t and "京都 芝確定したレースがまだ無かった" in t  # phase161 の札
    assert "データなし" in _text(bs.trends_page("", None, None, tmp_path / "none.db"))


def _nar_race(n=5):
    hs = [{"horse_number": i, "horse_name": f"馬{i}", "top3": 0.9 - i * 0.1, "scratched": False} for i in range(1, n + 1)]
    return {"status": "ok", "race_id": "202645101501", "race_date": "2026-10-15", "track": "川崎", "horses": hs}


def test_nar_stats_record_matches_hand_calc(monkeypatch):
    import site_stats
    res = {"source": "official", "finish": {1: 1, 2: 3, 3: 2, 4: 4, 5: 5}, "cancelled": False, "full": True, "scratched": set(),
           "pays": [("単勝", "1", 300, 1), ("複勝", "1", 110, 1), ("馬連", "1-3", 900, 2)]}
    monkeypatch.setattr(site_nar, "race_result", lambda *a, **k: res)
    monkeypatch.setattr(site_nar, "judgement", lambda r: {"verdict": "買い"})
    rec = site_nar.stats_record(_nar_race(), None, "2026-10-16")
    t = rec["types"]
    # 単勝 ◎○(1・2)= 200円で 300円、複勝 ◎ = 100円で 110円、馬連 ◎-○▲△(1-2・1-3・1-4)= 300円で 900円
    assert (t["単勝"]["stake"], t["単勝"]["payout"]) == (200, 300) and (t["複勝"]["stake"], t["複勝"]["payout"]) == (100, 110)
    assert (t["馬連"]["points"], t["馬連"]["payout"]) == (3, 900) and rec["verdict"] == "買い"
    a = site_stats.aggregate([rec])[site_stats.TOTAL]
    assert (a["stake"], a["payout"], a["races"]) == (600, 1310, 1)
    html = bs.nar_roi_section([rec])
    assert "地方の回収率・的中率(参考)" in html and "218.3%" in html and "モデルの合否の判定には使わない" in html
    assert "218.3%" in bs.top_summary_nar([rec]) and "—" in bs.top_summary_nar([])


def test_nar_stats_record_live_unknown_finish_is_excluded(monkeypatch):
    # 速報で着順の無い馬(取消か中止か見分けない)を含む券種は「照合できない」で外す。結果なしで翌日までは結果待ち
    res = {"source": "live", "finish": {1: 1, 2: None, 3: 2, 4: 3, 5: 4}, "cancelled": False, "full": True, "scratched": None,
           "pays": [("単勝", "1", 300, 1), ("複勝", "1", 110, 1), ("馬連", "1-3", 900, 2)]}
    monkeypatch.setattr(site_nar, "race_result", lambda *a, **k: res)
    monkeypatch.setattr(site_nar, "judgement", lambda r: None)
    t = site_nar.stats_record(_nar_race(), None, "2026-10-16")["types"]
    assert t["単勝"]["status"] == "照合できない" and t["複勝"]["status"] == "対象" and t["馬連"]["status"] == "照合できない"
    monkeypatch.setattr(site_nar, "race_result", lambda *a, **k: None)
    assert site_nar.stats_record(_nar_race(), None, "2026-10-16")["types"]["複勝"]["status"] == "結果待ち"
    assert site_nar.stats_record(_nar_race(), None, "2026-10-18")["types"]["複勝"]["status"] == "結果未取得"


def test_roi_table_pending_races_are_noted_not_excluded(monkeypatch):
    # まだ結果の無いレースは「集計から外したレース」に並べず、表の下に件数だけ
    import site_stats
    monkeypatch.setattr(site_nar, "race_result", lambda *a, **k: None)
    monkeypatch.setattr(site_nar, "judgement", lambda r: {"verdict": "買い"})
    rec = site_nar.stats_record(_nar_race(), None, "2026-10-15")
    html = bs._roi_rows(site_stats.aggregate([rec]))
    assert "結果待ち 1" not in html and "まだ結果の無いレース(今日のこれから走るレースなど)1件は含まない" in html


def test_archive_page_links_both_regions():
    row = {"track": "東京", "tcode": "05", "a1": None, "res": {"done": False}}
    c = {"date": "2026-10-15", "track": "川崎", "rid": "202645101501", "rec": True}
    t = bs.archive_page({"2026-10-12": [row]}, [c], "")
    assert "day_20261012.html" in t and "nar_day_20261015.html" in t and t.index("2026-10-15") < t.index("2026-10-12")
    assert "archive.html' class=active>過去予想" in t


def test_race_meta_falls_back_to_shutuba_facts(tmp_path):
    """障害など展開のアニメーションを作れないレースでも、結果の取り込み前にレース名・馬番・枠・騎手を出す(2026-10-17 京都4R)。"""
    import jra_live
    result = {"race": {"race_name": "障害3歳以上未勝利", "surface": None, "distance_m": None, "conditions": "障害3歳以上未勝利",
                       "date": "2026-10-17", "head_count": 8},
              "entries": [{"horse_name": "オリンポスカズマ", "horse_number": 5, "post_position": 5, "jockey_name": "騎手A",
                           "jockey_id": "01234", "sex_age": "牡4", "weight_carried": 60.0}]}
    jra_live.write_meta("202608040604", result, tmp_path)
    saved = json.loads((tmp_path / "202608040604.json").read_text(encoding="utf-8"))
    assert saved["horses"][0]["jockey_id"] == "01234"  # 予測の時点の jockey_id を残す(phase78 X2)
    conn = sqlite3.connect(":memory:")
    conn.execute("create table races (race_id, race_name, surface, distance_m, head_count, conditions)")
    conn.execute("create table entries (race_id, horse_name, horse_number, post_position, jockey_name, sex_age, weight_carried)")
    m = bs.race_meta(conn, "202608040604", tmp_path, tmp_path)
    assert m["name"] == "障害3歳以上未勝利" and m["course"] == "障害" and m["head_count"] == 8
    assert m["horses"]["オリンポスカズマ"]["num"] == 5 and m["horses"]["オリンポスカズマ"]["frame"] == 5
    assert bs.race_meta(conn, "202608040605", tmp_path, tmp_path)["name"] is None  # ファイルが無ければ今までどおり


def test_nar_payout_no_duplicate_names():
    res = {"source": "live", "finish": {}, "cancelled": False, "note": "n",
           "pays": [("単勝", "3", 300, 1), ("馬連", "3-12", 2400, 8), ("ワイド", "2-3", 580, 6)]}
    horses = [{"horse_number": 3, "horse_name": "パワポ", "post_position": 3, "top3_max": True},
              {"horse_number": 12, "horse_name": "タケノ", "post_position": 8},
              {"horse_number": 2, "horse_name": "ラブリ", "post_position": 2}]
    html = site_nar.payout_section(res, horses)
    t = _text(html)
    assert t.count("パワポ") == 1 and "タケノ" not in t and "ラブリ" not in t  # 馬名は単勝の行だけ
    assert "3 - 12" in t and "2 - 3" in t and "◎" in t  # 組み合わせは馬番、◎の印は残る
