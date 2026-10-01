"""勝率・連対率・3着内率の一括計算と整合性チェック (reports/phase3b_design.md 2節)。

勝率(p1)からHarvilleモデルで連対率(p2)・3着内率(p3)を O(n^3) で一括計算する
(betting.place_probability / show_probability と同じ定義。全馬分を一度に求める)。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

TOLERANCE = 1e-6


class ProbabilityCheckError(ValueError):
    """確率の整合性チェック違反(出力してはいけない状態)。"""


@dataclass(frozen=True)
class FinishProbabilities:
    win: dict[str, float]
    top2: dict[str, float]
    top3: dict[str, float] | None  # 頭数2以下では None(3着が存在しない)

    @property
    def head_count(self) -> int:
        return len(self.win)

    def place_bet_probability(self, key: str) -> float:
        """複勝の的中確率(7頭以下は2着まで、8頭以上は3着まで。R4)。"""
        if self.head_count <= 7 or self.top3 is None:
            return self.top2[key]
        return self.top3[key]


def compute_finish_probabilities(win_probs: dict[str, float]) -> FinishProbabilities:
    keys = list(win_probs)
    p = [win_probs[k] for k in keys]
    n = len(keys)
    top2 = list(p)
    top3 = list(p)
    for j in range(n):
        rem_j = 1.0 - p[j]
        if rem_j <= 0:
            continue
        for k in range(n):
            if k == j:
                continue
            p_jk = p[j] * p[k] / rem_j  # j1着・k2着
            top2[k] += p_jk
            top3[k] += p_jk
            rem_jk = rem_j - p[k]
            if rem_jk <= 0:
                continue
            for h in range(n):
                if h == j or h == k:
                    continue
                top3[h] += p_jk * p[h] / rem_jk
    return FinishProbabilities(
        win=dict(win_probs),
        top2=dict(zip(keys, top2)),
        top3=dict(zip(keys, top3)) if n >= 3 else None,
    )


def check_finish_probabilities(fp: FinishProbabilities) -> list[str]:
    """違反内容のリストを返す(空なら整合)。"""
    errors: list[str] = []
    n = fp.head_count
    if n == 0:
        return ["出走馬がいません"]
    for key, p1 in fp.win.items():
        p2 = fp.top2[key]
        p3 = fp.top3[key] if fp.top3 is not None else None
        values = [p1, p2] + ([p3] if p3 is not None else [])
        if any(not math.isfinite(v) for v in values):
            errors.append(f"{key}: NaN/inf を含む")
            continue
        if not (-TOLERANCE <= p1 <= p2 + TOLERANCE <= 1 + 2 * TOLERANCE):
            errors.append(f"{key}: 0 ≤ 勝率 ≤ 連対率 ≤ 1 に違反 ({p1:.6f}, {p2:.6f})")
        if p3 is not None and not (p2 - TOLERANCE <= p3 <= 1 + TOLERANCE):
            errors.append(f"{key}: 連対率 ≤ 3着内率 ≤ 1 に違反 ({p2:.6f}, {p3:.6f})")
    if abs(sum(fp.win.values()) - 1.0) > TOLERANCE:
        errors.append(f"勝率の合計 {sum(fp.win.values()):.6f} ≠ 1")
    if n >= 2 and abs(sum(fp.top2.values()) - 2.0) > TOLERANCE:
        errors.append(f"連対率の合計 {sum(fp.top2.values()):.6f} ≠ 2")
    if fp.top3 is not None and abs(sum(fp.top3.values()) - 3.0) > TOLERANCE:
        errors.append(f"3着内率の合計 {sum(fp.top3.values()):.6f} ≠ 3")
    return errors


def validate_finish_probabilities(fp: FinishProbabilities) -> None:
    errors = check_finish_probabilities(fp)
    if errors:
        raise ProbabilityCheckError("; ".join(errors))


def summary_text(fp: FinishProbabilities) -> str:
    parts = [f"Σ勝率={sum(fp.win.values()):.3f}", f"Σ連対率={sum(fp.top2.values()):.3f}"]
    if fp.top3 is not None:
        parts.append(f"Σ3着内率={sum(fp.top3.values()):.3f}")
    return ", ".join(parts)
