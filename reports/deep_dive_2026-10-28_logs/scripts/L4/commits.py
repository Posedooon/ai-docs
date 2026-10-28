import subprocess, re, collections, sys
sys.stdout.reconfigure(encoding="utf-8")
out = subprocess.run(["git", "-C", r"C:\Users\kudou\競馬AI", "log", "--format=%ad|%s", "--date=short"],
                     capture_output=True).stdout.decode("utf-8", "replace")
msgs = [l.split("|", 1) for l in out.splitlines() if "|" in l]
cats = [
    ("review", r"reviewer|レビュー|指摘|点検"),
    ("ledger_registration_guard", r"台帳|oos_ledger|ledger|registry|事前登録|prereg|登録|守り|guard|fingerprint|ハッシュ|凍結|freeze"),
    ("forward_judge", r"Forward|forward|判定|confirm|look|counts"),
    ("explore", r"探索|explore|P-有望|P-待機|P-低|P-不安定|P-終了|H\d{3}"),
    ("display_site", r"サイト|site|表示|画面|build_site|soon|UI|スマホ|ページ"),
    ("ops_fetch", r"取得|fetch|jvodds|0B41|JV|live_launcher|運用|T3|odds_capture|調教"),
    ("docs_status", r"STATUS|README|メモリ|memory|文書|history|設計書|ai-docs|同期"),
]
def cat(s):
    for k, pat in cats:
        if re.search(pat, s):
            return k
    return "other"
for lo, hi, label in (("2026-10-02", "2026-10-14", "10/02-10/14"), ("2026-10-15", "2026-10-28", "10/15-10/28"), ("2026-10-02", "2026-10-28", "all")):
    sub = [s for d, s in msgs if lo <= d <= hi]
    c = collections.Counter(cat(s) for s in sub)
    print(label, len(sub), dict(c.most_common()))
# phases mentioned per commit
ph = collections.Counter()
for d, s in msgs:
    for m in re.findall(r"phase(\d+)", s):
        ph[int(m)] += 1
print("commits mentioning phase>=62:", sum(v for k, v in ph.items() if k >= 62), "phases:", len([k for k in ph if k >= 62]))
top = sorted(((v, k) for k, v in ph.items()), reverse=True)[:12]
print("top phases by commits:", top)
