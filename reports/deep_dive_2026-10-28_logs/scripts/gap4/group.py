import os, collections
OUT = os.path.dirname(os.path.abspath(__file__))
rows = [l.rstrip("\n").split("\t", 1) for l in open(os.path.join(OUT, "other_docs_main.txt"), encoding="utf-8")]
g = collections.defaultdict(list)
for s, p in rows:
    parts = p.split("/")
    if parts[0] == "reports" and len(parts) > 2:
        key = "reports/*_logs/" + os.path.splitext(p)[1]
    elif parts[0] == "reports":
        key = "reports/(top)" + os.path.splitext(p)[1]
    else:
        key = parts[0] + ("/" + parts[1] if len(parts) > 2 else "")
    g[key].append((int(s), p))
for k in sorted(g, key=lambda k: -len(g[k])):
    v = g[k]
    print(f"{k}\tn={len(v)}\tbytes={sum(s for s,_ in v)}")
print()
for k in sorted(g):
    if k.startswith("reports/*_logs"):
        continue
    for s, p in g[k]:
        print(f"  {s}\t{p}")
