"""地方競馬の条件・騎手の検証(reports/phase26_nar_conditions_design.md v2)。

- keiba_nar.db を読み取り専用。keiba.db も読み取り専用(中央との行き来の確認だけ)。2026-07-01 以降は読まない。
- 前半(2025-11〜2026-02)で選び、後半(2026-03〜06)で1回だけ確かめる。
- 見込み = 確定単勝オッズ → Harville → 場ごと・頭数の区分つきのロジスティック補正(採点だけにオッズを使う)。

使い方: python scripts/nar_conditions.py
"""

from __future__ import annotations

import json
import sqlite3
import sys
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import undervalued_factors as uf  # noqa: E402
from jockey_lore import bh  # noqa: E402
from keiba_ai.features import _RECENT_FORM_WINDOW, _normalized_position_score  # noqa: E402
from keiba_ai.probabilities import compute_finish_probabilities, fit_place_lambdas  # noqa: E402

NAR_DB = ROOT / "keiba_nar.db"
JRA_DB = ROOT / "keiba.db"
HIST_FROM, LAST = "2025-10-01", "2026-06-30"  # 2026-07-01 以降は読まない(地方モデルの合否用)
FIRST = ("2025-11-01", "2026-02-28")
SECOND = ("2026-03-01", "2026-06-30")
BANEI = "65"
MIN_HEAD = 5
CONDS = ("F1", "F3", "F4", "F5", "F6", "F7", "F8")  # F2・F9・F10 は事前に除く(設計 3章・8章)
MIN_COND_N = 300
MIN_JOCKEY_RIDES = 300
JOCKEY_SCORE_MIN = 20
N_BOOT = 10_000
OUT_DIR = ROOT / "reports" / "phase26_logs"


@dataclass
class NRow:
    race_id: str
    date: str
    track: str
    hc_bucket: int  # 0: 5〜7頭, 1: 8〜11頭, 2: 12頭以上
    horse_id: str
    jockey: str | None
    pop: int
    odds: float
    q: float
    h3: float
    win: int
    top3: int
    place_payout: float
    jra_between: bool
    factors: dict = field(default_factory=dict)
    exp_win: float = 0.0
    exp_raw: float = 0.0  # uf.analyze が使う名前(ここでは補正後の3着内率を入れる)


def hc_bucket(n: int) -> int:
    return 0 if n <= 7 else 1 if n <= 11 else 2


def jra_dates(path: Path = JRA_DB) -> dict[str, list[str]]:
    if not path.exists():
        return {}
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    out = defaultdict(list)
    for hid, d in conn.execute("SELECT e.horse_id, r.date FROM entries e JOIN races r USING(race_id) WHERE e.horse_id IS NOT NULL"):
        if d:
            out[hid].append(d)
    for v in out.values():
        v.sort()
    return out


def ran_in_jra_between(dates: list[str] | None, start: str, end: str) -> bool:
    """start(地方の前走の日)と end(今回の日)の間に中央の出走があるか(両端は含まない)。"""
    if not dates:
        return False
    i = bisect_right(dates, start)
    return i < len(dates) and dates[i] < end


def judge_nar(cur: dict, hist: list[uf.Run], jn, jp, ctx) -> dict:
    """phase23 の判定を使い、地方用に F3(計4走)・F8(jockey_id と騎乗数の下限)を直し、F2・F9・F10 を外す。"""
    f = uf.judge(cur, hist, jn, jp, ctx)
    if len(hist) < 4:
        f["F3"] = None
    return {k: f[k] for k in CONDS}


