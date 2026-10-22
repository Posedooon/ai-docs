"""phase80 の件数と設計効果の部品のテスト(合成データ、DB・ネットワークなし)。"""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import phase80_counts as pc  # noqa: E402
import phase80_x5_deff as x5  # noqa: E402


def test_cluster_deff_independent_and_duplicated():
    rng = np.random.default_rng(0)
    d = rng.normal(size=4000)
    one = x5.cluster_deff(d, range(4000))  # 1 頭 1 クラスタなら比は 1
    assert one["deff"] == pytest.approx(1.0)
    dup = np.repeat(d[:1000], 4)  # 同じ値を 4 頭ずつ同じクラスタに → 比は約 4
    r = x5.cluster_deff(dup, np.repeat(np.arange(1000), 4))
    assert r["deff"] == pytest.approx(4.0) and r["clusters"] == 1000
    assert x5.cluster_deff(np.array([1.0]), [0])["deff"] is None


def test_lore_jra_conditions():
    sires = {"h1": "パイロ", "h2": "コパノリッキー", "h3": "ディープインパクト"}
    rows = [
        ("r1", "2022-01-05", "06", "ダート", "4歳以上1勝クラス", "重", "h1", 1, "横山典", 470, 7),   # 9・12・13
        ("r2", "2022-01-05", "06", "芝", "障害4歳以上未勝利", "不良", "h1", 1, "横山典", 470, 2),    # 障害は数えない
        ("r3", "2023-02-01", "05", "ダート", "3歳未勝利", "良", "h2", 5, "ルメー", 500, 1),           # 12 の良の母数
        ("r4", "2023-02-01", "05", "ダート", "3歳未勝利", "稍重", "h3", 3, "横山典", 480, 2),        # 9 の参考だけ
        ("r5", "2024-03-01", "06", "芝", "4歳以上2勝クラス", "重", "h3", 3, "横山典", None, 4),        # 馬体重なし・13 の参考
    ]
    out = pc.lore_jra(rows, sires)
    assert out["9_heavy_light"]["total"]["rides"] == 1 and out["9_heavy_light"]["detail"]["heavy_no_weight"] == 1
    assert out["9_ref_with_yayaomo"]["total"]["rides"] == 2
    assert out["12_heavy_sires"]["total"]["rides"] == 1 and out["12_ref_good_same_sires"]["total"]["rides"] == 1
    assert out["13_nori_inner_nakayama"]["total"]["rides"] == 1 and out["13_nori_inner_nakayama"]["detail"] == {"枠1〜2_人気6以下": 1}
    assert out["13_ref_waku1to3"]["total"]["rides"] == 2


def test_lore_nar_conditions():
    rows = [("n1", "2025-05-01", "35", 1600, "山本聡哉", "a", 1), ("n2", "2025-05-02", "36", 1400, "他", "b", 2),
            ("n3", "2025-05-03", "35", 1600, "山本聡哉", "c", 5), ("n4", "2025-06-01", "44", 2000, "達城龍次", "d", 8),
            ("n5", "2025-06-02", "44", 1800, "達城龍次", "e", None), ("n6", "2025-06-03", "44", 1600, "達城龍次", "f", 1)]
    out = pc.lore_nar(rows, {"山本聡哉"}, {"達城龍次"})
    assert out["11_yamamoto_morioka_mizusawa_pop1to3"]["total"]["rides"] == 1
    assert out["11_ref_all_pop1to3_same_tracks"]["total"]["rides"] == 2
    assert out["14_tatsushiro_oi_1800plus"]["total"]["rides"] == 2 and out["14_ref_2000plus"]["total"]["rides"] == 1


def test_bets_n_and_pop_band():
    assert pc.bets_n('{"bets": [1, 2]}') == 2 and pc.bets_n(None) == 0 and pc.bets_n("x") == 0
    assert [pc.pop_band(p) for p in (1, 4, 9, None)] == ["1〜3", "4〜5", "6以下", "不明"]
