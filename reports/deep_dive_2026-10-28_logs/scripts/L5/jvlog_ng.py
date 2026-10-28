"""0B41 の取得ログの NG・temp の行の時刻と戻り値(読むだけ)。"""
import re, glob, os, collections, json, sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
ROOT = r"C:/Users/kudou/競馬AI/logs/jvodds"


def lines_of(f):
    raw = open(f, "rb").read()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16").splitlines()
    return raw.decode("utf-8", errors="replace").lstrip("\ufeff").splitlines()


by_min = collections.Counter(); rcs = collections.Counter(); sample = None
for f in sorted(glob.glob(os.path.join(ROOT, "backfill_*.log"))):
    for line in lines_of(f):
        m = re.match(r"^(\d{12}) (NG|temp) (\{.*)$", line.strip())
        if not m:
            continue
        try:
            d = json.loads(m.group(3))
        except ValueError:
            d = {}
            js = m.group(3)
            st = re.search(r'"started_at": "([^"]+)"', js) or re.search(r'"start[^"]*": "([^"]+)"', js)
            rc = re.search(r'"open_rc": (-?\d+)', js)
            d = {"started": st.group(1) if st else None, "open_rc": int(rc.group(1)) if rc else None}
        if sample is None:
            sample = (os.path.basename(f), list(d.keys())[:20])
        start = d.get("started_at") or d.get("start") or d.get("started")
        rc = d.get("open_rc"); rr = d.get("read_rc"); ex = d.get("exception")
        rcs[(m.group(2), rc, rr, (ex or "")[:40])] += 1
        if start:
            by_min[(os.path.basename(f), m.group(2), str(start)[:15])] += 1
print("sample keys:", sample)
print("rc counts:", rcs.most_common(10))
print("by 10-min bucket:")
for k, v in sorted(by_min.items()):
    print(k, v)
