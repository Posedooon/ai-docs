"""推奨買い目(A)・見送り判断のバックテスト (reports/phase3b_design.md 7節・8節)。

- 特徴量は optimize.build_training_rows と同じ walk-forward(各レースより前の蓄積のみ)。
- 開催日単位で時系列分割し、訓練期間で β(calibration.fit_beta)と見送り・信頼度の
  分位点(固定分位 30%・5分位)を決め、検証期間では評価のみ行う(閾値探索はしない)。
- 的中判定・払戻は payouts テーブル(実際の払戻組番)で行う。同着・7頭以下の複勝・
  特払い等はJRAの実際の払戻に従って自動的に反映される(R4)。
- 取消・除外馬のいるレース・払戻表の無いレースは評価対象外。
- 確定オッズ(人気)はベースライン(1番人気複勝・1-2番人気ワイド)の選定にのみ使う。
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass, field

from keiba_ai import storage
from keiba_ai.betting import scores_to_win_probabilities
from keiba_ai.calibration import RaceSample, fit_beta
from keiba_ai.odds import now_jst_iso
from keiba_ai.payouts import combination_key
from keiba_ai.probabilities import compute_finish_probabilities
from keiba_ai.recommend import (
    GRADES,
    SKIP_QUANTILE,
    Bet,
    BettingRules,
    build_plan_a,
    confidence_score,
    decide_skip,
    grade_for,
)

logger = logging.getLogger(__name__)


@dataclass
class RaceCase:
    race_id: str
    date: str
    head_count: int
    conditions: str | None
    race_name: str | None
    keys: list[str]
    scores: list[float]
    horse_numbers: dict[str, int]
    finish: dict[str, int]
    win_odds: dict[str, float | None]
    no_history_share: float
    payouts: dict[tuple[str, str], int]  # (券種, 組番) -> 払戻(100円あたり)


@dataclass
class PlanStats:
    races: int = 0
    hits: int = 0
    points: int = 0
    payout: float = 0.0  # 100円単位の払戻合計(1点=1単位)
    predicted_hit_sum: float = 0.0
    predicted_count: int = 0

    def add(self, hit: bool, points: int, payout_units: float, predicted: float | None = None) -> None:
        """races は「件数」(券種別集計では1点ずつ数えるため点数と同じ意味になる)。"""
        self.races += 1
        self.hits += int(hit)
        self.points += points
        self.payout += payout_units
        if predicted is not None:
            self.predicted_hit_sum += predicted
            self.predicted_count += 1

    def as_dict(self) -> dict:
        return {
            "races": self.races,
            "hit_rate": self.hits / self.races if self.races else None,
            "mean_predicted_hit": self.predicted_hit_sum / self.predicted_count if self.predicted_count else None,
            "avg_points": self.points / self.races if self.races else None,
            "roi": self.payout / self.points if self.points else None,
        }


@dataclass
class BetBacktestReport:
    beta: float
    rules: BettingRules
    train_period: tuple[str, str]
    test_period: tuple[str, str]
    results: dict = field(default_factory=dict)


def load_race_cases(conn: sqlite3.Connection, score_fn) -> list[RaceCase]:
    """walk-forward で各レースのpre-raceスコアと結果・払戻を集める。"""
    from keiba_ai.features import FeatureHistory
    from keiba_ai.optimize import _fetch_races_ordered

    history = FeatureHistory()
    cases: list[RaceCase] = []
    payout_rows = conn.execute("SELECT race_id, bet_type, combination, payout_yen FROM payouts").fetchall()
    payouts_by_race: dict[str, dict] = {}
    for race_id, bet_type, combination, yen in payout_rows:
        payouts_by_race.setdefault(race_id, {})[(bet_type, combination)] = yen

    for race_id in _fetch_races_ordered(conn):
        entries = storage.get_entries_for_race(conn, race_id)
        if len(entries) < 2:
            continue
        keys = [e.get("horse_id") or str(e.get("horse_number")) for e in entries]
        finish = [e.get("finish_position") for e in entries]
        if any(fp is None for fp in finish) or len(set(keys)) != len(keys):
            continue
        race = storage.get_race(conn, race_id) or {}
        kw = dict(
            surface=race.get("surface"), date=race.get("date"), head_count=len(entries),
            distance_m=race.get("distance_m"), direction=race.get("direction"),
            track_condition=race.get("track_condition"),
        )
        scores = [
            score_fn(history.get_features(k, e.get("jockey_name"), race.get("track_code"),
                                          post_position=e.get("post_position"),
                                          weight_carried=e.get("weight_carried"), **kw))
            for k, e in zip(keys, entries)
        ]
        no_hist = sum(1 for k in keys if not history.has_history(k)) / len(keys)
        if race.get("date") and race_id in payouts_by_race and all(e.get("horse_number") for e in entries):
            cases.append(
                RaceCase(
                    race_id=race_id, date=race["date"], head_count=len(entries),
                    conditions=race.get("conditions"), race_name=race.get("race_name"),
                    keys=keys, scores=scores,
                    horse_numbers={k: e["horse_number"] for k, e in zip(keys, entries)},
                    finish=dict(zip(keys, finish)),
                    win_odds={k: e.get("win_odds") for k, e in zip(keys, entries)},
                    no_history_share=no_hist,
                    payouts=payouts_by_race[race_id],
                )
            )
        for k, e, pos in zip(keys, entries, finish):
            history.update(
                k, e.get("jockey_name"), race.get("track_code"), pos, len(entries),
                time_seconds=e.get("time"), surface=race.get("surface"), distance_m=race.get("distance_m"),
                track_condition=race.get("track_condition"), date=race.get("date"),
                post_position=e.get("post_position"), direction=race.get("direction"),
                passing_order=e.get("passing_order"), weight_carried=e.get("weight_carried"),
            )
    return cases


def bet_payout_units(bet: Bet, case: RaceCase) -> float:
    """実際の払戻(100円単位)。不的中は0。"""
    numbers = [case.horse_numbers[h] for h in bet.horses]
    yen = case.payouts.get((bet.bet_type, combination_key(numbers, bet.bet_type)))
    return (yen or 0) / 100.0


def _split(cases: list[RaceCase], train_fraction: float) -> tuple[list[RaceCase], list[RaceCase]]:
    dates = sorted({c.date for c in cases})
    cut = dates[max(1, int(len(dates) * train_fraction))]
    return [c for c in cases if c.date < cut], [c for c in cases if c.date >= cut]


def _quantile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    if not ordered:
        raise ValueError("empty")
    idx = min(len(ordered) - 1, max(0, int(q * len(ordered))))
    return ordered[idx]


def _evaluate(cases: list[RaceCase], beta: float, rules: BettingRules | None, prob_fn=None,
              lam2: float = 1.0, lam3: float = 1.0) -> dict:
    """prob_fn(case) -> {馬キー: 勝率} を渡すと、A1スコア+β の代わりにその確率で評価する(model_v2用)。"""
    a_all, a_bet, a_skipped = PlanStats(), PlanStats(), PlanStats()
    fav_place, fav_wide = PlanStats(), PlanStats()
    by_rule: dict[str, PlanStats] = {}
    by_grade: dict[str, PlanStats] = {g: PlanStats() for g in GRADES}
    by_bet_type: dict[str, PlanStats] = {}
    verdicts = {"買い": 0, "少額": 0, "見送り": 0}
    skip_reasons: dict[str, int] = {}
    # 同じ母集団・同じ点数での比較用(レビュー指摘3): A の最有力1点 / 買いレースのみのベースライン
    best_one, best_one_bet, fav_place_bet = PlanStats(), PlanStats(), PlanStats()

    for case in cases:
        probs = prob_fn(case) if prob_fn is not None else scores_to_win_probabilities(dict(zip(case.keys, case.scores)), beta=beta)
        fp = compute_finish_probabilities(probs, lam2, lam3)
        plan = build_plan_a(fp, rules.disabled_rules if rules is not None else ())
        if plan is None:
            continue
        payouts = [bet_payout_units(b, case) for b in plan.bets]
        hit = any(p > 0 for p in payouts)
        a_all.add(hit, plan.points, sum(payouts), plan.hit_probability)
        rule_key = plan.rule_key or plan.rule.split("(")[0]
        by_rule.setdefault(rule_key, PlanStats()).add(hit, plan.points, sum(payouts), plan.hit_probability)
        for b, p in zip(plan.bets, payouts):
            by_bet_type.setdefault(b.bet_type, PlanStats()).add(p > 0, 1, p, b.model_probability)

        decision = decide_skip(
            fp, conditions=case.conditions, race_name=case.race_name, race_date_known=True,
            missing_id_rows=0, no_history_share=case.no_history_share, rules=rules,
        )
        verdicts[decision.verdict] += 1
        for reason in decision.reasons:
            category = reason.split("(")[0].split(":")[0]
            skip_reasons[category] = skip_reasons.get(category, 0) + 1
        target = a_skipped if decision.verdict == "見送り" else a_bet
        target.add(hit, plan.points, sum(payouts), plan.hit_probability)
        best = plan.best_bet
        best_units = bet_payout_units(best, case)
        best_one.add(best_units > 0, 1, best_units, best.model_probability)
        is_bet = decision.verdict != "見送り"
        if is_bet:
            best_one_bet.add(best_units > 0, 1, best_units, best.model_probability)
        # 信頼度の単調性確認用: 見送りに関係なく自信スコアだけで分類する
        if rules is not None and decision.confidence_score is not None:
            by_grade[grade_for(decision.confidence_score, rules)].add(
                hit, plan.points, sum(payouts), plan.hit_probability
            )

        # ベースライン(確定オッズの人気順。オッズ欠損レースは除外)
        if all(case.win_odds[k] for k in case.keys):
            fav = sorted(case.keys, key=lambda k: case.win_odds[k])
            pb = Bet("複勝", (fav[0],), 0.0)
            pu = bet_payout_units(pb, case)
            fav_place.add(pu > 0, 1, pu)
            if is_bet:
                fav_place_bet.add(pu > 0, 1, pu)
            wb = Bet("ワイド", (fav[0], fav[1]), 0.0)
            wu = bet_payout_units(wb, case)
            fav_wide.add(wu > 0, 1, wu)

    return {
        "A_all": a_all.as_dict(),
        "A_bet(買い+少額)": a_bet.as_dict(),
        "A_skipped(見送り)": a_skipped.as_dict(),
        "verdicts": verdicts,
        "skip_reasons(延べ)": skip_reasons,
        "A_最有力1点(全レース)": best_one.as_dict(),
        "A_最有力1点(買い+少額)": best_one_bet.as_dict(),
        "baseline_1番人気複勝(買い+少額のレースのみ)": fav_place_bet.as_dict(),
        "A_by_rule": {k: v.as_dict() for k, v in by_rule.items()},
        "A_by_grade": {k: v.as_dict() for k, v in by_grade.items()},
        "A_by_bet_type": {k: v.as_dict() for k, v in by_bet_type.items()},
        "baseline_1番人気複勝": fav_place.as_dict(),
        "baseline_1-2番人気ワイド": fav_wide.as_dict(),
    }


WARMUP_DAYS = 90  # DB開始直後は過去走のない馬ばかりで確率が平坦になるため、分位点の算出から除く


def run_bet_backtest(
    conn: sqlite3.Connection, score_fn, train_fraction: float = 0.7, weights: str = "general"
) -> BetBacktestReport:
    from datetime import date, timedelta

    cases = load_race_cases(conn, score_fn)
    train, test = _split(cases, train_fraction)
    warmup_end = (date.fromisoformat(cases[0].date) + timedelta(days=WARMUP_DAYS)).isoformat()
    logger.info("買い目バックテスト: 訓練%dレース / 検証%dレース", len(train), len(test))

    # β は訓練期間のみで推定
    samples = [
        RaceSample(c.race_id, c.date, c.scores, [1 if c.finish[k] == 1 else 0 for k in c.keys],
                   [1.0] * len(c.keys), [c.finish[k] for k in c.keys])
        for c in train if sum(1 for k in c.keys if c.finish[k] == 1) == 1
    ]
    beta = fit_beta(samples)

    # 見送り・信頼度の分位点(訓練期間の自信スコアから。固定分位で探索しない)
    def _scores(use_warmup: bool) -> list[float]:
        values = []
        for c in train:
            if use_warmup and c.date < warmup_end:
                continue
            fp = compute_finish_probabilities(scores_to_win_probabilities(dict(zip(c.keys, c.scores)), beta=beta))
            s = confidence_score(fp)
            if s is not None:
                values.append(s)
        return values

    train_scores = _scores(True) or _scores(False)  # 訓練期間がウォームアップより短い場合は全件
    rules = BettingRules(
        skip_cutoff=_quantile(train_scores, SKIP_QUANTILE),
        grade_cutoffs=[_quantile(train_scores, q) for q in (0.8, 0.6, 0.4, 0.2)],
        train_period=(train[0].date, train[-1].date),
        fitted_at=now_jst_iso(),
        beta=beta,
        weights=weights,
        notes=[
            "券種の閾値は事前固定(reports/phase3b_design.md 8.1)。見送りは訓練期間の自信スコア30%分位、信頼度は5分位。",
            f"分位点はDB開始から{WARMUP_DAYS}日間(〜{warmup_end})を除いて算出(過去走の蓄積が無く確率が平坦なため)。",
            "検証期間では評価のみ。的中確率はモデル推定値。回収率は確定払戻で計算(参考値)。",
            "A1の重みは人手設定で、過去に全期間のバックテストを見て調整された可能性があり、検証期間は完全には独立していない(R12)。",
        ],
    )
    return BetBacktestReport(
        beta=beta,
        rules=rules,
        train_period=(train[0].date, train[-1].date),
        test_period=(test[0].date, test[-1].date),
        results={"train": _evaluate(train, beta, rules), "test": _evaluate(test, beta, rules)},
    )
