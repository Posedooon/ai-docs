"""推奨買い目(A: 的中率最優先)・見送り判断・レース信頼度・最終結論
(reports/phase3b_design.md 3節・4節・8節 v1)。

方針:
- 期待値(EV)は使わない(ユーザー決定 2026-10-02)。券種・買い目はモデルの
  着順確率(Harville)だけで決める。
- 券種の閾値は事前に固定した値(8.1節)で、データを見て最適化しない(過学習防止、R2/R3)。
- 見送り・信頼度の区切りは、訓練期間の自信スコアの固定分位点(30%・5分位)を
  config/betting_rules.json から読む(backtest_bets.py が作成)。無ければ「確認できない」。
- 的中確率はすべて「モデル推定値」であり、実際の的中率とは異なりうる(R5)。
"""

from __future__ import annotations

import json
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from keiba_ai.probabilities import FinishProbabilities, compute_finish_probabilities

# --- 券種の固定閾値(8.1節。事前に固定) ------------------------------------------
T_EXACTA = 0.15  # 馬単 h1→h2 のモデル確率
T_QUINELLA = 0.20  # 馬連 h1-h2
T_PLACE_AXIS = 0.60  # 複勝 s1 の的中確率
T_TRIO_TOTAL = 0.25  # 三連複 s1軸-相手4頭(6点)の合計
MAX_POINTS = 6

# --- 見送りの固定ルール(8.2節) ---------------------------------------------------
SKIP_QUANTILE = 0.30  # 自信スコアが訓練期間のこの分位未満なら見送り
NO_HISTORY_SHARE_SMALL_BET = 0.5  # 過去走なしの馬の割合がこれ以上なら少額
MIN_HEAD_COUNT = 5
GRADES = ("S", "A", "B", "C", "D")

DEFAULT_RULES_PATH = Path(__file__).resolve().parents[2] / "config" / "betting_rules.json"


@dataclass(frozen=True)
class Bet:
    bet_type: str  # 単勝/複勝/馬連/ワイド/馬単/3連複
    horses: tuple[str, ...]  # 馬キー(馬単は着順どおり)
    model_probability: float


@dataclass
class BetPlan:
    label: str
    rule: str
    bets: list[Bet]
    hit_probability: float  # いずれか1点以上が的中する確率(モデル推定値)
    rule_key: str = ""  # RULE_ORDER のキー または "default"

    @property
    def points(self) -> int:
        return len(self.bets)

    @property
    def best_bet(self) -> Bet | None:
        return max(self.bets, key=lambda b: b.model_probability) if self.bets else None


@dataclass
class SkipDecision:
    verdict: str  # 買い / 少額 / 見送り
    reasons: list[str] = field(default_factory=list)
    unknowns: list[str] = field(default_factory=list)
    confidence_score: float | None = None
    grade: str | None = None  # S〜D、区切りが無い場合 None


@dataclass
class BettingRules:
    skip_cutoff: float
    grade_cutoffs: list[float]  # 降順の4境界(S/A, A/B, B/C, C/D)
    train_period: tuple[str, str] | None = None
    fitted_at: str | None = None
    beta: float | None = None
    notes: list[str] = field(default_factory=list)
    # 基準を作ったときの重みプロファイル。異なる重みの自信スコアには使わない(レビュー指摘1)
    weights: str = "general"
    # 訓練期間(OOF)の二項検定で無効化したルール(phase4 R7)
    disabled_rules: list[str] = field(default_factory=list)


# --- 的中判定(着順から) -----------------------------------------------------------


def bet_hits(bet: Bet, order: tuple[str, ...], head_count: int) -> bool:
    """着順 order(1着, 2着, 3着, ...)のとき bet が的中するか(JRAの払戻ルール)。"""
    first2, first3 = set(order[:2]), set(order[:3])
    h = bet.horses
    if bet.bet_type == "単勝":
        return order[0] == h[0]
    if bet.bet_type == "複勝":
        return h[0] in (first2 if head_count <= 7 else first3)
    if bet.bet_type == "馬連":
        return set(h) == first2
    if bet.bet_type == "馬単":
        return tuple(order[:2]) == h
    if bet.bet_type == "ワイド":
        return set(h) <= first3
    if bet.bet_type == "3連複":
        return set(h) == first3
    if bet.bet_type == "3連単":
        return tuple(order[:3]) == h
    raise ValueError(bet.bet_type)


