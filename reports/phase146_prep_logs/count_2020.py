"""phase146 下調べ: 2020 年の 0B41(O1)の生ファイルだけで、#1(複勝の 1 頭集中)と #2(T-30→T-10 の単勝の動き)の件数と分布を数える。

読む物: data/raw/jravan/odds_ts/2020*/*.txt(1 行 = filename<TAB>O1 レコード)、keiba_hist.db の races の条件の列(surface 等、?mode=ro)。
読まない物: keiba_jv_odds.db、entries・payouts 等の結果の表、着順・払戻。2021 以降の生ファイル。
使う列: オッズ・票数・発表時刻・頭数・平地/障害・芝ダ・日付だけ。
時刻(phase131 §2): T* = 最後の中間(区分 1)の発表時刻 + 1 分。as_of(T-k) = 発表時刻 <= T*-k の最後の中間。
  厳密の窓: T*-k-5 分より古ければ欠け(phase131 の T-10 の規則を T-30・T-5 にも当てた)。緩い窓(10 分)の欠けも数える。
  中間が 5 行未満のレースは欠け。同じ発表時刻の中間が 2 行あれば、ファイルの後の行を使う。
late_start(自分で決めた基準): (a) 最後の 2 つの中間の間隔が 8 分以上(通常は 5〜6 分)、または
  (b) 最後の 3 つの間隔のどれかが、そのレースの T* 前 60 分の間隔の中央値の 2 倍を超える。
  参考: phase131 の字句どおりの基準(同じ日・同じ場の前のレースの T* からの間隔が、その日の間隔の中央値から 5 分以上外れる)も数える(昼休みで外れる)。
使い方: python -I count_2020.py [--limit N] [--workers K]
"""
from __future__ import annotations

import collections
import glob
import json
import os
import pathlib
import sqlite3
import statistics as st
import sys
import time
from datetime import datetime, timedelta

sys.path.insert(0, r"C:\Users\kudou\競馬AI")
PREP = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, PREP)

import numpy as np  # noqa: E402

from scripts.jvodds.o1 import ParseError, parse_o1  # noqa: E402
from place_invert import estimate_place_votes_detail  # noqa: E402

ROOT_TS = r"C:\Users\kudou\競馬AI\data\raw\jravan\odds_ts"
HIST = r"C:\Users\kudou\競馬AI\keiba_hist.db"
OUT = os.path.join(PREP, "count_2020.json")
TPS = {"T30": 30, "T10": 10, "T5": 5}
WIN_STRICT, WIN_LOOSE = 5, 10
PERIODS = [("P0_1/5-2/23", "2020-01-01", "2020-02-27"), ("P1_2/29-10/4", "2020-02-28", "2020-10-08"),
           ("P2_10/10-12/27", "2020-10-09", "2020-12-31")]  # 無観客の時期の区切り(日付は要確認)
LIVE_FLAGS = {"ok", "cap"}


def _live_place(rec):
    return [p for p in rec.place if p[1].flag not in ("scratched_before", "scratched_after", "blank")
            and p[2].flag not in ("scratched_before", "scratched_after", "blank")]


def _win_probs(rec):
    od = {num: ov.value for num, ov, _pop in rec.win if ov.flag in LIVE_FLAGS and ov.value}
    s = sum(1.0 / o for o in od.values())
    return {num: (o, (1.0 / o) / s) for num, o in od.items()} if s > 0 else {}


def _invert(rec, with_range=False):
    lp = _live_place(rec)
    d = estimate_place_votes_detail(rec.place, rec.place_sold, len(lp), with_range=with_range)
    return {"f": d["f"], "fav": d["fav"], "exact": d["exact"], "f_min": d["f_min"], "f_max": d["f_max"],
            "P": d["P"], "n_live": len(lp), "place_sold": rec.place_sold, "win_sold": rec.win_sold}


