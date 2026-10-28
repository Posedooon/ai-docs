"""子のログ(読むだけ)で「RaceData01 の形式を一部解析できませんでした」を日ごと・ログごとに数える(見出し ===== の日付で)。"""
import re, glob, os, collections, sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
D = r"C:/Users/kudou/競馬AI/logs"
hdr = re.compile(r"^===== (\d{4}-\d{2}-\d{2})T")
ts = re.compile(r"^(\d{4}-\d{2}-\d{2})[ T]")
pat = re.compile(r"RaceData01 の形式を一部解析できませんでした\(race_id=(\d+)\)")
by = collections.defaultdict(lambda: collections.defaultdict(set))
runs = collections.defaultdict(lambda: collections.Counter())
for f in glob.glob(os.path.join(D, "**", "*.log"), recursive=True):
    name = os.path.basename(f)
    if name.startswith("build_site"):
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
        d = cur or (m2.group(1) if m2 else "?")
        m3 = pat.search(line)
        if m3:
            by[name][d].add(m3.group(1)); runs[name][d] += 1
for name in sorted(by):
    print(name)
    for d in sorted(by[name]):
        tracks = collections.Counter(r[4:6] for r in by[name][d])
        print("  ", d, "races", len(by[name][d]), "lines", runs[name][d], "tracks", dict(tracks))