def _hit_mask(bet: Bet, fp: FinishProbabilities, a, b, c):
    """3着までの同時分布の添字配列 (a,b,c) に対する的中マスク(bet_hits と同じ規則)。"""
    ix = [fp.index(k) for k in bet.horses]
    t = bet.bet_type
    if t == "単勝":
        return a == ix[0]
    if t == "複勝":
        hit = (a == ix[0]) | (b == ix[0])
        return hit if fp.head_count <= 7 else hit | (c == ix[0])
    if t == "馬連":
        return ((a == ix[0]) & (b == ix[1])) | ((a == ix[1]) & (b == ix[0]))
    if t == "馬単":
        return (a == ix[0]) & (b == ix[1])
    if t == "ワイド":
        top = lambda i: (a == i) | (b == i) | (c == i)  # noqa: E731
        return top(ix[0]) & top(ix[1])
    if t == "3連複":
        top = lambda i: (a == i) | (b == i) | (c == i)  # noqa: E731
        return top(ix[0]) & top(ix[1]) & top(ix[2])
    if t == "3連単":
        return (a == ix[0]) & (b == ix[1]) & (c == ix[2])
    raise ValueError(t)


def plan_hit_probability(bets: list[Bet], win_probs: dict[str, float], fp: FinishProbabilities | None = None) -> float:
    """いずれかの買い目が的中する確率(3着までの同時分布を集計して厳密計算)。

    fp を省略した場合は従来のHarville(λ2=λ3=1)で計算する。
    """
    if fp is None:
        fp = compute_finish_probabilities(win_probs)
    if fp.triple is None or not bets:
        return 0.0
    a, b, c = np.indices(fp.triple.shape)
    mask = np.zeros(fp.triple.shape, dtype=bool)
    for bet in bets:
        mask |= _hit_mask(bet, fp, a, b, c)
    return float(fp.triple[mask].sum())


def _single_bet_probability(bet: Bet, win_probs: dict[str, float], fp: FinishProbabilities | None = None) -> float:
    """単一買い目の的中確率(補正済み同時分布から。plan_hit_probabilityと同じ定義)。"""
    if fp is None:
        fp = compute_finish_probabilities(win_probs)
    if bet.bet_type == "単勝":
        return fp.win[bet.horses[0]]
    if bet.bet_type == "複勝":
        return fp.place_bet_probability(bet.horses[0])
    if bet.bet_type in ("馬単", "馬連") and fp.pair is not None:
        i, j = (fp.index(k) for k in bet.horses)
        return float(fp.pair[i, j] + (fp.pair[j, i] if bet.bet_type == "馬連" else 0.0))
    return plan_hit_probability([bet], win_probs, fp)


RULE_ORDER = ("exacta", "quinella", "place_wide", "trio")  # 判定順(固定、phase4 R7)


def build_plan_a(fp: FinishProbabilities, disabled_rules: tuple[str, ...] | list[str] = ()) -> BetPlan | None:
    """A: 的中率最優先の買い目(8.1節の固定ルールを上から順に判定)。頭数3未満は None。

    disabled_rules: 訓練期間(OOF)の検定で無効化されたルール(RULE_ORDER のキー)。
    """
    wp = fp.win
    if len(wp) < 3:
        return None
    disabled = set(disabled_rules)
    h = sorted(wp, key=lambda k: wp[k], reverse=True)
    place_p = {k: fp.place_bet_probability(k) for k in wp}
    s = sorted(wp, key=lambda k: (place_p[k], wp[k]), reverse=True)

    def bet(bet_type: str, horses: tuple[str, ...]) -> Bet:
        provisional = Bet(bet_type, horses, 0.0)
        return Bet(bet_type, horses, _single_bet_probability(provisional, wp, fp))

    exacta = bet("馬単", (h[0], h[1]))
    quinella = bet("馬連", (h[0], h[1]))
    trio = [bet("3連複", (s[0],) + pair) for pair in _pairs(s[1:5])] if len(s) >= 5 else []
    # 3連複の各組は互いに排反なので合計 = いずれかが的中する確率
    trio_total = sum(b.model_probability for b in trio)
    if "exacta" not in disabled and exacta.model_probability >= T_EXACTA:
        key, bets = "exacta", [exacta, quinella]
        rule = f"着順が読みやすい(馬単確率{exacta.model_probability:.1%} ≥ {T_EXACTA:.0%})"
    elif "quinella" not in disabled and quinella.model_probability >= T_QUINELLA:
        key, bets = "quinella", [quinella, bet("ワイド", (h[0], h[1]))]
        rule = f"2頭が抜けている(馬連確率{quinella.model_probability:.1%} ≥ {T_QUINELLA:.0%})"
    elif "place_wide" not in disabled and place_p[s[0]] >= T_PLACE_AXIS:
        key, bets = "place_wide", [bet("複勝", (s[0],)), bet("ワイド", (s[0], s[1])), bet("ワイド", (s[0], s[2]))]
        rule = f"軸が非常に安定(複勝確率{place_p[s[0]]:.1%} ≥ {T_PLACE_AXIS:.0%})"
    elif "trio" not in disabled and trio and trio_total >= T_TRIO_TOTAL:
        key, bets = "trio", trio
        rule = f"軸1頭+相手複数(三連複6点の合計{trio_total:.1%} ≥ {T_TRIO_TOTAL:.0%})"
    else:
        key, bets = "default", [bet("ワイド", (s[0], s[1])), bet("ワイド", (s[0], s[2]))]
        rule = "既定(上記の条件に該当しないため軸-相手2頭のワイド)"
    bets = bets[:MAX_POINTS]
    plan = BetPlan("A", rule, bets, plan_hit_probability(bets, wp, fp))
    plan.rule_key = key
    return plan


