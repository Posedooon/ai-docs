"""直前の 1 画面(phase128)のテスト。合成のデータだけ。"""
from datetime import datetime

import build_site
import site_signals
import site_soon

NOW = datetime(2026, 10, 25, 14, 0, tzinfo=build_site.JST)


def test_front_count_and_minutes():
    rep = [{"num": i, "corners": [i, i]} for i in range(1, 13)]
    assert site_soon.front_count(rep) == 3  # 12 頭で順位 ≤ 3
    assert site_soon.front_count(rep[:6] + [{"num": i} for i in range(7, 13)]) == 3  # 半分は位置あり
    assert site_soon.front_count(rep[:3] + [{"num": i} for i in range(4, 13)]) is None
    assert site_soon.minutes_to("2026-10-25 14:30", NOW) == 30 and site_soon.minutes_to(None, NOW) is None


def _row(post="2026-10-25 14:30"):
    class P(dict):
        def keys(self):
            return super().keys()
    p = P(probs_json='{"h1": {"name": "アア", "win": 0.4, "top3": 0.7}, "h2": {"name": "イイ", "win": 0.3, "top3": 0.5}, "h3": {"name": "ウウ", "win": 0.1, "top3": 0.2}}',
          odds_json='{"アア": 2.0, "イイ": 6.0, "ウウ": 8.0}', verdict="買い", grade="A", odds_as_of="2026-10-25T13:50:00+09:00")
    meta = {"name": "テスト特別", "horses": {"アア": {"num": 1, "frame": 1}, "イイ": {"num": 5, "frame": 3}, "ウウ": {"num": 8, "frame": 4}}}
    res = {"done": False, "by_name": {}, "by_id": {}, "by_num": {}, "pays": [], "fav": None, "pay_keys": {}, "place": set()}
    sig = {"by_key": {"h1": [site_signals.Signal("H056", "予想で前", "−", "前の買いかぶり"), site_signals.Signal("H069", "前走も前", "−", "前の買いかぶり")]}}
    return {"rid": "202605040811", "date": "2026-10-25", "track": "東京", "r": 11, "post_time": post, "a1": (p, "auto"), "meta": meta, "res": res,
            "danger": {"h2": ("芝", "ダート")}, "fade": {"h1": {"fade": True, "sum": 2}}, "signals": sig, "post_hoc": False}


def test_jra_item_and_page():
    h = build_site.soon_helpers()
    it = site_soon.jra_item(_row(), {"excluded": None, "b_day": 0.1, "favored": "内", "strong": 1, "n_prior": 3}, [{"num": i, "corners": [i, i]} for i in range(1, 9)], h)  # 8 頭: 順位 1・2 が ≤ 0.25
    assert it["top"]["num"] == 1 and it["top"]["pop"] == 1 and it["post_time"] == "2026-10-25 14:30"
    assert "values" not in it  # 「A1 が強気」は phase145 で外した
    assert len(it["dangers"]) == 2  # 馬ごとに 1 つにまとめる(phase180)、人気の順
    assert ">1</span> アア<small>1番人気・人気ほど来ない・予想で前・前走も前</small>" in it["dangers"][0]  # reason が無ければ既定の言葉(phase228)
    assert ">5</span> イイ<small>2番人気・芝ダ替わり</small>" in it["dangers"][1]
    row = _row()  # phase163 H116 / phase228: reason(当たった印の言葉)があればそれを出す
    row["fade"] = {"h1": {"fade": True, "sum": 3, "checked": True, "reason": "前走逃げ切り・休み明け(2014〜19年で来にくい)"}}
    it2 = site_soon.jra_item(row, None, [], h)
    assert "1番人気・前走逃げ切り・休み明け(2014〜19年で来にくい)・予想で前・前走も前</small>" in it2["dangers"][0]
    assert "<span class='dgs'>" in site_soon.dangers_html(it) and site_soon.dangers_html({"dangers": []}) == "該当なし"
    assert it["front_n"] == 2 and it["bias"] == "内が来ている(強)・3R から"
    row3 = _row()  # phase246: 1 時間で急に売れた馬は、10 分前の人気が 1〜3 番のときだけ理由に出す
    row3["hour_move"] = {"by_num": {8: {"o60": 20.0, "o10": 8.0, "rank": 3, "label": "x", "note": "y"},
                                    5: {"o60": 12.0, "o10": 6.0, "rank": 4, "label": "x", "note": "y"}}}
    it3 = site_soon.jra_item(row3, None, [], h)
    assert any(">8</span> ウウ<small>3番人気・1時間で急に売れた</small>" in d for d in it3["dangers"])
    assert not any("急に売れた" in d for d in it3["dangers"] if "イイ" in d)
    nar = {"kind": "nar", "rid": "202644102511", "href": "nar_race_202644102511.html", "post_time": "2026-10-25 16:30", "track": "大井", "r": 11,
           "name": "", "signal": "<span class='signal buy'>買い判定 地方B</span>", "top": {"num": 7, "frame": 6, "name": "エエ", "top3": 0.55, "pop": 2},
           "dangers": [], "front_n": 4, "bias": "記録なし", "pop_at": None}
    html = site_soon.soon_page(build_site.page, [nar, it, None, {**it, "post_time": "2026-10-25 13:00"}], NOW, h)
    assert html.index("東京 11R") < html.index("それより後のレース(1)") < html.index("大井 11R")  # 90 分以内が上、後は折りたたみ
    assert "13:00" not in html.split("soon-none")[0] or "data-post='2026-10-25 13:00'" not in html  # 発走の過ぎたレースは出さない
    assert "逃げ候補 4頭" in html and "soon.html" in html and "data-post='2026-10-25 14:30'" in html
    assert "土台" not in html and "回収率" not in html  # 「土台」の行は 10/31 に外した(中央・地方)
    assert "A1 が強気" not in html and "×1.4" not in html
    assert site_soon.jra_item({**_row(), "a1": None}, None, [], h) is None
    # 抜けた馬(phase157): 1 番人気 2.0 倍なので無し。節は出るが行は無い
    assert it["s1"] is None and "抜けた馬(単勝 1.5 倍未満)のレース" in html and "抜けた馬のレースはない" in html
    assert "<span class='lbl'>抜けた馬</span>" not in html


