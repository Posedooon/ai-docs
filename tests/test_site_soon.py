"""直前の 1 画面(phase128)のテスト。合成のデータだけ。"""
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_site  # noqa: E402
import site_signals  # noqa: E402
import site_soon  # noqa: E402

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
    assert any("消し候補 R=2: 1 アア" in d for d in it["dangers"]) and any("危険な人気馬: 5 イイ" in d for d in it["dangers"])
    assert any("印 −1: 1 アア(1番人気)" in d for d in it["dangers"])  # 同じ系統は 1 つに数える
    assert it["front_n"] == 2 and it["bias"] == "内が来ている(強)・3R から"
    nar = {"kind": "nar", "rid": "202644102511", "href": "nar_race_202644102511.html", "post_time": "2026-10-25 16:30", "track": "大井", "r": 11,
           "name": "", "signal": "<span class='signal buy'>買い判定 地方B</span>", "top": {"num": 7, "frame": 6, "name": "エエ", "top3": 0.55, "pop": 2},
           "dangers": [], "front_n": 4, "bias": "記録なし", "pop_at": None}
    html = site_soon.soon_page(build_site.page, [nar, it, None, {**it, "post_time": "2026-10-25 13:00"}], NOW, h)
    assert html.index("東京 11R") < html.index("それより後のレース(1)") < html.index("大井 11R")  # 90 分以内が上、後は折りたたみ
    assert "13:00" not in html.split("soon-none")[0] or "data-post='2026-10-25 13:00'" not in html  # 発走の過ぎたレースは出さない
    assert "逃げ候補 4頭" in html and "soon.html" in html and "data-post='2026-10-25 14:30'" in html
    assert "<span class='lbl'>土台</span>◎1番人気の回収率 単" in html and "◎2番人気の回収率" in html  # 中央・地方
    assert "A1 が強気" not in html and "×1.4" not in html
    assert site_soon.jra_item({**_row(), "a1": None}, None, [], h) is None