def load(ctx: dict, jra: dict) -> tuple[list[NRow], list, list]:
    conn = sqlite3.connect(f"file:{NAR_DB}?mode=ro", uri=True)
    races = conn.execute("SELECT race_id, date, track_code, surface, distance_m, track_condition FROM races "
                         "WHERE date BETWEEN ? AND ? AND substr(race_id,5,2) <> ? ORDER BY date, race_id",
                         (HIST_FROM, LAST, BANEI)).fetchall()
    pays = defaultdict(dict)
    for rid, comb, yen in conn.execute("SELECT race_id, combination, payout_yen FROM payouts WHERE bet_type='複勝'"):
        pays[rid][comb] = yen
    history: dict[str, list[uf.Run]] = defaultdict(list)
    jhist: dict[str, list[float]] = defaultdict(list)
    rows, lam_races, jdiffs = [], [], []

    def jscore(jid):
        h = jhist.get(jid) if jid else None
        if not h or len(h) < JOCKEY_SCORE_MIN:
            return None
        w = h[-_RECENT_FORM_WINDOW:]
        return sum(w) / len(w)

    for rid, d, tc, surface, dist, cond in races:
        ents = conn.execute("SELECT horse_id, horse_number, post_position, jockey_id, weight_carried, finish_position, "
                            "passing_order, final_3f, win_odds, popularity FROM entries WHERE race_id=?", (rid,)).fetchall()
        runners = [e for e in ents if e[8] and e[0]]
        if len(runners) < 2:
            continue
        hc = len(runners)
        tc = tc or rid[4:6]
        course = (tc, surface, dist)
        f3s = sorted(e[7] for e in runners if e[7] is not None)
        scoring = d >= FIRST[0] and hc >= MIN_HEAD
        inv = {e[0]: 1.0 / e[8] for e in runners}
        s = sum(inv.values())
        q = {k: v / s for k, v in inv.items()}
        fp = compute_finish_probabilities(q, *ctx.get("lam", (1.0, 1.0)))
        h3 = fp.top3 if fp.top3 is not None else fp.top2
        pop_by_odds = {e[0]: i + 1 for i, e in enumerate(sorted(runners, key=lambda e: e[8]))}
        order = [e[0] for e in sorted(runners, key=lambda e: e[5] or 99) if e[5]]
        if scoring and len(order) >= 3:
            lam_races.append((q, order[:3]))
        for e in runners:
            hid, num, waku, jid, w, fin, passing, f3, odds, pop = e
            hist = history.get(hid)
            if scoring and hist:
                curd = {"surface": surface, "distance": dist, "condition": cond, "weight": w, "jockey": jid, "waku": waku}
                jn, jp = jscore(jid), jscore(hist[-1].jockey)
                if jid and hist[-1].jockey and jid != hist[-1].jockey and jn is not None and jp is not None:
                    jdiffs.append((d, jn - jp))
                row = NRow(rid, d, tc, hc_bucket(hc), hid, jid, pop or pop_by_odds[hid], odds, q[hid], h3[hid],
                           int(fin == 1), int(bool(fin) and fin <= 3),
                           (pays[rid].get(str(num), 0) or 0) / 100.0 if rid in pays else float("nan"),
                           ran_in_jra_between(jra.get(hid), hist[-1].date, d))
                row.factors = judge_nar(curd, hist, jn, jp, ctx)
                rows.append(row)
        for e in runners:
            hid, num, waku, jid, w, fin, passing, f3, odds, pop = e
            rank = (1 + sum(1 for x in f3s if x < f3)) if f3 is not None else None
            history[hid].append(uf.Run(d, surface, dist, cond, fin, hc, rank, None, w, jid, waku, course))
            if jid:
                jhist[jid].append(_normalized_position_score(fin or hc, hc))
    return rows, lam_races, jdiffs


def fit_logistic_x(X: np.ndarray, y: np.ndarray) -> np.ndarray:
    w = np.zeros(X.shape[1])
    w[1] = 1.0
    for _ in range(60):
        p = 1 / (1 + np.exp(-X @ w))
        h = X.T @ (X * (p * (1 - p))[:, None]) + 1e-9 * np.eye(X.shape[1])
        step = np.linalg.solve(h, X.T @ (y - p))
        w += step
        if np.abs(step).max() < 1e-10:
            break
    return w


