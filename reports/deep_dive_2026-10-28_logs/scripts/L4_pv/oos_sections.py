"""Count oos_ledger table rows per section, and within sections 2.4 and 5 how many rows'
period / hypothesis_id columns (cols 1-2 only; result/note columns are NOT read) mention central-JRA markers."""
import re, sys, collections
sys.stdout.reconfigure(encoding="utf-8")
L = open(r"C:/Users/kudou/競馬AI/reports/oos_ledger.md", encoding="utf-8").read().splitlines()
sec = None
rows = collections.defaultdict(list)
for i, l in enumerate(L, 1):
    if l.startswith("#"):
        sec = l.strip("# ").split(" ")[0]
        continue
    if l.startswith("|") and not l.startswith("|---") and not l.startswith("| period") and not l.startswith("| 列"):
        c = [x.strip() for x in l.strip().strip("|").split("|")]
        rows[sec].append((i, c[:2]))
for s, r in rows.items():
    print(s, len(r))
central_pat = re.compile(r"中央|keiba_hist|JRA|2020〜2024|2021〜2024|2021|2022|2023")
nar_pat = re.compile(r"地方|nar|NAR")
for s in ("2.4", "5."):
    r = rows.get(s, [])
    c = [x for x in r if central_pat.search(" ".join(x[1])) and not nar_pat.search(" ".join(x[1]))]
    print(f"section {s}: rows {len(r)}; rows whose period/id cols mention central markers and not 地方: {len(c)}")
    for ln, cols in c[:40]:
        print("  ", ln, cols[0][:60], "|", cols[1][:50])
