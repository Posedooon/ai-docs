"""phase263 一覧のカードに出す内外の偏りの「強」の札のテスト。合成のデータだけ(ネットワークなし)。"""

import re
import sqlite3

import build_site as bs
import site_nar
import site_race

JRA_COLS = ("race_id TEXT, computed_at TEXT, date TEXT, track TEXT, surface TEXT, post_time TEXT, b_day REAL, n_prior INTEGER, "
            "prior_race_ids TEXT, strong INTEGER, favored TEXT, excluded TEXT, horses_json TEXT, gamma REAL, def_version TEXT, code_commit TEXT")
NAR_COLS = ("race_id TEXT NOT NULL, computed_at TEXT NOT NULL, date TEXT NOT NULL, track TEXT, surface TEXT, post_time TEXT, stage TEXT NOT NULL, "
            "b_day REAL, n_prior INTEGER, prior_race_ids TEXT, lean TEXT, strong INTEGER, excluded TEXT, gamma REAL, horses_json TEXT, "
            "def_version TEXT, code_commit TEXT")
POST = "2026-11-07T13:00:00+09:00"
T1, T2, LATE = "2026-11-07T12:00:00+09:00", "2026-11-07T12:40:00+09:00", "2026-11-07T13:05:00+09:00"


def _text(html: str) -> str:
    return re.sub(r"<[^>]+>", "", html)


def _extra_db(path, recs):
    c = sqlite3.connect(path)
    c.execute(f"CREATE TABLE track_bias_live ({JRA_COLS}, PRIMARY KEY (race_id, computed_at))")
    c.executemany("INSERT INTO track_bias_live (race_id, computed_at, post_time, b_day, n_prior, strong, favored, excluded) "
                  "VALUES (?,?,?,?,?,?,?,?)", recs)
    c.commit()
    c.close()
    return path


def _rows():
    return [{"rid": x, "date": "2026-11-07"} for x in "ABCDEFH"] + [{"rid": "G", "date": "2026-10-03"}, {"rid": "I", "date": "日付不明"}]


def test_central_bias_strong_picks_last_record_before_post(tmp_path):
    db = _extra_db(tmp_path / "x.db", [
        ("A", T1, POST, -0.1, 2, 0, "内", None), ("A", T2, POST, -0.5, 3, 1, "内", None),  # 弱 → 強。後の計算が残る
        ("B", T2, POST, 0.1, 3, 0, "外", None), ("B", LATE, POST, 0.6, 4, 1, "外", None),  # 発走の後の計算は使わない
        ("C", T1, POST, 0.6, 2, 1, "外", None), ("C", T2, POST, 0.1, 3, 0, "外", None),  # 強 → 弱。後の計算が残る
        ("D", T2, POST, 0.6, 3, 1, "外", "新馬"),  # 対象外
        ("E", T2, POST, None, 0, None, None, None),  # 確定がまだ無い
        ("F", T2, None, 0.6, 5, 1, "外", None),  # 発走時刻の無い記録
        ("G", "2026-10-03T12:40:00+09:00", "2026-10-03T13:00:00+09:00", 0.6, 3, 1, "外", None),  # 前向きの判定の期間より前
        ("I", T2, POST, 0.6, 3, 1, "外", None),  # 日付の分からないレース
    ])
    rows = _rows()
    site_race.central_bias_strong(rows, path=db)
    got = {r["rid"]: r["bias_strong"] for r in rows}
    assert got == {"A": {"side": "内", "n": 3}, "B": None, "C": None, "D": None, "E": None, "F": {"side": "外", "n": 5},
                   "G": None, "H": None, "I": None}


def test_central_bias_strong_without_db_or_table(tmp_path):
    rows = _rows()
    site_race.central_bias_strong(rows, path=tmp_path / "missing.db")
    assert all(r["bias_strong"] is None for r in rows)
    empty = tmp_path / "empty.db"
    sqlite3.connect(empty).close()
    rows = [{"rid": "A", "date": "2026-11-07", "bias_strong": {"side": "内", "n": 1}}]  # 前の値は残さない
    site_race.central_bias_strong(rows, path=empty)
    assert rows[0]["bias_strong"] is None


