"""scripts/blinker_check.py(phase35)の判定のテスト。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import blinker_check as bc  # noqa: E402


def test_status_of_unknown_when_race_not_ok_or_row_missing():
    ok, b = {"r1"}, {("r1", 3): (1, "1"), ("r2", 3): (0, "2")}
    assert bc.status_of("r1", 3, ok, b) == 1
    assert bc.status_of("r1", 4, ok, b) is None  # 馬番がつながらない
    assert bc.status_of("r2", 3, ok, b) is None  # レースの取得が ok でない


def test_classify():
    assert bc.classify(1, [0, 0])["first"] is True
    assert bc.classify(0, [0, 1])["first"] is False and bc.classify(0, [0, 1])["never_ctrl"] is None
    assert bc.classify(1, [0, 1])["first"] is None and bc.classify(1, [0, 1])["repeat"] is True
    assert bc.classify(0, [0, 1])["removed"] is True
    assert bc.classify(1, [])["first"] is None  # 前走なし
    assert bc.classify(1, [0, None])["first"] is None  # 前走に分からない走
    assert bc.classify(None, [0])["first"] is None
