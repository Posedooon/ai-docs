"""phase111 前の馬に関わる印を同時に入れて重なりを分解する(reports/phase111_front_signals_design.md)。読み取りのみ・ネットワークなし。

- 探索(α なし、H003・H056・H069・H045・H070・H054・phase109・110 の結果を見た後)。前走・市場・期間は phase109 と同じ。
- H082(中央)・H083(地方): y = 3着内 − exp3 を、印(階層を満たす交互作用)と市場の十分位のダミーに最小二乗で当てる(M1)。
  M2 1 つ抜いた版(抜く項 × 比べる係数を固定)・M3 印の数 K・M4 過去の期間で当てた印の係数を次の期間に当てる。
- 区間は開催日ブロックと馬ごとのブロック(各 1,000 回、種 20261025)。日・馬ごとの X'X・X'y と (K, 十分位) の合計を先に足す。
- 使い方: python scripts/phase111_front_signals.py --counts / --run(1 回だけ、reports/phase111_logs/explore.json)
"""
from __future__ import annotations

import json
import sys
import time
from collections import Counter, defaultdict
from datetime import date as _date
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
import phase88_position_battle as p88  # noqa: E402
import phase97_front_prev as p97  # noqa: E402
import phase109_prev_decompose as p109  # noqa: E402
import track_bias_check as tb  # noqa: E402
from keiba_ai import nar_formation as nf  # noqa: E402
from keiba_ai import pace  # noqa: E402

OUT = ROOT / "reports" / "phase111_logs" / "explore.json"
P97_OUT = ROOT / "reports" / "phase97_logs" / "explore.json"
P88_OUT = ROOT / "reports" / "phase88_logs" / "explore.json"
FRONT = pace.FRONT_THRESHOLD
MAX_POP = 3
LEAD_DAYS = 365
SIG_JRA = ("F", "P", "W", "L", "T", "FP", "FT", "PT", "FPT")
SIG_NAR = SIG_JRA + ("N3", "FN3")
BASE = {"JRA": ("F", "P", "W", "L", "T"), "NAR": ("F", "P", "W", "L", "T", "N3")}
ND = 10  # 市場の十分位
SEED, N_BOOT, CHUNK = 20261025, 1_000, 50
MIN_N = 300  # 各項の当たる件数の下限(下回れば --run の前に止めて相談)
MAX_FAIL = 0.05  # 解けない反復の割合の上限(超えたらその量の区間は読まない)
Z95 = 1.959964
# M2: 抜く項 → 比べる係数(設計 2 章の表)。W を抜いた L は Δ を出さず、抜いた後の値だけ別に記録する
DROPS = {"W": ("FPT", "P"), "L": ("W",), "F系統": ("P", "W", "L"), "FPT": ("FP", "FT", "PT")}
F_FAMILY = ("F", "FP", "FT", "FPT", "FN3")
JRA_FOLDS = [(("2021-01-01", f"{y - 1}-12-31"), (f"{y}-01-01", f"{y}-12-31")) for y in (2022, 2023, 2024)]
NAR_FOLDS = [(("2024-01-01", a), (b, c)) for a, b, c in (("2024-06-30", "2024-07-01", "2024-12-31"),
                                                        ("2024-12-31", "2025-01-01", "2025-06-30"),
                                                        ("2025-06-30", "2025-07-01", "2025-12-31"),
                                                        ("2025-12-31", "2026-01-01", "2026-06-30"))]


# ---- 判定と行列(テストあり。結果の列は使わない) ------------------------------------------------
def first_pass(po) -> int | None:
    """通過順の最初の数字(graded_special.prev_front_win と同じ読み方)。"""
    return next((int(v) for v in (str(po or "")).split("-") if v.isdigit()), None)


def days_between(a: str, b: str) -> int:
    return abs((_date.fromisoformat(a) - _date.fromisoformat(b)).days)


