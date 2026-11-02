"""Elo型レーティングモデル (強さ推定の層1候補、docs/model_candidates.md 4節)。

対戦(レース)ごとにレーティングを逐次更新する強さ推定モデル。新馬のコールドスタート
問題に初期レーティングで対応しやすく、調子の波(時間変化)も自然に表現できる。
多頭数レースは全出走馬の総当たりペア比較に分解して更新する。
"""

from __future__ import annotations


class EloRatingSystem:
    """馬ごとのEloレーティングを保持・更新するシステム。"""

    def __init__(self, initial_rating: float = 1500.0, k_factor: float = 32.0) -> None:
        self.initial_rating = initial_rating
        self.k_factor = k_factor
        self._ratings: dict[str, float] = {}

    def get_rating(self, horse_id: str) -> float:
        """馬のレーティングを取得する。未登録の馬は初期レーティングを返す。"""
        return self._ratings.get(horse_id, self.initial_rating)

    def update_from_race(self, finishing_order: list[str]) -> None:
        """レース結果からレーティングを更新する。

        finishing_order: 着順順(1着, 2着, ...)に並んだ馬ID(または馬名)のリスト。
        全出走馬の総当たりペア比較に分解し、平均更新幅を各馬に適用する。
        """
        n = len(finishing_order)
        if n < 2:
            return

        current_ratings = {horse: self.get_rating(horse) for horse in finishing_order}
        score_sums = {horse: 0.0 for horse in finishing_order}

        for i, horse_i in enumerate(finishing_order):
            for j, horse_j in enumerate(finishing_order):
                if i == j:
                    continue
                expected = 1.0 / (
                    1.0 + 10 ** ((current_ratings[horse_j] - current_ratings[horse_i]) / 400.0)
                )
                actual = 1.0 if i < j else 0.0
                score_sums[horse_i] += actual - expected

        for horse in finishing_order:
            delta = self.k_factor * score_sums[horse] / (n - 1)
            self._ratings[horse] = current_ratings[horse] + delta
