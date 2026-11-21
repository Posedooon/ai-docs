import html
import json
import sqlite3

import build_site as bs
import site_jockey_trial as sj
import site_signals


class FakeP(dict):
    def keys(self):
        return super().keys()


def _row(src="auto", meta_jockeys=True, tmp=None):
    probs = {"h1": {"name": "ミウラ馬", "win": 0.2, "top2": 0.3, "top3": 0.45},
             "h2": {"name": "ヨコヤマ馬", "win": 0.1, "top2": 0.2, "top3": 0.3},
             "h3": {"name": "ホカ馬", "win": 0.05, "top2": 0.1, "top3": 0.15}}
    odds = {"ミウラ馬": 2.5, "ヨコヤマ馬": 6.0, "ホカ馬": 20.0}
    p = FakeP(probs_json=json.dumps(probs), odds_json=json.dumps(odds), jockey_adj_json=None)
    by_name = {n: {"name": n, "num": i + 1, "odds": o, "finish": None, "frame": i + 1} for i, (n, o) in enumerate(odds.items())}
    row = {"rid": "202606050101", "date": "2026-10-24", "tcode": "06", "surface": "ダート", "distance": 1800,
           "meta": {"name": "3歳以上1勝クラス", "conditions": "", "horses": {n: {"num": i + 1, "frame": i + 1, "weight": 57.0}
                                                                      for i, n in enumerate(odds)}},
           "res": {"by_name": by_name, "done": False}, "a1": (p, src), "db_jockeys": {"h1": "01122", "h2": "01170", "h3": "99999"}}
    if tmp is not None and meta_jockeys:
        (tmp / f"{row['rid']}.json").write_text(json.dumps({"race_id": row["rid"], "horses": [
            {"name": "ミウラ馬", "num": 1, "jockey_id": "01122", "weight": 57.0},
            {"name": "ヨコヤマ馬", "num": 2, "jockey_id": "01170", "weight": 57.0},
            {"name": "ホカ馬", "num": 3, "jockey_id": "99999", "weight": 57.0}]}), encoding="utf-8")
    return row, probs


class FakeIdx:
    def prev_style(self, hid, date):
        return "sashi" if hid == "h2" else None


def test_hits_from_meta_jockey_and_pre_odds(tmp_path):
    row, probs = _row(tmp=tmp_path)
    t = sj.trial_hits(row, FakeIdx(), tmp_path)
    assert t["reason"] is None and t["src"] == "pre" and t["db_jockey"] == 0
    assert set(t["hits"]["h1"]) == {"R1", "H-b"}          # 三浦・ダート・1番人気
    assert t["hits"]["h2"] == ["C45"]                       # 横山武・前走差し・抜けていない
    assert "h3" not in t["hits"]


def test_falls_back_to_db_jockey_and_final_odds(tmp_path):
    row, probs = _row(src="batch", meta_jockeys=False, tmp=tmp_path)
    t = sj.trial_hits(row, None, tmp_path)
    assert t["src"] == "final" and t["db_jockey"] == 3 and "R1" in t["hits"]["h1"]
    s = sj.section_html(t, probs, html.escape)
    assert "確定オッズ" in s and "結果の記録" in s and "使っていない" in s


def test_reasons_and_section(tmp_path):
    row, probs = _row(tmp=tmp_path)
    row["surface"] = None
    assert sj.trial_hits(row, None, tmp_path)["reason"] == "芝・ダートの平地のレースではない"
    assert "判定できない" in sj.section_html({"hits": {}, "reason": "x"}, probs, html.escape)
    assert "該当なし" in sj.section_html({"hits": {}, "reason": None, "src": "pre"}, probs, html.escape)
    for cid in ("R3", "C43"):  # 騎手の札には ⚠ と注記を出さない(2026-11-21 ユーザー。プラスの岩田望・マイナスの鮫島駿)
        tag = sj.tag_html(cid, html.escape)
        assert "⚠" not in tag and "予測が悪くなる" not in tag
    assert "tag warn" in sj.tag_html("C17", html.escape) and "tag blue" in sj.tag_html("C06", html.escape)