def enrich(prev: dict | None, res: dict, date: str) -> dict | None:
    """phase109 の tag 済みの前走に、着順・通過順の最初・対象の日との間隔を足す。前走なし → None。
    中央の走(転入馬)・着順なし・通過順なし → missing(設計 1 章)。"""
    if prev is None:
        return None
    if prev.get("missing") or not prev.get("nar", True):
        return {"missing": True}
    fin, po = res.get((prev["hid"], prev["date"]), (None, None))
    fb = p109.fin_band(fin)
    first = first_pass(po)
    if fb is None or first is None:
        return {"missing": True}
    return {"pos4": prev["pos4"], "win": fb == "1", "first": first, "gap": days_between(date, prev["date"])}


def signals(grp: str | None, pv: dict | None, pop: int, n_front: int, nar: bool) -> dict | None:
    """1 頭の印(0/1)。予想の位置が無い・前走が無い・欠け → None(分析から外す)。"""
    if grp is None or not pv or pv.get("missing"):
        return None
    f = grp == "前"
    p = pv["pos4"] <= FRONT
    w = pv["win"]
    lead = w and pv["first"] == 1 and pv["gap"] <= LEAD_DAYS
    t = pop <= MAX_POP
    s = {"F": f, "P": p, "W": w, "L": lead, "T": t, "FP": f and p, "FT": f and t, "PT": p and t, "FPT": f and p and t}
    if nar:
        n3 = n_front >= p88.MANY
        s.update({"N3": n3, "FN3": f and n3})
    return {k: int(v) for k, v in s.items()}


def k_count(s: dict, nar: bool) -> int:
    """M3 の K: F・P・W(地方は F×N3 も)のうち当たる数。L は W と二重に数えないので入れない。"""
    return s["F"] + s["P"] + s["W"] + (s["FN3"] if nar else 0)


def layout(p: int, nk: int) -> dict:
    """1 ブロックの合計の並び: X'X(q×q)・X'y(q)・(K, 十分位) の件数・y の和。q = 印 p + 十分位 ND。"""
    q = p + ND
    return {"p": p, "q": q, "nk": nk, "xtx": slice(0, q * q), "xty": slice(q * q, q * q + q),
            "kn": slice(q * q + q, q * q + q + nk * ND), "ks": slice(q * q + q + nk * ND, q * q + q + 2 * nk * ND),
            "m": q * q + q + 2 * nk * ND}


def block_sums(S: np.ndarray, dec: np.ndarray, y: np.ndarray, K: np.ndarray, blk: np.ndarray, nb: int, nk: int,
               chunk: int = 20_000) -> np.ndarray:
    """ブロックごとの合計 (nb, m)。S は印 (n, p)、dec は十分位 0〜9、K は印の数。"""
    lay = layout(S.shape[1], nk)
    q = lay["q"]
    arr = np.zeros((nb, lay["m"]))
    for i in range(0, len(y), chunk):
        sl = slice(i, i + chunk)
        n = len(y[sl])
        Z = np.zeros((n, q))
        Z[:, :lay["p"]] = S[sl]
        Z[np.arange(n), lay["p"] + dec[sl]] = 1.0
        part = np.zeros((n, lay["m"]))
        part[:, lay["xtx"]] = (Z[:, :, None] * Z[:, None, :]).reshape(n, q * q)
        part[:, lay["xty"]] = Z * y[sl, None]
        cell = K[sl] * ND + dec[sl]
        part[np.arange(n), lay["kn"].start + cell] = 1.0
        part[np.arange(n), lay["ks"].start + cell] = y[sl]
        o = np.argsort(blk[sl], kind="stable")
        b = blk[sl][o]
        starts = np.flatnonzero(np.r_[True, b[1:] != b[:-1]])
        arr[b[starts]] += np.add.reduceat(part[o], starts, axis=0)
    return arr


def solve(tot: np.ndarray, lay: dict, keep: list[int], drop_empty: bool = False) -> np.ndarray | None:
    """印の列 keep と十分位の全列で解いた、keep の係数。解けなければ None。
    drop_empty = 行の無い十分位の列を除く(phase111 の補足の記述、1〜3 番人気だけの版)。"""
    q, p = lay["q"], lay["p"]
    xtx = tot[lay["xtx"]].reshape(q, q)
    cols = list(keep) + [j for j in range(p, q) if not drop_empty or xtx[j, j] > 0]
    A = tot[lay["xtx"]].reshape(q, q)[np.ix_(cols, cols)]
    b = tot[lay["xty"]][cols]
    if np.linalg.cond(A) > 1e12:
        return None
    return np.linalg.solve(A, b)[:len(keep)]


