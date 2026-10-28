import re
from collections import Counter
from pathlib import Path

p = Path(r"C:/Users/kudou/競馬AI/logs/live_launcher/build_site_2026-10-28.log")
lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
heads = [l for l in lines if l.startswith("=====")]
print("lines", len(lines), "runs", len(heads), "first", heads[0][:40] if heads else None, "last", heads[-1][:40] if heads else None)
norm = Counter()
rids = Counter()
for l in lines:
    if l.startswith("====="):
        continue
    k = re.sub(r"\d{12}", "<RID>", l)
    k = re.sub(r"\d+", "<N>", k)[:120]
    norm[k] += 1
    for r in re.findall(r"\b(20\d{10})\b", l):
        rids[r] += 1
for k, v in norm.most_common(12):
    print(v, k)
print("rids", len(rids), rids.most_common(10))