def process(path):
    rid = os.path.basename(path).split("_")[0]
    out = {"rid": rid, "bad": 0, "lines": 0, "kinds": {}, "dup_at": 0}
    mids, k4 = {}, None
    for line in open(path, encoding="cp932", errors="replace").read().splitlines():
        out["lines"] += 1
        if "\t" not in line:
            out["bad"] += 1
            continue
        rec = line.split("\t", 1)[1]
        try:
            r = parse_o1(rec)
        except ParseError:
            out["bad"] += 1
            continue
        out["kinds"][r.data_kind] = out["kinds"].get(r.data_kind, 0) + 1
        if r.data_kind == "1" and r.announced_at:
            if r.announced_at in mids:
                out["dup_at"] += 1
            mids[r.announced_at] = r
        elif r.data_kind == "4":
            k4 = r
    out["date"] = (k4.race_date if k4 else (next(iter(mids.values())).race_date if mids else None))
    ats = sorted(mids)
    dts = [datetime.fromisoformat(a) for a in ats]
    out["n_mid"] = len(dts)
    if len(dts) < 5:
        out["tstar"] = None
        return out
    T = dts[-1] + timedelta(minutes=1)
    out["tstar"] = T.isoformat()
    ivs60 = [(b - a).total_seconds() / 60 for a, b in zip(dts, dts[1:]) if (T - b).total_seconds() <= 3600]
    ivs = [(b - a).total_seconds() / 60 for a, b in zip(dts, dts[1:])]
    med = st.median(ivs60) if ivs60 else None
    last3 = ivs[-3:]
    out["last3_iv"] = last3
    out["med_iv60"] = med
    out["late_a"] = bool(last3 and last3[-1] >= 8)
    out["late_b"] = bool(med and any(x > 2 * med for x in last3))
    out["late"] = out["late_a"] or out["late_b"]
    tp = {}
    for name, k in TPS.items():
        cut = T - timedelta(minutes=k)
        idx = None
        for i, d in enumerate(dts):
            if d <= cut:
                idx = i
            else:
                break
        if idx is None:
            tp[name] = {"lag": None, "strict": False, "loose": False}
            continue
        lag = (cut - dts[idx]).total_seconds() / 60
        rec = mids[ats[idx]]
        e = {"lag": lag, "strict": lag <= WIN_STRICT, "loose": lag <= WIN_LOOSE, "at": ats[idx],
             "win": {str(n): v for n, v in _win_probs(rec).items()}}
        if name in ("T10", "T5"):
            inv = _invert(rec, with_range=False)
            if name == "T10" and inv["f"] is not None and 0.75 <= inv["f"] <= 0.95:
                inv = _invert(rec, with_range=True)
            e["inv"] = inv
        tp[name] = e
    out["tp"] = tp
    if k4 is not None:
        out["final"] = {"inv": _invert(k4, with_range=False), "win": {str(n): v for n, v in _win_probs(k4).items()}}
    return out


def load_hist():
    p = pathlib.Path(HIST)
    c = sqlite3.connect(p.as_uri() + "?mode=ro", uri=True)
    rows = c.execute("SELECT race_id, date, track_code, race_number, surface, distance_m, race_name, conditions "
                     "FROM races WHERE date LIKE '2020%'").fetchall()
    c.close()
    info = {}
    for rid, date, tc, rn, surf, dist, name, cond in rows:
        jump = (surf is None) and (("障害" in (name or "")) or ("障害" in (cond or "")))
        kind = "flat" if surf in ("芝", "ダート") else ("jump" if jump else "unknown")
        info[rid] = {"date": date, "kind": kind, "surface": surf, "dist": dist}
    return info


def q(a, ps):
    a = np.asarray(a, float)
    return {f"p{p}": (round(float(np.percentile(a, p)), 4) if len(a) else None) for p in ps}


DEC = [10, 20, 30, 40, 50, 60, 70, 80, 90]


