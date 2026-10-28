"""点検: 2020 の 2 レースで T*・as_of・f・r を独立に再計算し、count_2020.process と比べる。結果の列は読まない。"""
import glob, os, sys
from datetime import datetime, timedelta
sys.stdout.reconfigure(encoding="utf-8")
PREP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PREP); sys.path.insert(0, r"C:\Users\kudou\競馬AI")
from scripts.jvodds.o1 import parse_o1, ParseError
import count_2020 as cc

ROOT = r"C:\Users\kudou\競馬AI\data\raw\jravan\odds_ts"
RIDS = sys.argv[1:]

def f_from_hi(rec):
    """最高オッズ(相手 = 票の少ない 2 頭)だけから割合を固定点で解く。床・上限の馬は残りで埋める。"""
    hs = {n: hi.value for n, lo, hi, _ in rec.place if hi.flag == "ok"}
    lows = {n: lo.value for n, lo, hi, _ in rec.place if lo.flag == "ok"}
    live = [n for n, lo, hi, _ in rec.place if hi.flag in ("ok", "cap", "no_vote")]
    P = int(rec.place_pay_key) if rec.place_pay_key in ("2", "3") else (3 if len(live) >= 8 else 2)
    use = {n: o for n, o in hs.items() if o > 1.15}
    w = {n: 1.0 / len(live) for n in live}
    for _ in range(200):
        small = sorted(w.values())[:P - 1]
        ssum = sum(small)
        for n, o in use.items():
            # o+0.05 = 0.8*(w + (1-w-ss)/P)/w  →  w = 0.8(1-ss)/P / (o+0.05 - 0.8 + 0.8/P)
            w[n] = 0.8 * (1 - ssum) / P / (o + 0.05 - 0.8 + 0.8 / P)
        rest = [n for n in live if n not in use]
        left = 1 - sum(w[n] for n in use)
        for n in rest:
            w[n] = left / len(rest) if rest else 0
    fav = max(w, key=w.get)
    return fav, w[fav], P, len(rest)

for rid in RIDS:
    path = glob.glob(os.path.join(ROOT, "2020*", rid + "_*.txt"))[0]
    mids = {}
    for line in open(path, encoding="cp932", errors="replace").read().splitlines():
        try:
            r = parse_o1(line.split("\t", 1)[1])
        except (ParseError, IndexError):
            continue
        if r.data_kind == "1" and r.announced_at:
            mids[r.announced_at] = r
    ats = sorted(mids); dts = [datetime.fromisoformat(a) for a in ats]
    T = dts[-1] + timedelta(minutes=1)
    def asof(k):
        cut = T - timedelta(minutes=k)
        c = [a for a, d in zip(ats, dts) if d <= cut]
        return c[-1] if c else None
    a10, a30 = asof(10), asof(30)
    r10, r30 = mids[a10], mids[a30]
    fav, f, P, nrest = f_from_hi(r10)
    def p(rec):
        od = {n: o.value for n, o, _ in rec.win if o.flag in ("ok", "cap") and o.value}
        s = sum(1 / o for o in od.values()); return {n: (o, 1 / o / s) for n, o in od.items()}
    p10, p30 = p(r10), p(r30)
    rs = {n: round(p10[n][1] / p30[n][1], 3) for n in p10 if 10 <= p10[n][0] <= 50 and n in p30}
    print(f"[独立] {rid} T*={T.isoformat()} as_of10={a10} as_of30={a30} P={P} key={r10.place_pay_key} n_runners={r10.n_runners} "
          f"fav={fav} f≈{f:.4f}(床の馬 {nrest} 頭を等分) r={rs}")
    o = cc.process(path)
    t = o["tp"]
    rc = {n: round(v[1] / t["T30"]["win"][n][1], 3) for n, v in t["T10"]["win"].items() if 10 <= v[0] <= 50 and n in t["T30"]["win"]}
    print(f"[count] tstar={o['tstar']} at10={t['T10']['at']} lag10={t['T10']['lag']} at30={t['T30']['at']} lag30={t['T30']['lag']} "
          f"fav={t['T10']['inv']['fav']} f={t['T10']['inv']['f']:.4f} late={o['late']} r={rc}")
    print("   place 表示(T-10):", [(n, lo.value, hi.value, lo.flag) for n, lo, hi, _ in r10.place if lo.flag != "blank"])
