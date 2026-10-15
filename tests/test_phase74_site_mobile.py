"""phase74 予想サイトのスマホ向けの調整(段階1: 馬番の箱・前後ナビ・組み合わせの馬名)。合成のデータはテスト専用。"""

import json
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_site as bs  # noqa: E402
import site_nar  # noqa: E402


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


def test_race_card_has_five_items_and_bets_count():
    t = _text(bs.nar_row(_nar_card(), ""))
    for want in ("川崎 3R", "15:30", "買い判定 地方B", "C4", "◎12 テスト", "1000m · 11頭", "買い目 3点"):
        assert want in t, want
    assert "買い目" not in _text(bs.nar_row(_nar_card(rec=False, signal="<span class='signal skip'>見送り</span>"), ""))
    assert "予想なし" in _text(bs.nar_row(_nar_card(top_num=None, top_name=None), ""))


def test_bottom_nav_and_viewport():
    html = bs.page("t", "<p>x</p>", active="results")
    assert "<nav class=\"bnav\"" in html and "viewport-fit=cover" in html
    assert "class=active>成績</a>" in html and html.count("class=active>") == 2  # 上のタブと下のナビの両方
    assert "class=active>ホーム</a>" in bs.page("t", "", active="detail")  # レース詳細はホームの扱い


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
    assert "東京 ダート外が来ている 強" in t and "前の 5 レースから" in t and "京都 芝確定したレースがまだ無かった" in t
    assert "データなし" in _text(bs.trends_page("", None, None, tmp_path / "none.db"))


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
