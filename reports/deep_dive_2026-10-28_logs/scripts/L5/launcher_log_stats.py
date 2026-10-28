"""live_launcher の日ごとのログ(読むだけ)から、子の実行回数・失敗・長い実行・直列の待ちで飛んだ刻みを数える。"""
import re, glob, os, collections, json, sys, io
from datetime import datetime, timedelta
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
D = r"C:/Users/kudou/競馬AI/logs/live_launcher"
start_re = re.compile(r"^(\S+) 開始 (\w+)\(([^)]*)\)")
end_re = re.compile(r"^(\S+) 終了 (\w+)\(([^)]*)\): 終了コード (-?\d+) → (\w+)")
out = {}
tot = collections.Counter()
long_runs = []
for f in sorted(glob.glob(os.path.join(D, "2026-10-*.log"))):
    day = os.path.basename(f)[:10]
    runs = collections.Counter(); nonzero = collections.Counter(); acts = collections.Counter()
    starts = {}
    durations = []
    jra_pre_keys = set(); nar_pre_keys = set()
    restarts = 0; allstop = 0
    for line in open(f, encoding="utf-8"):
        line = line.rstrip("\n")
        if "開始(pid" in line:
            restarts += 1
        if "全体を止める" in line:
            allstop += 1
        m = start_re.match(line)
        if m:
            t, name, key = m.groups()
            starts[(name, key)] = datetime.fromisoformat(t)
            runs[name] += 1
            if name == "jra_pre":
                jra_pre_keys.add(key)
            if name == "nar_pre":
                nar_pre_keys.add(key)
            continue
        m = end_re.match(line)
        if m:
            t, name, key, rc, act = m.groups()
            acts[act] += 1
            if rc != "0":
                nonzero[(name, rc, act)] += 1
            s = starts.get((name, key))
            if s:
                dur = (datetime.fromisoformat(t) - s).total_seconds() / 60
                durations.append((name, key, round(dur, 1)))
                if dur > 10:
                    long_runs.append((day, name, key, round(dur, 1), rc))
    blocked = sum(d for _, _, d in durations if d > 10)
    out[day] = dict(runs=dict(runs), acts=dict(acts), nonzero={f"{a}:{b}:{c}": v for (a, b, c), v in nonzero.items()},
                    blocked_min_over10=round(blocked, 1), restarts=restarts, all_stop=allstop,
                    jra_pre_slots_run=len(jra_pre_keys), nar_pre_slots_run=len(nar_pre_keys))
    tot.update({"runs": sum(runs.values()), "nonzero": sum(nonzero.values()), "restarts": restarts, "all_stop": allstop})
print(json.dumps(out, ensure_ascii=False, indent=1))
print("TOTAL", dict(tot))
print("LONG RUNS (>10 min):")
for r in long_runs:
    print(r)
