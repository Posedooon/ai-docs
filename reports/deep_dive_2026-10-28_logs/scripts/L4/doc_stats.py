"""Size stats of ledgers (no result/note content printed)."""
import re, sys, collections
sys.stdout.reconfigure(encoding="utf-8")
base = r"C:/Users/kudou/競馬AI/reports/"
# registry
reg = open(base + "hypothesis_registry.md", encoding="utf-8").read()
lines = reg.splitlines()
hrows = [l for l in lines if l.startswith("| H")]
ids = collections.Counter(l.split("|")[1].strip() for l in hrows)
print("registry bytes", len(reg.encode("utf-8")), "lines", len(lines), "H-rows", len(hrows), "unique IDs", len(ids))
print("registry rows per ID: max", ids.most_common(5))
lens = sorted(len(l.encode("utf-8")) for l in hrows)
print("registry H-row bytes median", lens[len(lens)//2], "p90", lens[int(len(lens)*0.9)], "max", lens[-1], "sum", sum(lens))
# oos ledger: only count rows + byte length, no content
oos = open(base + "oos_ledger.md", encoding="utf-8").read()
ol = oos.splitlines()
trows = [l for l in ol if l.startswith("|") and not re.match(r"^\|\s*-", l)]
print("oos bytes", len(oos.encode("utf-8")), "lines", len(ol), "table lines", len(trows))
lens = sorted(len(l.encode("utf-8")) for l in trows)
print("oos table-line bytes median", lens[len(lens)//2], "p90", lens[int(len(lens)*0.9)], "max", lens[-1], "sum", sum(lens))
# tokens estimate: JP 1.1 tok/char, ASCII 0.28 tok/char (token_usage_review 0章)
def tok(s):
    a = sum(1 for ch in s if ord(ch) < 128)
    return round(a * 0.28 + (len(s) - a) * 1.1)
for f in ["hypothesis_registry.md", "oos_ledger.md", "research_policy.md", "hypothesis_status.md", "README.md", "ideas_backlog.md", "audit_2026-10-27.md", "ledger_summary.md", "roi_issues_2026-10-28.md"]:
    s = open(base + f, encoding="utf-8").read()
    print("tokens_est", f, tok(s))
s = open(r"C:/Users/kudou/競馬AI/STATUS.md", encoding="utf-8").read()
print("tokens_est STATUS.md", tok(s), "bytes", len(s.encode("utf-8")))
