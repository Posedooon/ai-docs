"""ベースライン予想ロジック (候補A1: 手動ヒューリスティック重み付けスコア)。

設計根拠: docs/model_candidates.md 2節。特徴量ごとに人手で重みを設定し
線形結合してスコア化する。パラメータ最適化を伴わないため過学習の余地がなく、
少データでも動作するweek2-4のベースラインモデルとして採用。

インターフェース仕様: docs/mvp_spec.md 4.1節。

## 距離区分別モデル (2026-10-02〜、第1弾: 中距離)
短距離〜マイル(short_mile)/中距離(middle)/長距離(long)で重要な指標の重み付けが
異なるという想定(例: 短距離は枠順バイアス・瞬発力の寄与が大きく、中距離は
コース適性・ペース配分・スタミナの寄与が大きい)のもと、距離区分ごとに異なる
feature_weightsを使うHorseRaceAdvisorを使い分ける。現時点では中距離のみ
専用重みを用意し、短距離・長距離は今後の課題(汎用重みのまま)。
DISTANCE_CATEGORY_FEATURE_WEIGHTS[category]をHorseRaceAdvisor(feature_weights=...)
に渡すことで使い分ける(backtest.py/cli.py参照)。
"""

from __future__ import annotations

# 特徴量ごとの重み (docs/mvp_spec.md 4.1 記載の簡略化された特徴量に対応)。
# time_index(タイム指数)/track_bias(トラックバイアス)/course_aptitude(コース適性)は
# features.py参照。いずれも人手で設定した重みであり、最適化は行っていない
# (候補A1の設計方針どおり)。距離区分を問わない汎用の重み。
_FEATURE_WEIGHTS: dict[str, float] = {
    "recent_form": 0.30,
    "track_score": 0.15,
    "jockey_score": 0.10,
    "time_index": 0.20,
    "track_bias": 0.10,
    "course_aptitude": 0.15,
}

# 中距離(1601〜2400m)特化の重み (2026-10-02追加、距離区分別モデルの第1弾)。
# 根拠(ユーザー確認の観点):
# - コース適性(course_aptitude)・タイム指数(time_index): 中距離はコース形態
#   (坂・直線長さ等)とスタミナの寄与が大きいため汎用重みより引き上げ
# - トラックバイアス(track_bias): 枠順の有利不利は助走距離が長い中距離では
#   短距離ほど致命的でないため汎用重みより引き下げ
# - pace_style(脚質)/track_condition_aptitude(馬場適性): 中距離はペース配分・
#   馬場状態への適応力の寄与が大きいと考えられるため新規に重みを割り当てた
# - weight_burden(斤量負担): 距離が伸びるほど斤量の影響(スタミナ消耗)が
#   大きくなるという一般論に基づき新規に重みを割り当てた
# いずれも人手設定であり、A2(ロジスティック回帰)等によるデータ駆動の最適化は
# 今後の課題。
_MIDDLE_DISTANCE_FEATURE_WEIGHTS: dict[str, float] = {
    "recent_form": 0.18,
    "track_score": 0.08,
    "jockey_score": 0.08,
    "time_index": 0.18,
    "track_bias": 0.05,
    "course_aptitude": 0.18,
    "pace_style": 0.10,
    "track_condition_aptitude": 0.07,
    "weight_burden": 0.08,
}

# distance_category(features.py参照)の値 → 専用feature_weightsの対応表。
# 短距離(short_mile)・長距離(long)は専用重み未整備のため汎用重み(_FEATURE_WEIGHTS)
# にフォールバックして使うこと(未登録のキーはcli.py/backtest.py側で判定)。
DISTANCE_CATEGORY_FEATURE_WEIGHTS: dict[str, dict[str, float]] = {
    "middle": _MIDDLE_DISTANCE_FEATURE_WEIGHTS,
}


class HorseRaceAdvisor:
    """期待値ベース買い目推奨AIの基本スコアモデル(候補A1: ヒューリスティック)。"""

    def __init__(self, feature_weights: dict[str, float] | None = None) -> None:
        self._feature_weights = feature_weights or _FEATURE_WEIGHTS

    def _score(self, horse: dict) -> float:
        return sum(
            horse[feature] * weight
            for feature, weight in self._feature_weights.items()
            if feature in horse
        )

    def score(self, horse: dict) -> float:
        """単一馬の特徴量(recent_form/track_score/jockey_score等)からスコアを算出する。

        backtest.py等、レース一覧ではなく馬単位でスコアが必要な外部呼び出し向けの
        公開インターフェース。
        """
        return self._score(horse)

    def predict_top_horses(self, races: list[dict], top_n: int = 3) -> list[dict]:
        """races[0]["horses"] を予想スコア降順に並べ替えた上位top_n件を返す。

        各要素に "score" キーを付与する。同点の場合は安定ソートにより
        入力順を保持する。
        """
        horses = races[0]["horses"]
        scored = [{**horse, "score": self._score(horse)} for horse in horses]
        scored.sort(key=lambda h: h["score"], reverse=True)
        return scored[:top_n]
