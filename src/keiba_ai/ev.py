"""期待値(EV)の計算と、計算できない理由の明示 (reports/phase2_design.md 3.5節 v1.1)。

- 表示の基本は「推定確率 × オッズ」(回収率ベース、1.0が損益分岐)。
  純期待値(×オッズ − 1)は betting.expected_value と同じ定義で補助的に使う。
- 複勝はオッズに幅があるため、下限・上限の両方で計算する。
- 計算できない/してはいけない場合は reasons に理由を積み、値は None にする。
  推定値・過去オッズ・予想オッズでの代用は行わない。
- 確率の校正ゲート(calibration.py)が不合格の場合は "prob_uncalibrated" を付ける。
  この場合、値自体は計算するが既定では表示しない(cli.py参照)。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from keiba_ai.odds import (
    BET_TYPE_PLACE,
    BET_TYPE_WIN,
    EV_ALLOWED_STATUSES,
    OddsQuote,
    OddsSnapshot,
    OddsStatus,
    normalize_horse_name,
)

REASON_LABELS: dict[str, str] = {
    "odds_unavailable": "オッズを確認できない",
    "forecast_only": "予想オッズのみで実オッズを確認できない",
    "unmatched": "オッズ表に該当馬が見つからない",
    "scratched": "取消・除外",
    "odds_capped": "オッズが表示上限(999.9)で実値を確認できない",
    "invalid_odds": "オッズ値が不正・欠損",
    "invalid_probability": "推定確率が不正",
    "prob_uncalibrated": "確率が未校正(校正ゲート不合格/未実施)",
    "market_comparison_unavailable": "市場との比較ができないため券種のゲート未合格",
}

# 表示時の優先順位(先頭ほど根本的な理由)
_REASON_ORDER = tuple(REASON_LABELS)


@dataclass(frozen=True)
class EVResult:
    bet_type: str
    horse_name: str
    probability: float | None
    odds_low: float | None
    odds_high: float | None
    value_ratio_low: float | None  # 確率 × オッズ下限
    value_ratio_high: float | None  # 確率 × オッズ上限
    reasons: tuple[str, ...]
    odds_source: str | None
    odds_status: OddsStatus | None
    odds_fetched_at: str | None

    @property
    def is_valid(self) -> bool:
        return not self.reasons

    @property
    def only_uncalibrated(self) -> bool:
        """校正ゲート以外の問題が無い(=--show-uncalibrated-evで参考表示してよい)か。"""
        # market_comparison_unavailable(複勝など市場比較ができない券種)は参考表示もしない
        return bool(self.reasons) and set(self.reasons) <= {"prob_uncalibrated"}

    def reason_text(self) -> str:
        return "、".join(REASON_LABELS.get(r, r) for r in self.reasons)


def _sorted_reasons(reasons: set[str]) -> tuple[str, ...]:
    return tuple(sorted(reasons, key=lambda r: _REASON_ORDER.index(r) if r in _REASON_ORDER else len(_REASON_ORDER)))


def find_quote(
    snapshots: list[OddsSnapshot | None], bet_type: str, horse_name: str
) -> tuple[OddsQuote | None, OddsSnapshot | None]:
    """優先順(先頭優先)に並べたSnapshotから、該当馬のオッズを探す。

    見つからない場合でも、最優先の(Noneでない)Snapshotを返す(理由判定用)。
    """
    key = normalize_horse_name(horse_name)
    first_snapshot = next((s for s in snapshots if s is not None), None)
    for snapshot in snapshots:
        if snapshot is None:
            continue
        quote = snapshot.quotes_by_name(bet_type).get(key)
        if quote is not None:
            return quote, snapshot
    return None, first_snapshot


def compute_ev(
    bet_type: str,
    horse_name: str,
    probability: float | None,
    snapshots: list[OddsSnapshot | None],
    gate_passed: bool,
    market_comparable: bool = True,
) -> EVResult:
    """market_comparable=False: 確率の妥当性を市場と比較検証できない券種(現状の複勝)。
    EVは常に無効とし、--show-uncalibrated-ev でも表示しない(設計7-3)。"""
    quote, snapshot = find_quote(snapshots, bet_type, horse_name)
    reasons: set[str] = set()
    if not market_comparable:
        reasons.add("market_comparison_unavailable")

    if snapshot is None or snapshot.status == OddsStatus.UNAVAILABLE:
        reasons.add("odds_unavailable")
    elif snapshot.status == OddsStatus.FORECAST_ONLY:
        reasons.add("forecast_only")
    elif snapshot.status not in EV_ALLOWED_STATUSES:
        reasons.add("odds_unavailable")

    if snapshot is not None and snapshot.status in EV_ALLOWED_STATUSES and quote is None:
        reasons.add("unmatched")
    if quote is not None:
        if quote.is_scratched:
            reasons.add("scratched")
        elif quote.capped:
            reasons.add("odds_capped")
        elif quote.invalid_reason is not None or quote.odds_low is None:
            reasons.add("invalid_odds")

    if probability is None or not math.isfinite(probability) or not 0.0 < probability <= 1.0:
        reasons.add("invalid_probability")
    if not gate_passed:
        reasons.add("prob_uncalibrated")

    # 予想オッズ・確認できないオッズは、オッズ値としても保持しない
    # (表示で実オッズと誤認されるのを防ぐ。値そのものも計算しない=代用禁止)
    real_odds = quote is not None and quote.usable and snapshot is not None and snapshot.status in EV_ALLOWED_STATUSES
    odds_low = quote.odds_low if real_odds else None
    odds_high = quote.odds_high if real_odds else None
    value_low = value_high = None
    if odds_low is not None and odds_high is not None and "invalid_probability" not in reasons:
        value_low = probability * odds_low
        value_high = probability * odds_high

    return EVResult(
        bet_type=bet_type,
        horse_name=horse_name,
        probability=probability,
        odds_low=odds_low,
        odds_high=odds_high,
        value_ratio_low=value_low,
        value_ratio_high=value_high,
        reasons=_sorted_reasons(reasons),
        odds_source=snapshot.source if snapshot is not None else None,
        odds_status=snapshot.status if snapshot is not None else None,
        odds_fetched_at=snapshot.fetched_at if snapshot is not None else None,
    )


def market_implied_win_probabilities(
    snapshot: OddsSnapshot | None, horse_names: list[str]
) -> dict[str, float] | None:
    """確定/手動の単勝オッズから市場の示唆勝率(1/オッズの正規化)を返す。

    全頭の有効な単勝オッズがそろわない場合や、予想オッズの場合は None
    (一部の馬だけで正規化すると歪むため計算しない)。
    """
    if snapshot is None or snapshot.status not in EV_ALLOWED_STATUSES:
        return None
    quotes = snapshot.quotes_by_name(BET_TYPE_WIN)
    inverse: dict[str, float] = {}
    for name in horse_names:
        quote = quotes.get(normalize_horse_name(name))
        if quote is None or not quote.usable:
            return None
        inverse[name] = 1.0 / quote.odds_low
    total = sum(inverse.values())
    return {name: value / total for name, value in inverse.items()}


__all__ = [
    "BET_TYPE_PLACE",
    "BET_TYPE_WIN",
    "EVResult",
    "REASON_LABELS",
    "compute_ev",
    "find_quote",
    "market_implied_win_probabilities",
]
