"""2020 年 0B41 の各レースの最後の中間オッズで:
(A) 床のないレース: 最低オッズから w を解き、最高オッズの予測の相対誤差を見る。
(B) 最低オッズ ≤1.1 の馬 F が 1 頭だけのレース: w_F は最低オッズからは決まらない(同次)ので、
    他の馬の最高オッズに合う w_F を格子で探し、F の表示(最低・最高)を規則で予測して当てる。
    規則: 生の値 raw = R(W_F + D/P)/W_F。10 円未満切り捨てで 100 円以下 → 100 円、
    そのとき附則5条3項: 1.1*W_F + Σ_{他の勝馬} R(W_j + D/P) > S なら上乗せなし(1.0)、でなければ 1.1。
"""
import sys, glob, os, math, collections, statistics as st
sys.path.insert(0, r"C:\Users\kudou\競馬AI")
from scripts.jvodds.o1 import parse_o1, ParseError

ROOT = r"C:\Users\kudou\競馬AI\data\raw\jravan\odds_ts"
OUT = sys.argv[1]
R = 0.8


def trunc01(x):
    return math.floor(x * 10 + 1e-9) / 10


def solve_others(xs, P, wF=None, F=None, iters=300):
    n = len(xs)
    w = [1.0 / n] * n
    if F is not None:
        w[F] = wF
    k = P - 1
    for _ in range(iters):
        new = list(w)
        for i in range(n):
            if i == F:
                continue
            others = sorted((w[j] for j in range(n) if j != i), reverse=True)
            new[i] = max(1e-7, (1 - sum(others[:k])) / (P * xs[i] + 1))
        w2 = [0.5 * a + 0.5 * b for a, b in zip(w, new)]
        d = max(abs(a - b) for a, b in zip(w, w2))
        w = w2
        if d < 1e-12:
            break
    return w


def raw_odds(w, i, P, mode):
    others = sorted((w[j] for j in range(len(w)) if j != i), reverse=(mode == "min"))
    s = sum(others[:P - 1])
    D = 1 - w[i] - s
    return R * (w[i] + D / P) / w[i], s, D


def shown_rule(w, i, P, mode, plus10_check=True):
    raw, s, D = raw_odds(w, i, P, mode)
    t = trunc01(raw)
    if t > 1.0:
        return t
    if not plus10_check:
        return 1.1
    # 他の勝馬 P-1 頭は床に当たらない前提(このレースでは他は最低 1.2 以上)
    total = 1.1 * w[i] + R * (s + (P - 1) * D / P)
    return 1.0 if total > 1.0 + 1e-12 else 1.1


relerr = []
floor_rows = []
files = sorted(glob.glob(os.path.join(ROOT, "2020*", "*.txt")))
for fp in files:
    last = None
    for line in open(fp, encoding="ascii", errors="replace"):
        body = line.split("\t", 1)[-1]
        if body.startswith("O1") and body[2] == "1":
            last = body
    if last is None:
        continue
    r = parse_o1(last)
    if r.place_pay_key not in ("2", "3"):
        continue
    P = int(r.place_pay_key)
    pl = [(num, lo, hi) for num, lo, hi, pop in r.place]
    if any(lo.flag != "ok" or hi.flag != "ok" for _, lo, hi in pl) or len(pl) < P + 2:
        continue
    los = [lo.value for _, lo, _ in pl]
    his = [hi.value for _, _, hi in pl]
    n = len(pl)
    fl = [i for i, v in enumerate(los) if v <= 1.1]
    if not fl and min(los) >= 1.2:
        xs = [(v + 0.05) / R - 1 for v in los]
        w = solve_others(xs, P)
        for i in range(n):
            pred = raw_odds(w, i, P, "max")[0]
            relerr.append((pred - (his[i] + 0.05)) / (his[i] + 0.05))
    elif len(fl) == 1:
        F = fl[0]
        if min(v for i, v in enumerate(los) if i != F) < 1.2:
            continue
        c = [None if i == F else 1.0 / (P * ((v + 0.05) / R - 1) + 1) for i, v in enumerate(los)]
        order = sorted((i for i in range(n) if i != F), key=lambda i: -c[i])  # 重い順(最低オッズの低い順)
        m1, m2 = order[0], order[1]
        best = None
        for step in range(1, 1000):
            wF = step / 1000
            B = 1 - wF
            w = [0.0] * n
            w[F] = wF
            if P == 2:
                for i in order:
                    w[i] = B * c[i]
            else:
                w[m1] = B * c[m1] * (1 - c[m2]) / (1 - c[m1] * c[m2])
                for i in order[1:]:
                    w[i] = (B - w[m1]) * c[i]
            if any(w[i] > wF for i in order):
                continue
            err = 0.0
            asc = sorted(range(n), key=lambda j: w[j])
            k = P - 1
            for i in range(n):
                if i == F:
                    continue
                small = [j for j in asc[:k + 1] if j != i][:k]
                s = sum(w[j] for j in small)
                pred = R * (w[i] + (1 - w[i] - s) / P) / w[i]
                err += (math.log(max(pred, 1e-6)) - math.log(his[i] + 0.05)) ** 2
            if best is None or err < best[0]:
                best = (err, wF, w)
        if best is None:
            continue
        err, wF, w = best
        sumw = sum(w)
        floor_rows.append({
            "file": os.path.basename(fp), "P": P, "n": n, "wF": wF, "sumw": sumw, "fit_rmse": math.sqrt(err / (n - 1)),
            "lo": los[F], "hi": his[F],
            "pred_lo": shown_rule(w, F, P, "min"), "pred_hi": shown_rule(w, F, P, "max"),
            "pred_lo_noCheck": shown_rule(w, F, P, "min", plus10_check=False), "pred_hi_noCheck": shown_rule(w, F, P, "max", plus10_check=False),
            "raw_lo": raw_odds(w, F, P, "min")[0], "raw_hi": raw_odds(w, F, P, "max")[0],
        })

