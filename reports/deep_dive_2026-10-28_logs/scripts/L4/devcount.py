import re, sys, collections
sys.stdout.reconfigure(encoding="utf-8")
txt = open(r"C:/Users/kudou/競馬AI/reports/hypothesis_status.md", encoding="utf-8").read()
rows = [l for l in txt.splitlines() if l.startswith("| H")]
ids = []
for l in rows:
    c = [x.strip() for x in l.strip().strip("|").split("|")]
    ids.append((c[0], c[1], c[2]))
central = [i for i in ids if "中央" in i[1] and "地方" not in i[1][:8]]
nar = [i for i in ids if "地方" in i[1][:12]]
num = lambda s: int(re.sub(r"\D", "", s)[:3] or 0)
print("IDs total", len(ids), "central-tagged", len(central), "nar-tagged", len(nar))
print("IDs >= H037 (after 10/15 era):", len([i for i in ids if num(i[0]) >= 37]))
print("central-tagged >= H037:", len([i for i in central if num(i[0]) >= 37]))
# registry: count IDs whose rows mention 2021〜2024 or 開発
reg = open(r"C:/Users/kudou/競馬AI/reports/hypothesis_registry.md", encoding="utf-8").read()
hrows = [l for l in reg.splitlines() if l.startswith("| H")]
dev_ids = set()
for l in hrows:
    hid = l.split("|")[1].strip()
    if re.search(r"2021|2020〜2024|2021〜2024|開発", l):
        dev_ids.add(hid)
print("registry IDs mentioning dev period/2021:", len(dev_ids))
