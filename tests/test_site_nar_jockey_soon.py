"""phase189 の騎手の札を直前の画面にも(2026-11-06): − は 1〜3 番人気だけ危ない人気馬の理由、+ は「人気以上に来る騎手」の行。合成のデータだけ。"""
from __future__ import annotations

import build_site
import site_nar
import site_soon
from test_site_nar_jockey import CFG


def _r():
    return {"race_id": "202646110501", "race": {"track_code": "46"},
            "horses": [{"horse_number": 3, "post_position": 2, "horse_name": "ウ", "jockey_id": "j1"},
                       {"horse_number": 1, "post_position": 1, "horse_name": "ア", "jockey_id": "j2"},
                       {"horse_number": 2, "post_position": 1, "horse_name": "イ", "jockey_id": "j2"},
                       {"horse_number": 4, "post_position": 3, "horse_name": "エ", "jockey_id": "j1", "scratched": True},
                       {"horse_number": 5, "post_position": 3, "horse_name": "オ", "jockey_id": "zz"}]}


def test_jockey_soon_minus_only_popular_and_plus_in_number_order():
    minus, plus = site_nar.jockey_soon(_r(), {1: 1, 2: 5, 3: 4}, CFG)
    assert minus == [1]  # − の騎手は 1〜3 番人気だけ(2 は 5 番人気)
    assert plus == [(3, 2, "ウ")]  # 取消は出さない
    assert site_nar.jockey_soon({**_r(), "race": {"track_code": "44"}}, {1: 1}, CFG) == ([], [])  # 別の場
    assert site_nar.jockey_soon({"race_id": "x", "horses": None}, {}, CFG) == ([], [])  # 作れなければ空


def test_card_row_only_when_jplus_given():
    h = build_site.soon_helpers()
    it = {"kind": "nar", "rid": "r", "href": "x.html", "post_time": "2026-11-06 16:30", "track": "金沢", "r": 1, "name": "", "signal": "",
          "top": {"num": 1, "frame": 1, "name": "ア", "top3": 0.5, "pop": 1}, "dangers": [], "ups": [], "front_n": 1, "bias": "記録なし", "pop_at": None}
    assert "人気以上に来る騎手" not in site_soon.card_html(it, h)  # 中央の形(jplus なし)は行を出さない
    assert "<span class='lbl' title=" in site_soon.card_html({**it, "jplus": []}, h) and "人気以上に来る騎手</span>該当なし" in site_soon.card_html({**it, "jplus": []}, h)
    html = site_soon.card_html({**it, "jplus": [(3, 2, "ウ")]}, h)
    assert "人気以上に来る騎手</span>" in html and ">3</span> ウ" in html
