"""refs/remotes/docs/main の reflog の各点で、送った木のファイル数・許可外の数・viz/site の有無を数える(読むだけ)。"""
import subprocess, sys, os
sys.stdout = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "reflog_scope_out.txt"), "w", encoding="utf-8")
REPO = r"C:\Users\kudou\競馬AI"
def git(*a):
    return subprocess.run(["git", "-C", REPO, "-c", "core.quotepath=false", *a], capture_output=True).stdout.decode("utf-8", "replace")
def allowed(p):
    return p.endswith(".md") or (p.endswith(".py") and p.split("/")[0] in ("scripts", "src", "tests"))
lines = git("reflog", "show", "--date=iso", "--format=%h|%gd|%gs", "refs/remotes/docs/main").splitlines()
print("reflog entries", len(lines))
prev = None
for l in reversed(lines):
    h, gd, gs = l.split("|", 2)
    files = git("ls-tree", "-r", "--name-only", h).splitlines()
    other = [p for p in files if not allowed(p)]
    site = [p for p in files if p.startswith("viz/site/")]
    key = (len(files) > 0 and len(other) > 0, len(site))
    row = f"{gd} {h} total={len(files)} other={len(other)} viz_site={len(site)} mybets={'viz/site/mybets.html' in files} gs={gs[:30]}"
    if key != prev:
        print(row)
        prev = key
print("last:", row)