with open(OUT, "w", encoding="utf-8") as o:
    a = sorted(abs(e) for e in relerr)
    o.write(f"[A] max-odds rel.err (top-2/bottom-2 rule, R=0.8): horses={len(a)} median|e|={a[len(a)//2]:.4f} p90={a[len(a)*9//10]:.4f} p99={a[len(a)*99//100]:.4f} within1%={sum(1 for e in a if e<=0.01)/len(a):.3f} within2%={sum(1 for e in a if e<=0.02)/len(a):.3f} signed_median={st.median(relerr):+.4f}\n")
    rows = floor_rows
    o.write(f"[B] floor favourites: races={len(rows)}  fit_rmse median={st.median(r['fit_rmse'] for r in rows):.4f}  sum_w median={st.median(r['sumw'] for r in rows):.4f}\n")
    good = [r for r in rows if r["fit_rmse"] < 0.02]
    o.write(f"    well-fit (rmse<0.02): {len(good)}\n")
    for label, key_lo, key_hi in (("rule with 附則5条3項 check", "pred_lo", "pred_hi"), ("rule, always +10", "pred_lo_noCheck", "pred_hi_noCheck")):
        hit_lo = sum(1 for r in good if abs(r[key_lo] - r["lo"]) < 1e-9)
        hit_hi = sum(1 for r in good if abs(r[key_hi] - r["hi"]) < 1e-9)
        o.write(f"    {label}: lo exact {hit_lo}/{len(good)}  hi exact {hit_hi}/{len(good)}\n")
    c = collections.Counter((r["lo"], r["hi"], r["pred_lo"], r["pred_hi"]) for r in good)
    o.write("    (obs_lo, obs_hi, pred_lo, pred_hi) counts: " + str(c.most_common(12)) + "\n")
    o.write("    examples obs lo=1.0: " + str([(r["file"][:12], round(r["wF"], 3), round(r["raw_lo"], 3), round(r["raw_hi"], 3), r["lo"], r["hi"], r["pred_lo"], r["pred_hi"]) for r in good if r["lo"] == 1.0][:12]) + "\n")
    for lo_, hi_ in ((0.0, 0.9), (0.9, 1.0), (1.0, 1.1), (1.1, 9.0)):
        sub = sorted(r["sumw"] for r in good if lo_ <= r["raw_lo"] < hi_)
        if sub:
            o.write(f"    raw_lo in [{lo_},{hi_}): n={len(sub)} sum_w p10={sub[len(sub)//10]:.4f} med={sub[len(sub)//2]:.4f} p90={sub[len(sub)*9//10]:.4f}\n")
    allw = sorted(r["wF"] for r in good)
    o.write(f"    wF dist: p10={allw[len(allw)//10]:.3f} med={allw[len(allw)//2]:.3f} p90={allw[len(allw)*9//10]:.3f} max={allw[-1]:.3f}; wF>=0.85: {sum(1 for v in allw if v >= 0.85)}\n")
    allr = sorted(rows, key=lambda r: -r["wF"])
    o.write("    top wF (all floor rows, incl. poor fit): " + str([(r["file"][:12], r["n"], round(r["wF"], 3), round(r["fit_rmse"], 3), r["lo"], r["hi"]) for r in allr[:8]]) + "\n")
    miss = [r for r in good if r["pred_lo"] != r["lo"] or r["pred_hi"] != r["hi"]]
    o.write("    misses: " + str([(r["file"][:12], round(r["wF"], 3), round(r["raw_lo"], 3), round(r["raw_hi"], 3), r["lo"], r["hi"], r["pred_lo"], r["pred_hi"]) for r in miss][:15]) + "\n")