def test_bias_strong_tag_is_the_same_badge_as_soon():
    tag = bs.bias_strong_tag({"side": "内", "n": 9})
    assert "class='bb in strong'" in tag and _text(tag) == "内有利強9R から"
    assert "class='bb out strong'" in bs.bias_strong_tag({"side": "外", "n": 3})
    assert bs.bias_strong_tag(None) == "" and bs.bias_strong_tag({}) == "" and bs.bias_strong_tag({"side": None, "n": 3}) == ""
    for n in (1, 2, None):  # v1.2: 1〜2 レースだけからの強は出さない(3 レース以上)
        assert bs.bias_strong_tag({"side": "外", "n": n}) == "", n


class _P(dict):
    def keys(self):
        return super().keys()


def _jra_row(**kw):
    p = _P(probs_json='{"h1": {"name": "アア", "win": 0.4, "top3": 0.7}, "h2": {"name": "イイ", "win": 0.3, "top3": 0.5}}',
           verdict="見送り", grade="")
    meta = {"name": "テスト特別", "course": "芝1600m", "head_count": 2, "horses": {"アア": {"num": 1, "frame": 1}, "イイ": {"num": 5, "frame": 3}}}
    res = {"done": False, "by_name": {}, "by_id": {}, "by_num": {}, "pays": [], "fav": None, "pay_keys": {}, "place": set()}
    r = {"rid": "202605050811", "date": "2026-11-07", "track": "東京", "tcode": "05", "r": 11, "post_time": "2026-11-07T15:40:00+09:00",
         "a1": (p, "auto"), "meta": meta, "res": res, "danger": {}, "post_hoc": False,
         "state": {"key": "結果待ち", "label": "… 結果待ち", "cls": "st-wait", "note": ""}}
    r.update(kw)
    return r


def test_race_row_shows_badge_only_when_strong():
    plain = bs.race_row(_jra_row(), "")
    assert "有利" not in plain and "class='bb" not in plain  # 強でないレースは今まで通り(灰色の「偏り —」も出さない)
    assert "class='bb" not in bs.race_row(_jra_row(bias_strong=None), "")
    html = bs.race_row(_jra_row(bias_strong={"side": "外", "n": 4}), "", ["<span class='note'>理由</span>"])
    meta = html.split("class='rc-meta'", 1)[1]
    assert "class='bb out strong'" in meta and "外有利強4R から" in _text(meta)  # 距離・頭数・状態の行に出る
    assert "東京 11R" in _text(html) and "芝1600m · 2頭" in _text(html) and "理由" in _text(meta)


def _nar_conn(recs):
    c = sqlite3.connect(":memory:")
    c.execute(f"CREATE TABLE nar_bias_live ({NAR_COLS}, PRIMARY KEY (race_id, computed_at))")
    c.executemany("INSERT INTO nar_bias_live (race_id, computed_at, date, post_time, stage, b_day, n_prior, lean, strong, excluded) "
                  "VALUES (?,?,'2026-11-07',?,?,?,?,?,?,?)", recs)
    return c


def test_nar_bias_extra_only_when_strong():
    conn = _nar_conn([
        ("A", T1, POST, "full", -0.1, 2, "内", 0, None), ("A", T2, POST, "full", -0.5, 9, "内", 1, None),  # 弱 → 強
        ("B", T2, POST, "full", 0.1, 3, "外", 0, None), ("B", LATE, POST, "full", 0.6, 4, "外", 1, None),  # 発走の後の計算は使わない
        ("C", T2, POST, "full", 0.1, 3, "外", 0, None),  # 弱い
        ("D", T2, POST, "hidden", 0.6, 3, "外", 1, None),  # 表示しない段階
        ("E", T2, POST, "full", 0.6, 3, "外", 1, "芝(検定していない)"),  # 対象外
        ("F", T2, POST, "full", None, 0, None, None, None),  # 確定がまだ無い
        ("G", T2, POST, "summary", 0.6, 3, "外", 1, None),  # 要約だけの段階でも強なら出す(レース詳細と同じ)
        ("H", T2, POST, "full", 0.6, 2, "外", 1, None),  # 強でも前のレースが 2 つだけ(v1.2 で出さない)
    ])
    row = lambda rid, post=POST: {"race_id": rid, "post_time": post}  # noqa: E731
    a = site_nar.bias_extra(conn, row("A"))
    assert len(a) == 1 and "class='bb in strong'" in a[0] and _text(a[0]) == "内有利強9R から"
    for rid in "BCDEFH":
        assert site_nar.bias_extra(conn, row(rid)) == [], rid
    assert "class='bb out strong'" in site_nar.bias_extra(conn, row("G"))[0]
    assert "class='bb out strong'" in site_nar.bias_extra(conn, row("B", None))[0]  # 発走時刻が分からなければ最後の記録
    assert site_nar.bias_extra(conn, row("Z")) == [] and site_nar.bias_extra(None, row("A")) == []
    assert site_nar.bias_extra(sqlite3.connect(":memory:"), row("A")) == []  # 表がまだ無い