def m3(tot: np.ndarray, lay: dict, w: np.ndarray) -> dict:
    """K の段の値 m(K) = Σ_d w_d ȳ(K,d)。空の十分位は、その段だけ残りの重みを合計 1 に直す。差は m(K) − m(0) と m(K≥2) − m(1)。"""
    nk = lay["nk"]
    n = tot[lay["kn"]].reshape(nk, ND)
    s = tot[lay["ks"]].reshape(nk, ND)

    def level(nn, ss):
        ok = nn > 0
        if not ok.any():
            return np.nan, ND
        ww = w * ok
        return float((ww * ss / np.maximum(nn, 1)).sum() / ww.sum()), int((~ok).sum())

    lv = [level(n[k], s[k]) for k in range(nk)]
    ge2 = level(n[2:].sum(0), s[2:].sum(0))
    out = {f"m{k}": lv[k][0] for k in range(nk)}
    out.update({f"d{k}": lv[k][0] - lv[0][0] for k in range(1, nk)})
    out["m_ge2"] = ge2[0]
    out["d_ge2_vs_1"] = ge2[0] - lv[1][0]
    out["empty_deciles"] = {**{str(k): lv[k][1] for k in range(nk)}, "ge2": ge2[1]}
    return out


def stats(tot: np.ndarray, lay: dict, names: tuple, w: np.ndarray) -> dict[str, float]:
    """M1・M2・M3 の量を 1 つの辞書(名前 → 値)に。解けない版は nan。"""
    idx = {n: i for i, n in enumerate(names)}
    out: dict[str, float] = {}
    full = solve(tot, lay, list(range(len(names))))
    for n in names:
        out[f"M1.{n}"] = float(full[idx[n]]) if full is not None else np.nan
    for drop, comp in DROPS.items():
        gone = [n for n in names if n in F_FAMILY] if drop == "F系統" else [drop]
        keep = [i for n, i in idx.items() if n not in gone]
        b = solve(tot, lay, keep)
        pos = {names[i]: j for j, i in enumerate(keep)}
        for c in comp:
            after = float(b[pos[c]]) if b is not None else np.nan
            out[f"M2.{drop}.{c}.after"] = after
            out[f"M2.{drop}.{c}.delta"] = out[f"M1.{c}"] - after
        if drop == "W":
            out["M2.W.L.after(Δなし)"] = float(b[pos["L"]]) if b is not None else np.nan
    mm = m3(tot, lay, w)
    for k, v in mm.items():
        if k != "empty_deciles":
            out[f"M3.{k}"] = v
    return out


def boot_stats(arr: np.ndarray, lay: dict, names: tuple, w: np.ndarray, rng, n_boot: int = N_BOOT,
               chunk: int = CHUNK) -> tuple[list[str], np.ndarray]:
    """ブロックを復元抽出(各ブロックの選ばれた回数を重みに合計)し、各反復で stats をやり直す。(名前, (n_boot, k))。"""
    nb = arr.shape[0]
    keys, rows = None, []
    done = 0
    while done < n_boot:
        c = min(chunk, n_boot - done)
        cnt = rng.multinomial(nb, np.full(nb, 1.0 / nb), size=c).astype(float)
        for tot in cnt @ arr:
            st = stats(tot, lay, names, w)
            keys = keys or list(st)
            rows.append([st[k] for k in keys])
        done += c
    return keys, np.array(rows)


def summarize_boot(point: dict, keys: list[str], b: np.ndarray, n_coef: int) -> dict:
    """点推定・95% 区間・解けない反復の数。M1 の係数には Bonferroni(係数の数、正規近似)の参考の区間。"""
    out = {}
    zb = _z_bonf(n_coef)
    for j, k in enumerate(keys):
        v = b[:, j]
        ok = ~np.isnan(v)
        fail = int((~ok).sum())
        d = {"est": point[k], "fail": fail}
        if ok.sum() and fail <= MAX_FAIL * len(v):
            lo, hi = float(np.quantile(v[ok], 0.025)), float(np.quantile(v[ok], 0.975))
            d["ci95"] = [lo, hi]
            if k.startswith("M1."):
                se = (hi - lo) / (2 * Z95)
                d["ci_bonf_normal"] = [point[k] - zb * se, point[k] + zb * se]
        else:
            d["ci95"] = None
        out[k] = d
    return out


