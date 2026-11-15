"""phase283 ネットの調査の 3 つ(reports/phase283_web_ideas_design.md)。11/16 に run して閉じたので tests/oneshot/ に移した(全体テストでは集めない)。"""

import phase283_web_ideas as g


def _hist(*runs):
    runs = sorted(({"date": d, "rid": f"r{i}", "fin": f, "pop": 1} for i, (d, f) in enumerate(runs)), key=lambda z: z["date"])
    return {"dates": [z["date"] for z in runs], "runs": runs}


def test_last_win_excludes_same_day():
    """最後の 1着を「今回の日より前」で探すのを「今回の日以前」に変えたら、当日の自分の勝ち(結果)が入って落ちる。"""
    hh = _hist(("2022-04-30", 1), ("2022-05-01", 1))
    assert g.last_win(hh, "2022-05-01") == (1, 1)
    assert g.last_win(_hist(("2022-05-01", 1)), "2022-05-01") == (None, None)
    assert g.last_win(_hist(("2022-01-01", 1), ("2022-03-01", 5), ("2022-04-01", 2)), "2022-05-01") == (120, 3)


def test_day_bands_edges_and_no_win():
    """日数の群の境(以下/超え)か、勝ちなしの行き先を変えたら落ちる。勝ちなしは 366 日以上に入る(2020-01 以降に勝ちが無い馬)。"""
    assert [g.day_band(v) for v in (90, 91, 180, 181, 365, 366, None)] == \
        ["≤90", "91〜180", "91〜180", "181〜365", "181〜365", "366 以上", "366 以上"]
    assert [g.long_band(v, "2023-03-01") for v in (365, 366, 730, 731, None)] == ["n/a", "366〜730", "366〜730", "731 以上", "731 以上"]
    assert g.long_band(800, "2022-12-31") == "n/a"


def test_body_weight_bands_and_missing():
    """馬体重の群の境か、無い馬(None・0)を除く扱いを変えたら落ちる。"""
    assert [g.bw_band(v) for v in (439, 440, 479, 480, 519, 520)] == ["≤439", "440〜479", "440〜479", "480〜519", "480〜519", "520 以上"]
    assert [g.bw_band(v) for v in (None, 0)] == ["n/a", "n/a"]
