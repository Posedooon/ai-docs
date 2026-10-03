"""連系の買い目B(参考)。phase21(reports/phase21_plan_b_design.md)。

買い目A・見送りの判定・本命の確率には使わない。凍結済みの recommend / probabilities は呼ぶだけで変えない。
組み方はモデルの確率だけで決める(オッズ・期待値は使わない)。頭数・点数は事前に固定。
"""

from __future__ import annotations

from itertools import combinations, permutations

from keiba_ai.probabilities import FinishProbabilities
from keiba_ai.recommend import Bet, plan_hit_probability

VERSION = "plan_b_v1"
BET_TYPES = ("馬連", "馬単", "3連複", "3連単")
FORMS = ("box", "nagashi", "top")
FORM_LABELS = {"box": "ボックス", "nagashi": "本命の流し", "top": "確率順(参考)"}
BOX_SIZE = {"馬連": 4, "馬単": 3, "3連複": 4, "3連単": 3}
PARTNERS = 4  # 流しの相手の頭数
TOP_N = 5  # 確率順の点数
SIZE = {"馬連": 2, "馬単": 2, "3連複": 3, "3連単": 3}
ORDERED = {"馬単", "3連単"}


def ranking(fp: FinishProbabilities) -> list[str]:
    """買い目Aの s と同じ並び(複勝の的中確率 → 勝率の降順。同順位は元の並び)。s[0] が本命。"""
    keys = list(fp.keys) or list(fp.win)
    return sorted(keys, key=lambda k: (fp.place_bet_probability(k), fp.win[k]), reverse=True)


def combo_probability(fp: FinishProbabilities, bet_type: str, horses: tuple[str, ...]) -> float:
    ix = [fp.index(k) for k in horses]
    if bet_type in ("馬連", "馬単"):
        p = float(fp.pair[ix[0], ix[1]])
        return p + float(fp.pair[ix[1], ix[0]]) if bet_type == "馬連" else p
    if bet_type == "3連単":
        return float(fp.triple[ix[0], ix[1], ix[2]])
    return float(sum(fp.triple[a, b, c] for a, b, c in permutations(ix)))  # 3連複


def _combos(bet_type: str, horses: list[str]) -> list[tuple[str, ...]]:
    n = SIZE[bet_type]
    return list(permutations(horses, n) if bet_type in ORDERED else combinations(horses, n))


def _form_combos(fp: FinishProbabilities, bet_type: str, form: str, s: list[str]) -> list[tuple[str, ...]]:
    n = SIZE[bet_type]
    if form == "box":
        box = s[:BOX_SIZE[bet_type]]
        return _combos(bet_type, box) if len(box) >= n else []
    if form == "nagashi":
        axis, partners = s[0], s[1:1 + PARTNERS]
        if len(partners) < n - 1:
            return []
        if bet_type == "馬単":
            return [(axis, p) for p in partners]
        if bet_type == "3連単":
            return [(axis,) + rest for rest in permutations(partners, 2)]
        return [(axis,) + rest for rest in combinations(partners, n - 1)]
    allc = _combos(bet_type, s)
    allc.sort(key=lambda c: combo_probability(fp, bet_type, c), reverse=True)
    return allc[:TOP_N]


def build_plan_b(fp: FinishProbabilities | None) -> dict | None:
    """券種 × 形 の買い目。組めない形は available=False(的中確率は出さない)。"""
    if fp is None or fp.pair is None:
        return None
    s = ranking(fp)
    out = {"version": VERSION, "honmei": s[0], "forms": []}
    for bt in BET_TYPES:
        for form in FORMS:
            entry = {"type": bt, "form": form, "available": False, "bets": [], "hit_probability": None}
            if SIZE[bt] == 3 and fp.triple is None:
                out["forms"].append(entry)
                continue
            combos = _form_combos(fp, bt, form, s)
            if combos:
                bets = [Bet(bt, c, combo_probability(fp, bt, c)) for c in combos]
                # 同じ券種の別の組は同時に当たらない(排反)ので合計 = いずれかが当たる確率。triple があれば厳密計算と一致する
                hit = plan_hit_probability(bets, fp.win, fp) if fp.triple is not None else sum(b.model_probability for b in bets)
                entry.update(available=True, hit_probability=hit,
                             bets=[{"horses": list(b.horses), "p": b.model_probability} for b in bets])
            out["forms"].append(entry)
    return out