def design(x: np.ndarray, bucket: np.ndarray) -> np.ndarray:
    z = np.log(np.clip(x, 1e-6, 1 - 1e-6) / (1 - np.clip(x, 1e-6, 1 - 1e-6)))
    return np.column_stack([np.ones_like(z), z, bucket == 1, bucket == 2]).astype(float)


def calibrate(rows: list[NRow]) -> dict:
    """場ごとに、勝率・3着内率それぞれ logit(p) = a + b·logit(x) + 頭数の区分 を当てはめ、各行の見込みを入れる。"""
    by_track = defaultdict(list)
    for i, r in enumerate(rows):
        by_track[r.track].append(i)
    params = {}
    for tc, idx in by_track.items():
        rs = [rows[i] for i in idx]
        b = np.array([r.hc_bucket for r in rs])
        out = {}
        for name, x, y in (("win", np.array([r.q for r in rs]), np.array([r.win for r in rs], float)),
                           ("top3", np.array([r.h3 for r in rs]), np.array([r.top3 for r in rs], float))):
            X = design(x, b)
            keep = [0, 1] + [j for j in (2, 3) if X[:, j].sum() >= 50]  # 件数の少ない区分は項を入れない
            w = fit_logistic_x(X[:, keep], y)
            p = 1 / (1 + np.exp(-X[:, keep] @ w))
            out[name] = (keep, w.tolist())
            for r, v in zip(rs, p):
                if name == "win":
                    r.exp_win = float(v)
                else:
                    r.exp_raw = float(max(v, r.exp_win))
        params[tc] = out
    return params


def in_period(rows, period):
    return [r for r in rows if period[0] <= r.date <= period[1]]


def conditions(rows: list[NRow]) -> dict:
    first, second = in_period(rows, FIRST), in_period(rows, SECOND)
    exp1 = np.array([r.exp_raw for r in first])
    deciles = np.quantile(exp1, np.linspace(0.1, 0.9, 9))
    r1 = uf.analyze(first, exp1, deciles)
    eligible = {f: r1[f]["p_two_sided"] for f in CONDS if r1[f].get("n", 0) >= MIN_COND_N}
    chosen = uf.holm(eligible)
    exp2 = np.array([r.exp_raw for r in second])
    r2 = uf.analyze(second, exp2, deciles, seed=1)
    confirm = {}
    for f, ok in chosen.items():
        if ok:
            sign = np.sign(r1[f]["excess"])
            lo, hi = r2[f]["excess_ci95"]
            confirm[f] = bool(r2[f]["n"] and ((sign > 0 and lo > 0) or (sign < 0 and hi < 0)))
    unknown = {f: {"first": sum(1 for r in first if r.factors.get(f) is None),
                   "second": sum(1 for r in second if r.factors.get(f) is None)} for f in CONDS}
    sens = {}
    for name, part in (("first", first), ("second", second)):
        keep = [r for r in part if not r.jra_between]
        e = np.array([r.exp_raw for r in keep])
        sens[f"{name}_no_jra_between"] = {f: v.get("excess_ci95") for f, v in uf.analyze(keep, e, deciles).items() if f in CONDS}
        e_all = np.array([r.exp_raw for r in part])
        sens[f"{name}_horse_cluster"] = {f: v.get("excess_ci95") for f, v in uf.analyze(part, e_all, deciles, cluster="horse").items() if f in CONDS}
        idx = uf.cap_per_horse(part)
        sens[f"{name}_cap3"] = {f: v.get("excess_ci95") for f, v in uf.analyze([part[i] for i in idx], e_all[idx], deciles).items() if f in CONDS}
    return {"first": {f: r1[f] for f in CONDS}, "holm_first": chosen, "second": {f: r2[f] for f in CONDS},
            "confirmed": confirm, "unknown_counts": unknown, "sensitivity": sens}


