"""子のログ(読むだけ)で、名前解決の失敗(getaddrinfo / NameResolutionError)を「===== 時刻」の見出しごとに数える。"""
import re, glob, os, collections, sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
D = r"C:/Users/kudou/競馬AI/logs"
files = glob.glob(os.path.join(D, "live_launcher", "*.log")) + glob.glob(os.path.join(D, "*.log"))
hdr = re.compile(r"^===== (\d{4}-\d{2}-\d{2}T\d{2}:\d{2})")
ts = re.compile(r"^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})")
pat = re.compile(r"getaddrinfo failed|NameResolutionError|名前解決")
hits = collections.Counter()   # (file, run header) -> count
runs_with = collections.defaultdict(set)
for f in files:
    name = os.path.basename(f)
    if name.startswith("2026-10-") or name.startswith("state_") or name.startswith("build_site"):
        continue
    cur = None
    try:
        fh = open(f, encoding="utf-8", errors="replace")
    except OSError:
        continue
    for line in fh:
        m = hdr.match(line)
        if m:
            cur = m.group(1); continue
        m2 = ts.match(line)
        if m2 and not cur:
            pass
        if pat.search(line):
            key = cur or (m2.group(1) + "T" + m2.group(2) if m2 else "?")
            hits[(name, key[:13])] += 1
            runs_with[name].add(key)
by_hour = collections.Counter()
for (name, k), v in hits.items():
    by_hour[k] += 1
print("runs(=子の起動) with DNS errors, by file:")
for n, s in sorted(runs_with.items()):
    print(n, len(s), sorted(s)[:3], "...", sorted(s)[-3:])
print("by hour (file-runs):")
for k, v in sorted(by_hour.items()):
    print(k, v)
