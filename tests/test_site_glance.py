"""phase129 サイトの一目の改善(判定の色の段・スマホの「次」ボタン・レース詳細の 3 行サマリ)。合成のデータだけ。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_site  # noqa: E402
import site_glance  # noqa: E402
import site_nar  # noqa: E402
import site_soon  # noqa: E402
from test_site_soon import _row  # noqa: E402


def test_grade_class_on_buy_only():
    assert build_site.grade_class("買い", "S") == " g-S" and build_site.grade_class("買い", "C") == " g-C"
    assert build_site.grade_class("少額", "A") == "" and build_site.grade_class("見送り", "C") == "" and build_site.grade_class("買い", "") == ""
    assert 'class="tag buy g-A"' in build_site.verdict_tag({"verdict": "買い", "grade": "A"})
    assert 'class="tag small"' in build_site.verdict_tag({"verdict": "少額", "grade": "B"})
    assert "class='signal buy g-S'" in build_site.signal_tag({"verdict": "買い", "grade": "S"})
    assert "class='signal skip'" in build_site.signal_tag({"verdict": "見送り", "grade": "C"})
    assert "class='signal buy g-B'" in site_nar.signal({"verdict": "買い", "grade": "B"}) and "地方B" in site_nar.signal({"verdict": "買い", "grade": "B"})
    assert "g-" not in site_nar.signal({"verdict": "少額", "grade": "B"})
    assert ".buy.g-S{" in build_site.CSS and ".buy.g-C{" in build_site.CSS


def test_glance_card_jra_and_nar():
    h = build_site.soon_helpers()
    it = site_soon.jra_item(_row(), {"excluded": None, "b_day": 0.1, "favored": "内", "strong": 1, "n_prior": 3},
                            [{"num": i, "corners": [i, i]} for i in range(1, 9)], h)
    html = site_glance.glance_card(it, h)
    assert html.count("glance-row") == 3 and "<span class='lbl'>土台</span>" in html and "A1 が強気" not in html and "割安" not in html
    assert "◎1番人気の回収率 単" in html and "×1.4" not in html and "消し候補 R=2: 1 アア" in html
    assert "逃げ候補 2頭" in html and "tag warn" not in html and "内が来ている(強)" in html and site_soon.NOTE[:10] in html
    # 人気なし
    assert "人気を確認できない" in site_glance.glance_card({**it, "top": {**it["top"], "pop": None}, "pop_at": None}, h)
    assert "該当なし" in site_glance.glance_card({**it, "dangers": []}, h)
    # 地方: 中央と同じ 3 行(土台は地方の表)。逃げ候補 3 頭以上は注意の色
    nar = {"kind": "nar", "top": {"pop": 3}, "dangers": [], "front_n": 4, "bias": "記録なし", "pop_at": None}
    html = site_glance.glance_card(nar, h)
    assert html.count("glance-row") == 3 and "◎3番人気の回収率" in html and "<span class='tag warn'>逃げ候補 4頭</span>" in html
    assert site_glance.glance_card(None, h) == ""
    assert "逃げ候補 確認できない" in site_glance.glance_card({**nar, "front_n": None}, h)


def test_glance_html_post_hoc_hides_base():
    row = _row()
    assert "◎1番人気の回収率" in build_site.glance_html(row)
    html = build_site.glance_html({**row, "post_hoc": True})  # 一括の予想だけ: 確定オッズの人気で土台を出さない
    assert "人気を確認できない" in html and "◎1番人気" not in html and "消し候補" in html
    assert build_site.glance_html({**row, "a1": None}) == ""


def test_bottom_nav_next_button():
    html = build_site.page("t", "<div class='race' data-date='2026-10-25'><span class='rtime'>14:30</span></div>", active="soon")
    assert "<a href='soon.html' class='bn-next active'><i>次<small id='bn-left'></small></i><b>直前</b></a>" in html
    assert html.count("<nav class=\"bnav\"") == 1 and html.split('<nav class="bnav"')[1].split("</nav>")[0].count("<a ") == 7
    assert "repeat(7,1fr)" in html and "bn-left" in html.split("</nav>")[1]  # 一覧のページには NEXT_JS
    assert "getElementById('bn-left')" not in build_site.page("t", "<p>レース詳細</p>", active="home")  # 一覧でないページには入れない
    assert "class='bn-next'" in build_site.page("t", "", active="home")
