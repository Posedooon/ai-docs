import subprocess, re, json, collections, sys, os
sys.stdout = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "peek_out2.txt"), "w", encoding="utf-8")
REPO = r"C:\Users\kudou\競馬AI"
def show(path, ref="docs/main"):
    r = subprocess.run(["git", "-C", REPO, "show", f"{ref}:{path}"], capture_output=True)
    return r.stdout.decode("utf-8", errors="replace")

t = show("reports/audit_2026-10-27_logs/jvdata_sheets.txt")
lines = t.splitlines()
print("jvdata_sheets lines", len(lines))
# 構造だけ: 行頭の 40 文字までを 5 行
for l in lines[:5]:
    print("  |", l[:60])
print("  sheet-like headers:", sum(1 for l in lines if l.startswith(("##", "==", "[", "Sheet", "sheet"))))

t = show("reports/phase104_odds_digest.jsonl")
ls = t.splitlines()
print("odds_digest lines", len(ls))
try:
    o = json.loads(ls[0]); print("  keys", list(o.keys()))
    print("  value types", {k: type(v).__name__ for k, v in o.items()})
except Exception as ex:
    print("  parse err", ex)

for p in ["reports/phase138_logs/counts.json", "reports/phase13_logs/regression_after.json", "reports/phase28_logs/calcheck5.json"]:
    t = show(p)
    c = collections.Counter(re.findall(r"[ァ-ヴ][ァ-ヴー]{2,8}", t))
    try:
        o = json.loads(t)
        ks = list(o.keys())[:12] if isinstance(o, dict) else type(o).__name__
    except Exception as ex:
        ks = str(ex)
    print(p, "top-level keys", ks, "distinct kata", len(c), "most common kata", c.most_common(4))

# git log of jvdata_sheets
r = subprocess.run(["git", "-C", REPO, "-c", "core.quotepath=false", "log", "--format=%h %ci %s", "docs/main", "--", "reports/audit_2026-10-27_logs/jvdata_sheets.txt"], capture_output=True)
print(r.stdout.decode("utf-8"))