def _z_bonf(m: int) -> float:
    from statistics import NormalDist
    return NormalDist().inv_cdf(1 - 0.025 / m)


def check_dates(loaded: dict, limits: dict) -> None:
    p109.check_dates(loaded, limits)


def check_rows(ns: dict[str, int]) -> None:
    """M1・M2・M3・単独の matched_diff が同じ行で計算されているか(設計 2 章)。"""
    if len(set(ns.values())) != 1:
        raise SystemExit(f"量ごとの行数が一致しない: {ns}")


# ---- 作る ---------------------------------------------------------------------------------
def prev_results(days: dict) -> dict[tuple[str, str], tuple]:
    """(horse_id, 日付) → (着順, 通過順)。"""
    return {(x["horse_id"], d): (x.get("finish_position"), x.get("passing_order"))
            for d, races in days.items() for _r, ents, _p in races for x in ents if x.get("horse_id")}


def make_rows(races, period, ents, pred, prev, tagged, res, nar: bool) -> tuple[list, dict]:
    info = p88.info_map(races, pred)
    key = lambda r, x: (r.race_id, x.horse_id)  # noqa: E731
    g = lambda r, x: info.get(key(r, x), (None, 0))  # noqa: E731

    def sig(r, x, e, s, p):
        f, nfr = g(r, x)
        pv = enrich(tagged.get(key(r, x)), res, r.date)
        return signals(f["grp"] if f else None, pv, p, nfr, nar)

    def why(r, x, e, s, p):  # 外した理由(件数だけ)
        f, _n = g(r, x)
        pv = tagged.get(key(r, x))
        if not f or f["grp"] is None:
            return "no_formation"
        if pv is None:
            return "no_prev"
        return "prev_missing" if enrich(pv, res, r.date).get("missing") else "used"

    fns = {"_sig": sig, "_why": why,
           # 再現の確かめ(分析の行に絞る前の全行): phase97 の主(H069・H070)・phase88 の前(H056・H045)
           "h069_main": lambda r, x, e, s, p: p97.j_split(g(r, x)[0], prev.get(key(r, x)), p),
           "front": lambda r, x, e, s, p: p86.j_front(g(r, x)[0])}
    rows = le.make_rows(races, period, ents, None, fns)
    names = SIG_NAR if nar else SIG_JRA
    for rw in rows:  # 単独の matched_diff 用の旗(分析の行は True/False、外した行は None)
        sg = rw.flags["_sig"]
        for n in names:
            rw.flags[f"s_{n}"] = None if sg is None else bool(sg[n])
    return rows, fns


def _load_common(conn, days, period, use_jra, jra_runs, races, nar):
    pred, prev = p97.formation_prev(days, period, use_jra, jra_runs)
    tagged = p109.tag_prev(prev, days)
    races_p = [r for r in races if period[0] <= r.date <= period[1]]
    return make_rows(races_p, period, ml.load_entries(conn), pred, prev, tagged, prev_results(days), nar)


def load_jra():
    conn, races, _mk = ml.prepare(p87.JRA_PERIOD[1], fixed_market=tb._market(tb.P37_MARKET, "market"))
    days = nf.load_days(conn, p87.JRA_FROM, p87.JRA_UNTIL, jra=True)
    rows, fns = _load_common(conn, days, p87.JRA_PERIOD, True, None, races, False)
    return {"rows": rows, "fns": fns, "nar": False, "max_date": max(days) if days else None,
            "races_max_date": max(r.date for r in races)}


