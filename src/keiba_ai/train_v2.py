"""model_v2 の学習・評価・採用判定 (reports/phase4_model_design.md v1)。

手順:
1. build_dataset(日付単位更新・障害除外・ウォームアップ除外)
2. 開催日単位で 70/30 に分割(訓練/検証)。検証期間は最後に1回だけ評価する。
3. 訓練期間を時系列4ブロックに分け、L2 をブロック1-3学習→ブロック4評価で選ぶ(候補 0.01/0.1/1)。
4. 拡張ウィンドウで OOF 予測(ブロック2〜4)を作り、見送り分位点・ルール無効化(二項検定)を
   OOF で決める(R1/R7)。A1(スコア+β)も同じ手順で評価する(R5)。
5. 最終モデル = 訓練期間全体で学習。検証期間で比較し、採用条件(R5)を判定する。
"""

from __future__ import annotations

import logging
import math
import sqlite3

import numpy as np

from keiba_ai.backtest_bets import RaceCase, _evaluate, _quantile, bet_payout_units
from keiba_ai.betting import scores_to_win_probabilities
from keiba_ai.calibration import RaceSample, fit_beta
from keiba_ai.model_v2 import (
    FEATURE_NAMES,
    WARMUP_DAYS,
    ModelV2Artifact,
    RaceRow,
    build_dataset,
    fit_conditional_logit,
    race_logloss,
)
from keiba_ai.odds import now_jst_iso
from keiba_ai.probabilities import compute_finish_probabilities
from keiba_ai.recommend import RULE_ORDER, SKIP_QUANTILE, BettingRules, build_plan_a, confidence_score

logger = logging.getLogger(__name__)

L2_CANDIDATES = (0.01, 0.1, 1.0)
RULE_MIN_COUNT = 100
RULE_P_VALUE = 0.05
ADOPT_MIN_LOGLOSS_GAIN = 0.03
N_BLOCKS = 4


def _split_dates(rows: list[RaceRow], fraction: float) -> tuple[list[RaceRow], list[RaceRow]]:
    dates = sorted({r.date for r in rows})
    cut = dates[max(1, int(len(dates) * fraction))]
    return [r for r in rows if r.date < cut], [r for r in rows if r.date >= cut]


def _blocks(rows: list[RaceRow], n: int) -> list[list[RaceRow]]:
    dates = sorted({r.date for r in rows})
    bounds = [dates[int(len(dates) * i / n)] for i in range(1, n)]
    out: list[list[RaceRow]] = [[] for _ in range(n)]
    for r in rows:
        out[sum(1 for b in bounds if r.date >= b)].append(r)
    return out


class _V2:
    def __init__(self, model):
        self.model = model

    def probs(self, row: RaceRow) -> dict[str, float]:
        return dict(zip(row.keys, self.model.win_probabilities(row.X).tolist()))


class _A1:
    def __init__(self, beta: float):
        self.beta = beta

    def probs(self, row: RaceRow) -> dict[str, float]:
        return scores_to_win_probabilities(dict(zip(row.keys, row.a1_scores)), beta=self.beta)


def _fit_a1(rows: list[RaceRow]) -> _A1:
    samples = [RaceSample(r.race_id, r.date, r.a1_scores, [1 if r.finish[k] == 1 else 0 for k in r.keys],
                          [1.0] * len(r.keys), [r.finish[k] for k in r.keys]) for r in rows]
    return _A1(fit_beta(samples))


def _to_case(row: RaceRow, payouts: dict) -> RaceCase:
    return RaceCase(
        race_id=row.race_id, date=row.date, head_count=len(row.keys), conditions=row.conditions,
        race_name=row.race_name, keys=row.keys, scores=[], horse_numbers=row.horse_numbers,
        finish=row.finish, win_odds=row.win_odds, no_history_share=row.no_history_share,
        payouts=payouts.get(row.race_id, {}),
    )


