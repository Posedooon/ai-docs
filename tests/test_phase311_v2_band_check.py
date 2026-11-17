"""phase311 下調べの道具の守り(1 回だけの調べ。run して閉じたら tests/oneshot/ へ移す候補)。"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import phase311_v2_band_check as bc  # noqa: E402


def test_window_must_not_reach_gate_window():
    """読み込みか窓の終わりを 2024 年に延ばしたら、B-2・B-3 の門の窓(2024-01〜03)の結果を先に読んでしまう → 止まる。"""
    bc.check_bounds()  # 今の決まりは通る
    with pytest.raises(RuntimeError):
        bc.check_bounds(("2020-01-01", "2024-03-31"), ("2021-01-01", "2023-12-31"))
    with pytest.raises(RuntimeError):
        bc.check_bounds(("2020-01-01", "2023-12-31"), ("2021-01-01", "2024-01-05"))


def test_band_edges():
    """帯の境目(3 は 2〜3、4 は 4〜7、8 は 8 以下)を変えたら、設計で固定した 4 つの帯と数えが合わなくなる → 落ちる。"""
    assert [bc.band_of(p) for p in (1, 2, 3, 4, 7, 8, 18)] == ["1", "2-3", "2-3", "4-7", "4-7", "8+", "8+"]
