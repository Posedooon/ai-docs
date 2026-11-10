"""自分の馬券のフォーメーション(phase261)。列ごとに選んだ馬から 1 頭ずつ取った組を買う方式。

馬連・ワイド・枠連・馬単は 2 列、3連複・3連単は 3 列。同じ馬を 2 回使う組は作らない。馬単・3連単は列の順が着順、ほかは小さい順にそろえて同じ組は 1 回だけ。
記録の形: method="フォーメーション"、legs=[[列 1],[列 2],…](各列は小さい順)、nums=全部の列の和(小さい順。legs を知らない読み手のため)、axis=[]。
user_bets.py は勘 K1 の前向きの記録(H106)の副で固定しているので変えない。フォーメーションだけをここで受け、ほかの方式は user_bets にそのまま渡す
(サーバーの口と精算は、user_bets.validate・settle の代わりにここの validate・settle を呼ぶ)。
"""
from __future__ import annotations

from datetime import datetime
from itertools import product

from . import user_bets as ub

METHOD = "フォーメーション"


def expand(bet_type, legs) -> list[tuple[int, ...]]:
    """列の一覧を組の一覧にする(小さい順。馬単・3連単は着順どおり、ほかは 1 組の中も小さい順)。"""
    n = ub.N_OF.get(bet_type) if isinstance(bet_type, str) else None
    if n is None:
        raise ub.BetError("券種が不正")
    if n == 1:
        raise ub.BetError("単勝・複勝にフォーメーションは無い")
    if not isinstance(legs, list) or len(legs) != n:
        raise ub.BetError(f"{bet_type}のフォーメーションは {n} 列")
    hi = 8 if bet_type == "枠連" else 18
    cols = [ub._nums(leg, "馬番", hi=hi) for leg in legs]
    if any(not col for col in cols):
        raise ub.BetError("どの列も 1 頭以上を選ぶ")
    ordered = bet_type in ub.ORDERED
    combos = {c if ordered else tuple(sorted(c)) for c in product(*cols) if len(set(c)) == n}
    if not combos:
        raise ub.BetError("同じ馬だけでは組ができない")
    return sorted(combos)


def validate(payload, now: datetime | None = None) -> dict:
    """user_bets.validate の代わりに呼ぶ。フォーメーションでなければそのまま渡す(結果は同じ)。"""
    if not isinstance(payload, dict) or payload.get("method") != METHOD:
        return ub.validate(payload, now)
    combos = expand(payload.get("bet_type"), payload.get("legs"))
    if len(combos) > ub.MAX_POINTS:
        raise ub.BetError(f"点数が {ub.MAX_POINTS} を超える")
    if payload.get("axis") or payload.get("multi"):
        raise ub.BetError("フォーメーションに軸・マルチは無い")
    # レース・金額・タグ・考察・財布などの検査は user_bets に任せる(最初の 1 組を「通常」として通し、組の項目だけ差し替える)
    rec = ub.validate({**payload, "method": "通常", "nums": list(combos[0]), "axis": [], "multi": False}, now)
    legs = [sorted(leg) for leg in payload["legs"]]
    rec.update(method=METHOD, legs=legs, nums=sorted({x for leg in legs for x in leg}), axis=[],
               points=len(combos), total_yen=rec["unit_yen"] * len(combos))
    return rec


def settle(rec: dict, payouts: list[tuple[str, str, int]], scratched: set[int] | frozenset[int] = frozenset()) -> dict:
    """user_bets.settle の代わりに呼ぶ。フォーメーションは 1 組ずつ「通常」として照合して足し合わせる(結果の形は同じ)。"""
    if rec.get("method") != METHOD:
        return ub.settle(rec, payouts, scratched)
    combos = expand(rec["bet_type"], rec.get("legs"))
    unit = rec["unit_yen"]

    def one(combo: tuple[int, ...]) -> dict:
        return ub.settle({"bet_type": rec["bet_type"], "method": "通常", "nums": list(combo), "axis": [],
                          "unit_yen": unit, "total_yen": unit}, payouts, scratched)

    first = one(combos[0])
    if not first["settled"]:  # 未確定・その券種の払戻の行が無い(どの組でも同じ)
        return {**first, "cost": rec["total_yen"]}
    out = {"settled": True, "hit": 0, "payout_yen": 0, "cost": 0, "profit": 0, "hits": [], "refund_yen": 0}
    for s in [first] + [one(c) for c in combos[1:]]:
        for k in ("hit", "payout_yen", "cost", "refund_yen"):
            out[k] += s[k]
        out["hits"] += s["hits"]
    out["profit"] = out["payout_yen"] - out["cost"]
    return out