def period_of(date):
    for name, lo, hi in PERIODS:
        if lo <= date <= hi:
            return name
    return "other"


def main():
    args = sys.argv[1:]
    limit = int(args[args.index("--limit") + 1]) if "--limit" in args else None
    workers = int(args[args.index("--workers") + 1]) if "--workers" in args else 6
    files = sorted(glob.glob(os.path.join(ROOT_TS, "2020*", "*.txt")))
    if limit:
        files = files[::max(1, len(files) // limit)][:limit]
    t0 = time.time()
    from multiprocessing import Pool
    with Pool(workers) as pool:
        res = pool.map(process, files, chunksize=8)
    elapsed = time.time() - t0
    hist = load_hist()
    R = {r["rid"]: r for r in res}
    J = {"elapsed_sec": round(elapsed, 1), "files": len(files)}
    # 1. 読み取り
    kinds = collections.Counter()
    for r in res:
        kinds.update(r["kinds"])
    J["read"] = {"lines": sum(r["lines"] for r in res), "bad_lines": sum(r["bad"] for r in res), "kinds": dict(kinds),
                 "dup_announced_at": sum(r["dup_at"] for r in res),
                 "races_no_final_kind4": sum(1 for r in res if "final" not in r),
                 "races_lt5_mid": sum(1 for r in res if r.get("tstar") is None),
                 "n_mid_pct": q([r["n_mid"] for r in res], [0, 1, 50, 99, 100])}
    # 2. 条件
    kc = collections.Counter(hist.get(rid, {"kind": "no_hist"})["kind"] for rid in R)
    J["cond"] = {"by_kind": dict(kc), "hist_2020_races": len(hist), "hist_not_in_ts": sorted(set(hist) - set(R))[:20],
                 "ts_not_in_hist": sorted(set(R) - set(hist))[:20]}
    # 3. 時刻・late_start
    ok = [r for r in res if r.get("tstar")]
    late_a = sum(1 for r in ok if r["late_a"])
    late_b = sum(1 for r in ok if r["late_b"])
    late = sum(1 for r in ok if r["late"])
    # phase131 字句どおり(参考)
    byday = collections.defaultdict(list)
    for r in ok:
        byday[(r["date"], r["rid"][4:6])].append((r["rid"], datetime.fromisoformat(r["tstar"])))
    p131 = 0
    for key, lst in byday.items():
        lst.sort()
        gaps = [((b[1] - a[1]).total_seconds() / 60, b[0]) for a, b in zip(lst, lst[1:])]
        if not gaps:
            continue
        m = st.median(g for g, _ in gaps)
        p131 += sum(1 for g, _ in gaps if abs(g - m) >= 5)
    lastiv = collections.Counter(r["last3_iv"][-1] for r in ok if r["last3_iv"])
    J["timing"] = {"late_a_lastiv_ge8": late_a, "late_b_2x_median": late_b, "late_any": late,
                   "late_phase131_literal_ref": p131, "last_iv_counts": {str(k): v for k, v in sorted(lastiv.items())}}
    miss = {}
    for name in TPS:
        miss[name] = {"no_row": sum(1 for r in ok if r["tp"][name]["lag"] is None),
                      "strict_missing": sum(1 for r in ok if not r["tp"][name]["strict"]),
                      "loose_missing": sum(1 for r in ok if not r["tp"][name]["loose"]),
                      "lag_counts": dict(collections.Counter(str(r["tp"][name]["lag"]) for r in ok))}
    J["timing"]["as_of"] = miss
    # 母集団
    def flat(r):
        return hist.get(r["rid"], {}).get("kind") == "flat"

    def has(r, name):
        return r["tp"][name]["strict"] and "inv" in r["tp"][name] and r["tp"][name]["inv"]["f"] is not None

    base_all = [r for r in ok if flat(r) and has(r, "T10") and r["tp"]["T10"]["inv"]["n_live"] >= 8]
    base = [r for r in base_all if not r["late"]]
    J["pop1"] = {"flat_ok": sum(1 for r in ok if flat(r)), "flat_8plus_T10_all": len(base_all),
                 "flat_8plus_T10_main_excl_late": len(base),
                 "flat_T10_n_live_lt8": sum(1 for r in ok if flat(r) and has(r, "T10") and r["tp"]["T10"]["inv"]["n_live"] < 8),
                 "flat_T10_inv_fail": sum(1 for r in ok if flat(r) and r["tp"]["T10"]["strict"] and not has(r, "T10"))}
    # 4. #1
    out1 = {}
    for label, pop in (("main", base), ("incl_late", base_all)):
        d = {}
        for name in ("T10", "T5", "final"):
            if name == "final":
                fs = [r["final"]["inv"]["f"] for r in pop if "final" in r and r["final"]["inv"]["f"] is not None]
            else:
                fs = [r["tp"][name]["inv"]["f"] for r in pop if has(r, name)]
            d[name] = {"n": len(fs), "dec": q(fs, DEC + [95, 99]), "max": round(max(fs), 4) if fs else None,
                       "ge": {str(t): sum(1 for x in fs if x >= t) for t in (0.75, 0.80, 0.85, 0.90)}}
        pairs = [(r["tp"]["T10"]["inv"], r["final"]["inv"]) for r in pop if "final" in r and r["final"]["inv"]["f"] is not None]
        df = [b["f"] - a["f"] for a, b in pairs]
        d["delta_final_minus_T10"] = {"n": len(df), "dec": q(df, [5] + DEC + [95]), "mean": round(float(np.mean(df)), 4)}
        hi = [(a, b) for a, b in pairs if a["f"] >= 0.80]
        d["delta_if_T10_ge080"] = {"n": len(hi), "dec": q([b["f"] - a["f"] for a, b in hi], [10, 50, 90]),
                                   "same_fav": sum(1 for a, b in hi if a["fav"] == b["fav"])}
        for th in (0.85, 0.80, 0.90):
            s = [(a, b) for a, b in pairs if a["f"] >= th]
            d[f"persist_T10ge{th}"] = {"n": len(s), "final_ge_same": sum(1 for a, b in s if b["f"] >= th),
                                       "final_ge_minus002": sum(1 for a, b in s if b["f"] >= th - 0.02)}
        p5 = [(r["tp"]["T10"]["inv"], r["tp"]["T5"]["inv"]) for r in pop if has(r, "T5")]
        s = [(a, b) for a, b in p5 if a["f"] >= 0.85]
        d["persist_T10ge085_to_T5"] = {"n": len(s), "T5_ge085": sum(1 for a, b in s if b["f"] >= 0.85)}
        # 範囲が 0.85 をまたぐ
        rng = [r["tp"]["T10"]["inv"] for r in pop if r["tp"]["T10"]["inv"]["f_min"] is not None]
        d["T10_range"] = {"n_with_range": len(rng), "straddle_085": sum(1 for v in rng if v["f_min"] < 0.85 <= v["f_max"]),
                          "range_none_in_0.75_0.95": sum(1 for r in pop if 0.75 <= r["tp"]["T10"]["inv"]["f"] <= 0.95
                                                         and r["tp"]["T10"]["inv"]["f_min"] is None),
                          "width_median": round(float(np.median([v["f_max"] - v["f_min"] for v in rng])), 5) if rng else None}
        ex = [r["tp"]["T10"]["inv"]["exact"] for r in pop if r["tp"]["T10"]["inv"]["exact"] is not None]
        d["T10_exact"] = {"mean": round(float(np.mean(ex)), 4), "p10": round(float(np.percentile(ex, 10)), 4)}
        # 単勝の割合との関係(T-10)
        rows = []
        for r in pop:
            inv, win = r["tp"]["T10"]["inv"], r["tp"]["T10"]["win"]
            w = win.get(str(inv["fav"]))
            if w is None:
                continue
            top = max(win.items(), key=lambda kv: kv[1][1])[0]
            rows.append((inv["f"], w[1], w[0], str(inv["fav"]) == top))
        bins = [(0, .5), (.5, .7), (.7, .8), (.8, .85), (.85, .9), (.9, 1.01)]
        rel = {}
        for lo, hi_ in bins:
            s = [x for x in rows if lo <= x[0] < hi_]
            rel[f"{lo}-{hi_}"] = {"n": len(s), "win_share_med": round(float(np.median([x[1] for x in s])), 3) if s else None,
                                 "win_odds_med": round(float(np.median([x[2] for x in s])), 2) if s else None,
                                 "fav_is_win_fav": sum(1 for x in s if x[3])}
        fa, wa = np.array([x[0] for x in rows]), np.array([x[1] for x in rows])
        from scipy.stats import spearmanr
        rel["spearman_f_vs_winshare"] = round(float(spearmanr(fa, wa).correlation), 3)
        rel["pearson"] = round(float(np.corrcoef(fa, wa)[0, 1]), 3)
        d["winshare_rel_T10"] = rel
        # 層: 頭数・芝ダ・時期
        lay = collections.defaultdict(lambda: [0, 0])
        for r in pop:
            f = r["tp"]["T10"]["inv"]["f"]
            nl = r["tp"]["T10"]["inv"]["n_live"]
            hb = "8-11" if nl <= 11 else ("12-15" if nl <= 15 else "16-18")
            for key in (f"heads_{hb}", f"surf_{hist[r['rid']]['surface']}", f"period_{period_of(r['date'])}"):
                lay[key][0] += 1
                lay[key][1] += f >= 0.85
        d["layers_T10_ge085"] = {k: {"races": v[0], "ge085": v[1]} for k, v in sorted(lay.items())}
        per = collections.defaultdict(list)
        for r in pop:
            per[period_of(r["date"])].append(r["tp"]["T10"]["inv"]["place_sold"] or 0)
        d["period_place_sold_T10_median_100yen"] = {k: float(np.median(v)) for k, v in sorted(per.items())}
        # T-10 の票数 ÷ 確定の票数(薄まりの目安)
        rw = [r["tp"]["T10"]["inv"]["win_sold"] / r["final"]["inv"]["win_sold"] for r in pop
              if "final" in r and r["tp"]["T10"]["inv"]["win_sold"] and r["final"]["inv"]["win_sold"]]
        rp = [r["tp"]["T10"]["inv"]["place_sold"] / r["final"]["inv"]["place_sold"] for r in pop
              if "final" in r and r["tp"]["T10"]["inv"]["place_sold"] and r["final"]["inv"]["place_sold"]]
        d["sold_ratio_T10_over_final"] = {"win": q(rw, [10, 50, 90]), "place": q(rp, [10, 50, 90])}
        d["ge_low"] = {str(t): sum(1 for r in pop if r["tp"]["T10"]["inv"]["f"] >= t) for t in (0.60, 0.65, 0.70)}
        top = sorted(pop, key=lambda r: -r["tp"]["T10"]["inv"]["f"])[:20]
        d["top20_T10"] = [{"rid": r["rid"], "f10": round(r["tp"]["T10"]["inv"]["f"], 4),
                           "f5": round(r["tp"]["T5"]["inv"]["f"], 4) if has(r, "T5") else None,
                           "ffin": round(r["final"]["inv"]["f"], 4) if "final" in r and r["final"]["inv"]["f"] else None,
                           "n": r["tp"]["T10"]["inv"]["n_live"],
                           "win_odds_F_T10": r["tp"]["T10"]["win"].get(str(r["tp"]["T10"]["inv"]["fav"]), [None])[0]}
                          for r in top]
        out1[label] = d
    J["h1"] = out1
    # 5. #2
    out2 = {}
    for label, latefilter, minheads in (("main_flat", True, 0), ("flat_8plus", True, 8), ("incl_late_flat", False, 0)):
        pop = [r for r in ok if flat(r) and (not latefilter or not r["late"])]
        n_t10 = sum(1 for r in pop if r["tp"]["T10"]["strict"])
        both = [r for r in pop if r["tp"]["T10"]["strict"] and r["tp"]["T30"]["strict"]]
        if minheads:
            both = [r for r in both if len(r["tp"]["T10"]["win"]) >= minheads]
        rs, per_race, setchg, per_period = [], [], 0, collections.defaultdict(lambda: [0, 0])
        band = collections.defaultdict(lambda: [0, 0])  # T-10 の単勝の帯ごとの (頭数, r>=1.5)
        for r in both:
            w10, w30 = r["tp"]["T10"]["win"], r["tp"]["T30"]["win"]
            if set(w10) != set(w30):
                setchg += 1
            cur = []
            for num, (o, p) in w10.items():
                if 10.0 <= o <= 50.0 and num in w30:
                    cur.append(p / w30[num][1])
                    b = "10-20" if o < 20 else ("20-30" if o < 30 else "30-50")
                    band[b][0] += 1
                    band[b][1] += cur[-1] >= 1.5
            rs += cur
            per_race.append(cur)
            pp = period_of(r["date"])
            per_period[pp][0] += 1
            per_period[pp][1] += any(x >= 1.5 for x in cur)
        d = {"races_flat_T10": n_t10, "races_T30_missing_strict": sum(1 for r in pop if r["tp"]["T10"]["strict"] and not r["tp"]["T30"]["strict"]),
             "races_T30_missing_loose": sum(1 for r in pop if r["tp"]["T10"]["strict"] and not r["tp"]["T30"]["loose"]),
             "races_both": len(both), "races_liveset_changed_T30_T10": setchg, "horses_10to50": len(rs),
             "races_with_10to50": sum(1 for c in per_race if c), "r_dec": q(rs, [1, 5] + DEC + [95, 99]),
             "r_max": round(max(rs), 3) if rs else None}
        for th in (1.3, 1.5, 2.0):
            d[f"r_ge{th}"] = {"horses": sum(1 for x in rs if x >= th), "races_ge1": sum(1 for c in per_race if any(x >= th for x in c))}
        d["r_le_1/1.5"] = {"horses": sum(1 for x in rs if x <= 1 / 1.5)}
        d["by_period_races_r_ge1.5"] = {k: {"races": v[0], "with": v[1]} for k, v in sorted(per_period.items())}
        d["by_T10_odds_band_r_ge1.5"] = {k: {"horses": v[0], "r_ge1.5": v[1]} for k, v in sorted(band.items())}
        # 緩い窓(T-30 の行が 10 分以内)での r>=1.5
        both_l = [r for r in pop if r["tp"]["T10"]["strict"] and r["tp"]["T30"]["loose"]]
        if minheads:
            both_l = [r for r in both_l if len(r["tp"]["T10"]["win"]) >= minheads]
        cnt_h = cnt_r = 0
        for r in both_l:
            w10, w30 = r["tp"]["T10"]["win"], r["tp"]["T30"]["win"]
            c = [p / w30[n][1] for n, (o, p) in w10.items() if 10.0 <= o <= 50.0 and n in w30]
            cnt_h += sum(1 for x in c if x >= 1.5)
            cnt_r += any(x >= 1.5 for x in c)
        d["loose_window_r_ge1.5"] = {"races_both": len(both_l), "horses": cnt_h, "races_ge1": cnt_r}
        out2[label] = d
    J["h2"] = out2
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(J, fh, ensure_ascii=False, indent=1)
    print(json.dumps({k: J[k] for k in ("elapsed_sec", "files", "read")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
