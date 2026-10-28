"""live_launcher の子のログから「通信の不調」の回数を、実行(===== の見出し)ごとに数える。読むだけ。"""
import re
from pathlib import Path

L = Path(r"C:/Users/kudou/競馬AI/logs/live_launcher")
files = ["nar_bias.log", "nar_bias_2026-10-28.log", "nar_pre.log", "nar_pre_2026-10-28.log", "nar_predict.log",
         "nar_predict_2026-10-28.log", "jra_pre.log", "jra_races.log", "jra_morning.log", "jra_bias.log"]
pat = re.compile(r"通信の不調|NameResolution|ConnectionError|getaddrinfo|Max retries")
for fn in files:
    p = L / fn
    if not p.exists():
        continue
    head, hits, out = None, 0, []
    first_line = None
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("====="):
            if head and hits:
                out.append((head, hits, first_line))
            head, hits, first_line = line[6:31], 0, None
            continue
        if pat.search(line):
            hits += 1
            if first_line is None:
                first_line = line[:160]
    if head and hits:
        out.append((head, hits, first_line))
    print(f"### {fn}: 通信の不調を含む実行 {len(out)}")
    for h, n, fl in out:
        if h >= "2026-10-10":
            print(f"  {h} 行数={n} 例={fl}")