def load_nar():
    conn, races, _dirs, _conds = nbc.load(p86.PERIOD[1])
    ha.market(races, fit_period=le.NAR_FIT)
    days = nf.load_nar(conn, until=p86.UNTIL)
    ids = {x["horse_id"] for v in days.values() for _r, es, _p in v for x in es if x["horse_id"]}
    jra_runs = {h: [r for r in rs if r.date < p86.UNTIL] for h, rs in nf.load_jra(ids).items()}
    rows, fns = _load_common(conn, days, p86.PERIOD, "fallback", jra_runs, races, True)
    jmax = max((r.date for rs in jra_runs.values() for r in rs), default=None)
    return {"rows": rows, "fns": fns, "nar": True, "max_date": max(days) if days else None, "jra_runs_max_date": jmax,
            "races_max_date": max(r.date for r in races)}


def analysis(reg: dict) -> dict:
    """分析の行の配列。十分位は phase109 と同じ(その地域の全行の exp3 の分位点)。"""
    rows = reg["rows"]
    names = SIG_NAR if reg["nar"] else SIG_JRA
    deciles = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
    use = [rw for rw in rows if rw.flags["_sig"] is not None]
    S = np.array([[rw.flags["_sig"][n] for n in names] for rw in use], float)
    dec = np.searchsorted(deciles, np.array([rw.exp3 for rw in use]))
    y = np.array([float(rw.top3) - rw.exp3 for rw in use])
    K = np.array([k_count(rw.flags["_sig"], reg["nar"]) for rw in use])
    w = np.bincount(dec, minlength=ND) / len(use)
    return {"rows": use, "all_rows": rows, "names": names, "deciles": deciles, "S": S, "dec": dec, "y": y, "K": K, "w": w,
            "nk": 5 if reg["nar"] else 4, "dates": np.array([rw.date for rw in use]),
            "pop": np.array([rw.flags["pop"] for rw in use]), "surface": np.array([rw.flags["surface"] for rw in use])}


def counts(reg: dict) -> dict:
    rows = reg["rows"]
    a = analysis(reg)
    out = {"rows_all": len(rows), "why": dict(Counter(rw.flags["_why"] for rw in rows)), "rows_used": len(a["rows"]),
           "signal_n": {n: int(a["S"][:, j].sum()) for j, n in enumerate(a["names"])},
           "K": {str(k): int((a["K"] == k).sum()) for k in range(a["nk"])}}
    out["below_min_n"] = [n for n, v in out["signal_n"].items() if v < MIN_N]
    for h in ("h069_main", "front"):
        cc = Counter(rw.flags.get(h) for rw in rows)
        out[h] = {"true": cc[True], "false": cc[False], "horses_true": len({rw.horse_id for rw in rows if rw.flags.get(h)})}
    out["year_used"] = dict(sorted(Counter(rw.date[:4] for rw in a["rows"]).items()))
    return out


def check_repro(cj: dict, cn: dict) -> dict:
    """phase97 の主(H069・H070)と phase88 の前(H056・H045、前走の条件の前)の件数。一致しなければ止まる。"""
    r97 = json.loads(P97_OUT.read_text(encoding="utf-8"))["counts"]
    r88 = json.loads(P88_OUT.read_text(encoding="utf-8"))["counts"]
    got = {k: {"h069_main": c["h069_main"], "front": {"true": c["front"]["true"], "false": c["front"]["false"]}}
           for k, c in (("jra", cj), ("nar", cn))}
    want = {k: {"h069_main": r97[k]["main"], "front": {"true": r88[k]["front"]["true"], "false": r88[k]["front"]["false"]}}
            for k in ("jra", "nar")}
    if got != want:
        raise SystemExit(f"phase97・phase88 の件数と一致しない: {got} != {want}")
    return want


def fit_point(a: dict, mask: np.ndarray, keep_names: tuple, drop_empty: bool = False) -> dict:
    """部分の行で M1(keep_names の印だけ)の点推定。"""
    names = a["names"]
    if mask.sum() == 0:
        return {}
    cols = [names.index(n) for n in keep_names]
    arr = block_sums(a["S"][mask][:, cols], a["dec"][mask], a["y"][mask], a["K"][mask], np.zeros(int(mask.sum()), int), 1, a["nk"])
    lay = layout(len(cols), a["nk"])
    b = solve(arr[0], lay, list(range(len(cols))), drop_empty)
    return {"n": int(mask.sum()), **({n: float(v) for n, v in zip(keep_names, b)} if b is not None else {"singular": True})}