SLICES = {"all": lambda r: True, "ninki": lambda r: r.pop <= 3, "ana": lambda r: r.pop >= 6}


def jockey_test(rows: list[NRow], jid: str, slice_name: str, rng) -> dict:
    """対象騎手と、同じ場・同じ区分の他の騎手の超過3着内率の差(場は対象騎手の騎乗数で重みづけ)。"""
    sl = SLICES[slice_name]
    dates = sorted({r.date for r in rows})
    pos = {d: i for i, d in enumerate(dates)}
    tgt = [r for r in rows if r.jockey == jid and sl(r)]
    tracks = sorted({r.track for r in tgt})
    tix = {t: i for i, t in enumerate(tracks)}
    nb, nt = len(dates), len(tracks)
    arr = np.zeros((nb, nt * 4))
    exp_events = 0.0
    n_ctrl = 0
    for r in rows:
        if r.track not in tix or not sl(r) or r.jockey is None:
            continue
        res = r.top3 - r.exp_raw
        j = tix[r.track]
        if r.jockey == jid:
            arr[pos[r.date], j * 4] += res
            arr[pos[r.date], j * 4 + 1] += 1
            exp_events += r.exp_raw
        else:
            arr[pos[r.date], j * 4 + 2] += res
            arr[pos[r.date], j * 4 + 3] += 1
            n_ctrl += 1

    def diff(tot):
        tot = np.atleast_2d(tot)
        rt, nt_, rc, nc = (tot[:, j::4] for j in range(4))
        w = nt_ / np.maximum(nt_.sum(1, keepdims=True), 1)
        return (w * (rt / np.maximum(nt_, 1) - rc / np.maximum(nc, 1))).sum(1)

    n = len(tgt)
    out = {"jockey": jid, "slice": slice_name, "n": n, "n_control": n_ctrl, "expected_events": exp_events,
           "tracks": tracks}
    if n == 0:
        return out
    out.update(actual=float(np.mean([r.top3 for r in tgt])), expected=float(np.mean([r.exp_raw for r in tgt])),
               diff=float(diff(arr.sum(0))[0]))
    win = np.array([r.win for r in tgt], float)
    out["win_roi"] = float((win * np.array([r.odds for r in tgt])).mean())
    pv = np.array([r.place_payout for r in tgt])
    out["place_roi"] = float(np.nanmean(pv)) if np.isfinite(pv).any() else None
    out["eligible"] = bool(n >= 50 and exp_events >= 10 and n_ctrl >= 50)
    if out["eligible"]:
        d = diff(uf.bootstrap(arr, rng, N_BOOT))
        out["ci95"] = [float(np.quantile(d, 0.025)), float(np.quantile(d, 0.975))]
        out["p_two_sided"] = float(min(1.0, 2 * min((d <= 0).mean(), (d >= 0).mean())))
    return out


def jockeys(rows: list[NRow]) -> dict:
    first, second = in_period(rows, FIRST), in_period(rows, SECOND)
    counts = defaultdict(int)
    for r in rows:
        if r.jockey:
            counts[r.jockey] += 1
    targets = sorted(j for j, c in counts.items() if c >= MIN_JOCKEY_RIDES)
    rng = np.random.default_rng(0)
    res1 = {(j, s): jockey_test(first, j, s, rng) for j in targets for s in SLICES}
    sel = {}
    for group in (("all",), ("ninki", "ana")):  # 主(全騎乗)と探索(人気馬・穴馬)は別に BH
        p = {f"{j}|{s}": v["p_two_sided"] for (j, s), v in res1.items() if s in group and v.get("eligible")}
        sel.update(bh(p))
    rng2 = np.random.default_rng(1)
    confirmed = {}
    res2 = {}
    for key, ok in sel.items():
        if not ok:
            continue
        j, s = key.split("|")
        r2 = jockey_test(second, j, s, rng2)
        res2[key] = r2
        sign = np.sign(res1[(j, s)]["diff"])
        ci = r2.get("ci95")
        confirmed[key] = bool(ci and ((sign > 0 and ci[0] > 0) or (sign < 0 and ci[1] < 0)))
    return {"targets": len(targets), "first": {f"{j}|{s}": v for (j, s), v in res1.items()}, "bh_first": sel,
            "second": res2, "confirmed": confirmed}


