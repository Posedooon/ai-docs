"""phase84 の判定のテスト(合成データ、DB・ネットワークなし)。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import phase84_weight_ss as p82  # noqa: E402


def test_weight_thresholds():
    assert p82.j_weight_at("重", 470, 470) is True and p82.j_weight_at("重", 471, 470) is False
    assert p82.j_weight_at("不良", 460, 460) is True and p82.j_weight_at("不良", 465, 460) is False
    assert p82.j_weight_at("稍重", 450, 470) is None and p82.j_weight_at("重", None, 470) is None
    assert p82.j_weight_at("良", 450, 460, want_heavy=False) is True


def test_transfer_state():
    jra = ["2023-01-10", "2023-06-01"]
    assert p82.transfer_state("2022-12-31", jra, []) is None  # 中央の走より前
    assert p82.transfer_state("2023-07-01", jra, []) == "first"  # 直前が中央で 30 日
    assert p82.transfer_state("2023-08-01", jra, ["2023-07-01"]) == "later"  # 直前が地方
    assert p82.transfer_state("2024-06-01", jra, []) == "later"  # 中央から 180 日を超える
    assert p82.transfer_state("2023-06-01", jra, []) == "first"  # 同じ日の中央の走は「前」に入れない(2023-01-10 が直前、142 日)


def test_born_from():
    assert p82.born_from("2018105432", 2018) and not p82.born_from("2017100001", 2018)
    assert not p82.born_from(None, 2018) and not p82.born_from("abcd", 2018)


def test_j_ss():
    assert p82.j_ss("first", "シルバーステート") is True and p82.j_ss("later", "ロードカナロア") is False
    assert p82.j_ss(None, "シルバーステート") is None and p82.j_ss("first", None) is None
    assert p82.j_ss("later", "シルバーステート", "first") is None and p82.j_ss("first", "シルバーステート", "first") is True