def _rules_from_oof(oof: list[tuple[RaceRow, dict]], payouts: dict, weights: str, train_period) -> BettingRules:
    """OOF予測から見送り分位点とルール無効化を決める(訓練期間のみ、R1/R7)。"""
    from scipy.stats import binom

    scores = []
    for _row, probs in oof:
        s = confidence_score(compute_finish_probabilities(probs))
        if s is not None:
            scores.append(s)
    disabled: list[str] = []
    notes = []
    for rule in RULE_ORDER:  # 判定順は固定。前のルールの無効化を反映してから次を検定する
        n = hits = 0
        pred = 0.0
        for row, probs in oof:
            plan = build_plan_a(compute_finish_probabilities(probs), disabled)
            if plan is None or plan.rule_key != rule:
                continue
            case = _to_case(row, payouts)
            n += 1
            hits += int(any(bet_payout_units(b, case) > 0 for b in plan.bets))
            pred += plan.hit_probability
        if n >= RULE_MIN_COUNT:
            p_value = float(binom.cdf(hits, n, pred / n))
            notes.append(f"ルール{rule}: OOF {n}件 的中{hits} 予測{pred:.1f} 片側p={p_value:.4f}")
            if p_value < RULE_P_VALUE:
                disabled.append(rule)
        else:
            notes.append(f"ルール{rule}: OOF {n}件(<{RULE_MIN_COUNT})のため判定せず有効のまま")
    return BettingRules(
        skip_cutoff=_quantile(scores, SKIP_QUANTILE),
        grade_cutoffs=[_quantile(scores, q) for q in (0.8, 0.6, 0.4, 0.2)],
        train_period=train_period, fitted_at=now_jst_iso(), beta=None, weights=weights,
        disabled_rules=disabled,
        notes=["見送り・信頼度の分位点とルール無効化は、訓練期間のOOF予測(拡張ウィンドウ)で決定。"] + notes,
    )


def _band_ratios(rows: list[RaceRow], probs_list: list[dict]) -> dict:
    bands = {"1-5": [0.0, 0], "5-20": [0.0, 0], "20+": [0.0, 0]}
    for row, probs in zip(rows, probs_list):
        if not all(row.win_odds[k] for k in row.keys):
            continue
        for k in row.keys:
            o = row.win_odds[k]
            b = "1-5" if o < 5 else ("5-20" if o < 20 else "20+")
            bands[b][0] += probs[k]
            bands[b][1] += int(row.finish[k] == 1)
    return {b: {"predicted": v[0], "wins": v[1], "ratio": (v[0] / v[1]) if v[1] else None} for b, v in bands.items()}


def _brier(rows: list[RaceRow], probs_list: list[dict]) -> dict:
    tot = {"p1": 0.0, "p2": 0.0, "p3": 0.0}
    n = 0
    for row, probs in zip(rows, probs_list):
        fp = compute_finish_probabilities(probs)
        for k in row.keys:
            pos = row.finish[k]
            tot["p1"] += (fp.win[k] - (pos == 1)) ** 2
            tot["p2"] += (fp.top2[k] - (pos <= 2)) ** 2
            tot["p3"] += (fp.top3[k] - (pos <= 3)) ** 2
            n += 1
    return {k: v / n for k, v in tot.items()}


def _market_logloss(rows: list[RaceRow]) -> float | None:
    total, n = 0.0, 0
    for r in rows:
        if not all(r.win_odds[k] for k in r.keys):
            continue
        inv = {k: 1.0 / r.win_odds[k] for k in r.keys}
        s = sum(inv.values())
        w = next(k for k in r.keys if r.finish[k] == 1)
        total -= math.log(inv[w] / s)
        n += 1
    return total / n if n else None


def _monotonic(grades: dict) -> bool:
    rates = [grades[g]["hit_rate"] for g in ("S", "A", "B", "C", "D") if grades[g]["hit_rate"] is not None]
    return all(a >= b for a, b in zip(rates, rates[1:]))