CONFIRM = {"05670": -1, "a0258": +1, "05598": -1, "05590": +1, "a05e0": +1, "05524": -1, "05559": +1, "a05df": -1,
           "05669": -1, "05488": +1, "05411": +1}  # 設計 10章(前半の全騎乗で名目上 p < 0.05、向きは前半の向き)


def fixed_track_diff(rows, jid, weights: dict[str, float], exclude_horses: set, cluster: str, rng, n_boot: int) -> dict:
    """前半に固定した場と重みで、後半の「対象騎手 − 同じ場の他の騎手」の超過3着内率の差。"""
    tracks = sorted(weights)
    tix = {t: i for i, t in enumerate(tracks)}
    if cluster == "date":
        keys = sorted({r.date for r in rows})
        pos = {k: i for i, k in enumerate(keys)}
        key_of = lambda r: r.date  # noqa: E731
    else:
        keys = sorted({r.horse_id for r in rows})
        pos = {k: i for i, k in enumerate(keys)}
        key_of = lambda r: r.horse_id  # noqa: E731
    arr = np.zeros((len(keys), len(tracks) * 4))
    n = 0
    for r in rows:
        if r.track not in tix or r.jockey is None:
            continue
        j = tix[r.track]
        res = r.top3 - r.exp_raw
        if r.jockey == jid:
            if r.horse_id in exclude_horses:
                continue
            arr[pos[key_of(r)], j * 4] += res
            arr[pos[key_of(r)], j * 4 + 1] += 1
            n += 1
        else:
            arr[pos[key_of(r)], j * 4 + 2] += res
            arr[pos[key_of(r)], j * 4 + 3] += 1
    w = np.array([weights[t] for t in tracks])

    def diff(tot):
        tot = np.atleast_2d(tot)
        rt, nt_, rc, nc = (tot[:, j::4] for j in range(4))
        has = nt_ > 0
        ww = np.where(has, w, 0.0)
        ww = ww / np.maximum(ww.sum(1, keepdims=True), 1e-12)
        return (ww * (rt / np.maximum(nt_, 1) - rc / np.maximum(nc, 1))).sum(1)

    out = {"n": n}
    if n < 50:
        return out
    out["diff"] = float(diff(arr.sum(0))[0])
    d = diff(uf.bootstrap(arr, rng, n_boot))
    out["ci95"] = [float(np.quantile(d, 0.025)), float(np.quantile(d, 0.975))]
    return out


def confirm(rows: list[NRow]) -> dict:
    first, second = in_period(rows, FIRST), in_period(rows, SECOND)
    rng = np.random.default_rng(1)  # jockey_id の順に回す
    res = {}
    for jid in sorted(CONFIRM):
        mine = [r for r in first if r.jockey == jid]
        cnt = defaultdict(int)
        for r in mine:
            cnt[r.track] += 1
        weights = {t: c / len(mine) for t, c in cnt.items()}  # 場と重みは前半に固定
        main = fixed_track_diff(second, jid, weights, set(), "date", np.random.default_rng(0), 1)  # 点推定と件数
        r = {"sign": CONFIRM[jid], "weights": weights, "main": main, "p_one_sided": 1.0}  # 件数不足は「再現せず」
        if "diff" in main:
            d = _boot_diffs(second, jid, weights, rng)
            main["ci95"] = [float(np.quantile(d, 0.025)), float(np.quantile(d, 0.975))]
            opp = (d <= 0).sum() if r["sign"] > 0 else (d >= 0).sum()
            r["p_one_sided"] = float((opp + 1) / (len(d) + 1))  # 片側(前半の向き)、下限 1/(B+1)
        res[jid] = r
    holm = uf.holm({j: res[j]["p_one_sided"] for j in CONFIRM})
    for jid in CONFIRM:
        first_horses = {r.horse_id for r in first if r.jockey == jid}
        res[jid]["holm_pass"] = bool(holm[jid] and np.sign(res[jid]["main"].get("diff", 0)) == res[jid]["sign"])
        res[jid]["sens_exclude_first_horses"] = fixed_track_diff(second, jid, res[jid]["weights"], first_horses, "date",
                                                                 np.random.default_rng(2), N_BOOT)
        res[jid]["sens_horse_cluster"] = fixed_track_diff(second, jid, res[jid]["weights"], set(), "horse",
                                                          np.random.default_rng(3), 1_000)
    return res


