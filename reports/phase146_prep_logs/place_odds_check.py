"""2020 年の 0B41(O1)だけで、複勝の最低・最高オッズの表示の規則を確かめる。結果の列は使わない(O1 に無い)。
1) 最低・最高の値の分布(1.0 / 1.1 / 1.0 未満の有無、刻み)
2) 仮説 H: 最低 = 他の 2 頭が票の最多 2 頭、最高 = 最少 2 頭、R=0.8、P=3(着払キー 3)、100 円あたり 10 円未満切り捨て
   最低オッズから各馬の複勝票の割合 w を解き(未知数 n、式 n)、その w で (a) Σw≈1 か、(b) 最高オッズを当てられるか を見る。
3) 最低オッズが 1.0 / 1.1 の馬 F: 他の馬の最低オッズと Σw=1 で w_F を解き、F の生の最低オッズ(床・上乗せ前)を出す。
"""
import sys, glob, os, math, collections, json
sys.path.insert(0, r"C:\Users\kudou\競馬AI")
from scripts.jvodds.o1 import parse_o1, ParseError

ROOT = r"C:\Users\kudou\競馬AI\data\raw\jravan\odds_ts"
OUT = sys.argv[1]
R = 0.8


def solve_w(xs, P, fixed_sum_idx=None, iters=400):
    """xs[i] = 最低オッズ/R - 1 の推定(None は未知)。w_i = (1 - topk_others) / (P*x_i + 1)。"""
    n = len(xs)
    w = [1.0 / n] * n
    k = P - 1
    for _ in range(iters):
        new = []
        for i in range(n):
            if xs[i] is None:
                new.append(None)
                continue
            others = sorted((w[j] for j in range(n) if j != i), reverse=True)
            t = sum(others[:k])
            new.append((1 - t) / (P * xs[i] + 1))
        if fixed_sum_idx is not None:
            s = sum(v for v in new if v is not None)
            new[fixed_sum_idx] = max(1e-6, 1 - s)
        w2 = [0.5 * a + 0.5 * b for a, b in zip(w, new)]
        delta = max(abs(a - b) for a, b in zip(w, w2))
        w = w2
        if delta < 1e-12:
            break
    return w


def odds_from(w, i, P, mode):
    n = len(w)
    k = P - 1
    others = sorted((w[j] for j in range(n) if j != i), reverse=(mode == "min"))
    t = sum(others[:k])
    raw = R * (w[i] + (1 - w[i] - t) / P) / w[i]  # 1 円あたり
    return raw


def trunc01(x):
    return math.floor(x * 10 + 1e-9) / 10


lo_counter = collections.Counter()
hi_counter = collections.Counter()
n_rec = 0
n_err = 0
kinds = collections.Counter()
test_rows = []  # (sum_w, max_hit_rate, n)
fav_rows = []
files = sorted(glob.glob(os.path.join(ROOT, "2020*", "*.txt")))
for fp in files:
    last = None
    recs = []
    with open(fp, encoding="ascii", errors="replace") as fh:
        for line in fh:
            body = line.split("\t", 1)[-1]
            if not body.startswith("O1"):
                continue
            try:
                r = parse_o1(body)
            except ParseError:
                n_err += 1
                continue
            n_rec += 1
            kinds[r.data_kind] += 1
            for num, lo, hi, pop in r.place:
                if lo.flag == "ok":
                    lo_counter[lo.value] += 1
                if hi.flag == "ok":
                    hi_counter[hi.value] += 1
            recs.append(r)
    # 検定は各レースの中間オッズの最後の 1 件(発走に一番近い時点)だけ
    mids = [r for r in recs if r.data_kind == "1"]
    if not mids:
        continue
    r = mids[-1]
    if r.place_pay_key not in ("2", "3"):
        continue
    P = int(r.place_pay_key)
    pl = [(num, lo, hi) for num, lo, hi, pop in r.place]
    if any(lo.flag != "ok" or hi.flag != "ok" for _, lo, hi in pl):
        continue
    n = len(pl)
    if n < P + 2:
        continue
    los = [lo.value for _, lo, _ in pl]
    his = [hi.value for _, _, hi in pl]
    floor_idx = [i for i, v in enumerate(los) if v <= 1.1]
    if not floor_idx:
        if min(los) < 1.2:
            continue
        xs = [(v + 0.05) / R - 1 for v in los]
        w = solve_w(xs, P)
        sw = sum(w)
        hits = 0
        hits_lo = 0
        for i in range(n):
            pred_hi = trunc01(odds_from(w, i, P, "max"))
            if abs(pred_hi - his[i]) <= 0.1 + 1e-9:
                hits += 1
            pred_lo = trunc01(odds_from(w, i, P, "min"))
            if abs(pred_lo - los[i]) <= 0.1 + 1e-9:
                hits_lo += 1
        # 対立仮説: 最高 = 最少 2 頭 ではなく、ランダムな 2 頭の平均 等は試さない。代わりに 最高 を「最多 2 頭」で出した場合の当たりも数える(対照)
        ctrl = 0
        for i in range(n):
            pred_bad = trunc01(odds_from(w, i, P, "min"))
            if abs(pred_bad - his[i]) <= 0.1 + 1e-9:
                ctrl += 1
        test_rows.append({"file": os.path.basename(fp), "P": P, "n": n, "sum_w": sw, "hi_hit": hits / n, "lo_hit": hits_lo / n, "ctrl_hit": ctrl / n})
    elif len(floor_idx) == 1:
        F = floor_idx[0]
        others_lo = [v for i, v in enumerate(los) if i != F]
        if min(others_lo) < 1.2:
            continue
        xs = [None if i == F else (v + 0.05) / R - 1 for i, v in enumerate(los)]
        w = solve_w(xs, P, fixed_sum_idx=F)
        rawF_min = odds_from(w, F, P, "min")
        rawF_max = odds_from(w, F, P, "max")
        fav_rows.append({"file": os.path.basename(fp), "P": P, "n": n, "wF": w[F], "shown_lo": los[F], "shown_hi": his[F],
                         "rawF_min": rawF_min, "rawF_max": rawF_max})

