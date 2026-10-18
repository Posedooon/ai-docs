"""phase78 K5 の補足: 族の α を分けたときの 1 本あたりの水準(0.0125・0.0083)と、保守的な件数(発走前の予想の残り c・
開催日の相関の設計効果 DEFF)での最小検出差(reports/phase78_integrated_plan.md 4 章)。

- 入力は K1 の件数(k1_counts.json)だけ。計算の部品は scripts/phase78_k5_power.py(テスト済み)をそのまま使う。
- c・DEFF は根拠のある推定ではなく、感度の仮定(c = 0.8、DEFF = 1.2 → 実効の件数 = n × c / DEFF)。
- 出力: reports/phase78_logs/k5_supplement.json。

使い方: python scripts/phase78_k5_supplement.py
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import phase78_k5_power as k5  # noqa: E402

OUT = k5.ROOT / "reports" / "phase78_logs" / "k5_supplement.json"
ALPHAS = (0.025, 0.0125, 0.05 / 3, 0.025 / 3)   # 1 本 / 2 本で 0.025 / 3 本で 0.05 / 3 本で 0.025
SCEN = {"楽観(c 1.0・DEFF 1.0)": 1.0, "保守(c 0.8・DEFF 1.2)": 0.8 / 1.2}
YEARS = (1.0, 2.0, 3.0)
D = 0.03


def run(k1: dict) -> list[dict]:
    rows = []
    for h, ny in k5.scenarios(k1).items():
        for sname, f in SCEN.items():
            for yrs in YEARS:
                n = ny * yrs * f
                for a in ALPHAS:
                    m50 = [k5.mde(p, D, n, a, 0.5) for p in k5.P_LIST]
                    m80 = [k5.mde(p, D, n, a, 0.8) for p in k5.P_LIST]
                    rows.append({"hyp": h, "scenario": sname, "years": yrs, "n_eff": n, "alpha": a, "d": D,
                                 "mde50_worst": max(m50), "mde80_worst": max(m80),
                                 "power_tau_d_best": max(k5.power(p, D, D, n, a) for p in k5.P_LIST)})
    return rows


def main() -> int:
    k1 = json.loads(k5.K1.read_text(encoding="utf-8"))
    out = {"made_at": datetime.now().isoformat(timespec="seconds"), "input": "reports/phase78_logs/k1_counts.json",
           "assumptions": "phase78_k5_power と同じ(片側・正規近似・単純な加算・p̄ 0.2〜0.6 の最も不利な値)。c・DEFF は感度の仮定",
           "rows": run(k1)}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    for r in out["rows"]:
        if r["years"] in (2.0, 3.0):
            print(f"{r['hyp']:<22} {r['scenario']:<16} {r['years']}y a={r['alpha']:.4f} n={r['n_eff']:.0f} "
                  f"MDE50 {r['mde50_worst'] * 100:.1f} MDE80 {r['mde80_worst'] * 100:.1f} pw(τ=d) {r['power_tau_d_best']:.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