def m4(a: dict, folds: list, market_fit: str) -> dict:
    """過去の期間で当てた印の係数 → 次の期間の S。S の傾き(y を S と十分位に当てる)を当てた期間の開催日ブロックで。"""
    names, nk = a["names"], a["nk"]
    lay = layout(len(names), nk)
    out, pooled = {"folds": []}, []
    for (tr0, tr1), (te0, te1) in folds:
        tr = (a["dates"] >= tr0) & (a["dates"] <= tr1)
        te = (a["dates"] >= te0) & (a["dates"] <= te1)
        arr = block_sums(a["S"][tr], a["dec"][tr], a["y"][tr], a["K"][tr], np.zeros(int(tr.sum()), int), 1, nk)
        beta = solve(arr[0], lay, list(range(len(names))))
        s = a["S"][te] @ beta
        oos = market_fit < te0
        out["folds"].append({"signal_train": [tr0, tr1], "applied": [te0, te1], "market_fit": market_fit,
                             "market_and_signal_out_of_sample": oos, "n_test": int(te.sum()),
                             "beta": dict(zip(names, map(float, beta))), "slope": slope(s, a, te)})
        pooled.append((s, te, oos))
    s_all = np.concatenate([s for s, _t, _o in pooled])
    edges = np.quantile(s_all, [0.2, 0.4, 0.6, 0.8])
    q = []
    ys = np.concatenate([a["y"][t] for _s, t, _o in pooled])
    qi = np.searchsorted(edges, s_all, side="right")
    for k in range(5):
        m = qi == k
        q.append({"n": int(m.sum()), "mean_S": float(s_all[m].mean()) if m.any() else None,
                  "mean_y": float(ys[m].mean()) if m.any() else None})
    out["quintiles_pooled"] = q
    out["quintile_edges"] = [float(v) for v in edges]
    out["slope_pooled"] = slope_multi([(s, t) for s, t, _o in pooled], a)
    oo = [(s, t) for s, t, o in pooled if o]
    out["slope_pooled_out_of_sample"] = slope_multi(oo, a) if oo else None
    return out


def _slope_arr(s: np.ndarray, a: dict, te: np.ndarray) -> tuple[np.ndarray, int]:
    """y を [S, 十分位] に当てる量の、当てた期間の開催日ごとの合計。"""
    days = a["dates"][te]
    keys = sorted(set(days))
    pos = {d: i for i, d in enumerate(keys)}
    blk = np.array([pos[d] for d in days])
    arr = block_sums(s[:, None], a["dec"][te], a["y"][te], np.zeros(len(s), int), blk, len(keys), 1)
    return arr, len(keys)


def slope(s: np.ndarray, a: dict, te: np.ndarray) -> dict:
    return slope_multi([(s, te)], a)


def slope_multi(parts: list, a: dict) -> dict:
    arrs = [_slope_arr(s, a, te)[0] for s, te in parts]
    arr = np.vstack(arrs)
    lay = layout(1, 1)
    est = solve(arr.sum(0), lay, [0])
    rng = np.random.default_rng(SEED)
    nb = arr.shape[0]
    bs = []
    for i in range(0, N_BOOT, CHUNK):
        cnt = rng.multinomial(nb, np.full(nb, 1.0 / nb), size=min(CHUNK, N_BOOT - i)).astype(float)
        for tot in cnt @ arr:
            b = solve(tot, lay, [0])
            bs.append(np.nan if b is None else float(b[0]))
    bs = np.array(bs)
    ok = ~np.isnan(bs)
    return {"est": None if est is None else float(est[0]), "ci95": [float(np.quantile(bs[ok], 0.025)), float(np.quantile(bs[ok], 0.975))]
            if ok.sum() else None, "fail": int((~ok).sum()), "n_days": nb}