with open(OUT, "w", encoding="utf-8") as o:
    o.write(f"files={len(files)} O1_records={n_rec} parse_err={n_err} kinds={dict(kinds)}\n")
    o.write("lowest place-min values: " + str(sorted(lo_counter.items())[:12]) + "\n")
    o.write("lowest place-max values: " + str(sorted(hi_counter.items())[:12]) + "\n")
    below1 = sum(c for v, c in lo_counter.items() if v < 1.0)
    o.write(f"min<1.0 count={below1}\n")
    # 刻み: 値 *10 が整数か
    o.write("all values multiple of 0.1: " + str(all(abs(v * 10 - round(v * 10)) < 1e-9 for v in lo_counter)) + "\n")
    if test_rows:
        import statistics as st
        for P in (2, 3):
            rows = [t for t in test_rows if t["P"] == P]
            if not rows:
                continue
            o.write(f"\n[H test] P={P} races={len(rows)}\n")
            o.write(f"  sum_w median={st.median(t['sum_w'] for t in rows):.4f} p10={sorted(t['sum_w'] for t in rows)[len(rows)//10]:.4f} p90={sorted(t['sum_w'] for t in rows)[len(rows)*9//10]:.4f}\n")
            o.write(f"  max-odds hit(±0.1) mean={st.mean(t['hi_hit'] for t in rows):.3f}  min self-hit mean={st.mean(t['lo_hit'] for t in rows):.3f}  control(max via top-2) mean={st.mean(t['ctrl_hit'] for t in rows):.3f}\n")
    o.write(f"\n[floor favourites] n={len(fav_rows)}\n")
    for shown in (1.0, 1.1):
        rows = [f for f in fav_rows if abs(f["shown_lo"] - shown) < 1e-9]
        o.write(f"  shown_lo={shown}: n={len(rows)}\n")
        if rows:
            raws = sorted(f["rawF_min"] for f in rows)
            wfs = sorted(f["wF"] for f in rows)
            o.write(f"    rawF_min min={raws[0]:.3f} med={raws[len(raws)//2]:.3f} max={raws[-1]:.3f}\n")
            o.write(f"    wF min={wfs[0]:.3f} med={wfs[len(wfs)//2]:.3f} max={wfs[-1]:.3f}\n")
            o.write(f"    raw<1.0: {sum(1 for f in rows if f['rawF_min'] < 1.0)}  raw in[1.0,1.1): {sum(1 for f in rows if 1.0 <= f['rawF_min'] < 1.1)}  raw>=1.1: {sum(1 for f in rows if f['rawF_min'] >= 1.1)}\n")
            o.write(f"    wF>2/3: {sum(1 for f in rows if f['wF'] > 2/3)}\n")
    with open(OUT + ".fav.json", "w", encoding="utf-8") as j:
        json.dump(fav_rows, j, ensure_ascii=False, indent=0)