def test_soon_hides_up_row_when_crowded():
    """中央の札が多すぎるレース(site_fade の up_crowded)では、直前の画面の「上がり好走」の行ごと出さない(「該当なし」とも書かない)。
    直前の画面が印を見なくなったら落ちる。"""
    h = build_site.soon_helpers()
    row = _row()
    row["fade"] = {"h1": {"up": True, "up_crowded": True}, "h2": {"up": True, "up_crowded": True}, "h3": {"up_crowded": True}}
    it = site_soon.jra_item(row, None, [], h)
    assert it["ups"] == [] and it["ups_hidden"] is True
    assert "<span class='lbl'>上がり好走</span>" not in site_soon.card_html(it, h)


def test_soon_minus_words_skip_hidden_jockey_tag():
    """phase276: 直前の画面の − の印の名前を、画面に出さない騎手の傾向(1 ポイント未満)まで出すようにしたら落ちる。"""
    row = _row()
    row["signals"]["by_key"]["h1"].append(site_signals.Signal("P78:C19", "ルメール・芝の1〜2番人気の勝ち −", "−"))
    it = site_soon.jra_item(row, None, [], build_site.soon_helpers())
    assert "1番人気・人気ほど来ない・予想で前・前走も前</small>" in it["dangers"][0] and "ルメール" not in it["dangers"][0]


def test_s1_section_and_card_row():
    h = build_site.soon_helpers()
    row = _row()
    row["a1"][0]["odds_json"] = '{"アア": 1.3, "イイ": 6.0, "ウウ": 8.0}'
    it = site_soon.jra_item(row, None, [], h)
    assert it["s1"]["num"] == 1 and it["s1"]["name"] == "アア" and it["s1"]["odds"] == 1.3
    assert [r[0] for r in it["s1"]["rivals"]] == [5, 8]
    nar = {"kind": "nar", "rid": "202644102511", "href": "nar_race_202644102511.html", "post_time": "2026-10-25 14:50", "track": "大井", "r": 11,
           "name": "", "signal": "", "top": {"num": 7, "frame": 6, "name": "エエ", "top3": 0.55, "pop": 2}, "dangers": [], "front_n": 1,
           "bias": "記録なし", "pop_at": None, "s1": {"num": 2, "frame": 2, "name": "オオ", "odds": 1.2, "rivals": [(7, 6, "エエ"), (4, 4, "カカ"), (9, 7, "キキ")]}}
    html = site_soon.soon_page(build_site.page, [nar, it, {**it, "post_time": "2026-10-25 13:00"}], NOW, h)
    assert "class='card s1'" in html and "土台" not in html
    assert html.count("class='s1row'") == 2  # 発走の過ぎた 13:00 は入れない
    assert html.index("14:30</b> <b>東京 11R") < html.index("14:50</b> <b>大井 11R")  # 発走順
    assert "<b>オオ</b> <span class='note'>1.2倍</span> → 相手" in html and "<span class='lbl'>抜けた馬</span>" in html
    assert html.count("<span class='lbl'>抜けた馬</span>") == 2  # カードの行(中央・地方)
    assert "抜けた馬のレースはない" not in html
