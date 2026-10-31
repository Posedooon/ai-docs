"""phase179 万馬券の見込み(表示だけ)。合成のデータだけ。"""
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
REG = {"line_yen": 50000, "3連単": {"w": [1.9, 1.2, -0.5], "rate_fit": 0.35, "scale": 0.5},
       "3連複": {"w": [2.1, 1.4, -0.4], "rate_fit": 0.08, "scale": 0.5}}
TAB = {"show": True, "section_ratio": 2.0, "regions": {"jra": REG, "nar": {**REG, "line_yen": 10000}}}


def test_harville_sums_to_one_and_line_is_monotone():
    p = np.array([0.4, 0.25, 0.15, 0.12, 0.08])
    assert abs(sm.tri_probs(p).sum() - 1) < 1e-9
    zero = sm.raw_scores(ODDS, 0)
    assert abs(zero["3連単"] - 1) < 1e-9 and abs(zero["3連複"] - 1) < 1e-9 and zero["n"] == 8
    s = [sm.raw_scores(ODDS, y) for y in (1000, 10000, 50000, 500000)]
    assert all(a["3連単"] >= b["3連単"] and a["3連複"] >= b["3連複"] for a, b in zip(s, s[1:]))
    assert s[2]["3連単"] > s[2]["3連複"]  # 同じ線なら 3連単のほうが超えやすい
    v = sm.combo_probs([10.0] * 16)["3連複"]  # 横並び: どの組も推定 42,000 円で、線で切ると 0、なだらかなら線の手前も数える
    assert sm.score(v, "3連複", 50000, 0.0) == 0 and 0.3 < sm.score(v, "3連複", 50000, 0.5) < 0.5
    soft = [sm.raw_scores(ODDS, y, {"3連単": 0.5, "3連複": 0.5}) for y in (1000, 10000, 50000, 500000)]
    assert all(a["3連単"] > b["3連単"] and a["3連複"] > b["3連複"] for a, b in zip(soft, soft[1:]))
    assert sm.raw_scores([2.0, 3.0, 5.0, 9.0], 10000) is None  # 5 頭未満
    assert sm.raw_scores([2.0, 3.0, None, 0, 5.0, 9.0], 10000) is None  # オッズの無い馬は数えない


def test_chance_and_line():
    assert sm.chance(ODDS, "jra", {**TAB, "show": False}) is None and sm.chance(ODDS, "xx", TAB) is None
    mb = sm.chance(ODDS, "jra", TAB)
    assert 0 < mb["3連複"] < mb["3連単"] < 1 and mb["base"] == {"3連単": 0.35, "3連複": 0.08} and mb["line"] == 50000
    assert mb["hot"] == (mb["3連複"] >= 0.16)
    html = sm.line_html(mb)
    assert "3連単 5万円以上" in html and "3連複 5万円以上" in html and "普段 35%" in html and "普段 8%" in html and "買い目ではない" in html
    assert "3連単 1万円以上" in sm.line_html(sm.chance(ODDS, "nar", TAB))
    assert sm.line_html(None) == "" and sm.yen_text(12500) == "12,500円"
    flat = sm.chance([10.0] * 16, "jra", TAB)  # 横並びの 16 頭は人気の偏った 8 頭より万馬券になりやすい
    assert flat["3連単"] > mb["3連単"] and flat["3連複"] > mb["3連複"]


def test_section_and_glance(monkeypatch):
    hot = {"3連単": 0.6, "3連複": 0.2, "base": {"3連単": 0.35, "3連複": 0.08}, "line": 50000, "hot": True}
    cold = {**hot, "3連複": 0.05, "hot": False}
    items = [{"href": "race_a.html", "post_time": "2026-11-01 15:40", "track": "東京", "r": 11, "mb": hot},
             {"href": "race_b.html", "post_time": "2026-11-01 15:50", "track": "京都", "r": 12, "mb": cold},
             {"href": "race_c.html", "post_time": "2026-11-01 16:00", "track": "福島", "r": 1, "mb": None}]
    html = sm.section_html(items, TAB)
    assert "万馬券になりやすいレース" in html and "普段の 2 倍以上" in html and "東京 11R" in html and "京都" not in html and "福島" not in html
    assert "該当なし" in sm.section_html(items[1:], TAB) and sm.section_html(items, {**TAB, "show": False}) == ""
    h = build_site.soon_helpers()
    it = {"kind": "nar", "top": {"pop": 3}, "dangers": [], "front_n": 1, "bias": "記録なし", "pop_at": None}
    assert site_glance.glance_card(it, h).count("glance-row") == 2  # mb が無ければ今までどおり 2 行
    g = site_glance.glance_card({**it, "mb": hot}, h)
    assert g.count("glance-row") == 3 and ">万馬券<" in g and "60%" in g
    # 直前の画面: これから発走するレースの節に出る
    monkeypatch.setattr(sm, "load", lambda path=None: TAB)
    now = datetime(2026, 11, 1, 15, 0, tzinfo=timezone(timedelta(hours=9)))
    base_it = {"kind": "jra", "rid": "x", "name": "", "signal": "", "top": {"num": 1, "frame": 1, "name": "アア", "top3": 0.5, "pop": 1},
               "dangers": [], "ups": [], "front_n": None, "bias": "記録なし", "s1": None}
    page = site_soon.soon_page(lambda t, b, active=None: b, [{**base_it, **items[0]}, {**base_it, **items[1]}], now, h)
    sec = page.split("万馬券になりやすいレース")[1].split("</p></div>")[0]
    assert "race_a.html" in sec and "race_b.html" not in sec


def test_nar_mb_of(monkeypatch):
    import site_nar
    monkeypatch.setattr(sm, "load", lambda path=None: TAB)
    r = {"signals": {"odds": {str(i + 1): o for i, o in enumerate(ODDS)}}}
    mb = site_nar.mb_of(r)
    assert mb["line"] == 10000 and mb["3連単"] > sm.chance(ODDS, "jra", TAB)["3連単"]  # 線が低いほど超えやすい
    assert site_nar.mb_of({"signals": {}}) is None and site_nar.mb_of({}) is None


def test_jra_item_has_mb(monkeypatch):
    from test_site_soon import _row
    monkeypatch.setattr(sm, "load", lambda path=None: TAB)
    row = _row()
    assert site_soon.jra_item(row, None, [], build_site.soon_helpers())["mb"] is None  # 3 頭の合成は 5 頭未満
    names = ["アア", "イイ", "ウウ", "エエ", "オオ", "カカ"]
    row["a1"][0]["odds_json"] = "{" + ", ".join(f'"{n}": {o}' for n, o in zip(names, (2.0, 4.0, 7.0, 12.0, 20.0, 35.0))) + "}"
    mb = site_soon.jra_item(row, None, [], build_site.soon_helpers())["mb"]
    assert mb and mb["line"] == 50000 and 0 < mb["3連複"] < 1
    assert ">万馬券<" not in build_site.glance_html({**row, "post_hoc": True})  # 一括の予想だけには出さない
