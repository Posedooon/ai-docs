"""phase337 ばんえいの自厩舎騎乗(テスト 4 本: 窓の上限・所属を確認できない騎乗・今の所属を過去に当てない・騎手の中の比べ)。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import phase337_banei_own_stable as m  # noqa: E402
from db_window import WindowError  # noqa: E402


def test_window_after_june_2026_stops():
    """読み込みを期間の守りの無い読み方に替えると落ちる(取り置き 2026-07〜・前向きの期間を読んでしまう)。"""
    with pytest.raises(WindowError):
        m.load(("2026-02-07", "2026-07-01"))


def test_single_anchor_ride_is_unknown():
    """根拠が 1 つしかない騎手の騎乗を自厩舎か他厩舎に数えるように変えると落ちる(今の所属を過去に当てることになる)。"""
    table = {"J1": [("2026-11-25", "久田守")]}
    assert m.kind(table, "J1", "2024-05-01", "久田守") == "unknown"
    assert m.kind(table, "J9", "2024-05-01", "久田守") == "unknown"  # 表に無い騎手


def test_stable_only_between_matching_anchors():
    """前後の根拠が違う厩舎の間・最初の根拠より前・最後の根拠より後を埋めるように変えると落ちる。"""
    moved = [("2022-07-02", "岩本利春"), ("2026-11-25", "林豊")]
    same = [("2022-01-10", "金田勇"), ("2026-11-25", "金田勇")]
    assert m.stable_on(moved, "2024-05-01") is None
    assert m.stable_on(same, "2024-05-01") == "金田勇"
    assert m.stable_on(same, "2021-12-31") is None
    assert m.stable_on(same, "2026-12-01") is None


def test_within_jockey_removes_jockey_mix():
    """主の数字をまとめただけの差に変えると落ちる(腕のいい騎手ほど自厩舎に多く乗ると、騎手の差が自厩舎の差に見える)。"""
    # 騎手 A: 自厩舎 90・他 10、どちらも超過 +0.10。騎手 B: 自厩舎 10・他 90、どちらも超過 −0.10。
    a = np.array([[[90, 9.0], [10, 1.0]], [[10, -1.0], [90, -9.0]]])
    assert abs(m.within(a)) < 1e-9
    pooled = a.sum(0, keepdims=True)
    assert m.within(pooled) > 10  # まとめると +16pt に見える
