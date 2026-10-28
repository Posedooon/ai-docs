import json, re, sys
from datetime import datetime
from collections import Counter
from pathlib import Path

logs = Path(r"C:/Users/kudou/競馬AI/logs/jvodds")
for name in ["backfill_20261027b.log", "backfill_20261027f_3s.log"]:
    lines = (logs / name).read_text(encoding="utf-8", errors="replace").splitlines()
    print("==", name, len(lines))
    seq = []  # (idx, kind, started, dur, rc)
    for i, l in enumerate(lines):
        m = re.match(r"^(\d{12}) NG (\{.*\})$", l)
        if m:
            d = json.loads(m.group(2))
            s = datetime.fromisoformat(d["started"]); e = datetime.fromisoformat(d["ended"])
            seq.append((i, "NG", s, (e - s).total_seconds(), d["open_rc"], m.group(1)))
        elif re.match(r"^\d{12} ok ", l):
            seq.append((i, "ok", None, None, None, l[:12]))
    # windows: assign ok lines the time of nearest preceding NG (approx)
    def win(t):
        return t.strftime("%m-%d %H:%M")[:-1] + "0"
    durs = Counter()
    for (i, k, s, d, rc, rid) in seq:
        if k == "NG":
            b = "<5s" if d < 5 else "5-15" if d < 15 else "15-25" if d < 25 else ">=25"
            durs[(rc, b)] += 1
    print("NG duration buckets", sorted(durs.items(), key=str))
    # ok lines between first and last NG in 12:50-14:00 window
    ng_win = [x for x in seq if x[1] == "NG" and x[2].strftime("%m-%d %H:%M") >= "10-27 12:50" and x[2].strftime("%m-%d %H:%M") < "10-27 14:00"]
    if ng_win:
        a, b = ng_win[0][0], ng_win[-1][0]
        oks = [x for x in seq if x[1] == "ok" and a < x[0] < b]
        print("12:50-13:59 NG", len(ng_win), Counter(x[4] for x in ng_win), "ok lines between first and last NG:", len(oks),
              "distinct NG races", len(set(x[5] for x in ng_win)))
        # longest run of NG without ok
        run = mx = 0
        for x in seq[seq.index(ng_win[0]):seq.index(ng_win[-1]) + 1]:
            run = run + 1 if x[1] == "NG" else 0
            mx = max(mx, run)
        print("max consecutive NG", mx)
    # per 10min: NG count and ok count (ok assigned to time of previous NG/known)
    last = None
    per = Counter()
    for x in seq:
        if x[1] == "NG":
            last = x[2]
            per[(win(x[2]), "NG")] += 1
        elif last is not None:
            per[(win(last), "ok_after")] += 1
    for k in sorted(set(w for w, _ in per)):
        if k.startswith("10-27 1") or k.startswith("10-27 2"):
            print(k, "NG", per[(k, "NG")], "ok_after_last_NG", per[(k, "ok_after")])
