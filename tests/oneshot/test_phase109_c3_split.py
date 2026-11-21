"""phase109_c3_split(上がり好走の差を年齢・札の割合で分ける 1 回だけの数え)のテスト。合成の入力だけ。4 本(分けの境目 3・読み方 1)。"""
from types import SimpleNamespace

import phase109_c3_split as s


def test_share_band_boundaries():
    """帯の境目(4割ちょうど・半分ちょうど)を「以上」から「より上」に変えたら落ちる。対策の線(4割以上・半分以上)と同じ切り方。"""
    assert [s.share_band(t, 10) for t in (3, 4, 5)] == ["4割未満", "4〜5割", "5割以上"]
    assert [s.share_band(t, 11) for t in (4, 5, 6)] == ["4割未満", "4〜5割", "5割以上"]


def test_age_cell_reads_fullwidth_and_class():
    """全角の「２歳」を読めなくなる・2歳の新馬や未勝利が 1勝クラスの群に混ざると落ちる。"""
    assert s.age_cell("サラ系２歳 1勝クラス", None, True) == "2歳 1勝クラス・オープン"
    assert s.age_cell("2歳未勝利", None, True) == "2歳 未勝利" and s.age_cell("2歳新馬", None, True) == "2歳 新馬"
    assert s.age_cell(None, "札幌2歳ステークス", True) == "2歳 1勝クラス・オープン"
    assert s.age_cell("3歳以上1勝クラス", "特別", True) == "2歳以外"
    assert s.age_cell("サラ系２歳 2歳", "2歳ー5組", False) == "2歳戦" and s.age_cell("サラ系一般 C2", None, False) == "2歳以外"


def test_split_rows_share_uses_all_runners_and_counts_unknown():
    """割合の分母を「判定できた馬だけ」に変える・条件の無いレースを黙って落とすと落ちる。"""
    def row(rid, flag):
        return SimpleNamespace(race_id=rid, flags={"C3": flag})
    rows = [row("a", True), row("a", True), row("a", None), row("a", None), row("a", False),  # 2/5 = 4割
            row("b", True), row("b", None)]  # 条件の無いレース、1/2 = 半分
    age, share, unknown = s.split_rows(rows, {"a": ("2歳未勝利", None)}, True)
    assert {k: len(v) for k, v in share.items()} == {"4〜5割": 5, "5割以上": 2}
    assert {k: len(v) for k, v in age.items()} == {"2歳 未勝利": 5} and unknown == 2


def test_reading_needs_both_groups_and_interval():
    """対照が少ない群を読んでしまう・幅が 0 をまたぐのに「残っている」と書くと落ちる。"""
    e = {"ci95": [0.001, 0.03]}
    assert s.reading({"n": 5000, "n_control": 299, "excess_top3": e}) == "数が足りない"
    assert s.reading({"n": 5000, "n_control": 300, "excess_top3": e}) == "残っている"
    assert s.reading({"n": 5000, "n_control": 300, "excess_top3": {"ci95": [-0.001, 0.03]}}) == "残っているとは確認できない"
    assert s.reading({"n": 5000, "n_control": 300, "excess_top3": {"ci95": [-0.03, -0.001]}}) == "逆向き"