def test_build_site_reference_card_and_tags_do_not_change_probs(tmp_path):
    row, probs = _row(tmp=tmp_path)
    row["trial"] = sj.trial_hits(row, FakeIdx(), tmp_path)
    row["danger"] = {}
    card = bs.reference_card(row, probs, None)
    assert "騎手の傾向</h3>" in card and "三浦・ダートの人気馬" in card
    assert bs.trial_tags(row["trial"], "h1").count("<span") == 2 and bs.trial_tags(row["trial"], "h3") == ""
    assert json.loads(row["a1"][0]["probs_json"]) == probs  # 予想の確率は変えない


def test_under_1pt_hidden_on_screen_but_kept_in_hits_and_signals(tmp_path):
    """phase276: 1 ポイント未満の候補(丹内・1番人気 −0.7)を画面の 1 か所で絞り忘れたら・判定や印の記録の側で絞ったら落ちる。"""
    row, probs = _row(meta_jockeys=False, tmp=tmp_path)
    row["db_jockeys"]["h1"] = "01091"  # 1番人気を丹内に
    row["trial"] = sj.trial_hits(row, FakeIdx(), tmp_path)
    assert row["trial"]["hits"] == {"h1": ["C22"], "h2": ["C45"]}  # 判定(印の重なりの記録に回る)は全部の候補のまま
    sig = site_signals.central(row, None, {}, {})
    assert [s.code for s in sig["by_key"]["h1"]] == ["P78:C22"] and site_signals.count(sig["by_key"]["h1"]) == (0, 1)
    row["danger"] = {}
    card = bs.reference_card(row, probs, None)
    assert "横山武・前走差し" in card and "丹内" not in card
    assert bs.trial_tags(row["trial"], "h1") == "" and bs.trial_tags(row["trial"], "h2").count("<span") == 1
    assert site_signals.minus_words(sig["by_key"]["h1"]) == []  # 直前の画面の − の印の名前(11/17 に「印 −○」から替えた)
    assert site_signals.minus_words(sig["by_key"]["h2"]) == ["横山武・前走差し"]


def test_shown_edges_exact_1pt_and_takasugi_kept():
    """phase276: 未満を以下にしたら(ちょうど 1.0 の浜中・上里が消える)・高杉を残す例外を外したら落ちる。"""
    assert sj.shown("C41") and sj.shown("C07")
    assert sj.shown("C24")  # +0.9 だが出す(ユーザーの決定 2026-11-13)


def test_prev_style_index():
    conn = sqlite3.connect(":memory:")
    conn.execute("create table races (race_id, date)")
    conn.execute("create table entries (race_id, horse_id, passing_order, win_odds)")
    conn.executemany("insert into races values (?,?)", [("a", "2026-10-01"), ("b", "2026-10-24")])
    conn.executemany("insert into entries values (?,?,?,?)", [("a", "h1", "1-1-1", 2.0)] + [("a", f"x{i}", "5-5", 9.0) for i in range(8)]
                     + [("b", "h1", "9-9", 3.0)])
    idx = sj.PrevStyleIndex([conn])
    assert idx.prev_style("h1", "2026-10-24") == "nige" and idx.prev_style("h1", "2026-10-01") is None


def test_kawada_site_override_minus_over_1800(tmp_path):
    row, probs = _row(tmp=tmp_path)
    row["db_jockeys"] = {"h1": "01088", "h2": "01088", "h3": "01088"}  # 全頭 川田(結果の騎手で判定)
    for dist, hit in ((1800, False), (1801, True), (2000, True)):
        row["distance"] = dist
        t = sj.trial_hits(row, None, tmp_path / "none")
        assert ("H-c" in t["hits"].get("h3", [])) is hit
    tag = sj.tag_html("H-c", html.escape)
    assert "tag warn" in tag and "1801m以上 −" in tag and "-3.0ポイント" in tag
    assert "過去の兆候" not in tag  # 試しの札は過去のデータで選んでいない(11/21)。区分の名前が変わると事実と違う文が戻る
    import phase78_jockey_trial as tr
    assert tr.CANDIDATES["H-c"]["size"] == 0.030  # 段 B の定義は変えない


def test_course_distance():
    assert bs.course_distance("芝1600m(右)") == 1600 and bs.course_distance(None) is None
