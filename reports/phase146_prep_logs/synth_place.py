"""phase146 の下調べ(試した本数を使わない): 複勝の 1 頭集中の合成データ。

A. 払戻の関数 place_payouts / pay_sets(式 T = 依頼の式、比較で式 J。床 100 円・プラス10・不足分の負担 A/B)
B. 境界表: F の票の割合 f × F の 3着内の確率 q の格子で、F 以外の馬の複勝の期待値(Plackett-Luce、頭数 8・12・16)
C. 逆算の誤差: 合成のプールの表示(最低・最高、切り捨て・床)から place_invert で f を推定
D. 式の照合: 0B41 の 2020 年の O1(中間)の表示を式 T・J のどちらが再現するか(オッズと票数の合計だけ。結果の列は読まない)

結果のデータ(着順・払戻・的中・回収率)は一切使わない。DB は開かない。書くのは この folder の out/ だけ。
"""
from __future__ import annotations

import csv
import glob
import itertools
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, r"C:\Users\kudou\競馬AI")

import numpy as np

import place_invert as pi

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
OUT = os.path.join(HERE, "out")
os.makedirs(OUT, exist_ok=True)
R = 0.8
LOG = []


def say(*a):
    s = " ".join(str(x) for x in a)
    print(s)
    LOG.append(s)


# ---------------------------------------------------------------- A. 払戻
def pay_sets(W, sets, R=R, plus10=False, burden="A", formula="T"):
    """W: 各馬の票(単位自由)、sets: 的中の組 (組の数 × P) の添字。返り値: 各的中馬の 100 円あたりの払戻(円)、(組の数 × P)。
    式 T: 倍率 = R*(W_i + D/P)/W_i、式 J: 1 + (R*T - S_hit)/(P*W_i)。10 円未満は切り捨て、100 円未満は 100 円。
    burden A: 不足分は主催者が負担(他の的中馬は変えない)。
    burden B: 100 円に満たない的中馬の不足額(票 × (100 - 計算の払戻))を、100 円を越える他の的中馬の超過分から
              等額で差し引く(超過分が尽きた馬はそこで止め、残りを他の馬へ。全体で足りない分は主催者)。差し引きの分け方は仮定。
    plus10: 100 円の払戻を 110 円にする(上乗せは主催者の負担と仮定)。"""
    W = np.asarray(W, float)
    T = W.sum()
    sets = np.atleast_2d(np.asarray(sets))
    P = sets.shape[1]
    Wh = W[sets]
    S = Wh.sum(1, keepdims=True)
    raw = pi.raw_pay(Wh, S, T, P, R, formula) * 100.0
    if burden == "B":
        below = raw < 100.0
        short = np.where(below, Wh * (100.0 - raw), 0.0).sum(1)
        exc = np.where(below, 0.0, Wh * (raw - 100.0))
        sd = np.minimum(short, exc.sum(1))
        e = np.sort(exc, 1)
        lam = np.zeros(len(sets))
        found = np.zeros(len(sets), bool)
        cum = np.zeros(len(sets))
        for j in range(P):
            hit = (~found) & (sd <= cum + (P - j) * e[:, j] + 1e-12)
            lam[hit] = (sd[hit] - cum[hit]) / (P - j)
            found |= hit
            cum = cum + e[:, j]
        lam[~found] = e[~found, -1]
        d = np.minimum(exc, lam[:, None])
        raw = np.where(below, raw, raw - d / Wh)
    yen = np.floor(raw / 10.0 + 1e-9) * 10.0
    yen = np.maximum(yen, 100.0)
    if plus10:
        yen = np.where(yen == 100.0, 110.0, yen)
    return yen


def place_payouts(W, hits, R=R, plus10=False, burden="A", formula="T"):
    """A の関数(1 組): 票 W(配列)と 3着内の馬の添字 hits(7 頭以下なら 2 頭)→ {馬の添字: 100 円あたりの払戻(円)}。"""
    y = pay_sets(W, [list(hits)], R, plus10, burden, formula)[0]
    return {int(h): int(v) for h, v in zip(hits, y)}


def section_a():
    say("== A. 払戻の関数の例(R=0.8、12 頭、票は割合、F=添字 0) ==")
    for f in (0.85, 0.95):
        w = np.array([f] + [(1 - f) / 11] * 11)
        for hits, lab in (([0, 1, 2], "F が 3着内"), ([1, 2, 3], "F が着外")):
            row = []
            for formula in ("T", "J"):
                for burden in ("A", "B"):
                    for p10 in (False, True):
                        y = place_payouts(w, hits, plus10=p10, burden=burden, formula=formula)
                        row.append(f"{formula}{burden}{'+10' if p10 else ''}:" + "/".join(str(y[h]) for h in hits))
            say(f"f={f} {lab}: " + "  ".join(row))


