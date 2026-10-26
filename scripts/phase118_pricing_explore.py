"""phase118 隣の組の馬連・3連複の値付け(H094、#36)と、レースの種類ごとの穴バイアス(H095)。読み取りのみ・ネットワークなし。
(reports/phase118_pricing_explore_design.md、Stage 1 探索、α なし、開発の再使用、確定の払戻)

- H094: 隣の組(馬番の順の差 1)対 far(どの 2 頭も差 5 以上)。見込み = 市場 q の Harville(λ なし、phase92 と同じ)。
  馬連 = 2 頭が 1・2 着、3連複 = 3 頭が 3着内。帯(見込みの 5 分位)でそろえた回収率の差(開催日ブロック 10,000 回、phase92 の matched と同じ形)。
- H095: 種類ごとの「複勝の回収率(1〜3 番人気) − 複勝の回収率(8 番人気以下)」。区間は開催日ブロックの線形化(サンドイッチ)の正規近似。
  「全体の半分以下かつ区間が全体の点推定と重ならない」種類の数 k を、種類のラベルの置換 500 回の帰無分布と比べる。
- 使い方: python scripts/phase118_pricing_explore.py --counts / --run(1 回だけ、reports/phase118_logs/explore.json)
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import horse_aptitude as ha  # noqa: E402
import market_lore_check as ml  # noqa: E402
import nar_bias_check as nbc  # noqa: E402
import phase83_lore_explore as le  # noqa: E402
import phase86_formation_market as p86  # noqa: E402
import phase87_front_bias as p87  # noqa: E402
import phase92_adjacent_pairs as p92  # noqa: E402
import track_bias_check as tb  # noqa: E402
from h003_content_check import class_of_fixed  # noqa: E402

LOG = ROOT / "reports" / "phase118_logs"
OUT, COUNTS = LOG / "explore.json", LOG / "counts.json"
JRA_PERIOD, NAR_PERIOD, NAR_UNTIL = p87.JRA_PERIOD, p86.PERIOD, p86.UNTIL
NAR_OUT_OF_FIT = ("2025-07-01", "2026-06-30")  # 地方の市場の推定期間(2023-10〜2025-06)の外(副)
FAR = p92.FAR  # 5
N_BANDS = p92.N_BANDS  # 5
N_BOOT_H094, N_PERM, SEED = 10_000, 500, 0
HI_POP, LO_POP = 3, 8  # 1〜3 番人気 / 8 番人気以下
MIN_LOW = 300  # 人気薄の側の頭数の下限(未満は区間を出さない)
HEAD_BANDS_JRA = ((0, 10, "<=10"), (11, 14, "11-14"), (15, 99, "15+"))
HEAD_BANDS_NAR = ((0, 10, "<=10"), (11, 12, "11-12"), (13, 99, "13+"))
MIN_RUNNERS = 5


# ---- 確率(テストあり) --------------------------------------------------------------------------
def order_tensor(q: np.ndarray) -> np.ndarray:
    """Harville: t[i, j, k] = i が 1 着・j が 2 着・k が 3 着の確率(同じ馬を含む所は 0)。"""
    n = len(q)
    a = q[:, None, None]
    b = q[None, :, None] / np.maximum(1 - q[:, None, None], 1e-9)
    c = q[None, None, :] / np.maximum(1 - q[:, None, None] - q[None, :, None], 1e-9)
    t = a * b * c
    idx = np.arange(n)
    t[idx, idx, :] = 0
    t[idx, :, idx] = 0
    t[:, idx, idx] = 0
    return t


def quinella_prob(q: np.ndarray) -> np.ndarray:
    """2 頭が 1・2 着(どちらの順でも)の確率の行列(対称、対角 0)。"""
    a = q[:, None] * q[None, :] / np.maximum(1 - q[:, None], 1e-9)
    m = a + a.T
    np.fill_diagonal(m, 0.0)
    return m


def trio_prob(q: np.ndarray) -> np.ndarray:
    """3 頭が 3着内(順不同)の確率 T[i, j, k](対称)。"""
    t = order_tensor(q)
    return t + t.transpose(0, 2, 1) + t.transpose(1, 0, 2) + t.transpose(1, 2, 0) + t.transpose(2, 0, 1) + t.transpose(2, 1, 0)


def pair_gap_kind(i: int, j: int) -> str | None:
    g = abs(j - i)
    return "adj" if g == 1 else ("far" if g >= FAR else None)


def trio_kind(i: int, j: int, k: int) -> str:
    """adj = 隣の組を 1 つ以上含む / far = どの 2 頭も差 5 以上 / mid = それ以外(隣は含まない)。"""
    gaps = (j - i, k - j, k - i)
    if min(gaps) == 1:
        return "adj"
    if min(gaps) >= FAR:
        return "far"
    return "mid"


def head_band(n: int, bands) -> str:
    for lo, hi, nm in bands:
        if lo <= n <= hi:
            return nm
    return bands[-1][2]


def class3(conditions: str | None, name: str | None) -> str:
    c = class_of_fixed(conditions, name)
    return "新馬未勝利" if c in ("新馬", "未勝利") else ("オープン" if c == "オープン" else "1-3勝")


def race_type(region: str, surface: str | None, conditions: str | None, name: str | None, heads: int, track: str | None, dist: int | None) -> str:
    if region == "jra":
        return f"{surface}|{class3(conditions, name)}|{head_band(heads, HEAD_BANDS_JRA)}"
    return f"{track}|{head_band(heads, HEAD_BANDS_NAR)}|{'<=1400' if (dist or 0) <= 1400 else '1401+'}"


def pop_ranks(odds: list[float], numbers: list[int]) -> list[int]:
    order = sorted(range(len(odds)), key=lambda i: (odds[i], numbers[i]))
    out = [0] * len(odds)
    for rank, i in enumerate(order, 1):
        out[i] = rank
    return out


# ---- H094 の行 ------------------------------------------------------------------------------
def combo_rows(r: ha.RaceRec, pays: dict[tuple[str, str], int] | None, have: set[str]) -> tuple[list[dict], list[dict]]:
    """1 レースの (馬連の組の行, 3連複の組の行)。行 = {date, kind, exp, obs, pay}。払戻の記録が無い券種は pay None。"""
    if len(r.runners) < MIN_RUNNERS:
        return [], []
    fin = {x.number: x.finish for x in r.runners if x.finish is not None}
    top3 = {n for n, f in fin.items() if f <= 3}
    top2 = {n for n, f in fin.items() if f <= 2}
    if len(top3) != 3 or len(top2) != 2:
        return [], []
    rs = sorted(r.runners, key=lambda x: x.number)
    q = np.array([x.q for x in rs])
    nums = [x.number for x in rs]
    Q, T = quinella_prob(q), trio_prob(q)
    pairs, trios = [], []
    hq, ht = "馬連" in have, "3連複" in have
    for i, j in combinations(range(len(rs)), 2):
        kind = pair_gap_kind(i, j)
        if kind is None:
            continue
        both = nums[i] in top2 and nums[j] in top2
        pay = None if not hq else ((pays or {}).get(("馬連", f"{nums[i]}-{nums[j]}"), 0) if both else 0)
        pairs.append({"date": r.date, "kind": kind, "exp": float(Q[i, j]), "obs": float(both), "pay": pay})
    for i, j, k in combinations(range(len(rs)), 3):
        kind = trio_kind(i, j, k)
        all3 = nums[i] in top3 and nums[j] in top3 and nums[k] in top3
        pay = None if not ht else ((pays or {}).get(("3連複", f"{nums[i]}-{nums[j]}-{nums[k]}"), 0) if all3 else 0)
        trios.append({"date": r.date, "kind": kind, "exp": float(T[i, j, k]), "obs": float(all3), "pay": pay})
    return pairs, trios


def H094_summary(rows: list[dict], rng_fn, n_boot: int = N_BOOT_H094) -> dict:
    """隣 − far(帯でそろえた回収率の差と、実際 − 見込みの差)。副: 隣 − mid(3連複だけ)。年ごとの向き。"""
    by = defaultdict(list)
    for x in rows:
        by[x["kind"]].append(x)
    adj, far = by["adj"], by["far"]
    if not adj or not far:
        return {"n_adj": len(adj), "n_far": len(far)}
    edges = p92.band_edges(adj + far)
    out = {"n_adj": len(adj), "n_far": len(far), "band_edges": [float(v) for v in edges],
           "roi_matched(主)": p92.matched(adj, far, edges, rng_fn(), n_boot, value="roi"),
           "excess_matched": p92.matched(adj, far, edges, rng_fn(), n_boot),
           "roi_plain": p92.roi_diff(adj, far, rng_fn(), 2_000),
           "roi_by_year": {y: p92.matched([x for x in adj if x["date"][:4] == y], [x for x in far if x["date"][:4] == y], edges, rng_fn(), 300,
                                          value="roi").get("diff") for y in sorted({x["date"][:4] for x in adj})}}
    if by.get("mid"):
        out["roi_matched_vs_mid(副)"] = p92.matched(adj, by["mid"], edges, rng_fn(), 2_000, value="roi")
    return out


# ---- H095 ---------------------------------------------------------------------------------------
def race_H095(r: ha.RaceRec, rtype: str) -> tuple | None:
    """1 レースの (日付, 種類, n_hi, ret_hi, n_lo, ret_lo, win_hi, win_lo)。複勝の払戻の記録が無いレースは None。"""
    if not r.has_place_pay or not r.has_win_pay:
        return None
    pops = pop_ranks([x.odds for x in r.runners], [x.number for x in r.runners])
    n_hi = ret_hi = n_lo = ret_lo = w_hi = w_lo = 0.0
    for x, p in zip(r.runners, pops):
        pl, w = r.place_pay.get(x.number, 0) / 100.0, r.win_pay.get(x.number, 0) / 100.0
        if p <= HI_POP:
            n_hi += 1; ret_hi += pl; w_hi += w
        elif p >= LO_POP:
            n_lo += 1; ret_lo += pl; w_lo += w
    return (r.date, rtype, n_hi, ret_hi, n_lo, ret_lo, w_hi, w_lo)


def diff_se(day_sums: np.ndarray) -> tuple[float, float]:
    """day_sums: (日数, 4) = n_hi, ret_hi, n_lo, ret_lo の日ごとの合計。差 = ret_hi/n_hi − ret_lo/n_lo と、開催日ブロックの線形化の SE。"""
    N1, R1, N2, R2 = day_sums.sum(0)
    if N1 <= 0 or N2 <= 0:
        return float("nan"), float("nan")
    r1, r2 = R1 / N1, R2 / N2
    u = (day_sums[:, 1] - r1 * day_sums[:, 0]) / N1 - (day_sums[:, 3] - r2 * day_sums[:, 2]) / N2
    d = len(u)
    se = float(np.sqrt((u ** 2).sum() * d / max(d - 1, 1)))
    return float(r1 - r2), se


def H095_table(recs: list[tuple], types: np.ndarray, day_idx: np.ndarray, cols: tuple[int, ...]) -> dict[str, tuple[float, float, int, int]]:
    """種類 → (差, SE, n_hi, n_lo)。cols = 使う列(複勝: (2,3,4,5)、単勝: (2,6,4,7))。"""
    arr = np.array([[rc[c] for c in cols] for rc in recs], dtype=float)
    out = {}
    for t in np.unique(types):
        m = types == t
        days = np.unique(day_idx[m])
        ds = np.zeros((len(days), 4))
        np.add.at(ds, np.searchsorted(days, day_idx[m]), arr[m])
        diff, se = diff_se(ds)
        out[str(t)] = (diff, se, int(ds[:, 0].sum()), int(ds[:, 2].sum()))
    return out


def count_k(table: dict, overall: float) -> int:
    """全体の半分以下で、区間(±1.96 SE)の上端が全体の点推定より下にある種類の数(人気薄 300 頭以上だけ)。"""
    k = 0
    for diff, se, _nh, nl in table.values():
        if nl < MIN_LOW or not np.isfinite(diff):
            continue
        if diff <= overall / 2 and diff + 1.96 * se < overall:
            k += 1
    return k


def H095_summary(recs: list[tuple], rng, n_perm: int = N_PERM) -> dict:
    if not recs:
        return {"races": 0}
    days = sorted({rc[0] for rc in recs})
    dpos = {d: i for i, d in enumerate(days)}
    day_idx = np.array([dpos[rc[0]] for rc in recs])
    types = np.array([rc[1] for rc in recs])
    out = {"races": len(recs), "days": len(days)}
    for nm, cols in (("place", (2, 3, 4, 5)), ("win", (2, 6, 4, 7))):
        arr = np.array([[rc[c] for c in cols] for rc in recs], dtype=float)
        ds = np.zeros((len(days), 4))
        np.add.at(ds, day_idx, arr)
        od, ose = diff_se(ds)
        tbl = H095_table(recs, types, day_idx, cols)
        k = count_k(tbl, od)
        res = {"overall": {"diff": od, "se": se_or_none(ose), "ci95": [od - 1.96 * ose, od + 1.96 * ose],
                           "roi_hi": float(ds[:, 1].sum() / ds[:, 0].sum()), "roi_lo": float(ds[:, 3].sum() / ds[:, 2].sum())},
               "by_type": {t: {"diff": v[0], "se": se_or_none(v[1]), "ci95": [v[0] - 1.96 * v[1], v[0] + 1.96 * v[1]] if v[3] >= MIN_LOW else None,
                               "n_hi": v[2], "n_lo": v[3], "flag": bool(v[3] >= MIN_LOW and v[0] <= od / 2 and v[0] + 1.96 * v[1] < od)}
                           for t, v in sorted(tbl.items())},
               "k_observed": k}
        if nm == "place":
            ks = []
            for _ in range(n_perm):
                perm = types[rng.permutation(len(types))]
                ks.append(count_k(H095_table(recs, perm, day_idx, cols), od))
            ks = np.array(ks)
            res["k_null"] = {"mean": float(ks.mean()), "q95": float(np.quantile(ks, 0.95)), "max": int(ks.max()),
                             "p_ge_observed": float((ks >= k).mean()), "n_perm": n_perm}
            res["passes"] = bool(k > res["k_null"]["q95"])
        out[nm] = res
    return out


def se_or_none(v):
    return None if not np.isfinite(v) else float(v)


# ---- 読む --------------------------------------------------------------------------------------
def _payouts(conn, rids: set[str], bet_types=("馬連", "3連複")) -> tuple[dict, dict]:
    pays: dict[str, dict] = defaultdict(dict)
    have: dict[str, set] = defaultdict(set)
    q = ",".join("?" * len(bet_types))
    for rid, bt, comb, yen in conn.execute(f"SELECT race_id, bet_type, combination, payout_yen FROM payouts WHERE bet_type IN ({q})", bet_types):
        if rid in rids:
            key = (bt, str(comb).strip())
            pays[rid][key] = pays[rid].get(key, 0) + (yen or 0)  # 同着は足す
            have[rid].add(bt)
    return pays, have


def _meta(conn) -> dict:
    return {rid: (cond, name, hc) for rid, cond, name, hc in conn.execute("SELECT race_id, conditions, race_name, head_count FROM races")}


def build(region: str, conn, races: list[ha.RaceRec], period) -> dict:
    races_p = [r for r in races if period[0] <= r.date <= period[1]]
    pays, have = _payouts(conn, {r.race_id for r in races_p})
    meta = _meta(conn)
    pairs, trios, recs = [], [], []
    miss = Counter()
    for r in races_p:
        pr, tr = combo_rows(r, pays.get(r.race_id), have.get(r.race_id, set()))
        pairs.extend(pr); trios.extend(tr)
        for bt in ("馬連", "3連複"):
            if pr and bt not in have.get(r.race_id, set()):
                miss[bt] += 1
        cond, name, _hc = meta.get(r.race_id, (None, None, None))
        rt = race_type(region, r.surface, cond, name, len(r.runners), r.track, r.distance)
        rec = race_H095(r, rt)
        if rec is None:
            miss["複勝/単勝"] += 1
        else:
            recs.append(rec)
    return {"pairs": pairs, "trios": trios, "recs": recs, "races": len(races_p), "payout_missing": dict(miss),
            "max_date": max(r.date for r in races_p) if races_p else None}


def load_jra() -> dict:
    conn, races, _mk = ml.prepare(JRA_PERIOD[1], fixed_market=tb._market(tb.P37_MARKET, "market"))
    out = build("jra", conn, races, JRA_PERIOD)
    conn.close()
    return out


def load_nar() -> dict:
    conn, races, _dirs, _conds = nbc.load(NAR_PERIOD[1])
    ha.market(races, fit_period=le.NAR_FIT)
    out = build("nar", conn, races, NAR_PERIOD)
    out["period_hash"] = nbc.period_hash(conn, NAR_PERIOD)
    conn.close()
    return out


def counts_of(d: dict) -> dict:
    return {"races": d["races"], "pairs_by_kind": dict(Counter(x["kind"] for x in d["pairs"])),
            "trios_by_kind": dict(Counter(x["kind"] for x in d["trios"])),
            "pairs_with_pay": sum(1 for x in d["pairs"] if x["pay"] is not None), "trios_with_pay": sum(1 for x in d["trios"] if x["pay"] is not None),
            "payout_missing_races": d["payout_missing"], "H095_races": len(d["recs"]),
            "types": {t: n for t, n in sorted(Counter(rc[1] for rc in d["recs"]).items())},
            "types_low_ge_300": sum(1 for t, v in Counter({rc[1]: 0 for rc in d["recs"]}).items()
                                    if sum(rc[4] for rc in d["recs"] if rc[1] == t) >= MIN_LOW),
            "max_date": d["max_date"]}


def analyze(d: dict, extra_period=None) -> dict:
    rng_fn = lambda: np.random.default_rng(SEED)  # noqa: E731
    out = {"H094_quinella": H094_summary(d["pairs"], rng_fn), "H094_trio": H094_summary(d["trios"], rng_fn),
           "H095": H095_summary(d["recs"], np.random.default_rng(SEED))}
    if extra_period:
        sub = lambda rows: [x for x in rows if extra_period[0] <= x["date"] <= extra_period[1]]  # noqa: E731
        out["H094_out_of_fit(副)"] = {"period": list(extra_period), "quinella": H094_summary(sub(d["pairs"]), rng_fn, 2_000),
                                   "trio": H094_summary(sub(d["trios"]), rng_fn, 2_000)}
    return out


def code_hash() -> str:
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def run(counts_only: bool = False) -> dict:
    t0 = time.time()
    LOG.mkdir(parents=True, exist_ok=True)
    if not counts_only and OUT.exists():
        raise RuntimeError(f"{OUT} があるので止める(1 回だけ)")
    jra, nar = load_jra(), load_nar()
    if (jra["max_date"] or "") > JRA_PERIOD[1] or (nar["max_date"] or "") > NAR_PERIOD[1]:
        raise RuntimeError("期間の外を読んだ")
    base = {"commit": ml.git_head(), "code_sha256": code_hash(), "nar_period_hash": nar["period_hash"],
            "loaded": {"jra_max_date": jra["max_date"], "nar_max_date": nar["max_date"]},
            "counts": {"jra": counts_of(jra), "nar": counts_of(nar)}}
    if counts_only:
        base["seconds"] = round(time.time() - t0, 1)
        COUNTS.write_text(json.dumps(base, ensure_ascii=False, indent=1), encoding="utf-8")
        return base
    base["results"] = {"jra": analyze(jra), "nar": analyze(nar, NAR_OUT_OF_FIT)}
    base["seconds"] = round(time.time() - t0, 1)
    OUT.write_text(json.dumps(base, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return base


if __name__ == "__main__":
    if "--counts" in sys.argv:
        res = run(counts_only=True)
        print(json.dumps({k: res[k] for k in ("counts", "loaded", "seconds")}, ensure_ascii=False, indent=1))
    elif "--run" in sys.argv:
        res = run()
        print(json.dumps({"seconds": res["seconds"], "commit": res["commit"]}, ensure_ascii=False))
    else:
        print(__doc__)
