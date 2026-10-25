"""phase106 サイトの見た目の整理(reports/phase106_site_ui_design.md)。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import build_site as bs  # noqa: E402


def test_nav_same_five_on_pc_and_mobile():
    html = bs.page("t", "", active="nar")
    assert [k for k, _, _ in bs.NAV_ITEMS] == [k for k, _, _ in bs.BOTTOM_NAV] == ["home", "jra", "nar", "past", "results"]
    assert "index.html#races" not in html and "trends.html" not in html  # バイアスのページはやめた(phase106 11)
    assert html.count("class=active>") == 2 and "repeat(5,1fr)" in html
    assert "<a href='index.html#jra'>中央</a>" in html and "guide.html" not in html


def test_guide_moved_to_results():
    cards = bs.guide_cards_html({})
    assert "判定(買い/少額/見送り)と信頼度" in cards and "<html" not in cards
    old = bs.guide_page({}, "")
    assert "results.html#guide" in old and "判定(買い/少額/見送り)" not in old


def test_prev_day_links():
    by_date = {"2026-10-18": [], "2026-10-24": [], "日付不明": []}
    cards = [{"date": "2026-10-23"}, {"date": "2026-10-26"}]
    s = bs.prev_day_links(by_date, cards, "2026-10-25")
    assert "day_20261024.html" in s and "nar_day_20261023.html" in s and "20261026" not in s
    assert bs.prev_day_links({}, [], "2026-10-25") == ""


def test_area_block():
    assert bs.area_block("地方・x", "<p>a</p>").startswith("<div data-area='nar'>")
    s = bs.area_block("中央・表示した予想(発走前)", "<p>a</p>")
    assert s.startswith("<div data-area='jra'>") and "<details" in s
    assert "<details" not in bs.area_block("中央・一括の予想(主)", "<p>a</p>")