# ---------------------------------------------------------------- B. 境界表
def pl_tables(N, P=3):
    perms = np.array(list(itertools.permutations(range(N), P)))
    key = np.sort(perms, 1)
    sets, inv = np.unique(key, axis=0, return_inverse=True)
    return perms, sets, inv.ravel()


def pl_probs(s, perms, inv, nsets):
    p = np.ones(len(perms))
    rem = np.full(len(perms), s.sum())
    for k in range(perms.shape[1]):
        sk = s[perms[:, k]]
        p *= sk / rem
        rem = rem - sk
    return np.bincount(inv, weights=p, minlength=nsets)


def fit_fav(q, others, perms, sets, inv):
    """F(添字 0)の 3着内の確率が q になる F の強さを 1 次元の二分探索で決める。"""
    a, b = -5.0, 20.0
    for _ in range(80):
        m = 0.5 * (a + b)
        s = np.concatenate([[np.exp(m)], others])
        pr = pl_probs(s, perms, inv, len(sets))
        qf = pr[(sets == 0).any(1)].sum()
        if qf < q:
            a = m
        else:
            b = m
    s = np.concatenate([[np.exp(0.5 * (a + b))], others])
    pr = pl_probs(s, perms, inv, len(sets))
    return pr


def votes_for(f, N, spread, place_p):
    if spread == "比例しない":
        o = np.full(N - 1, (1 - f) / (N - 1))
    else:
        o = (1 - f) * place_p[1:] / place_p[1:].sum()
    return np.concatenate([[f], o])


def ev_all(W, sets, prob, N, **kw):
    y = pay_sets(W, sets, **kw)
    return np.bincount(sets.ravel(), weights=(prob[:, None] * y).ravel(), minlength=N) / 100.0


Q_GRID = np.round(np.arange(0.70, 0.9701, 0.01), 2)
F_GRID = np.round(np.arange(0.50, 0.9701, 0.01), 2)
NS = (8, 12, 16)
PROFS = {"均等": lambda n: np.ones(n), "なだらか": lambda n: np.exp(np.linspace(0.0, -2.0, n))}
SPREADS = ("比例しない", "比例する")
VARIANTS = [("T", "A"), ("T", "B"), ("J", "A")]  # 式 J では A と B は同じ(確認は下で)
THRS = (1.0, 1.1, 1.2)


def boundary(fs, vals, c):
    """vals > c が f の格子の末尾まで続く最小の f。末尾が c 以下なら None(> 0.97)。"""
    ok = vals > c
    if not ok[-1]:
        return None
    k = len(ok) - 1
    while k > 0 and ok[k - 1]:
        k -= 1
    return float(fs[k])


