"""予想パイプライン (docs/mvp_spec.md 4.2節のインターフェース・docs/requirements.md 4.3節に対応)。

強さ推定(model.py の候補A1 / rating.py のElo型)→ 確率変換(betting.py の
Harville/Plackett-Luce)→ バイアス補正(bias.py で採用されたパターン)→
買い目候補生成、という一連の流れを統合するオーケストレーション層。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from keiba_ai.betting import expected_value, quinella_probability, wide_probability

MARK_SEQUENCE: tuple[str, ...] = ("◎", "〇", "▲", "△", "×", "α", "β")


class BiasPatternLike(Protocol):
    """apply_bias_adjustmentが要求する最小限のインターフェース(bias.BiasPatternResultや
    storageから読み込んだレコードのどちらでも渡せるようにProtocolで緩く定義する)。"""

    condition: dict
    edge: float
    status: str


@dataclass
class BetSuggestion:
    """買い目候補 (docs/mvp_spec.md 4.2節)。"""

    bet_type: str
    combination: list[str]
    probability: float
    expected_value: float | None
    mark: str


@dataclass
class RacePrediction:
    """レース単位の予想結果 (docs/mvp_spec.md 4.2節)。"""

    race_id: str
    horse_scores: list[dict]
    suggestions: list[BetSuggestion] = field(default_factory=list)
    # 以下は cli.predict_race が設定する(reports/phase2_design.md 3章 v1.1)。
    # odds_snapshots: 優先順(手動 → 自動取得)の odds.OddsSnapshot
    odds_snapshots: list = field(default_factory=list)
    # 馬キー → 3着内確率(Harville)
    show_probabilities: dict = field(default_factory=dict)
    # probabilities.FinishProbabilities(勝率・連対率・3着内率、整合性チェック済み)
    finish: object | None = None
    # 馬キー → 馬名
    horse_names: dict = field(default_factory=dict)
    # 馬キー → 単勝人気・単勝オッズ(実オッズ=確定/中間/手動の場合のみ。予想オッズは使わない)
    # 「人気」は単勝オッズの昇順(公式の人気順ではない)。中間オッズのときは odds_as_of がその時点(phase16)
    popularity: dict = field(default_factory=dict)
    win_odds: dict = field(default_factory=dict)
    odds_as_of: str | None = None
    odds_source: str | None = None  # 人気に使ったオッズの取得元(jra / netkeiba / manual。phase17)
    # オッズ表示の取消・除外で確率計算から外した馬名(phase16。記録用)
    scratched_excluded: list = field(default_factory=list)
    # recommend.BetPlan(A: 的中率最優先) / recommend.SkipDecision
    plan_a: object | None = None
    # 連系の買い目B(参考、plan_b.build_plan_b の dict。判定には使わない。phase21)
    plan_b: dict | None = None
    # 騎手補正(参考、jockey_adj.apply_jockey_adj の dict。判定には使わない。phase25 A)
    jockey_adj: dict | None = None
    skip_decision: object | None = None
    # 利用者に必ず表示すべき注意事項(モード・情報源・欠損など)
    notices: list[str] = field(default_factory=list)
    # レース展開予想(cli.build_pace_view。隊列・脚質・想定ペース)
    pace_view: dict | None = None
    # 馬場の発表値・使用値(phase8): {"announced": str|None, "used": str|None, "manual": bool}
    going_info: dict | None = None
    # 馬場・ペースのシナリオ(cli.build_scenarios。表示専用、記録しない)
    scenarios: dict | None = None
    # 展開シミュレーション(cli.build_simulation_view。表示専用、記録しない)
    simulation: dict | None = None


def assign_marks(ranked_horses: list[str]) -> dict[str, str]:
    """勝率降順に並んだ馬に◎〇▲△×αβの印を割り当てる(対応範囲外は空文字)。"""
    return {
        horse: MARK_SEQUENCE[i] if i < len(MARK_SEQUENCE) else ""
        for i, horse in enumerate(ranked_horses)
    }


def _matches_condition(horse_conditions: dict, pattern_condition: dict) -> bool:
    return all(horse_conditions.get(key) == value for key, value in pattern_condition.items())


def apply_bias_adjustment(
    win_probs: dict[str, float],
    horse_conditions: dict[str, dict],
    active_patterns: list[BiasPatternLike],
) -> dict[str, float]:
    """requirements.md 4.2.1: 採用済み(status=="active")バイアスパターンに合致する
    馬の勝率にエッジを加減し、合計が1になるよう再正規化する。

    合致するパターンがない場合、またはactive_patternsが空の場合はwin_probsをそのまま返す。
    """
    adjusted = dict(win_probs)
    for horse, conditions in horse_conditions.items():
        if horse not in adjusted:
            continue
        for pattern in active_patterns:
            if getattr(pattern, "status", None) != "active":
                continue
            if _matches_condition(conditions, pattern.condition):
                adjusted[horse] = max(0.0, adjusted[horse] + pattern.edge)

    total = sum(adjusted.values())
    if total <= 0:
        return win_probs
    return {horse: value / total for horse, value in adjusted.items()}


def build_race_prediction(
    race_id: str,
    win_probs: dict[str, float],
    win_odds: dict[str, float] | None = None,
    quinella_odds: dict[tuple[str, str], float] | None = None,
    wide_odds: dict[tuple[str, str], float] | None = None,
) -> RacePrediction:
    """勝率(バイアス補正済み)から買い目候補(単勝・馬連・ワイド)を生成する。

    requirements.md 4.3節の出力例(◎単勝xx% ◎-〇馬連vv% ◎-△ワイドzz%)に対応。
    馬連は上位2頭(◎-〇)、ワイドは1位と4位(◎-△)を対象とする(出走頭数が
    不足する場合は該当する買い目候補を省略する)。
    """
    ranked = sorted(win_probs, key=lambda h: win_probs[h], reverse=True)
    marks = assign_marks(ranked)
    horse_scores = [
        {"name": horse, "win_probability": win_probs[horse], "mark": marks[horse]}
        for horse in ranked
    ]

    suggestions: list[BetSuggestion] = []
    if not ranked:
        return RacePrediction(race_id=race_id, horse_scores=horse_scores, suggestions=suggestions)

    top = ranked[0]
    win_odds = win_odds or {}
    win_ev = expected_value(win_probs[top], win_odds[top]) if top in win_odds else None
    suggestions.append(BetSuggestion("単勝", [top], win_probs[top], win_ev, marks[top]))

    if len(ranked) >= 2:
        second = ranked[1]
        q_prob = quinella_probability(win_probs, top, second)
        quinella_odds = quinella_odds or {}
        q_odds = quinella_odds.get((top, second)) or quinella_odds.get((second, top))
        q_ev = expected_value(q_prob, q_odds) if q_odds else None
        suggestions.append(
            BetSuggestion("馬連", [top, second], q_prob, q_ev, f"{marks[top]}-{marks[second]}")
        )

    if len(ranked) >= 4:
        fourth = ranked[3]
        w_prob = wide_probability(win_probs, top, fourth)
        wide_odds = wide_odds or {}
        w_odds = wide_odds.get((top, fourth)) or wide_odds.get((fourth, top))
        w_ev = expected_value(w_prob, w_odds) if w_odds else None
        suggestions.append(
            BetSuggestion("ワイド", [top, fourth], w_prob, w_ev, f"{marks[top]}-{marks[fourth]}")
        )

    return RacePrediction(race_id=race_id, horse_scores=horse_scores, suggestions=suggestions)