def _pairs(items: list[str]) -> list[tuple[str, str]]:
    return [(items[i], items[j]) for i in range(len(items)) for j in range(i + 1, len(items))]


# --- 見送り・信頼度 ------------------------------------------------------------------


def confidence_score(fp: FinishProbabilities) -> float | None:
    """自信スコア = 複勝的中確率が最大の馬のその確率(7頭以下は連対率)。"""
    if fp.head_count < 3:
        return None
    return max(fp.place_bet_probability(k) for k in fp.win)


def is_young_race(conditions: str | None) -> bool | None:
    if not conditions:
        return None
    return "2歳" in unicodedata.normalize("NFKC", conditions)


def is_debut_race(conditions: str | None, race_name: str | None = None) -> bool | None:
    text = unicodedata.normalize("NFKC", f"{conditions or ''} {race_name or ''}")
    if not text.strip():
        return None
    return "新馬" in text


def grade_for(score: float, rules: BettingRules) -> str:
    for grade, cutoff in zip(GRADES, rules.grade_cutoffs):
        if score >= cutoff:
            return grade
    return GRADES[-1]


def decide_skip(
    fp: FinishProbabilities,
    *,
    conditions: str | None,
    race_name: str | None,
    race_date_known: bool,
    missing_id_rows: int,
    no_history_share: float | None,
    rules: BettingRules | None,
) -> SkipDecision:
    """見送り判断(8.2節)。severe(見送り)→ small(少額)→ 買い の順に判定する。"""
    reasons: list[str] = []
    small: list[str] = []
    unknowns = ["展開予測(ペース予想の精度が低いため見送り判断には使わない)", "馬場急変(当日馬場の変化は未取得)", "オッズの妙味(期待値は使わない方針)"]

    young = is_young_race(conditions)
    debut = is_debut_race(conditions, race_name)
    if young is None:
        unknowns.append("年齢条件(レース条件を取得できない)")
    elif young:
        reasons.append("若駒戦(2歳)")
    if debut:
        reasons.append("新馬戦(初出走馬のみ)")
    if not race_date_known:
        reasons.append("情報不足: 開催日を確認できない")
    if missing_id_rows:
        reasons.append(f"情報不足: 馬ID・馬番を確認できない馬が{missing_id_rows}頭")
    if fp.head_count < MIN_HEAD_COUNT:
        reasons.append(f"情報不足: 出走頭数{fp.head_count}頭(<{MIN_HEAD_COUNT})")
    if no_history_share is not None and no_history_share >= NO_HISTORY_SHARE_SMALL_BET:
        small.append(f"過去データ不足: DB内に過去走がない馬が{no_history_share:.0%}")

    score = confidence_score(fp)
    grade = None
    if rules is None:
        unknowns.append("能力差の判定基準(config/betting_rules.json 未作成)")
    elif score is not None:
        grade = grade_for(score, rules)
        if score < rules.skip_cutoff:
            reasons.append(
                f"上位馬の能力差が小さい(自信スコア{score:.1%} < 基準{rules.skip_cutoff:.1%})"
            )

    if reasons:
        return SkipDecision("見送り", reasons + small, unknowns, score, "D")
    if small:
        return SkipDecision("少額", small, unknowns, score, grade)
    return SkipDecision("買い", [], unknowns, score, grade)


# --- 設定ファイル ---------------------------------------------------------------------


def rules_path(profile: str = "general") -> Path:
    """モデルの種類ごとの基準ファイル(general は従来の betting_rules.json)。"""
    return DEFAULT_RULES_PATH if profile == "general" else DEFAULT_RULES_PATH.with_name(f"betting_rules_{profile}.json")


def save_rules(rules: BettingRules, path: Path | None = None) -> None:
    path = path or rules_path(rules.weights)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(rules), ensure_ascii=False, indent=2), encoding="utf-8")


def load_rules(path: Path | None = None, profile: str = "general") -> BettingRules | None:
    path = path or rules_path(profile)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("train_period"):
            data["train_period"] = tuple(data["train_period"])
        return BettingRules(**data)
    except (OSError, ValueError, TypeError):
        return None
