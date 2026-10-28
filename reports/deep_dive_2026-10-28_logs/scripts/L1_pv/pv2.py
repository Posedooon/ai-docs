"""V3: 1 番人気の q の中央値と、KL を 1 番人気だけの δ が担うときの δ の SD(P6 の等分散の仮定の感度)。結果(着順・払戻)は使わない。"""
import json, math, sys
import numpy as np
from scipy.stats import norm
sys.path.insert(0, "C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L1")
from common import load

rs = load()
q1 = np.array([r["q"][0] for r in rs])
res = {"races": len(rs), "fav_q_median": round(float(np.median(q1)), 3), "fav_q_p25_p75": [round(float(np.percentile(q1, 25)), 3), round(float(np.percentile(q1, 75)), 3)]}
for lab, kl in [("M0.003", 0.003), ("M003_0.0101", 0.73e-3 * 13.8)]:
    sd_h = math.sqrt(2 * kl)
    # 1 番人気だけが δ を持ち、残りが正規化で -q1 δ/(1-q1) を受けるとき: Var_q(δ) ≈ q1 δ^2 /(1-q1)
    fac = np.sqrt((1 - q1) / q1)
    sd_f = sd_h * np.median(fac)
    res[lab] = {"sd_homoscedastic": round(sd_h, 4), "sd_fav_only(median race)": round(float(sd_f), 4),
                "P(delta>=0.223) homo": round(float(norm.sf(0.223 / sd_h)), 4),
                "P(delta>=0.223) fav_only": round(float(norm.sf(0.223 / sd_f)), 4),
                "P(delta>=0.494) fav_only": round(float(norm.sf(0.4936 / sd_f)), 5)}
out = "C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L1_pv/pv2_out.json"
json.dump(res, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(json.dumps(res, ensure_ascii=False, indent=1))
