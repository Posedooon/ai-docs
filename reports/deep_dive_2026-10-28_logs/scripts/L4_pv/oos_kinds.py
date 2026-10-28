"""Recount oos_ledger rows by section x kind, keeping the header across blank/non-table lines within a section
(ledger_summary.py resets the header on any non-table line). Uses scripts/ledger_summary.kind_of. Reads only the kind column."""
import sys, collections
sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, r"C:/Users/kudou/競馬AI/scripts")
from ledger_summary import kind_of, ledger_counts  # read-only import (main() not called)
text = open(r"C:/Users/kudou/競馬AI/reports/oos_ledger.md", encoding="utf-8").read()
orig = ledger_counts(text)
out = collections.defaultdict(collections.Counter)
section, header = None, None
for line in text.splitlines():
    if line.startswith("#"):
        section, header = line.lstrip("#").strip(), None
        continue
    if not line.startswith("|"):
        continue  # keep header within the section
    c = [x.strip() for x in line.strip().strip("|").split("|")]
    if c and c[0] == "period" and "kind" in c:
        header = c
        continue
    if header is None or set(c[0]) <= {"-", ":"}:
        continue
    k = c[header.index("kind")] if len(c) > header.index("kind") else ""
    out[section][kind_of(k)] += 1
tot_o, tot_n = collections.Counter(), collections.Counter()
for s in out:
    o = orig.get(s, collections.Counter())
    tot_o.update(o); tot_n.update(out[s])
    print(s[:30], "| ledger_summary:", sum(o.values()), dict(o), "| recount:", sum(out[s].values()), dict(out[s]))
print("TOTAL ledger_summary", sum(tot_o.values()), dict(tot_o))
print("TOTAL recount", sum(tot_n.values()), dict(tot_n))
