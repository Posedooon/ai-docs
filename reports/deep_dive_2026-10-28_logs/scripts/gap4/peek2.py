import subprocess, re, json, collections, sys, os
sys.stdout = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "peek2_out.txt"), "w", encoding="utf-8")
REPO = r"C:\Users\kudou\競馬AI"
def git(*a):
    r = subprocess.run(["git", "-C", REPO, "-c", "core.quotepath=false", *a], capture_output=True)
    return r.stdout.decode("utf-8", errors="replace")

o = json.loads(git("show", "docs/main:reports/phase104_odds_digest.jsonl").splitlines()[0])
print("odds_digest date/status/spec/at", o["date"], o["status"], o["spec"], o["at"], "n_rows", o["n_rows"], "len rows", len(o["rows"]))
r0 = o["rows"][0]
print("row0 type", type(r0).__name__, "len" , len(r0) if hasattr(r0, "__len__") else "")
if isinstance(r0, dict):
    print("row0 keys", list(r0.keys()))
elif isinstance(r0, list):
    print("row0 elem types", [type(x).__name__ for x in r0])
print(git("log", "--format=%h %ci %s", "docs/main", "--", "reports/phase104_odds_digest.jsonl"))
# README の説明
print(git("grep", "-n", "odds_digest", "docs/main", "--", "reports/*.md")[:1500])

# tests/fixtures の追加の経緯
print(git("log", "--diff-filter=A", "--format=%h %ci %s", "docs/main", "--", "tests/fixtures/nar_shutuba_sample.html", "tests/fixtures/odds_candidates", "tests/fixtures/regression", "tests/fixtures/nar"))
# .claude/settings.json のキーだけ
try:
    s = json.loads(git("show", "docs/main:.claude/settings.json"))
    print(".claude/settings.json keys", list(s.keys()), {k: (list(v.keys()) if isinstance(v, dict) else type(v).__name__) for k, v in s.items()})
except Exception as ex:
    print("settings err", ex)
# viz/predict_* と mock の追加
print(git("log", "--diff-filter=A", "--format=%h %ci %s", "docs/main", "--", "viz/predict_202506050811.html", "viz/mock", "reports/visualization_ui_mock_v1.html"))
print(git("log", "--diff-filter=A", "--format=%h %ci %s", "docs/main", "--", "viz/site/archive.html"))
# jpg
print(git("ls-tree", "-r", "--name-only", "docs/main", "--", "reports").count(".jpg"))
for l in git("ls-tree", "-r", "-l", "docs/main", "--", "reports").splitlines():
    if l.endswith(".jpg"):
        print("  ", l.split("\t")[1], l.split()[3])
