"""phase269 v1.1 の計算の部品(scripts/banei_video/pose_math.py)の守り。設計 4 章 v1.1・5 章 (5)〜(7)。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "phase269_pose_math", Path(__file__).resolve().parents[1] / "scripts" / "banei_video" / "pose_math.py")
pm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pm)


def test_find_h_skips_short_split_runs():
    """分割が 10 秒未満で消える所を H にしたり、分割の始まりを H にしたりしたら落ちる。"""
    split = [False] * 5 + [True] * 6 + [False] * 2 + [True] * 12 + [False] * 3 + [True] * 4
    assert pm.find_h(split) == 5 + 6 + 2 + 12
    assert pm.find_h([True] * 9 + [False]) is None


def test_measures_unchanged_by_left_right_mirror():
    """進む向きをそろえずに角度を出すようにしたら(左右の反転で値が変わったら)落ちる。"""
    kp = {"nose": (100, 260, 0.9), "neck_base": (180, 200, 0.9), "tail_base": (380, 180, 0.9),
          "back_left_thai": (350, 220, 0.9), "back_left_paw": (420, 330, 0.9),
          "back_right_thai": (345, 225, 0.9), "back_right_paw": (380, 335, 0.9),
          "front_left_paw": (190, 300, 0.9), "front_right_paw": (210, 305, 0.9)}
    a = pm.measures(kp)
    mirrored = {k: (1280 - x, y, c) for k, (x, y, c) in kp.items()}
    b = pm.measures(mirrored)
    assert a == b
    assert a["back_tilt"] > 0 and a["neck_drop"] > 0  # 前のめり・頭が下がる向きが正
    assert a["ground_tilt"] > pm.SLOPE_MIN_DEG and pm.on_slope(a)  # 前の蹄が高い = 坂の上
    assert pm.measures({**kp, "neck_base": (180, 200, 0.3)})["back_tilt"] is None  # 確信度 0.5 未満は使わない


def test_dedupe_merges_duplicates_keeps_separate():
    """二重の枠を残したり、離れた別の馬の枠を消したりしたら落ちる。"""
    boxes = [[100, 100, 300, 250], [110, 105, 305, 255], [150, 120, 250, 220], [600, 100, 800, 250]]
    scores = [0.95, 0.9, 0.8, 0.85]
    keep = pm.dedupe(boxes, scores)
    assert sorted(keep) == [0, 3]  # 1 は IoU で、2 は包含で消える
