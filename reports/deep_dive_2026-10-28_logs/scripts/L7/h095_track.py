"""L7: phase118 の H095 の種類ごとの差(複勝の回収率 1〜3 番人気 − 8 番人気以下)を、場ごとに件数で重みづけて集め直す(既存のログの再集計。DB は読まない)。"""
import json
import math
from collections import defaultdict

d = json.load(open(r"C:/Users/kudou/競馬AI/reports/phase118_logs/explore.json", encoding="utf-8"))
h = d["results"]["nar"]["H095"]["place"]
print("overall", {k: round(v, 4) if isinstance(v, float) else v for k, v in h["overall"].items()})
NAME = {"30": "門別", "35": "盛岡", "36": "水沢", "42": "浦和", "43": "船橋", "44": "大井", "45": "川崎", "46": "金沢",
        "47": "笠松", "48": "名古屋", "50": "園田", "51": "姫路", "54": "高知", "55": "佐賀"}
agg = defaultdict(lambda: [0.0, 0.0, 0, 0])  # sum w*diff, sum w^2 se^2, n_hi, n_lo
for t, v in h["by_type"].items():
    tr = t.split("|")[0]
    w = v["n_hi"] + v["n_lo"]
    agg[tr][0] += w * v["diff"]
    agg[tr][1] += (w * v["se"]) ** 2
    agg[tr][2] += v["n_hi"]
    agg[tr][3] += v["n_lo"]
rows = []
for tr, (s, s2, nh, nl) in agg.items():
    w = nh + nl
    m = s / w
    se = math.sqrt(s2) / w  # 種類の間を独立と置いた近似
    rows.append((m, tr, nh, nl, se))
for m, tr, nh, nl, se in sorted(rows):
    print(f"{tr} {NAME.get(tr, '?'):<4} diff(1-3 minus 8+)={m*100:+.1f}pt  approx se={se*100:.1f}  n_hi={nh} n_lo={nl}")
