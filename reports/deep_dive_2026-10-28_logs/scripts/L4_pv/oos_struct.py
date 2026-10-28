"""Structure of oos_ledger sections 2.1 and 2.4: for each line show line no, type (H=header row, T=table row, X=other),
and only the first 30 chars of col 1 (period). result/note columns are not printed."""
import sys
sys.stdout.reconfigure(encoding="utf-8")
L = open(r"C:/Users/kudou/競馬AI/reports/oos_ledger.md", encoding="utf-8").read().splitlines()
for lo, hi in ((21, 41), (96, 166)):
    print(f"== lines {lo}-{hi}")
    for i in range(lo, hi + 1):
        l = L[i - 1]
        if l.startswith("|"):
            c = [x.strip() for x in l.strip().strip("|").split("|")]
            t = "H" if c[0] == "period" else ("S" if set(c[0]) <= {"-", ":"} else "T")
            print(i, t, len(c), c[0][:30])
        else:
            print(i, "X", (l[:25] if l.strip() else "<blank>"))
