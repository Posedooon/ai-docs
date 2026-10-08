"""騎手補正(参考表示)。phase25 A(reports/phase25_jockey_adj_and_history_design.md v2)。

- 安定モデルの確率・本命・買い目・見送りは変えない。補正後の確率は別に持つ(表示と記録だけ)。
- 規則はユーザーの判断で選んだ3つ(phase24 の名目上の差の半分を補正量として事前に固定、後から調整しない)。
- 補正は「安定モデルの確率に足す」近似(phase24 の差は市場の見込みに対する差で、土台が違う)。倍率 k は2倍まで。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from keiba_ai.probabilities import FinishProbabilities, compute_finish_probabilities

VERSION = "jockey_adj_v1"
K_MAX = 2.0


@dataclass(frozen=True)
class Rule:
    rule_id: str
    jockey_id: str
    label: str
    metric: str  # "top3" / "win"
    delta: float
    needs_popularity: bool
    cond: Callable[[dict, int | None], bool]  # (race, 人気) -> 対象か


def _dirt(race):
    return race.get("surface") == "ダート"


def _debut(race):
    return "新馬" in (race.get("race_name") or "") or "新馬" in (race.get("conditions") or "")


RULES = (
    Rule("R1", "01122", "三浦皇成・ダートの人気馬(1〜3番人気)", "top3", 0.033, True,
         lambda race, pop: _dirt(race) and pop is not None and pop <= 3),
    Rule("R2", "01102", "北村友一・新馬戦", "win", 0.041, False, lambda race, pop: _debut(race)),
    Rule("R3", "01174", "岩田望来・人気馬(1〜3番人気)×阪神・京都・中京", "top3", 0.032, True,
         lambda race, pop: pop is not None and pop <= 3 and race.get("track_code") in ("09", "08", "07")),
)


def _metric(fp: FinishProbabilities, key: str, metric: str) -> float:
    if metric == "win":
        return fp.win[key]
    return (fp.top3 if fp.top3 is not None else fp.top2)[key]


def _scaled(win: dict[str, float], key: str, k: float) -> dict[str, float]:
    w = win[key]
    rest = 1.0 - w
    other = (1.0 - k * w) / rest if rest > 0 else 0.0
    return {h: (p * k if h == key else p * other) for h, p in win.items()}


def boost(fp: FinishProbabilities, key: str, metric: str, delta: float) -> tuple[FinishProbabilities, float, bool]:
    """key の指標が delta だけ上がるように勝率に倍率 k(1〜K_MAX)をかけ、他の馬を比例して縮める。
    戻り値: (補正後, k, 上限に当たったか)。1〜3着率は同じ λ で作り直す。"""
    lam2, lam3 = fp.lam2, fp.lam3
    target = _metric(fp, key, metric) + delta
    k_cap = min(K_MAX, 0.999 / fp.win[key]) if fp.win[key] > 0 else K_MAX
    top = compute_finish_probabilities(_scaled(fp.win, key, k_cap), lam2, lam3)
    if _metric(top, key, metric) <= target:
        return top, k_cap, True
    lo, hi = 1.0, k_cap
    for _ in range(40):
        mid = (lo + hi) / 2
        if _metric(compute_finish_probabilities(_scaled(fp.win, key, mid), lam2, lam3), key, metric) < target:
            lo = mid
        else:
            hi = mid
    k = (lo + hi) / 2
    return compute_finish_probabilities(_scaled(fp.win, key, k), lam2, lam3), k, False


def _honmei(fp: FinishProbabilities) -> str:
    top = fp.top3 if fp.top3 is not None else fp.top2
    return max(top, key=lambda k: top[k])


def apply_jockey_adj(fp: FinishProbabilities | None, race: dict, jockeys: dict[str, str | None],
                     popularity: dict[str, int] | None, names: dict[str, str | None] | None = None,
                     odds_note: str | None = None) -> dict | None:
    """対象の馬があれば補正後の確率を返す(規則の順に1頭ずつ適用)。対象が無ければ None。
    popularity は全頭分そろっている場合だけ使う(そろっていなければ人気を使う規則は「人気を確認できない」)。"""
    if fp is None or not fp.win:
        return None
    names = names or {}
    pop_ok = bool(popularity) and set(popularity) >= set(fp.win)
    applied, skipped = [], []
    cur = fp
    for rule in RULES:
        for key in fp.win:
            if jockeys.get(key) != rule.jockey_id:
                continue
            if rule.needs_popularity and not pop_ok:
                skipped.append({"rule": rule.rule_id, "horse": key, "name": names.get(key), "reason": "人気を確認できない"})
                continue
            pop = popularity.get(key) if pop_ok else None
            if not rule.cond(race, pop):
                continue
            before = _metric(cur, key, rule.metric)
            cur, k, capped = boost(cur, key, rule.metric, rule.delta)
            applied.append({"rule": rule.rule_id, "label": rule.label, "horse": key, "name": names.get(key), "popularity": pop,
                            "metric": rule.metric, "before": before, "after": _metric(cur, key, rule.metric),
                            "k": k, "capped": capped})
    if not applied and not skipped:
        return None
    top = cur.top3 if cur.top3 is not None else cur.top2
    return {
        "version": VERSION, "applied": applied, "skipped": skipped, "odds_note": odds_note,
        "after": {k: {"win": cur.win[k], "top3": top[k]} for k in cur.win} if applied else {},
        "honmei_before": _honmei(fp), "honmei_after": _honmei(cur) if applied else _honmei(fp),
    }