def _boot_diffs(rows, jid, weights, rng) -> np.ndarray:
    """fixed_track_diff と同じ計算で、ブートストラップの差の分布を返す(片側 p 用)。"""
    tracks = sorted(weights)
    tix = {t: i for i, t in enumerate(tracks)}
    keys = sorted({r.date for r in rows})
    pos = {k: i for i, k in enumerate(keys)}
    arr = np.zeros((len(keys), len(tracks) * 4))
    for r in rows:
        if r.track not in tix or r.jockey is None:
            continue
        j = tix[r.track]
        res = r.top3 - r.exp_raw
        c = 0 if r.jockey == jid else 2
        arr[pos[r.date], j * 4 + c] += res
        arr[pos[r.date], j * 4 + c + 1] += 1
    w = np.array([weights[t] for t in tracks])
    tot = uf.bootstrap(arr, rng, N_BOOT)
    rt, nt_, rc, nc = (tot[:, j::4] for j in range(4))
    ww = np.where(nt_ > 0, w, 0.0)
    ww = ww / np.maximum(ww.sum(1, keepdims=True), 1e-12)
    return (ww * (rt / np.maximum(nt_, 1) - rc / np.maximum(nc, 1))).sum(1)


def main_confirm() -> None:
    jra = jra_dates()
    rows, lam_races, jdiffs = load({}, jra)
    lam = fit_place_lambdas(lam_races)
    th = float(np.quantile([d for dd, d in jdiffs if dd <= LAST], 0.75)) if jdiffs else None
    rows, _, _ = load({"lam": lam, "jockey_threshold": th}, jra)
    calibrate(rows)
    res = confirm(rows)
    names = dict(sqlite3.connect(f"file:{NAR_DB}?mode=ro", uri=True).execute(
        "SELECT jockey_id, max(jockey_name) FROM entries WHERE jockey_id IS NOT NULL GROUP BY 1").fetchall())
    (OUT_DIR / "confirm.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print("| 騎手 | 前半の向き | 後半 件数 | 後半 差(95%区間) | 片側 p | Holm | 前半の馬を除く | 馬ごとの区間 |")
    print("|---|---|---|---|---|---|---|---|")
    fmt = lambda m: f"{m['diff']:+.1%} ({m['ci95'][0]:+.1%}〜{m['ci95'][1]:+.1%})" if "ci95" in m else f"件数不足({m['n']})"  # noqa: E731
    for jid in sorted(CONFIRM, key=lambda j: res[j]["p_one_sided"]):
        r = res[jid]
        print(f"| {names.get(jid, jid)} | {'+' if r['sign'] > 0 else '−'} | {r['main']['n']} | {fmt(r['main'])} | {r['p_one_sided']:.4f} | "
              f"{'○' if r['holm_pass'] else '×'} | {fmt(r['sens_exclude_first_horses'])} | {fmt(r['sens_horse_cluster'])} |")


def main() -> None:
    if "--confirm" in sys.argv[1:]:
        main_confirm()
        return
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    jra = jra_dates()
    rows, lam_races, jdiffs = load({}, jra)
    lam = fit_place_lambdas(lam_races)
    th = float(np.quantile([d for dd, d in jdiffs if dd <= LAST], 0.75)) if jdiffs else None
    rows, _, _ = load({"lam": lam, "jockey_threshold": th}, jra)
    params = calibrate(rows)
    check = {"mean_exp_top3": float(np.mean([r.exp_raw for r in rows])), "mean_top3": float(np.mean([r.top3 for r in rows])),
             "mean_exp_win": float(np.mean([r.exp_win for r in rows])), "mean_win": float(np.mean([r.win for r in rows])),
             "rows": len(rows), "max_date": max(r.date for r in rows), "jra_between": sum(r.jra_between for r in rows)}
    cres = conditions(rows)
    jres = jockeys(rows)
    names = dict(sqlite3.connect(f"file:{NAR_DB}?mode=ro", uri=True).execute(
        "SELECT jockey_id, max(jockey_name) FROM entries WHERE jockey_id IS NOT NULL GROUP BY 1").fetchall())
    out = {"meta": {"lam": list(lam), "jockey_threshold": th, "check": check, "calibration": params},
           "conditions": cres, "jockeys": jres, "jockey_names": names}
    (OUT_DIR / "result.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(check, ensure_ascii=False))
    print("\n① 条件(前半で選び、後半で確かめる)")
    print("| # | 条件 | 前半 件数 | 前半 超過(95%区間) | p | Holm | 後半 件数 | 後半 超過(95%区間) | 確認 |")
    print("|---|---|---|---|---|---|---|---|---|")
    for f in CONDS:
        a, b = cres["first"][f], cres["second"][f]
        if not a.get("n"):
            print(f"| {f} | {uf.FACTOR_LABELS[f]} | 0 | | | | | | |")
            continue
        h = {True: "○", False: "×"}.get(cres["holm_first"].get(f), "件数不足")
        c = {True: "再現", False: "再現せず"}.get(cres["confirmed"].get(f), "—")
        sb = f"{b['excess']:+.1%} ({b['excess_ci95'][0]:+.1%}〜{b['excess_ci95'][1]:+.1%})" if b.get("n") else ""
        print(f"| {f} | {uf.FACTOR_LABELS[f]} | {a['n']:,} | {a['excess']:+.1%} ({a['excess_ci95'][0]:+.1%}〜{a['excess_ci95'][1]:+.1%}) | "
              f"{a['p_two_sided']:.4f} | {h} | {b.get('n', 0):,} | {sb} | {c} |")
    print(f"\n② 騎手(対象 {jres['targets']} 人、前半で BH を通ったもの → 後半)")
    print("| 騎手 | 区分 | 場 | 前半 件数 | 前半 差(95%区間) | p | 後半 件数 | 後半 差(95%区間) | 確認 |")
    print("|---|---|---|---|---|---|---|---|---|")
    for key, ok in sorted(jres["bh_first"].items()):
        if not ok:
            continue
        a = jres["first"][key]
        b = jres["second"].get(key, {})
        j, s = key.split("|")
        sb = f"{b['diff']:+.1%} ({b['ci95'][0]:+.1%}〜{b['ci95'][1]:+.1%})" if b.get("ci95") else "件数不足"
        print(f"| {names.get(j, j)}({j}) | {s} | {','.join(a['tracks'])} | {a['n']} | {a['diff']:+.1%} ({a['ci95'][0]:+.1%}〜{a['ci95'][1]:+.1%}) | "
              f"{a['p_two_sided']:.4f} | {b.get('n', 0)} | {sb} | {'再現' if jres['confirmed'].get(key) else '再現せず'} |")
    n_tested = sum(1 for v in jres["first"].values() if v.get("eligible"))
    print(f"(前半で検定した騎手×区分: {n_tested}、BH を通ったもの: {sum(jres['bh_first'].values())})")


if __name__ == "__main__":
    main()
