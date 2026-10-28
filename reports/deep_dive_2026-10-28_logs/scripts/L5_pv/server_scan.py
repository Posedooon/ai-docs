import re
from collections import Counter
from pathlib import Path

d = Path(r"C:/Users/kudou/競馬AI/logs/live_launcher")
pat = re.compile(r'^(\S+) - - \[(\d\d)/(\w+)/(\d{4}) (\d\d):(\d\d):(\d\d)\] "(\S+) (\S+)[^"]*" (\d{3})')
tot = 0
st = Counter(); ips = Counter(); meth = Counter()
scan = Counter(); scan_day = Counter(); robots_day = Counter(); post501 = 0
scan_paths = Counter()
known_site = re.compile(r'^/(?:$|index\.html|[\w\-]+\.html(?:\?.*)?$|css/|js/|assets/|img/|favicon|race/|races/|nar/|jra/|api/bets|days/|site\.webmanifest|manifest|sw\.js|icon)')
scan_re = re.compile(r'(\.git|\.env|php|wp-|admin|\.aws|config\.|\.sql|\.bak|cgi-bin|\.well-known/security|actuator|server-status|\.DS_Store|xmlrpc|vendor/|/boaform|HNAP|\.asp|\.jsp|login|shell|setup|\.yml|\.json$|owa|ecp|remote)', re.I)
other404 = Counter()
for f in sorted(d.glob("server_*.log")):
    for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
        m = pat.match(line)
        if not m:
            continue
        ip, dd, mon, yy, hh, mi, ss, method, path, code = m.groups()
        tot += 1
        st[code] += 1; ips[ip] += 1; meth[method] += 1
        day = f"{mon}-{dd}"
        if path.startswith("/robots.txt"):
            robots_day[day] += 1
        if method == "POST" and path == "/" and code == "501":
            post501 += 1
        if scan_re.search(path) and not path.startswith("/api/bets"):
            scan[code] += 1; scan_day[day] += 1; scan_paths[path[:40]] += 1
        elif code == "404" and not path.startswith("/robots.txt") and not path.startswith("/favicon"):
            other404[path[:50]] += 1
print("total", tot, "status", st.most_common(), "ips", ips.most_common(5), "methods", meth.most_common())
print("scan-like", sum(scan.values()), scan.most_common(), sorted(scan_day.items()))
print("scan paths top", scan_paths.most_common(25))
print("robots by day", sorted(robots_day.items()), sum(robots_day.values()))
print("POST / 501", post501)
print("other 404 top", other404.most_common(30), sum(other404.values()))