def section_b():
    say("\n== B. 境界表(F 以外の馬の複勝の期待値 = 本当の確率で平均した 100 円あたりの払戻 / 100) ==")
    t0 = time.time()
    rows_ev = []
    bnd = []
    jb_diff = 0.0
    nonmono = 0
    maxdrop = 0.0
    for N in NS:
        perms, sets, inv = pl_tables(N)
        inF = (sets == 0).any(1)
        for pname, pf in PROFS.items():
            others = pf(N - 1)
            for q in Q_GRID:
                prob = fit_fav(q, others, perms, sets, inv)
                place_p = np.bincount(sets.ravel(), weights=np.repeat(prob, sets.shape[1]), minlength=N)
                assert abs(place_p[0] - q) < 1e-6
                for spread in SPREADS:
                    for formula, burden in VARIANTS:
                        for p10 in (False, True):
                            means, maxs, evF = [], [], []
                            for f in F_GRID:
                                W = votes_for(f, N, spread, place_p)
                                ev = ev_all(W, sets, prob, N, plus10=p10, burden=burden, formula=formula)
                                if formula == "J" and f in (0.6, 0.9) and not p10:
                                    evb = ev_all(W, sets, prob, N, plus10=p10, burden="B", formula=formula)
                                    jb_diff = max(jb_diff, float(np.abs(evb - ev).max()))
                                means.append(ev[1:].mean())
                                maxs.append(ev[1:].max())
                                evF.append(ev[0])
                                rows_ev.append((formula, burden, int(p10), N, pname, spread, q, f, ev[0], ev[1:].mean(), ev[1:].max()))
                            means, maxs = np.array(means), np.array(maxs)
                            nonmono += int(np.any(np.diff(means) < -1e-9))
                            maxdrop = max(maxdrop, float(-np.diff(means).min()))
                            for metric, vals in (("mean", means), ("max", maxs)):
                                for c in THRS:
                                    bnd.append((formula, burden, int(p10), N, pname, spread, metric, c, q, boundary(F_GRID, vals, c)))
    say(f"計算 {time.time() - t0:.1f} 秒。式 J の A と B の差の最大 = {jb_diff:.2e}(0 なら同じ)。"
        f"平均の期待値が f に対して単調でない組 = {nonmono} / {len(NS) * 2 * len(Q_GRID) * 2 * len(VARIANTS) * 2}"
        f"(10 円の切り捨てによる小さな段。隣の f との下がりの最大 {maxdrop:.3f}。境は「格子の末尾まで越え続ける最小の f」で取る)")
    with open(os.path.join(OUT, "ev_grid.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["formula", "burden", "plus10", "N", "strength", "spread", "q", "f", "ev_F", "ev_others_mean", "ev_others_max"])
        for r in rows_ev:
            w.writerow([*r[:6], f"{r[6]:.2f}", f"{r[7]:.2f}", f"{r[8]:.4f}", f"{r[9]:.4f}", f"{r[10]:.4f}"])
    with open(os.path.join(OUT, "boundary_all.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["formula", "burden", "plus10", "N", "strength", "spread", "metric", "threshold", "q", "f_boundary(>0.97=空)"])
        for r in bnd:
            w.writerow([*r[:9], "" if r[9] is None else f"{r[9]:.2f}"])
    return rows_ev, bnd


def fmt(v):
    return ">.97" if v is None else f"{v:.2f}"


def summarize_b(rows_ev, bnd):
    idx = {}
    for r in bnd:
        idx[r[:9]] = r[9]
    qs = (0.70, 0.75, 0.80, 0.85, 0.88, 0.90, 0.92, 0.95, 0.97)
    say("\n-- 主の条件: 12 頭・残りなだらか・票は確率に比例。各欄は「期待値 > 閾値」になる最小の f(格子 0.50〜0.97) --")
    say("   列: 平均>1.0 / 平均>1.1 / 平均>1.2 / 最大>1.2")
    for formula, burden in VARIANTS:
        for p10 in (0, 1):
            say(f" 式{formula} 負担{burden} プラス10{'あり' if p10 else 'なし'}")
            for q in qs:
                cells = [fmt(idx.get((formula, burden, p10, 12, "なだらか", "比例する", m, c, q)))
                         for m, c in (("mean", 1.0), ("mean", 1.1), ("mean", 1.2), ("max", 1.2))]
                say(f"   q={q:.2f}: " + " / ".join(cells))
    say("\n-- 頭数・残りの強さ・票の散らばりでの幅(式T 負担A プラス10なし、平均>1.2 の境の最小〜最大、12 通り) --")
    for formula, burden in (("T", "A"), ("T", "B")):
        for q in (0.80, 0.85, 0.90, 0.95):
            vals = [idx.get((formula, burden, 0, N, p, s, "mean", 1.2, q)) for N in NS for p in PROFS for s in SPREADS]
            num = [v for v in vals if v is not None]
            none = sum(v is None for v in vals)
            rng = f"{min(num):.2f}〜{max(num):.2f}" if num else "なし"
            say(f" 式{formula} 負担{burden} q={q:.2f}: {rng}(>0.97 が {none} 通り)")
    # 期待値の具体の値(主の条件)
    say("\n-- 主の条件の期待値の値(F 以外の平均 / 最大 / F 自身)、式T 負担A・B、プラス10なし --")
    ev = {(r[0], r[1], r[2], r[3], r[4], r[5], round(r[6], 2), round(r[7], 2)): r[8:] for r in rows_ev}
    for q in (0.85, 0.90, 0.95):
        for f in (0.80, 0.85, 0.90, 0.95):
            a = ev[("T", "A", 0, 12, "なだらか", "比例する", q, f)]
            b = ev[("T", "B", 0, 12, "なだらか", "比例する", q, f)]
            j = ev[("J", "A", 0, 12, "なだらか", "比例する", q, f)]
            approx = 0.8 * (2 * q / 3 + (1 - q) / (1 - f))
            say(f"   q={q:.2f} f={f:.2f}: A {a[1]:.2f}/{a[2]:.2f}/F{a[0]:.2f}  B {b[1]:.2f}/{b[2]:.2f}  J {j[1]:.2f}/{j[2]:.2f}  (近似 0.8[2q/3+(1-q)/(1-f)] = {approx:.2f})")


def market_fair_line():
    """F の期待値 = 他の馬の(票で重みを付けた)平均の期待値 になる f(市場が F を正しく値付けした点)。"""
    say("\n-- 市場が F を正しく値付けした点 f*: F の複勝の期待値 = 他の馬の票で重みを付けた期待値(12 頭・なだらか・比例、式T 負担A プラス10なし)--")
    N = 12
    perms, sets, inv = pl_tables(N)
    others = PROFS["なだらか"](N - 1)
    fs = np.round(np.arange(0.10, 0.9701, 0.005), 3)
    out = []
    for q in (0.70, 0.80, 0.85, 0.90, 0.95, 0.97):
        prob = fit_fav(q, others, perms, sets, inv)
        place_p = np.bincount(sets.ravel(), weights=np.repeat(prob, 3), minlength=N)
        best = None
        for f in fs:
            W = votes_for(f, N, "比例する", place_p)
            ev = ev_all(W, sets, prob, N, formula="T", burden="A")
            diff = ev[0] - np.average(ev[1:], weights=W[1:])
            if best is None or abs(diff) < abs(best[1]):
                best = (f, diff, ev[1:].mean())
        out.append((q, best[0], best[2]))
        say(f"   q={q:.2f}: f*≈{best[0]:.3f}(差 {best[1]:+.3f})、その時の他の馬の平均の期待値 {best[2]:.3f}。参考: 票が 3着内の確率に比例なら f=q/3={q / 3:.3f}")
    return out


# ---------------------------------------------------------------- C. 逆算の誤差
BANDS = [(0.30, 0.50), (0.50, 0.70), (0.70, 0.85), (0.85, 0.90), (0.90, 0.95), (0.95, 0.98)]


def synth_pool(rng, f, N):
    for _ in range(1000):  # F が 1 番の票になるまで引き直す
        sig = rng.uniform(0.5, 1.5)
        o = np.sort(rng.lognormal(0.0, sig, N - 1))[::-1]
        o = o / o.sum() * (1 - f)
        if o[0] < 0.98 * f:
            break
    T = float(np.exp(rng.uniform(np.log(2e4), np.log(2e6))))
    votes = np.maximum(np.round(np.concatenate([[f], o]) * T), 1.0)
    return votes


def section_c(n_per_band=400, seed=146):
    say("\n== C. 逆算の誤差(合成。生成も逆算も式T、表示は 0.1 倍の切り捨て・上限 999.9、表示の床は 1.1(2020 の形)と 1.0 の 2 通り) ==")
    recs = []
    t0 = time.time()
    for disp_floor in (1.1, 1.0):
        rng = np.random.default_rng(seed)
        for lo_b, hi_b in BANDS:
            for _ in range(n_per_band):
                N = int(rng.integers(8, 17))
                f = rng.uniform(lo_b, hi_b)
                votes = synth_pool(rng, f, N)
                ftrue = votes.max() / votes.sum()
                if not (votes[0] == votes.max()):
                    continue
                lo, hi = pi.display_min_max(votes, 3, formula="T", floor=disp_floor)
                pl = [(k + 1, lo[k], hi[k], None) for k in range(N)]
                d = pi.estimate_place_votes_detail(pl, votes.sum(), N, formula="T")
                cov = d["f_min"] is not None and d["f_min"] - 1e-6 <= ftrue <= d["f_max"] + 1e-6
                width = (d["f_max"] - d["f_min"]) if d["f_min"] is not None else np.nan
                recs.append((disp_floor, lo_b, hi_b, N, ftrue, d["f"], d["f_min"], d["f_max"], cov, width, d["exact"], d["fav"] == 1))
    say(f"計算 {time.time() - t0:.1f} 秒、{len(recs)} レース")
    with open(os.path.join(OUT, "invert_synth.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["disp_floor", "band_lo", "band_hi", "N", "f_true", "f_hat", "f_min", "f_max", "covered", "width", "exact", "fav_ok"])
        w.writerows(recs)
    say("   床 | 帯 | 件数 | 誤差の平均(偏り) | |誤差|の平均 | |誤差|の90%点 | |誤差|の最大 | 範囲が真を含む率 | 範囲の幅の中央値・90%点 | 範囲が 0.85 をまたぐ率 | F の取り違え")
    for disp_floor in (1.1, 1.0):
        for lo_b, hi_b in BANDS:
            r = [x for x in recs if x[0] == disp_floor and x[1] == lo_b]
            e = np.array([x[5] - x[4] for x in r])
            wdt = np.array([x[9] for x in r], float)
            cov = np.mean([x[8] for x in r])
            straddle = np.mean([(x[6] is not None and x[6] < 0.85 <= x[7]) for x in r])
            favok = np.mean([x[11] for x in r])
            say(f"   {disp_floor} | [{lo_b:.2f},{hi_b:.2f}) | {len(r)} | {e.mean():+.4f} | {np.abs(e).mean():.4f} | {np.quantile(np.abs(e), 0.9):.4f} | "
                f"{np.abs(e).max():.4f} | {cov:.3f} | {np.nanmedian(wdt):.4f}・{np.nanquantile(wdt, 0.9):.4f} | {straddle:.3f} | {1 - favok:.3f}")
    # 7 頭以下(P=2)の確認
    rng2 = np.random.default_rng(7)
    errs = []
    for _ in range(150):
        N = int(rng2.integers(5, 8))
        f = rng2.uniform(0.5, 0.97)
        votes = synth_pool(rng2, f, N)
        if votes[0] != votes.max():
            continue
        lo, hi = pi.display_min_max(votes, 2, formula="T", floor=1.1)
        d = pi.estimate_place_votes_detail([(k + 1, lo[k], hi[k], None) for k in range(N)], votes.sum(), N, formula="T")
        errs.append(d["f"] - votes[0] / votes.sum())
    errs = np.abs(np.array(errs))
    say(f"   5〜7 頭(P=2、f 0.5〜0.97、{len(errs)} 件): |誤差|の平均 {errs.mean():.4f}・90%点 {np.quantile(errs, 0.9):.4f}・最大 {errs.max():.4f}")


# ---------------------------------------------------------------- D. 式の照合(2020 の O1)
def section_d(n_races=300):
    from scripts.jvodds.o1 import ParseError, parse_o1
    say("\n== D. 式の照合: 0B41 2020 年の O1(中間、各レースの最後の発表 1 本)の複勝の表示を、式 T・J のどちらが再現するか ==")
    files = sorted(glob.glob(os.path.join(r"C:\Users\kudou\競馬AI\data\raw\jravan\odds_ts", "2020*", "*.txt")))
    step = max(1, len(files) // n_races)
    picked = files[::step][:n_races]
    res = {"T": [], "J": []}
    skipped = 0
    n10 = n11 = 0
    for p in picked:
        recs = []
        with open(p, encoding="cp932", errors="replace") as fh:
            for line in fh:
                if "\t" not in line:
                    continue
                rec = line.rstrip("\r\n").split("\t", 1)[1]
                if not rec.startswith("O1"):
                    continue
                try:
                    r = parse_o1(rec)
                except ParseError:
                    continue
                if r.data_kind == "1" and r.place_sold and r.n_runners and r.n_runners >= 5:
                    recs.append(r)
        if not recs:
            skipped += 1
            continue
        r = max(recs, key=lambda z: z.announced_at or "")
        vals = [v.value for _n, lo, hi, _p in r.place for v in (lo, hi) if v.flag == "ok"]
        n10 += any(abs(v - 1.0) < 1e-9 for v in vals)
        n11 += any(abs(v - 1.1) < 1e-9 for v in vals)
        for formula in ("T", "J"):
            if formula == "J" and len(res["J"]) >= 100:
                continue  # 式 J は合わないので 100 レースで足りる(計算が重い)
            d = pi.estimate_place_votes_detail(r.place, r.place_sold, r.n_runners, formula=formula)
            if d["exact"] is None:
                continue
            res[formula].append((d["exact"], d["f_min"] is not None))
    say(f"   表示の床の確認: 複勝の表示に 1.0 が在るレース {n10}、1.1 が在るレース {n11}(どちらも {len(picked) - skipped} レース中)")
    for formula, v in res.items():
        a = np.array(v, float)
        say(f"   式{formula}: {len(a)} レース(使えず {skipped})。表示の再現率の平均 {a[:, 0].mean():.4f}、全部再現 {np.mean(a[:, 0] == 1):.3f}、"
            f"全部の表示と矛盾しない票が在る(線形計画が解ける) {a[:, 1].mean():.3f}")


if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "ABCD"
    if "A" in which:
        section_a()
    if "B" in which:
        rows_ev, bnd = section_b()
        summarize_b(rows_ev, bnd)
        market_fair_line()
    if "C" in which:
        section_c()
    if "D" in which:
        section_d()
    name = "summary.txt" if which == "ABCD" else f"summary_{which}.txt"
    with open(os.path.join(OUT, name), "w", encoding="utf-8") as fh:
        fh.write("\n".join(LOG) + "\n")