def _nar_card(**kw):
    c = {"date": "2026-11-10", "track": "門別", "r": 10, "rid": "202630111010", "href": "nar_race_202630111010.html", "post_time": "19:20",
         "name": "C1", "course": "1200m", "heads": 12, "top_num": 11, "top_frame": 8, "top_name": "テスト", "top3": 0.61,
         "status_label": "予想あり", "status_warn": False, "state": {"key": "結果待ち", "label": "… 結果待ち", "cls": "st-wait", "note": ""},
         "signal": "<span class='signal buy'>買い判定 地方B</span>", "rec": True, "bets": 3}
    c.update(kw)
    return c


def test_nar_day_page_keeps_badge(monkeypatch):
    """地方の開催日のページはカードの extra を理由の文で置き換えるので、内外の強の札は別に足す。"""
    tag = bs.bias_strong_tag({"side": "内", "n": 9})
    cards = {"202630111010": _nar_card(extra=[tag], bias_extra=[tag]),
             "202630111011": _nar_card(r=11, rid="202630111011", href="nar_race_202630111011.html", extra=[], bias_extra=[])}
    monkeypatch.setattr(site_nar, "card", lambda r, conn, today: cards[r["race_id"]])
    rows = [{"race_id": rid, "track": "門別", "race": {"track_code": "30"}, "reason": "理由の文"} for rid in cards]
    html = site_nar.day_page("2026-11-10", rows, None)
    first, second = html.split("nar_race_202630111010.html", 1)[1].split("nar_race_202630111011.html", 1)
    assert "class='bb in strong'" in first and "内有利強9R から" in _text(first) and "理由の文" in first
    assert "class='bb" not in second and "理由の文" in second


# ---- v1.1: 前残り・差しが「強め」のレースの札 ----
def test_lean_strong_tag_only_when_strong():
    f = bs.lean_strong_tag({"b": -0.2, "n": 5, "side": "前残り", "level": "強め"})
    assert "class='bb front strong'" in f and _text(f) == "前有利強5R から"
    b = bs.lean_strong_tag({"b": 0.2, "n": 3, "side": "差し寄り", "level": "強め"})
    assert "class='bb back strong'" in b and _text(b) == "差し有利強3R から"
    lit = "cx='{}' cy='8' r='3.3' fill='currentColor' opacity='1'"  # 図: 前有利は先頭(右)、差し有利は最後方(左)の丸だけ濃い
    assert lit.format(21) in f and lit.format(5) not in f and lit.format(5) in b and lit.format(21) not in b
    for ln in (None, {}, {"n": 5, "side": "前残り", "level": "弱め"}, {"n": 5, "side": None, "level": "はっきりしない"},
               {"n": 5, "side": None, "level": "強め"}, {"n": 2, "side": "前残り", "level": "強め"}, {"n": 1, "side": "差し寄り", "level": "強め"}):
        assert bs.lean_strong_tag(ln) == "", ln


def test_race_row_lean_next_to_bias():
    strong = {"b": 0.3, "n": 4, "side": "差し寄り", "level": "強め"}
    meta = bs.race_row(_jra_row(bias_strong={"side": "内", "n": 4}, lean=strong), "").split("class='rc-meta'", 1)[1]
    assert meta.index("bb in strong") < meta.index("bb back strong")  # 内外の札の横(後)に並ぶ
    assert "内有利強4R から" in _text(meta) and "差し有利強4R から" in _text(meta)
    only = bs.race_row(_jra_row(lean=strong), "")
    assert "bb back strong" in only and "bb in" not in only and "bb out" not in only  # 片方だけでも出る
    assert "class='bb" not in bs.race_row(_jra_row(lean={"b": 0.1, "n": 4, "side": "差し寄り", "level": "弱め"}), "")


def test_nar_lean_extra_and_card_order():
    assert site_nar.lean_extra({"lean": None}) == [] and site_nar.lean_extra({}) == []
    assert site_nar.lean_extra({"lean": {"b": -0.1, "n": 7, "side": "前残り", "level": "弱め"}}) == []
    got = site_nar.lean_extra({"lean": {"b": -0.3, "n": 7, "side": "前残り", "level": "強め"}})
    assert len(got) == 1 and "class='bb front strong'" in got[0] and _text(got[0]) == "前有利強7R から"