def describe(a: dict, nar: bool) -> dict:
    names = a["names"]
    base = BASE["NAR" if nar else "JRA"]
    B = {n: a["S"][:, names.index(n)] for n in base}
    overlap = {}
    for i, x in enumerate(base):
        for yv in base[i + 1:]:
            both = int((B[x] * B[yv]).sum())
            c = float(np.corrcoef(B[x], B[yv])[0, 1]) if B[x].std() > 0 and B[yv].std() > 0 else None
            overlap[f"{x}×{yv}"] = {"both": both, "corr": c}
    out = {"overlap": overlap}
    out["M1_by_year"] = {yr: fit_point(a, np.char.startswith(a["dates"].astype(str), yr), names)
                         for yr in sorted({d[:4] for d in a["dates"]})}
    if not nar:
        out["M1_by_surface"] = {sf: fit_point(a, a["surface"] == sf, names) for sf in ("芝", "ダート")}
    keep = tuple(n for n in names if n not in ("T", "FT", "PT", "FPT"))
    out["M1_pop1to3_only"] = fit_point(a, a["pop"] <= MAX_POP, keep)
    # 当てはまりの点検: 十分位のダミーがあるので十分位ごとの残差の平均は 0 になる。十分位 × T・十分位 × F で見る
    lay = layout(len(names), a["nk"])
    arr = block_sums(a["S"], a["dec"], a["y"], a["K"], np.zeros(len(a["y"]), int), 1, a["nk"])
    q = lay["q"]
    A = arr[0][lay["xtx"]].reshape(q, q)
    beta = np.linalg.solve(A, arr[0][lay["xty"]])
    Z = np.zeros((len(a["y"]), q))
    Z[:, :len(names)] = a["S"]
    Z[np.arange(len(a["y"])), len(names) + a["dec"]] = 1.0
    res = a["y"] - Z @ beta
    chk = {}
    for nm in ("T", "F"):
        col = a["S"][:, names.index(nm)]
        chk[nm] = {f"{d}_{v}": round(float(res[(a["dec"] == d) & (col == v)].mean()), 5)
                   for d in range(ND) for v in (0, 1) if ((a["dec"] == d) & (col == v)).any()}
    out["residual_by_decile(記述)"] = chk
    return out


def region_part(reg: dict, market_fit: str, folds: list) -> dict:
    a = analysis(reg)
    names, nk = a["names"], a["nk"]
    lay = layout(len(names), nk)
    n = len(a["y"])
    out = {"names": list(names)}
    for cl in ("date", "horse"):
        keys = sorted({rw.date if cl == "date" else rw.horse_id for rw in a["rows"]})
        pos = {k: i for i, k in enumerate(keys)}
        blk = np.array([pos[rw.date if cl == "date" else rw.horse_id] for rw in a["rows"]])
        arr = block_sums(a["S"], a["dec"], a["y"], a["K"], blk, len(keys), nk)
        point = stats(arr.sum(0), lay, names, a["w"])
        keys_b, b = boot_stats(arr, lay, names, a["w"], np.random.default_rng(SEED))
        out[f"block_{cl}"] = {"n_blocks": len(keys), "stats": summarize_boot(point, keys_b, b, len(names))}
        if cl == "date":
            out["M3_empty_deciles"] = m3(arr.sum(0), lay, a["w"])["empty_deciles"]
            out["K_n"] = {str(k): int((a["K"] == k).sum()) for k in range(nk)}
    # 単独の matched_diff(参考、記述だけ。同じ行で)
    rng = lambda: np.random.default_rng(0)  # noqa: E731
    md, ns = {}, {"M1": n, "M3": int(sum(out["K_n"].values()))}
    for nm in names:
        r = ha.matched_diff(a["all_rows"], f"s_{nm}", a["deciles"], rng(), le.N_SENS)
        md[nm] = r.get("excess_top3")
        ns[f"matched_{nm}"] = sum(1 for rw in a["all_rows"] if rw.flags.get(f"s_{nm}") is not None)
    check_rows(ns)
    out["single_matched_diff(参考)"] = md
    out["rows_check"] = ns
    out["M4"] = m4(a, folds, market_fit)
    out["describe"] = describe(a, reg["nar"])
    return out


