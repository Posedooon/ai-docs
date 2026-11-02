"""phase46 H011 クラスの昇級・格下げの部品のテスト(合成データ・実際の条件の文字列の例)。"""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import h011_class_change as hc  # noqa: E402


def test_class_rank_fullwidth_and_special_races():
    assert hc.class_rank("サラ系３歳以上 ２勝クラス", "茨城新聞杯") == 2  # 全角・特別戦(旧判定はオープンに誤る)
    assert hc.class_rank("サラ系４歳以上 ３勝クラス", "迎春S") == 3
    assert hc.class_rank("サラ系３歳以上1勝クラス", None) == 1
    assert hc.class_rank("サラ系２歳 新馬", None) == 0 and hc.class_rank("サラ系３歳 未勝利", None) == 0
    assert hc.class_rank("サラ系４歳以上 1000万下", None) == 2  # 古い呼び名
    assert hc.class_rank("サラ系３歳以上 オープン", "有馬記念") == hc.OPEN


def test_age_cond():
    assert hc.age_cond("サラ系３歳以上 ２勝クラス") == "古馬混合"
    assert hc.age_cond("サラ系２歳 未勝利") == "2歳" and hc.age_cond("サラ系３歳 1勝クラス") == "3歳限定"


def test_groups_of():
    prev = ("2024-01-01", "r1", 1)
    g = hc.groups_of(2, prev, 1, 1, 30)
    assert g["A_up"] is True and g["A_down"] is None
    g = hc.groups_of(1, ("2024-01-01", "r1", 2), 1, 1, 30)
    assert g["A_up"] is False  # 同じクラスで2着 → 昇級初戦の対照
    g = hc.groups_of(1, ("2024-01-01", "r1", 7), 2, 1, 30)
    assert g["A_down"] is True and g["A_up"] is None
    g = hc.groups_of(1, ("2024-01-01", "r1", 7), 1, 1, 30)
    assert g["A_down"] is False
    assert hc.groups_of(1, ("2024-01-01", "r1", 1), 0, 0, 30)["skip"] == "未勝利馬の格上出走"
    assert hc.groups_of(1, prev, 1, 1, 400)["skip"]  # 365 日超
    assert hc.groups_of(1, None, None, 1, None)["skip"]


def test_strat_diff_weighting():
    # 層 0: 当て 0.5・対照 0.1(当て 2 頭)、層 1: 当て 0.0・対照 0.0(当て 1 頭)→ (2·0.4 + 1·0)/3
    flag = np.array([True, True, False, True, False])
    val = np.array([0.5, 0.5, 0.1, 0.0, 0.0])
    st = np.array([0, 0, 0, 1, 1])
    arr = hc.strat_sums(flag, val, st, np.zeros(5, int), 1, 2)
    assert hc.strat_diff(arr.sum(0), 2)[0] == pytest.approx(0.8 / 3)


def test_unwon_rule_only_when_career_seen():
    prev = ("2024-01-01", "r1", 1)
    assert hc.groups_of(1, prev, 0, 0, 30, career_seen=True)["skip"] == "未勝利馬の格上出走"
    g = hc.groups_of(2, ("2024-01-01", "r1", 1), 1, 0, 30, career_seen=False)  # 2020 年より前の勝ちが見えない古馬
    assert g["skip"] is None and g["A_up"] is True
