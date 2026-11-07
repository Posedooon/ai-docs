"""phase106 サイトの見た目の整理(reports/phase106_site_ui_design.md)。"""



import build_site as bs


def test_nav_same_five_on_pc_and_mobile():
    html = bs.page("t", "", active="nar")
    # 5 つ → phase126 で「自分の馬券」、phase128 で「直前」が加わり 7 つ(上と下は同じ並び)。
    # phase219 で上のタブにだけ「記録」(phases)。下ナビ(スマホ)は 7 つのまま(設計 1 章)
    # phase229 で成績・自分の馬券を「自分用」(mine)にまとめ、空いた枠に「ばんえい」。下ナビは 7 つのまま
    # 11/07 ばんえいは「地方」の中の切り替えへ。下ナビは 6 つで「次」(soon)を真ん中(左 3 = 右 2 の幅の合計)
    six = ["home", "jra", "nar", "soon", "past", "mine"]
    assert [k for k, _, _ in bs.BOTTOM_NAV] == six
    assert [k for k, _, _ in bs.NAV_ITEMS] == six + ["phases"]
    assert "index.html#races" not in html and "trends.html" not in html  # バイアスのページはやめた(phase106 11)
    assert html.count("class=active>") == 2 and "repeat(3,2fr) 76px repeat(2,3fr)" in bs.CSS and f'href="{bs.CSS_FILE}"' in html  # CSS は 1 ファイル(phase216)
    assert "aria-label='地方'" in html and "href='banei_today.html' class=''" in html  # 地方 / ばんえい の切り替え
    b = bs.page("t", "", active="banei")
    assert "nar_today.html' class=active>地方" in b and "href='banei_today.html' class='on' aria-current=page" in b
    assert "<a href='jra_today.html'>中央</a>" in html and "nar_today.html' class=active>地方" in html and "guide.html" not in html


def test_today_pages(tmp_path):
    assert bs.today_day(["2026-10-24", "2026-10-25"], "2026-10-25") == "2026-10-25"
    assert bs.today_day(["2026-10-24", "2026-10-31", "2026-11-01"], "2026-10-25") == "2026-10-31"  # 次の開催日
    assert bs.today_day(["2026-10-18", "2026-10-24"], "2026-10-25") == "2026-10-24"  # 無ければ最後
    assert bs.today_day([], "2026-10-25") is None
    (tmp_path / "day_20261025.html").write_text("jra day", encoding="utf-8")
    bs.write_today_pages(tmp_path, ["2026-10-25"], [], "2026-10-25")
    assert (tmp_path / "jra_today.html").read_text(encoding="utf-8") == "jra day"
    assert "地方の予想はまだない" in (tmp_path / "nar_today.html").read_text(encoding="utf-8")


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