def train_and_evaluate(conn: sqlite3.Connection, score_a1, train_fraction: float = 0.7):
    rows = build_dataset(conn, score_a1)
    train, test = _split_dates(rows, train_fraction)
    blocks = _blocks(train, N_BLOCKS)
    logger.info("model_v2: 全%dR / 訓練%dR / 検証%dR / ブロック%s", len(rows), len(train), len(test), [len(b) for b in blocks])
    payouts: dict = {}
    for race_id, bet_type, comb, yen in conn.execute("SELECT race_id, bet_type, combination, payout_yen FROM payouts"):
        payouts.setdefault(race_id, {})[(bet_type, comb)] = yen

    # L2 選択(ブロック1-3で学習、ブロック4で評価)
    inner_train = [r for b in blocks[:-1] for r in b]
    l2_scores = {}
    for l2 in L2_CANDIDATES:
        m = fit_conditional_logit(inner_train, l2)
        l2_scores[l2] = race_logloss([m.win_probabilities(r.X) for r in blocks[-1]], blocks[-1])
    best_l2 = min(l2_scores, key=l2_scores.get)
    logger.info("L2選択: %s → %s", l2_scores, best_l2)

    # OOF(拡張ウィンドウ)
    oof = {"v2": [], "a1": []}
    for k in range(1, N_BLOCKS):
        past = [r for b in blocks[:k] for r in b]
        v2 = _V2(fit_conditional_logit(past, best_l2))
        a1 = _fit_a1(past)
        for r in blocks[k]:
            oof["v2"].append((r, v2.probs(r)))
            oof["a1"].append((r, a1.probs(r)))
    train_period = (train[0].date, train[-1].date)
    rules = {
        "v2": _rules_from_oof(oof["v2"], payouts, "v2", train_period),
        "a1": _rules_from_oof(oof["a1"], payouts, "general", train_period),
    }

    # 最終モデル(訓練期間全体)→ 検証期間で1回だけ評価
    final = {"v2": _V2(fit_conditional_logit(train, best_l2)), "a1": _fit_a1(train)}
    rules["a1"].beta = final["a1"].beta
    metrics: dict = {"l2_selection": {str(k): v for k, v in l2_scores.items()}, "best_l2": best_l2,
                     "market_logloss_test": _market_logloss(test), "uniform_logloss_test":
                     sum(math.log(len(r.keys)) for r in test) / len(test)}
    for name, model in final.items():
        probs_list = [model.probs(r) for r in test]
        cases = [_to_case(r, payouts) for r in test]
        by_id = dict(zip([r.race_id for r in test], probs_list))
        metrics[name] = {
            "logloss_test": race_logloss([np.array([p[k] for k in r.keys]) for r, p in zip(test, probs_list)], test),
            "bands_test": _band_ratios(test, probs_list),
            "brier_test": _brier(test, probs_list),
            "bets_test": _evaluate(cases, 0.0, rules[name], prob_fn=lambda c, by_id=by_id: by_id[c.race_id]),
        }
    v2m, a1m = metrics["v2"], metrics["a1"]
    r20 = lambda m: m["bands_test"]["20+"]["ratio"]  # noqa: E731
    checks = {
        "logloss_gain_ge_0.03": a1m["logloss_test"] - v2m["logloss_test"] >= ADOPT_MIN_LOGLOSS_GAIN,
        "band20_closer_to_1": abs(r20(v2m) - 1) < abs(r20(a1m) - 1),
        "best1_hit_ge_a1": v2m["bets_test"]["A_最有力1点(全レース)"]["hit_rate"] >= a1m["bets_test"]["A_最有力1点(全レース)"]["hit_rate"],
        "grades_monotonic": _monotonic(v2m["bets_test"]["A_by_grade"]),
    }
    adopted = all(checks.values())
    coef = dict(zip(FEATURE_NAMES, final["v2"].model.coef))
    metrics["v2_coefficients(標準化後)"] = dict(sorted(coef.items(), key=lambda kv: -abs(kv[1])))
    artifact = ModelV2Artifact(
        model=final["v2"].model.__dict__ | {}, adopted=adopted, train_period=train_period,
        test_period=(test[0].date, test[-1].date), fitted_at=now_jst_iso(), metrics=metrics,
        adoption_checks=checks,
        notes=[
            f"DB開始後{WARMUP_DAYS}日はウォームアップとして学習・評価から除外。障害レース除外。履歴は日付単位で更新(同日リークなし)。",
            "今回レースのオッズは入力していない(過去レースの市場評価のみ)。期待値は使わない。",
            "検証期間は最終モデルの評価に1回だけ使用。",
        ],
    )
    return artifact, rules, metrics
