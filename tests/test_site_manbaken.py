"""phase179 万馬券の見込み(表示だけ。表示名は「高配当期待」、3連複 1 万円以上を大・中・小で)。合成のデータだけ。"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_site  # noqa: E402
import site_glance  # noqa: E402
import site_manbaken as sm  # noqa: E402
import site_soon  # noqa: E402

ODDS = [2.1, 4.5, 6.0, 9.8, 15.0, 22.0, 40.0, 75.0]
REG = {"line_yen": 10000, "3連複": {"w": [2.1, 1.4, -0.4], "rate_fit": 0.33, "scale": 0.5, "cuts_fit": [0.25, 0.4]}}
TAB = {"show": True, "regions": {"jra": REG, "nar": {**REG, "3連複": {**REG["3連複"], "cuts_fit": [0.09, 0.16]}}}}


def test_harville_sums_to_one_and_line_is_monotone():
    p = np.array([0.4, 0.25, 0.15, 0.12, 0.08])
    assert abs(sm.tri_probs(p).sum() - 1) < 1e-9
    zero = sm.raw_scores(ODDS, 0)
    assert abs(zero["3連複"] - 1) < 1e-9 and zero["n"] == 8 and "3連単" not in zero
    s = [sm.raw_scores(ODDS, y) for y in (1000, 10000, 50000, 500000)]
    assert all(a["3連複"] >= b["3連複"] for a, b in zip(s, s[1:]))
    v = sm.combo_probs([10.0] * 16)["3連複"]  # 横並び: どの組も推定 42,000 円で、線(5 万)で切ると 0、なだらかなら線の手前も数える
    assert sm.score(v, "3連複", 50000, 0.0) == 0 and 0.3 < sm.score(v, "3連複", 50000, 0.5) < 0.5
    soft = [sm.raw_scores(ODDS, y, {"3連複": 0.5}) for y in (1000, 10000, 50000, 500000)]
    assert all(a["3連複"] > b["3連複"] for a, b in zip(soft, soft[1:]))
    assert sm.raw_scores([2.0, 3.0, 5.0, 9.0], 10000) is None  # 5 頭未満
    assert sm.raw_scores([2.0, 3.0, None, 0, 5.0, 9.0], 10000) is None  # オッズの無い馬は数えない


def test_chance_and_line():
    assert sm.chance(ODDS, "jra", {**TAB, "show": False}) is None and sm.chance(ODDS, "xx", TAB) is None
    old = {"show": True, "regions": {"jra": {"line_yen": 50000, "3連単": REG["3連複"]}}}
    assert sm.chance(ODDS, "jra", old) is None  # 表の券種か境が無い(作り直す前の表)なら出さない
    nocut = {"show": True, "regions": {"jra": {**REG, "3連複": {k: v for k, v in REG["3連複"].items() if k != "cuts_fit"}}}}
    assert sm.chance(ODDS, "jra", nocut) is None
    mb = sm.chance(ODDS, "jra", TAB)
    p = mb["3連複"]
    assert 0 < p < 1 and mb["line"] == 10000 and mb["level"] == ("大" if p >= 0.4 else "中" if p >= 0.25 else "小")
    assert mb["hot"] == (mb["level"] == "大")
    html = sm.line_html(mb)
    assert f"<b>{mb['level']}</b>" in html and "%</b>" not in html and "普段" not in html and "大 40% 以上・小 25% 未満" in html
    assert "買い目ではない" in html and sm.line_html(None) == ""
    flat = sm.chance([10.0] * 16, "jra", TAB)  # 横並びの 16 頭は人気の偏った 8 頭より万馬券になりやすい
    assert flat["3連複"] > p and flat["level"] == "大"
    chalk = sm.chance([1.3, 5.0, 8.0, 20.0, 40.0, 60.0], "jra", TAB)  # 1 番人気が抜けた少頭数は小
    assert chalk["level"] == "小" and not chalk["hot"]


def test_section_and_glance(monkeypatch):
    hot = {"3連複": 0.6, "level": "大", "cuts": [0.25, 0.4], "line": 10000, "hot": True}
    cold = {**hot, "3連複": 0.3, "level": "中", "hot": False}
    items = [{"href": "race_a.html", "post_time": "2026-11-01 15:40", "track": "東京", "r": 11, "mb": hot},
             {"href": "race_b.html", "post_time": "2026-11-01 15:50", "track": "京都", "r": 12, "mb": cold},
             {"href": "race_c.html", "post_time": "2026-11-01 16:00", "track": "福島", "r": 1, "mb": None}]
    html = sm.section_html(items, TAB)
    assert "高配当期待のレース" in html and "高配当期待が「大」のレース" in html and "<b>大</b>" in html
    assert "東京 11R" in html and "京都" not in html and "福島" not in html and "万馬券" not in html and "60%" not in html
    assert "該当なし" in sm.section_html(items[1:], TAB) and sm.section_html(items, {**TAB, "show": False}) == ""
    h = build_site.soon_helpers()
    it = {"kind": "nar", "top": {"pop": 3}, "dangers": [], "front_n": 1, "bias": "記録なし", "pop_at": None}
    assert site_glance.glance_card(it, h).count("glance-row") == 2  # mb が無ければ今までどおり 2 行
    g = site_glance.glance_card({**it, "mb": hot}, h)
    assert g.count("glance-row") == 3 and ">高配当期待<" in g and "<b>大</b>" in g and "60%" not in g
    # 直前の画面: これから発走するレースの節に出る
    monkeypatch.setattr(sm, "load", lambda path=None: TAB)
    now = datetime(2026, 11, 1, 15, 0, tzinfo=timezone(timedelta(hours=9)))
    base_it = {"kind": "jra", "rid": "x", "name": "", "signal": "", "top": {"num": 1, "frame": 1, "name": "アア", "top3": 0.5, "pop": 1},
               "dangers": [], "ups": [], "front_n": None, "bias": "記録なし", "s1": None}
    page = site_soon.soon_page(lambda t, b, active=None: b, [{**base_it, **items[0]}, {**base_it, **items[1]}], now, h)
    sec = page.split("高配当期待のレース")[1].split("</p></div>")[0]
    assert "race_a.html" in sec and "race_b.html" not in sec


def test_nar_mb_of(monkeypatch):
    import site_nar
    monkeypatch.setattr(sm, "load", lambda path=None: TAB)
    r = {"signals": {"odds": {str(i + 1): o for i, o in enumerate(ODDS)}}}
    mb = site_nar.mb_of(r)
    jra = sm.chance(ODDS, "jra", TAB)
    assert mb["line"] == 10000 and abs(mb["3連複"] - jra["3連複"]) < 1e-12  # 同じ線・同じ係数
    assert mb["cuts"] == [0.09, 0.16] and sm.LEVELS.index(mb["level"]) > sm.LEVELS.index(jra["level"])  # 地方は境が低い
    assert site_nar.mb_of({"signals": {}}) is None and site_nar.mb_of({}) is None


def test_live_cuts_override_fit_cuts():
    """11/03: 表に cuts_live(発走前のオッズで並べた境)があればそちらで分け、title は分位の説明で % の境を出さない。"""
    live = {**TAB, "regions": {**TAB["regions"], "nar": {**REG, "3連複": {**REG["3連複"], "cuts_fit": [0.09, 0.16],
                                                                          "cuts_live": [0.99, 0.999], "live": {"q": [0.5, 0.85]}}}}}
    fit = sm.chance(ODDS, "nar", TAB)
    mb = sm.chance(ODDS, "nar", live)
    assert abs(mb["3連複"] - fit["3連複"]) < 1e-12 and mb["cuts"] == [0.99, 0.999]  # 見込みは同じ、境だけ替わる
    assert fit["level"] != "小" and mb["level"] == "小" and not mb["hot"]
    html = sm.line_html(mb)
    assert "上位 15% を大・下 50% を小" in html and "以上・小" not in html and "買い目ではない" in html
    assert "大 16% 以上・小 9% 未満" in sm.line_html(fit)  # cuts_live の無い地域は今までどおり


def test_quantile_cuts():
    import manbaken_fit
    assert manbaken_fit.quantile_cuts(range(101), (0.5, 0.85)) == [50.0, 85.0]


def test_jra_live_odds_uses_last_pre_race_prediction(tmp_path, monkeypatch):
    """中央の境の入力は、サイトと同じく発走前の予想の最後の 1 件の odds_json(確定オッズの予想・期間の外は数えない)。"""
    import sqlite3
    import manbaken_fit
    db = tmp_path / "keiba.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE predictions (prediction_id INTEGER, race_id TEXT, race_date TEXT, predicted_at TEXT, model_kind TEXT,"
                 " pre_race_flag TEXT, odds_status TEXT, odds_json TEXT)")
    rows = [(1, "r1", "2026-10-04", "2026-10-04T10:00", "a1:general", "auto", None, '{"a": 2.0, "b": 5.0}'),
            (2, "r1", "2026-10-04", "2026-10-04T11:00", "a1:general", "auto", None, '{"a": 3.0, "b": 4.0}'),
            (3, "r1", "2026-10-04", "2026-10-04T18:00", "a1:general", "auto", "final", '{"a": 9.0}'),
            (4, "r2", "2026-09-27", "2026-09-27T11:00", "a1:general", "auto", None, '{"a": 2.0}'),
            (5, "r3", "2026-10-05", "2026-10-05T11:00", "v2", "auto", None, '{"a": 2.0}')]
    conn.executemany("INSERT INTO predictions VALUES (?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()
    monkeypatch.setattr(manbaken_fit, "JRA_PRED_DB", db)
    assert manbaken_fit.live_odds("jra", {}, "2026-10-01", "2026-11-02") == [[3.0, 4.0]]


def test_jra_item_has_mb(monkeypatch):
    from test_site_soon import _row
    monkeypatch.setattr(sm, "load", lambda path=None: TAB)
    row = _row()
    assert site_soon.jra_item(row, None, [], build_site.soon_helpers())["mb"] is None  # 3 頭の合成は 5 頭未満
    names = ["アア", "イイ", "ウウ", "エエ", "オオ", "カカ"]
    row["a1"][0]["odds_json"] = "{" + ", ".join(f'"{n}": {o}' for n, o in zip(names, (2.0, 4.0, 7.0, 12.0, 20.0, 35.0))) + "}"
    mb = site_soon.jra_item(row, None, [], build_site.soon_helpers())["mb"]
    assert mb and mb["line"] == 10000 and 0 < mb["3連複"] < 1
    assert ">高配当期待<" not in build_site.glance_html({**row, "post_hoc": True})  # 一括の予想だけには出さない
