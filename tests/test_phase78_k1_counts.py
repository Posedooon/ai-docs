import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import phase78_k1_counts as k1  # noqa: E402


def test_conditions():
    assert k1.matches("H-a", "芝", 2000) and not k1.matches("H-a", "芝", 1800) and not k1.matches("H-a", "ダート", 2100)
    assert k1.matches("H-b", "ダート", 1200) and not k1.matches("H-b", "芝", 1200)
    assert k1.matches("H-c", "芝", 1600) and k1.matches("H-c", "ダート", 1800) and not k1.matches("H-c", "芝", 1400)


def test_race_filter():
    assert k1.is_flat_target_race("芝", "3歳以上1勝クラス", "")
    assert not k1.is_flat_target_race("芝", "障害3歳以上未勝利", "")
    assert not k1.is_flat_target_race("ダート", "2歳新馬", "")
    assert not k1.is_flat_target_race("ダート", "", "2歳新馬")
    assert not k1.is_flat_target_race("障", "", "")


def test_count():
    rows = [
        ("2021-05-01", "r1", "05339", "芝", 2400, "", "", 0, 1),   # H-a
        ("2021-05-01", "r2", "05339", "芝", 1600, "", "", 0, 1),   # 距離が外
        ("2022-06-01", "r3", "01122", "ダート", 1200, "", "", 0, 2),  # H-b・R1 と重なる
        ("2022-06-01", "r4", "01122", "ダート", 1400, "", "", 0, 7),  # H-b・R1 の対象外
        ("2022-06-01", "r5", "01122", "ダート", 1400, "", "", 1, None),  # 取消・除外
        ("2023-07-01", "r6", "01088", "ダート", 1800, "2歳新馬", "", 0, 1),  # 新馬
        ("2023-07-01", "r7", "01088", "ダート", 1800, "", "", 0, 1),  # H-c
        ("2023-07-01", "r8", "99999", "芝", 2400, "", "", 0, 1),   # 他の騎手
    ]
    out = k1.count(rows)
    assert out["H-a"]["rides"]["2021"] == 1 and out["H-a"]["rides_total"] == 1
    assert out["H-b"]["rides"]["2022"] == 2 and out["H-b"]["meeting_days"]["2022"] == 1
    assert out["H-b"]["r1_overlap_reference"]["2022"] == {"R1 と重なる(1〜3番人気)": 1, "R1 の対象外(4番人気以下)": 1}
    assert out["H-c"]["rides"]["2023"] == 1
    assert out["excluded"] == {"H-b|取消・除外": 1, "H-c|障害・新馬・芝ダ以外": 1}