def run(counts_only: bool = False) -> dict:
    if not counts_only and OUT.exists():
        raise SystemExit("explore.json がある(1 回だけ)")
    t0 = time.time()
    jra, nar = load_jra(), load_nar()
    loaded = {"jra_days": jra["max_date"], "jra_rows": max(rw.date for rw in jra["rows"]), "jra_races": jra["races_max_date"],
              "nar_days": nar["max_date"], "nar_rows": max(rw.date for rw in nar["rows"]), "nar_races": nar["races_max_date"],
              "nar_jra_runs": nar["jra_runs_max_date"]}
    lim_j, lim_n = p87.JRA_PERIOD[1], p86.PERIOD[1]
    check_dates(loaded, {"jra_days": lim_j, "jra_rows": lim_j, "jra_races": lim_j,
                         "nar_days": lim_n, "nar_rows": lim_n, "nar_races": lim_n, "nar_jra_runs": lim_n})
    cj, cn = counts(jra), counts(nar)
    repro = check_repro(cj, cn)
    if counts_only:
        return {"loaded": loaded, "jra": cj, "nar": cn, "reproduced": repro}
    if cj["below_min_n"] or cn["below_min_n"]:
        raise SystemExit(f"{MIN_N} 件未満の項がある(実行の前に相談): jra {cj['below_min_n']} nar {cn['below_min_n']}")
    out = {"commit": ml.git_head(), "jra_period": p87.JRA_PERIOD, "nar_period": p86.PERIOD, "loaded": loaded,
           "counts": {"jra": cj, "nar": cn}, "reproduced": repro,
           "results": {"jra": region_part(jra, "2024-12-31", JRA_FOLDS), "nar": region_part(nar, le.NAR_FIT[1], NAR_FOLDS)},
           "map": {"H082": "jra", "H083": "nar"},
           "market_fit": {"jra": "phase37 の固定値(2021〜2024 で推定)", "nar": le.NAR_FIT},
           "note": ("探索(α なし、結果を見た後の分解)。単位は割合(0.01 = 1pt)。M1 の係数は他の印と十分位をそろえた条件付きの量で、"
                    "matched_diff と直接比べない。Bonferroni は M1 の係数の数で 95% 区間からの正規近似")}
    out["elapsed_sec"] = round(time.time() - t0, 1)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


SUPP = ROOT / "reports" / "phase111_logs" / "supplement.json"


def supplement() -> dict:
    """補足(記述、2026-10-25 のユーザーの指示): 1〜3 番人気だけの M1 を、行の無い十分位の列を除いて当てる。
    explore.json の describe では空の列を残したため解けなかった(実装の誤り)。1 回だけ。"""
    if SUPP.exists():
        raise SystemExit("supplement.json がある(1 回だけ)")
    t0 = time.time()
    jra, nar = load_jra(), load_nar()
    loaded = {"jra_rows": max(rw.date for rw in jra["rows"]), "nar_rows": max(rw.date for rw in nar["rows"]),
              "nar_jra_runs": nar["jra_runs_max_date"]}
    check_dates(loaded, {"jra_rows": p87.JRA_PERIOD[1], "nar_rows": p86.PERIOD[1], "nar_jra_runs": p86.PERIOD[1]})
    out = {"commit": ml.git_head(), "loaded": loaded, "results": {}}
    for nm, reg in (("jra", jra), ("nar", nar)):
        a = analysis(reg)
        keep = tuple(n for n in a["names"] if n not in ("T", "FT", "PT", "FPT"))
        m = a["pop"] <= MAX_POP
        out["results"][nm] = {"M1_pop1to3_only": fit_point(a, m, keep, drop_empty=True),
                              "deciles_used": [int(d) for d in range(ND) if ((a["dec"] == d) & m).any()]}
    out["note"] = "記述だけ(区間なし)。1〜3 番人気だけなので T とその交互作用は入れない(F×P は 1〜3 番人気の中の F×P×T に当たる)"
    out["elapsed_sec"] = round(time.time() - t0, 1)
    SUPP.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    if "--supplement" in sys.argv:
        print(json.dumps(supplement(), ensure_ascii=False))
    elif "--counts" in sys.argv:
        print(json.dumps(run(counts_only=True), ensure_ascii=False))
    elif "--run" in sys.argv:
        run()
        print("ok", OUT)
    else:
        print(__doc__)
