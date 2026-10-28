import json
from collections import defaultdict
from pathlib import Path

p = Path(r"C:/Users/kudou/競馬AI/data/raw/jravan/daily/fetch_log.jsonl")
slots = defaultdict(set)
for line in p.read_text(encoding="utf-8").splitlines():
    try:
        o = json.loads(line)
    except ValueError:
        continue
    s = o.get("started") or ""
    if len(s) >= 16:
        slots[s[:10]].add(s[11:16])
for d in sorted(slots):
    print(d, len(slots[d]), sorted({t[:2] for t in slots[d]}))
