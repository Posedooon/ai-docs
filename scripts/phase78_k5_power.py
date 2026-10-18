"""phase78 V1 の K5: 3 仮説の検出力の計算(reports/phase78_v1_power_estimation_plan.md 2.3・2.4・2.6〜2.8、5.8)。

- 入力は K1 の件数(reports/phase78_logs/k1_counts.json)だけ。DB・成績は読まない。
- 主の量(計画用の近似): 対象の馬の 3着内の対数損失の改善 Δ_i = LL(p) − LL(p + d)。真の 3着内率を p + τ とし、
  Δ_i の平均・分散は Bernoulli から正確に出す(2.3 の式はテイラー近似。テストで両者の一致を確かめる)。
- 検定: 片側(「改善 > 0」)、平均の正規近似、馬どうしは独立(同じ日・同じ騎手の相関は無視。結果には書く)。
- 補正は「単純な加算」(boost の上限・他の馬の縮みは無視)。全馬の p は同じ値(p̄)と置く。
- 出力: reports/phase78_logs/k5_power.json。仮説の採否・補正量・α は決めない。

使い方: python scripts/phase78_k5_power.py
"""
from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path
from statistics import NormalDist

ROOT = Path(__file__).resolve().parents[1]
K1 = ROOT / "reports" / "phase78_logs" / "k1_counts.json"
OUT = ROOT / "reports" / "phase78_logs" / "k5_power.json"

D_LIST = (0.01, 0.03, 0.05)                    # 補正量の候補(K3 未確定)
ALPHAS = (0.025, 0.05 / 3, 0.01, 0.005)        # 片側 α の候補(K4 未確定)
P_LIST = (0.2, 0.3, 0.4, 0.5, 0.6)             # 基準の 3着内率 p̄(2.6、データを読まずに振る)
YEARS = (0.5, 1.0, 2.0, 3.0)                   # 半年(1 ブロック)・1・2・3 年
POWERS = (0.5, 0.8)                            # 検出力の目標(50% は方針の足切り、80% は参考)
EXCESS_SD = 0.42                               # phase43 1 章: 3着内の超過の 1 騎乗あたりの SD(副の量の参考)
N = NormalDist()


def delta_moments(p: float, d: float, tau: float) -> tuple[float, float]:
    """1 頭の Δ(対数損失の改善、nats)の期待値と分散。真の 3着内率 q = p + tau。"""
    q = p + tau
    a = math.log((p + d) / p)                  # 3着内のとき
    b = math.log((1 - p - d) / (1 - p))        # 3着外のとき
    return q * a + (1 - q) * b, (a - b) ** 2 * q * (1 - q)


def taylor_moments(p: float, d: float, tau: float) -> tuple[float, float]:
    """2.3 の近似: E ≈ d(τ − d/2)/(p(1−p))、Var ≈ d²/(p(1−p))。"""
    v = p * (1 - p)
    return d * (tau - d / 2) / v, d * d / v


def power(p: float, d: float, tau: float, n: float, alpha: float) -> float:
    if n <= 0:
        return 0.0
    m, var = delta_moments(p, d, tau)
    return N.cdf(m * math.sqrt(n) / math.sqrt(var) - N.inv_cdf(1 - alpha))


def mde(p: float, d: float, n: float, alpha: float, target: float) -> float | None:
    """検出力が target になる最小の τ(二分法)。τ は d/2〜(1 − p − 0.001) の中。届かなければ None。"""
    lo, hi = d / 2, 1 - p - 1e-3
    if power(p, d, hi, n, alpha) < target:
        return None
    for _ in range(80):
        mid = (lo + hi) / 2
        if power(p, d, mid, n, alpha) < target:
            lo = mid
        else:
            hi = mid
    return hi


def excess_mde(n: float, alpha: float, target: float) -> float:
    """副の量(phase24 の方法、超過の差)の最小検出差の参考。他の騎手側の誤差は無視。"""
    return (N.inv_cdf(1 - alpha) + N.inv_cdf(target)) * EXCESS_SD / math.sqrt(n)


def scenarios(k1: dict) -> dict:
    c = k1["counts"]
    hb = c["H-b"]["r1_overlap_reference"]
    x = sum(v.get("R1 の対象外(4番人気以下)", 0) for v in hb.values()) / len(hb)
    return {
        "H-a": c["H-a"]["rides_per_year_mean"],
        "H-b(案 Y、全体)": c["H-b"]["rides_per_year_mean"],
        "H-b(案 X、4番人気以下・参考)": x,
        "H-c": c["H-c"]["rides_per_year_mean"],
    }


def run(k1: dict) -> dict:
    sc = scenarios(k1)
    rows = []
    for h, ny in sc.items():
        for yrs in YEARS:
            n = ny * yrs
            for d in D_LIST:
                for a in ALPHAS:
                    for p in P_LIST:
                        rows.append({"hyp": h, "years": yrs, "n": n, "d": d, "alpha": a, "p": p,
                                     **{f"mde_{int(t * 100)}": mde(p, d, n, a, t) for t in POWERS},
                                     **{f"power_tau_{k}": power(p, d, tau, n, a)
                                        for k, tau in (("half_d", d / 2), ("d", d), ("2d", 2 * d))}})
    excess = [{"hyp": h, "years": yrs, "n": ny * yrs, "alpha": a,
               **{f"mde_{int(t * 100)}": excess_mde(ny * yrs, a, t) for t in POWERS}}
              for h, ny in sc.items() for yrs in YEARS for a in ALPHAS]
    return {"rides_per_year": sc, "grid": rows, "excess_reference": excess}


def main() -> int:
    k1 = json.loads(K1.read_text(encoding="utf-8"))
    out = {"made_at": datetime.now().isoformat(timespec="seconds"),
           "input": "reports/phase78_logs/k1_counts.json(件数だけ。騎手はレース後の entries、三浦の人気は確定オッズ)",
           "assumptions": ["単純な加算の補正(boost の上限・他の馬の縮みは無視)", "全馬の基準確率は同じ p̄",
                           "片側検定・平均の正規近似", "馬どうしは独立(開催日・騎手の相関を無視)",
                           "Forward の年間件数 = 開発 2021〜2024 の年平均、発走前の予想が全レースに残る(N6 未確認)"],
           **run(k1)}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"書き出し: {OUT}({len(out['grid'])} 行)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
