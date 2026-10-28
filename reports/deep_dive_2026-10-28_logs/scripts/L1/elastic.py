"""I: 1 番人気の勝率を e^δ 倍にしたとき 3着内確率が何倍になるか(Harville、λ は harv の学習値)。
複勝 1 番人気の 100% に要る 3着内の比 1.19(roi_issues 2章)に要る δ と、D の M・M003 の大きさから出る δ の散らばり(KL ≈ Var/2)の比。結果は使わない。"""
import json, math
import numpy as np
from scipy.optimize import brentq
from scipy.stats import norm
from common import load, harville_top, BASE

rs = [r for r in load() if r["date"] >= "2023-01-01" and len(r["q"]) >= 8]
lam2, lam3 = 0.8366601863113703, 0.7122260634264718  # harv_out の raw q の λ


def fav_top3_ratio(p, d):
    x = p.copy(); x[0] *= math.exp(d); x /= x.sum()
    return harville_top(x, lam2, lam3)[1][0] / harville_top(p, lam2, lam3)[1][0]


need = []
el = []
for r in rs[:1500]:
    p = r["q"]
    el.append(math.log(fav_top3_ratio(p, 0.1)) / 0.1)
    try:
        need.append(brentq(lambda d: fav_top3_ratio(p, d) - 1.19, 0.0, 3.0))
    except ValueError:
        need.append(float("nan"))
need = np.array(need)
res = {"races": len(el), "fav_top3_elasticity_median": float(np.median(el)),
       "delta_needed_for_top3_ratio_1.19_median": float(np.nanmedian(need)), "share_unreachable": float(np.isnan(need).mean())}
for lab, kl in [("D の M 0.003 nats/レース", 0.003), ("M003 0.73e-3/頭 × 13.8 頭", 0.73e-3 * 13.8)]:
    sd = math.sqrt(2 * kl)
    res[lab] = {"sd_delta": round(sd, 4),
                "P(δ>=0.223: 単勝1番人気の比1.25)": round(float(norm.sf(0.223 / sd)), 4),
                "P(δ>=need: 複勝1番人気の比1.19)": round(float(norm.sf(np.nanmedian(need) / sd)), 6)}
json.dump(res, open(BASE + "elastic_out.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(json.dumps(res, ensure_ascii=False, indent=1))
