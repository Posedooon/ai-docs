"""docs/main の viz/site のページで、オッズの値らしき物が出ているかを、数字を # に伏せた前後の文字で見る。"""
import subprocess, re, sys, os
sys.stdout = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "odds_ctx_out.txt"), "w", encoding="utf-8")
REPO = r"C:\Users\kudou\競馬AI"
def show(path):
    r = subprocess.run(["git", "-C", REPO, "show", f"docs/main:{path}"], capture_output=True)
    return r.stdout.decode("utf-8", errors="replace")
tag = re.compile(r"<[^>]+>")
kata = re.compile(r"[ァ-ヴ][ァ-ヴー]{2,8}")
for f in ["soon", "jra_today", "index", "nar_today"]:
    t = tag.sub(" ", show(f"viz/site/{f}.html"))
    t = re.sub(r"\s+", " ", t)
    seen = set()
    n = 0
    for kw in ["オッズ", "倍", "人気"]:
        for m in re.finditer(kw, t):
            s = t[max(0, m.start() - 25): m.end() + 15]
            s = re.sub(r"\d", "#", s)
            s = kata.sub("[馬名?]", s)
            if s in seen:
                continue
            seen.add(s)
            n += 1
            if n <= 8:
                print(f, kw, "|", s)
    print(f, "distinct contexts", len(seen))
