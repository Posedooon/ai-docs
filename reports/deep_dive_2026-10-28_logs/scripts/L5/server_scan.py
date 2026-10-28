"""閲覧サーバーのアクセスログ(読むだけ)で、インターネットの走査(scanner)らしい要求と robots.txt を数える。値(URL・トークン)は出さない。"""
import re, glob, os, collections, sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
D = r"C:/Users/kudou/競馬AI/logs/live_launcher"
req = re.compile(r'\[([^\]]+)\] "(\w+) ([^ ]+) HTTP/[0-9.]+" (\d{3})')
scan = re.compile(r"php|\.env|\.git|wp-|admin|cgi|\.aws|actuator|_profiler|_environment|server-(status|info)|\.DS_Store|\.svn|backup|\.sql|\.zip|\.well-known/security|login|shell|vendor|telescope|debug", re.I)
for f in sorted(glob.glob(os.path.join(D, "server_*.log"))):
    rows = []
    for line in open(f, encoding="utf-8", errors="replace"):
        m = req.search(line)
        if m:
            rows.append(m.groups())
    sc = [r for r in rows if scan.search(r[2])]
    robots = [r for r in rows if r[2] == "/robots.txt"]
    posts = collections.Counter((r[2].split("?")[0], r[3]) for r in rows if r[1] == "POST")
    other_methods = collections.Counter(r[1] for r in rows if r[1] not in ("GET", "POST"))
    days_scan = collections.Counter(r[0][:11] for r in sc)
    print(os.path.basename(f), "req", len(rows), "first", rows[0][0] if rows else None, "last", rows[-1][0] if rows else None)
    print("  scanner-like", len(sc), "distinct paths", len({r[2] for r in sc}), "by day", dict(days_scan))
    print("  robots.txt", len(robots), "POST", dict(posts), "other methods", dict(other_methods))
