"""L1_iv c5: 1 番人気の確定単勝オッズの帯ごとに、1・2・3 番人気の複勝の回収率(110 円 → 100 円に直した値も)。
keiba_hist 2020-01〜2023-09(L1 の races.pkl、平地、5 頭以上)。開催日のブロックのブートストラップ 95%。"""
import sys, json
import numpy as np
sys.path.insert(0, r"C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L1")
from common import load  # noqa: E402

rs = [r for r in load() if len(r["q"]) >= 5]
rows = []
for r in rs:
    o = r["odds"].astype(float); pop = r["pop"].astype(int); pp = r["plcpay"].astype(float)
    if (pop == 1).sum() != 1:
        continue
    fo = float(o[pop == 1][0])
    band = "<=1.4" if fo < 1.45 else ("1.5-1.9" if fo < 1.95 else ("2.0-2.9" if fo < 2.95 else ">=3.0"))
    rec = {"date": r["date"], "band": band}
    for k in (1, 2, 3):
        m = pop == k
        if m.sum() != 1:
            rec[k] = None; continue
        v = float(pp[m][0])
        rec[k] = (v, 100.0 if v == 110 else v)
    rows.append(rec)
rng = np.random.default_rng(0)
dates = sorted({x["date"] for x in rows})
out = {"races": len(rows)}
for band in ["<=1.4", "1.5-1.9", "2.0-2.9", ">=3.0"]:
    sub = [x for x in rows if x["band"] == band]
    for k in (1, 2, 3):
        vals = [(x["date"], x[k][0], x[k][1]) for x in sub if x[k] is not None]
        a = np.array([v[1] for v in vals]); b = np.array([v[2] for v in vals])
        byd = {}
        for d, v1, v2 in vals:
            byd.setdefault(d, []).append((v1, v2))
        ds = list(byd)
        boots = []
        for _ in range(1000):
            pick = rng.integers(0, len(ds), len(ds))
            s1 = s2 = n = 0.0
            for i in pick:
                arr = byd[ds[i]]; s1 += sum(t[0] for t in arr); n += len(arr)
            boots.append(s1 / n)
        lo, hi = np.percentile(boots, [2.5, 97.5])
        out[f"{band} pop{k}"] = {"n": int(len(a)), "roi": round(float(a.mean()), 1), "ci": [round(float(lo), 1), round(float(hi), 1)],
                                 "roi_110to100": round(float(b.mean()), 1), "share_paid110": round(float((a == 110).mean()), 3)}
        print(band, k, out[f"{band} pop{k}"], flush=True)
json.dump(out, open(r"C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L1_iv/iv_c5_out.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
