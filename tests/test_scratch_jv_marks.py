"""JV の異常の印で「走っていない」とみなす印の集まりの見張り(問題台帳 P125、総覧 28)。写しは 1 文字も変えず、import して比べるだけ。

入れた物: site_race_level・yosou3_features・phase214_sale_price・site_handicap・site_unwon の NOT_STARTED と、
jvdata.entry_row が単勝オッズを空にする印。
入れていない物: site_blinker.NOT_RUN(今は発走除外が無い = C-2。初ブリンカーの除外の枝 wip/1120-c2-blinker-scratch を
入れる日に、ここへ足す)、SQL の中に書いた scripts/jvhist/rules.py・retro_common.py(読み取れる定数が無い)、
着順・オッズの列で決める側(test_results_rules.py・test_jvdata.py、枝 wip/1120-small-fixes の test_scratch_copies.py)。
"""
from __future__ import annotations

from keiba_ai import jvdata


def _se(mark: str | None) -> dict:
    """entry_row が読む欄だけの作り物の 1 頭(1 着・単勝 3.4 倍で走った馬に、異常の印 mark だけを付ける)。"""
    return {"race_id": "202605040811", "horse_id": "h1", "post_position": 1, "horse_number": 1, "horse_name": "テスト",
            "sex": "牡", "age": 3, "weight_carried": 55.0, "jockey_name": "騎手", "jockey_code": "01234",
            "trainer_name": "調教師", "east_west": "1", "body_weight": 480, "body_weight_diff": 0,
            "abnormal": mark, "finish_raw": 1, "finish": 1, "time": 95.0, "margin_code": "   ", "margin_plus": ("", ""),
            "corners": (1, 1), "last_3f": 34.0, "win_odds": 3.4, "win_pop": 1}


def test_jv_not_started_marks_agree():
    """JV の「走っていない」印の集まり(取消・競走除外・発走除外)を、どこか 1 か所だけ書き換えたら落ちる
    (JV の取り込みと、前走の相手の札・予想3 と 3 つの見方・セリの札と来にくい人気薄・ハンデ差の札が、同じ馬を別々に出走扱いにする)。"""
    import phase214_sale_price
    import site_handicap
    import site_race_level
    import site_unwon
    import yosou3_features

    assert jvdata.entry_row(_se(None))["win_odds"] == 3.4  # 印の無い馬はオッズを残す(作り物の入力が崩れていないこと)
    blanked = {m for m in jvdata.ABNORMAL.values() if jvdata.entry_row(_se(m))["win_odds"] is None}
    copies = {"site_race_level": site_race_level.NOT_STARTED, "yosou3_features": yosou3_features.NOT_STARTED,
              "phase214_sale_price": phase214_sale_price.NOT_STARTED, "site_handicap": site_handicap.NOT_STARTED,
              "site_unwon": site_unwon.NOT_STARTED}
    for name, marks in copies.items():
        assert set(marks) == blanked, name
