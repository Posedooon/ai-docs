"""バックテスト(性能検証)モジュール (docs/requirements.md 7節の評価指標に対応)。

storageに蓄積された過去レース結果に対し、walk-forward方式(未来の情報を使わず、
処理時点までのレースだけで強さ推定モデル(Elo or 候補A1)を逐次更新する)で
予想精度・回収率を評価する。ルックアヘッドバイアス(未来の結果を学習に混入させる
誤り)を避けるため、各レースの予想は「そのレースを含む更新を行う前」の
強さ推定で行う。
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field

from keiba_ai import storage
from keiba_ai.betting import scores_to_win_probabilities
from keiba_ai.bias import (
    MIN_SAMPLE_SIZE,
    MIN_UNIQUE_HORSE_COUNT,
    BiasPatternResult,
    benjamini_hochberg,
    evaluate_bias_pattern,
)
from keiba_ai.features import (
    FeatureHistory,
    body_weight_diff_bucket,
    distance_bucket,
    post_position_group,
)
from keiba_ai.features import distance_category as _distance_category
from keiba_ai.model import HorseRaceAdvisor
from keiba_ai.rating import EloRatingSystem

_STRENGTH_MODELS = ("elo", "a1")


@dataclass
class BacktestReport:
    """バックテストの集計結果 (requirements.md 7節: 的中率・回収率・順位妥当性)。"""

    races_evaluated: int = 0
    win_hits: int = 0
    quinella_hits: int = 0
    wide_hits: int = 0
    win_stake: float = 0.0
    win_payout: float = 0.0
    rank_correlations: list[float] = field(default_factory=list)
    skipped_races: int = 0

    @property
    def win_hit_rate(self) -> float:
        return self.win_hits / self.races_evaluated if self.races_evaluated else 0.0

    @property
    def quinella_hit_rate(self) -> float:
        return self.quinella_hits / self.races_evaluated if self.races_evaluated else 0.0

    @property
    def wide_hit_rate(self) -> float:
        return self.wide_hits / self.races_evaluated if self.races_evaluated else 0.0

    @property
    def win_roi(self) -> float:
        """単勝の回収率(1.0=収支トントン、1.0未満=マイナス収支)。"""
        return self.win_payout / self.win_stake if self.win_stake else 0.0

    @property
    def mean_rank_correlation(self) -> float:
        """予想順位と実際の着順のSpearman順位相関係数の平均(-1〜1、高いほど妥当)。"""
        if not self.rank_correlations:
            return 0.0
        return sum(self.rank_correlations) / len(self.rank_correlations)


def _spearman_correlation(predicted_ranks: list[float], actual_ranks: list[float]) -> float | None:
    """Spearman順位相関係数を計算する(scipy不使用、タイなしの単純実装)。

    出走頭数が2未満、または分散が0(全馬同着扱い等)の場合はNoneを返す。
    """
    n = len(predicted_ranks)
    if n < 2:
        return None

    mean_p = sum(predicted_ranks) / n
    mean_a = sum(actual_ranks) / n
    cov = sum((p - mean_p) * (a - mean_a) for p, a in zip(predicted_ranks, actual_ranks))
    var_p = sum((p - mean_p) ** 2 for p in predicted_ranks)
    var_a = sum((a - mean_a) ** 2 for a in actual_ranks)
    if var_p == 0 or var_a == 0:
        return None
    return cov / (var_p**0.5 * var_a**0.5)


def _fetch_races_ordered(conn: sqlite3.Connection) -> list[str]:
    """dateが設定されているレースを日付順に、未設定のレースはrace_id順で末尾に追加する。

    race_idは年+競馬場+開催回+開催日次+R番号のエンコードのため、同日付内のタイブレーク
    としても妥当な近似順序になる。
    """
    conn.row_factory = sqlite3.Row
    with_date = conn.execute(
        "SELECT race_id FROM races WHERE date IS NOT NULL ORDER BY date, race_id"
    ).fetchall()
    without_date = conn.execute(
        "SELECT race_id FROM races WHERE date IS NULL ORDER BY race_id"
    ).fetchall()
    return [row["race_id"] for row in (*with_date, *without_date)]


def build_feature_history(
    conn: sqlite3.Connection,
    before_date: str | None = None,
    exclude_race_ids: frozenset[str] | set[str] = frozenset(),
) -> FeatureHistory:
    """storage内の確定済み全レースを時系列順に処理し、現時点までの
    FeatureHistoryを構築する(cli.pyのpredictコマンド等、未来のレースを
    予想する前に「現在までの蓄積」が必要な場面向け)。

    run_walk_forward_backtestのa1分岐と同じ更新ロジック(features.FeatureHistory.
    update())を使う。スコアリングは行わない(呼び出し側がget_features()を使う)。

    before_date(YYYY-MM-DD): 指定すると、その日付以降(当日を含む)のレースと
    日付不明のレースを除外する(予想対象レース以降の結果が特徴量に混ざる
    リークの防止、reports/phase2_design.md RV-02)。
    exclude_race_ids: 予想対象レース自身など、明示的に除外するrace_id。
    """
    feature_history = FeatureHistory()
    for race_id in _fetch_races_ordered(conn):
        if race_id in exclude_race_ids:
            continue
        if before_date is not None:
            race_row = storage.get_race(conn, race_id)
            race_day = race_row.get("date") if race_row else None
            if race_day is None or race_day >= before_date:
                continue
        entries = storage.get_entries_for_race(conn, race_id)
        if len(entries) < 2:
            continue
        horse_keys = [entry.get("horse_id") or str(entry.get("horse_number")) for entry in entries]
        finish_positions = [entry.get("finish_position") for entry in entries]
        if any(fp is None for fp in finish_positions) or len(set(horse_keys)) != len(horse_keys):
            continue

        race = storage.get_race(conn, race_id)
        track_code = race.get("track_code") if race else None
        surface = race.get("surface") if race else None
        race_date = race.get("date") if race else None
        distance_m = race.get("distance_m") if race else None
        direction = race.get("direction") if race else None
        track_condition = race.get("track_condition") if race else None
        head_count = len(entries)

        for key, entry, finish_position in zip(horse_keys, entries, finish_positions):
            feature_history.update(
                key,
                entry.get("jockey_name"),
                track_code,
                finish_position,
                head_count,
                time_seconds=entry.get("time"),
                surface=surface,
                distance_m=distance_m,
                track_condition=track_condition,
                date=race_date,
                post_position=entry.get("post_position"),
                direction=direction,
                passing_order=entry.get("passing_order"),
                weight_carried=entry.get("weight_carried"),
            )

    return feature_history


def run_walk_forward_backtest(
    conn: sqlite3.Connection,
    elo: EloRatingSystem | None = None,
    strength_model: str = "elo",
    advisor: HorseRaceAdvisor | None = None,
    distance_category: str | None = None,
) -> BacktestReport:
    """storage内の全レースに対しwalk-forwardバックテストを実行する。

    各レースについて:
    1. そのレース「時点より前」の強さ推定(Eloレーティング or 候補A1特徴量スコア)で
       単勝確率を推定する
    2. 単勝1位(◎)・馬連(◎-〇)・ワイド(◎-△)の的中有無を実際の着順と照合する
    3. 単勝オッズが判明していれば、◎の単勝馬券(1単位)の損益を集計する
    4. 予想順位(スコア降順)と実際の着順のSpearman相関を記録する
    5. 最後に、このレースの実際の着順で強さ推定を更新する(次レース以降に反映)

    finish_positionが欠損している出走馬がいるレースは評価対象外としてスキップする
    (不完全な結果でバックテストすると指標が歪むため)。

    strength_model: "elo"(既定、rating.EloRatingSystem)または"a1"(候補A1、
        model.HorseRaceAdvisor + features.FeatureHistoryによる特徴量ベーススコア。
        同一馬の複数回出走が無くても近走成績等から予想できる)。
    distance_category: None(既定)の場合は全レースを評価対象とする。
        "short_mile"/"middle"/"long"(features.distance_categoryの分類)を指定すると、
        この区分に一致するレースのみをBacktestReportに集計する(距離区分別モデルの
        性能検証用)。ただし履歴の蓄積(feature_history.update/elo.update_from_race)は
        対象外のレースを含め全レースで引き続き実施する(recent_form等は距離を問わず学習するべきため)。
    """
    if strength_model not in _STRENGTH_MODELS:
        raise ValueError(
            f"unknown strength_model: {strength_model!r} (expected one of {_STRENGTH_MODELS})"
        )

    use_a1 = strength_model == "a1"
    feature_history: FeatureHistory | None = None
    if use_a1:
        advisor = advisor or HorseRaceAdvisor()
        feature_history = FeatureHistory()
    else:
        elo = elo or EloRatingSystem()
    report = BacktestReport()

    for race_id in _fetch_races_ordered(conn):
        entries = storage.get_entries_for_race(conn, race_id)
        if len(entries) < 2:
            report.skipped_races += 1
            continue

        horse_keys = [entry.get("horse_id") or str(entry.get("horse_number")) for entry in entries]
        finish_positions = [entry.get("finish_position") for entry in entries]
        if any(fp is None for fp in finish_positions) or len(set(horse_keys)) != len(horse_keys):
            report.skipped_races += 1
            continue

        if use_a1 or distance_category is not None:
            race = storage.get_race(conn, race_id)
        else:
            race = None

        race_matches_category = (
            distance_category is None
            or _distance_category(race.get("distance_m") if race else None) == distance_category
        )

        if use_a1:
            track_code = race.get("track_code") if race else None
            surface = race.get("surface") if race else None
            race_date = race.get("date") if race else None
            distance_m = race.get("distance_m") if race else None
            direction = race.get("direction") if race else None
            track_condition = race.get("track_condition") if race else None
            head_count = len(entries)
            pre_race_scores = {
                key: advisor.score(
                    feature_history.get_features(
                        key,
                        entry.get("jockey_name"),
                        track_code,
                        post_position=entry.get("post_position"),
                        surface=surface,
                        date=race_date,
                        head_count=head_count,
                        distance_m=distance_m,
                        direction=direction,
                        track_condition=track_condition,
                        weight_carried=entry.get("weight_carried"),
                    )
                )
                for key, entry in zip(horse_keys, entries)
            }
        else:
            pre_race_scores = {key: elo.get_rating(key) for key in horse_keys}
        win_probs = scores_to_win_probabilities(pre_race_scores)

        ranked_by_score = sorted(horse_keys, key=lambda k: pre_race_scores[k], reverse=True)
        top, second = ranked_by_score[0], ranked_by_score[1]

        entry_by_key = dict(zip(horse_keys, entries))
        actual_finish = dict(zip(horse_keys, finish_positions))

        if race_matches_category:
            if actual_finish[top] == 1:
                report.win_hits += 1
            top_two_actual = {k for k, pos in actual_finish.items() if pos in (1, 2)}
            if {top, second} == top_two_actual:
                report.quinella_hits += 1
            if len(ranked_by_score) >= 4:
                fourth = ranked_by_score[3]
                top_three_actual = {k for k, pos in actual_finish.items() if pos in (1, 2, 3)}
                if {top, fourth} <= top_three_actual:
                    report.wide_hits += 1

            win_odds = entry_by_key[top].get("win_odds")
            if win_odds is not None:
                report.win_stake += 1.0
                if actual_finish[top] == 1:
                    report.win_payout += win_odds

            correlation = _spearman_correlation(
                [float(ranked_by_score.index(k)) for k in horse_keys],
                [float(pos) for pos in finish_positions],
            )
            if correlation is not None:
                report.rank_correlations.append(correlation)

            report.races_evaluated += 1

        if use_a1:
            for key, entry, finish_position in zip(horse_keys, entries, finish_positions):
                feature_history.update(
                    key,
                    entry.get("jockey_name"),
                    track_code,
                    finish_position,
                    head_count,
                    time_seconds=entry.get("time"),
                    surface=surface,
                    distance_m=distance_m,
                    track_condition=track_condition,
                    date=race_date,
                    post_position=entry.get("post_position"),
                    direction=direction,
                    passing_order=entry.get("passing_order"),
                    weight_carried=entry.get("weight_carried"),
                )
        else:
            finishing_order = [
                key
                for key, _ in sorted(zip(horse_keys, finish_positions), key=lambda pair: pair[1])
            ]
            elo.update_from_race(finishing_order)

    return report


@dataclass
class SelectiveBettingReport:
    """バイアス検出レイヤー(bias.py)で「エッジあり」と判定された馬だけに絞って
    単勝を賭けた場合の収益性 (docs/requirements.md 4.2.1の検証用)。

    races_consideredは単勝オッズが判明している(バイアス評価の母集団になり得る)
    レース数。races_betはそのうち、モデルの◎(単勝1位予想)自身の属性
    (枠番・馬体重増減・騎手等、_CONDITION_EXTRACTORS参照)が統計的に有意な
    市場との乖離(エッジ)パターンに合致したため実際に賭けたレース数。
    baseline_*は同じraces_considered集合に対し、バイアス層を使わず全レース
    盲目的に賭けた場合の参考値(run_walk_forward_backtestのwin_roiとは評価
    対象レース集合が異なるため、必ず本レポート内のbaseline_roiと比較すること)。
    active_patterns_at_endは、バックテスト終了時点(全レース処理後)で統計的に
    有意な正のエッジありと判定されていた条件パターンの一覧(診断用、どの条件が
    効いたかの確認に使う)。
    """

    races_considered: int = 0
    races_bet: int = 0
    bet_hits: int = 0
    bet_stake: float = 0.0
    bet_payout: float = 0.0
    baseline_hits: int = 0
    baseline_stake: float = 0.0
    baseline_payout: float = 0.0
    active_patterns_at_end: list[BiasPatternResult] = field(default_factory=list)

    @property
    def bet_hit_rate(self) -> float:
        return self.bet_hits / self.races_bet if self.races_bet else 0.0

    @property
    def bet_roi(self) -> float:
        return self.bet_payout / self.bet_stake if self.bet_stake else 0.0

    @property
    def baseline_hit_rate(self) -> float:
        return self.baseline_hits / self.races_considered if self.races_considered else 0.0

    @property
    def baseline_roi(self) -> float:
        return self.baseline_payout / self.baseline_stake if self.baseline_stake else 0.0


def _market_implied_win_probabilities(
    entries: list[dict], horse_keys: list[str]
) -> dict[str, float] | None:
    """単勝オッズから市場推定勝率を算出する(1/オッズの単純比例正規化)。

    favorite-longshot bias(人気馬過小評価・穴馬過大評価)は未補正
    (既知の制約、docs/model_candidates.md GPT-Terraレビュー9番、Shin's method等への
    置換は将来課題)。一頭でもオッズが欠損していると正規化の前提
    (全馬の確率合計=1)が崩れるためNoneを返す。
    """
    odds_by_key = {key: entry.get("win_odds") for key, entry in zip(horse_keys, entries)}
    if any(odds is None or odds <= 0 for odds in odds_by_key.values()):
        return None
    inverse_odds = {key: 1.0 / odds for key, odds in odds_by_key.items()}
    total = sum(inverse_odds.values())
    return {key: value / total for key, value in inverse_odds.items()}


def _condition_post_position(entry: dict, race: dict | None, head_count: int) -> dict | None:
    surface = race.get("surface") if race else None
    post_position = entry.get("post_position")
    if surface is None or post_position is None:
        return None
    return {
        "family": "post_position",
        "surface": surface,
        "post_position_group": post_position_group(post_position, head_count),
    }


def _condition_body_weight(entry: dict, race: dict | None, head_count: int) -> dict | None:
    distance_m = race.get("distance_m") if race else None
    diff = entry.get("body_weight_diff")
    if distance_m is None or diff is None:
        return None
    return {
        "family": "body_weight",
        "distance_bucket": distance_bucket(distance_m),
        "body_weight_diff_bucket": body_weight_diff_bucket(diff),
    }


def _condition_jockey(entry: dict, race: dict | None, head_count: int) -> dict | None:
    jockey_id = entry.get("jockey_id")
    if not jockey_id:
        return None
    return {"family": "jockey", "jockey_id": jockey_id}


# requirements.md 4.2.1が例示する条件群 (馬場状態×脚質・血統は現行スキーマから
# 直接算出できないため未対応): 枠番×コース、馬体重増減×距離区分、騎手。
_CONDITION_EXTRACTORS: tuple[Callable[[dict, dict | None, int], dict | None], ...] = (
    _condition_post_position,
    _condition_body_weight,
    _condition_jockey,
)


def _condition_key(condition: dict) -> tuple:
    return tuple(sorted(condition.items()))


def _extract_conditions(entry: dict, race: dict | None, head_count: int) -> list[dict]:
    conditions = []
    for extractor in _CONDITION_EXTRACTORS:
        condition = extractor(entry, race, head_count)
        if condition is not None:
            conditions.append(condition)
    return conditions


def _evaluate_all_patterns(
    bucket_stats: dict[tuple, dict[str, object]],
    min_sample_size: int,
    min_unique_horse_count: int,
) -> dict[tuple, BiasPatternResult]:
    return {
        key: evaluate_bias_pattern(
            condition=dict(key),
            successes=bucket["successes"],
            sample_size=bucket["sample_size"],
            unique_horse_count=len(bucket["unique_horses"]),
            market_implied_win_rate=bucket["market_rate_sum"] / bucket["sample_size"],
            min_sample_size=min_sample_size,
            min_unique_horse_count=min_unique_horse_count,
        )
        for key, bucket in bucket_stats.items()
        if bucket["sample_size"] > 0
    }


def _significant_pattern_keys(
    patterns: dict[tuple, BiasPatternResult], target_fdr: float
) -> set[tuple]:
    if not patterns:
        return set()
    ordered_keys = list(patterns.keys())
    p_values = [patterns[key].p_value for key in ordered_keys]
    significances = benjamini_hochberg(p_values, target_fdr=target_fdr)
    return {key for key, significant in zip(ordered_keys, significances) if significant}


def run_bias_filtered_backtest(
    conn: sqlite3.Connection,
    strength_model: str = "a1",
    elo: EloRatingSystem | None = None,
    advisor: HorseRaceAdvisor | None = None,
    min_sample_size: int = MIN_SAMPLE_SIZE,
    min_unique_horse_count: int = MIN_UNIQUE_HORSE_COUNT,
    target_fdr: float = 0.1,
) -> SelectiveBettingReport:
    """walk-forward方式で、bias.pyの統計的検定を使い「◎(モデルの単勝1位予想)自身が
    統計的に有意な市場とのエッジ(過小評価)パターンに合致するレースだけ」賭けた場合の
    収益性を検証する(docs/requirements.md 4.2.1の簡易実装、条件細分化版)。

    条件は「エッジの符号」のような抽象的な区分ではなく、requirements.md 4.2.1が
    例示する具体的な馬の属性を使う(_CONDITION_EXTRACTORS参照):
    - 枠番(頭数に対する相対位置: 内/中/外)× コース(芝/ダート)
    - 馬体重増減(増加/減少/変化なし)× 距離区分(短距離/マイル/中距離/長距離)
    - 騎手(jockey_id)

    各レースについて:
    1. 強さ推定モデル(elo/a1)でwin_probsを算出し、◎(モデル1位予想)を決める
    2. 単勝オッズから市場推定勝率を算出する(全馬のオッズが判明しているレースのみ
       races_consideredに加算する)
    3. **このレースより前の蓄積のみ**を使い、現在蓄積されている全条件パターンに
       ついてbias.evaluate_bias_pattern()で統計的有意性を評価し、
       bias.benjamini_hochberg()でFDR補正を適用する(多重比較対策)
    4. ◎自身が持つ条件(枠番・馬体重増減・騎手)のいずれかが、最低サンプル基準を
       満たしFDR補正後も有意、かつ正のエッジ(実測勝率>市場推定勝率)と判定されて
       いた場合のみ、◎に1単位賭ける(races_bet)
    5. 賭けたかどうかに関わらず、このレースの**全出走馬**の結果で条件別の蓄積
       (成功数・サンプル数・unique_horse_count)を更新する(次レース以降に反映し、
       ルックアヘッドバイアスを防ぐ)。◎だけでなく全馬の結果を使うのは、
       「市場が織り込んでいない条件」を広く学習するため

    単勝オッズが一部でも欠損しているレースは市場推定確率を算出できないため
    (races_considered・バイアス評価の母集団から)除外する。

    **既知の簡略化(本格運用前に要検討)**: requirements.md 4.2.1が定める
    四半期単位のdiscover→apply→evaluateサイクル(勝者の呪い対策)の代わりに、
    本実装は1レースごとに連続的にパターンを再評価する簡易版。また市場推定確率は
    favorite-longshot bias未補正の単純比例正規化(_market_implied_win_probabilities参照)。
    馬場状態×脚質・血統(requirements.md 4.2.1の例の一つ)は現行のentries/races
    スキーマから直接算出できないため未対応。
    """
    if strength_model not in _STRENGTH_MODELS:
        raise ValueError(
            f"unknown strength_model: {strength_model!r} (expected one of {_STRENGTH_MODELS})"
        )

    use_a1 = strength_model == "a1"
    feature_history: FeatureHistory | None = None
    if use_a1:
        advisor = advisor or HorseRaceAdvisor()
        feature_history = FeatureHistory()
    else:
        elo = elo or EloRatingSystem()

    report = SelectiveBettingReport()
    bucket_stats: dict[tuple, dict[str, object]] = {}

    for race_id in _fetch_races_ordered(conn):
        entries = storage.get_entries_for_race(conn, race_id)
        if len(entries) < 2:
            continue

        horse_keys = [entry.get("horse_id") or str(entry.get("horse_number")) for entry in entries]
        finish_positions = [entry.get("finish_position") for entry in entries]
        if any(fp is None for fp in finish_positions) or len(set(horse_keys)) != len(horse_keys):
            continue

        race = storage.get_race(conn, race_id)
        track_code = race.get("track_code") if race else None
        head_count = len(entries)

        surface = race.get("surface") if race else None
        race_date = race.get("date") if race else None
        distance_m = race.get("distance_m") if race else None
        direction = race.get("direction") if race else None

        if use_a1:
            pre_race_scores = {
                key: advisor.score(
                    feature_history.get_features(
                        key,
                        entry.get("jockey_name"),
                        track_code,
                        post_position=entry.get("post_position"),
                        surface=surface,
                        date=race_date,
                        head_count=head_count,
                        distance_m=distance_m,
                        direction=direction,
                    )
                )
                for key, entry in zip(horse_keys, entries)
            }
        else:
            pre_race_scores = {key: elo.get_rating(key) for key in horse_keys}

        top = max(horse_keys, key=lambda k: pre_race_scores[k])
        entry_by_key = dict(zip(horse_keys, entries))
        actual_finish = dict(zip(horse_keys, finish_positions))
        market_probs = _market_implied_win_probabilities(entries, horse_keys)

        if market_probs is not None:
            report.races_considered += 1

            patterns = _evaluate_all_patterns(bucket_stats, min_sample_size, min_unique_horse_count)
            significant_keys = _significant_pattern_keys(patterns, target_fdr)

            top_condition_keys = [
                _condition_key(c) for c in _extract_conditions(entry_by_key[top], race, head_count)
            ]
            should_bet = any(
                key in patterns
                and key in significant_keys
                and patterns[key].meets_sample_threshold
                and patterns[key].edge > 0
                for key in top_condition_keys
            )

            win_odds = entry_by_key[top].get("win_odds")
            won = actual_finish[top] == 1
            if should_bet and win_odds is not None:
                report.races_bet += 1
                report.bet_stake += 1.0
                if won:
                    report.bet_hits += 1
                    report.bet_payout += win_odds

            if win_odds is not None:
                report.baseline_stake += 1.0
                if won:
                    report.baseline_hits += 1
                    report.baseline_payout += win_odds

            # ◎だけでなく全出走馬の結果で条件別の蓄積を更新する
            # (市場が織り込んでいない条件を広く学習するため)。
            for key_horse, entry in zip(horse_keys, entries):
                horse_won = actual_finish[key_horse] == 1
                for condition in _extract_conditions(entry, race, head_count):
                    bucket_key = _condition_key(condition)
                    bucket = bucket_stats.setdefault(
                        bucket_key,
                        {
                            "successes": 0,
                            "sample_size": 0,
                            "unique_horses": set(),
                            "market_rate_sum": 0.0,
                        },
                    )
                    bucket["sample_size"] += 1
                    bucket["market_rate_sum"] += market_probs[key_horse]
                    bucket["unique_horses"].add(key_horse)
                    if horse_won:
                        bucket["successes"] += 1

        if use_a1:
            track_condition = race.get("track_condition") if race else None
            for key, entry, finish_position in zip(horse_keys, entries, finish_positions):
                feature_history.update(
                    key,
                    entry.get("jockey_name"),
                    track_code,
                    finish_position,
                    head_count,
                    time_seconds=entry.get("time"),
                    surface=surface,
                    distance_m=distance_m,
                    track_condition=track_condition,
                    date=race_date,
                    post_position=entry.get("post_position"),
                    direction=direction,
                )
        else:
            finishing_order = [
                key
                for key, _ in sorted(zip(horse_keys, finish_positions), key=lambda pair: pair[1])
            ]
            elo.update_from_race(finishing_order)

    final_patterns = _evaluate_all_patterns(bucket_stats, min_sample_size, min_unique_horse_count)
    final_significant_keys = _significant_pattern_keys(final_patterns, target_fdr)
    report.active_patterns_at_end = [
        pattern
        for key, pattern in final_patterns.items()
        if key in final_significant_keys and pattern.meets_sample_threshold and pattern.edge > 0
    ]

    return report
