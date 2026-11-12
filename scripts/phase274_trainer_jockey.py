"""phase274 調教師 × 騎手の組(「切り札の騎手」)は市場に織り込まれているか(設計 reports/phase274_trainer_jockey_design.md)。

記述(研究方針 15.3 A2・A6)。検定なし。中央 2020〜2024(keiba_jv.db)、地方 2023-10〜2026-06(帯広を除く)。
前半だけで選んだ組(縮めた超過の上位・下位 10%)の、後半の全騎乗をまとめて見る。超過は人気の帯の平均を引いた値。

使い方:
  uv run python scripts/phase274_trainer_jockey.py counts   # 着順・オッズ・払戻を読まない件数
  uv run python scripts/phase274_trainer_jockey.py run      # 1 回だけ(run.json があれば止まる)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from db_window_nar import load_window_nar  # noqa: E402
from keiba_ai import sources  # noqa: E402
from nar_jockey_track import TRACK, fit_logistic, harville_top3, logit  # noqa: E402
from phase214_sale_price import (JST, MIN_RUNNERS, NOT_STARTED, P37_MARKET, VALID_FINISH, Boot, _ro, market_probs,  # noqa: E402
                                 ranks_of)

THIS = Path(__file__).resolve()
DEPS = ("scripts/phase214_sale_price.py", "scripts/nar_jockey_track.py", "scripts/db_window_nar.py", "scripts/db_window.py")
LOGS = ROOT / "reports" / "phase274_logs"
COUNTS, OUT, PAIRS, TABLES_MD = LOGS / "counts.json", LOGS / "run.json", LOGS / "pairs.json", LOGS / "tables.md"
JRA_WINDOW, JRA_SPLIT = ("2020-01-01", "2024-12-31"), "2023-01-01"
NAR_WINDOW, NAR_SPLIT = ("2023-10-01", "2026-06-30"), "2025-03-01"
MIN_RIDES = 30       # 候補の組(選ぶ期間の騎乗数)
FRAC = 0.10          # 上位・下位に選ぶ割合
MIN_CAND = 100       # 候補がこれ未満の本は測れない
SHARE_BORDER = 0.15  # たまに使う騎手の境(その調教師の出走に占める割合)
MIN_UNIT = 100       # 騎手・調教師の差の大きさを見積もるのに使う単位の下限
TAU_FLOOR = 1e-6
LIST_N = 20
BANDS = ((1, 1), (2, 3), (4, 7), (8, 999))
BAND_NAMES = ("1番人気", "2〜3番人気", "4〜7番人気", "8番人気以下")
EXAMPLES = (("00666", "01160", "武豊 × 武幸四郎"), ("00666", "01184", "武豊 × 四位洋文"))
STATUSES = ("switch", "same", "none")


@dataclass
class Rides:
    """1 行 = 1 騎乗(取消・除外を除く)。配列はどれも同じ長さ。"""
    date: np.ndarray     # 'YYYY-MM-DD'
    half: np.ndarray     # 0 = 前半、1 = 後半
    race: np.ndarray     # race_id
    horse: np.ndarray    # horse_id('' = 不明)
    trainer: np.ndarray  # 調教師のキー
    jockey: np.ndarray   # 騎手 ID
    band: np.ndarray     # 人気の帯 0〜3
    klass: np.ndarray    # 中央: 'flat' / 'special'、地方: 場コード
    e3: np.ndarray       # 3着内の見込み
    ew: np.ndarray       # 勝ちの見込み
    top3: np.ndarray
    win: np.ndarray
    wret: np.ndarray     # 単勝の払戻 ÷ 100(払戻の行の無いレースは nan)
    pret: np.ndarray     # 複勝の払戻 ÷ 100
    names: dict = field(default_factory=dict)  # 'T:キー' / 'J:ID' → 表示の名前


def band_of(rank: int) -> int:
    for i, (lo, hi) in enumerate(BANDS):
        if lo <= rank <= hi:
            return i
    return len(BANDS) - 1


def clean_name(s: str | None) -> str:
    return re.sub(r"^[▲△☆◇★]+", "", s or "")


# ---- 部品(作り物の行でテストする) ---------------------------------------------------------------------

def nar_trainer_keys(names, affs) -> list[str]:
    """地方の調教師のキー = 名前|所属。所属なしの行は、その名前の所属が 1 つだけならそこへ寄せる(2 つ以上なら寄せない)。"""
    seen: dict[str, set] = defaultdict(set)
    for n, a in zip(names, affs):
        if a:
            seen[n].add(a)
    out = []
    for n, a in zip(names, affs):
        if not a and len(seen[n]) == 1:
            a = next(iter(seen[n]))
        out.append(f"{n}|{a or ''}")
    return out


def prev_status(horse, jockey, date, race) -> np.ndarray:
    """同じ馬の直前の走り(今回より前)の騎手と比べる: 'switch'(別)/ 'same' / 'none'(前走なし・馬が不明)。"""
    order = np.lexsort((np.asarray(race), np.asarray(date)))
    last: dict[str, str] = {}
    out = np.full(len(horse), "none", dtype=object)
    for i in order:
        h = horse[i]
        if not h:
            continue
        p = last.get(h)
        if p is not None:
            out[i] = "same" if p == jockey[i] else "switch"
        last[h] = jockey[i]
    return out


def pair_stats(pid, n_pairs: int, mask, r, var):
    """組ごとの 騎乗数・和・平均・平均の分散(見込みからの 2 項の分散)。"""
    n = np.bincount(pid[mask], minlength=n_pairs).astype(float)
    s = np.bincount(pid[mask], weights=r[mask], minlength=n_pairs)
    v = np.bincount(pid[mask], weights=var[mask], minlength=n_pairs)
    with np.errstate(divide="ignore", invalid="ignore"):
        mean = np.where(n > 0, s / n, 0.0)
        se2 = np.where(n > 0, v / n ** 2, np.inf)
    return n, s, mean, se2


def shrink(mean, se2, cand):
    """経験ベイズで縮めた値(τ² は候補の組のモーメント法、phase189 と同じ)。戻りは (縮めた値, τ², 下限に当たったか)。"""
    raw = float(mean[cand].var() - se2[cand].mean()) if int(cand.sum()) > 1 else 0.0
    tau2 = max(raw, TAU_FLOOR)
    return mean * tau2 / (tau2 + se2), tau2, raw <= TAU_FLOOR


def pick(score, cand) -> tuple[np.ndarray, np.ndarray]:
    """候補の上位・下位 FRAC(値の大きい順、同じ値は組の番号の小さい順)。"""
    idx = np.flatnonzero(cand)
    k = int(len(idx) * FRAC)
    if k == 0:
        return idx[:0], idx[:0]
    order = idx[np.lexsort((idx, -score[idx]))]
    return order[:k], order[len(order) - k:]


def main_effects(r, jc, tc, n_j: int, n_t: int, mask, sigma2: float, iters: int = 30):
    """騎手の分 a・調教師の分 b(騎乗数で縮めた足し算の当てはめ)。縮めの強さ k = σ² ÷ 単位の間の分散(無ければ ∞ = 0 に縮める)。"""
    nj = np.bincount(jc[mask], minlength=n_j).astype(float)
    nt = np.bincount(tc[mask], minlength=n_t).astype(float)

    def k_of(code, n, size) -> float:
        s = np.bincount(code[mask], weights=r[mask], minlength=size)
        big = n >= MIN_UNIT
        if int(big.sum()) < 2:
            return float("inf")
        tau2 = float((s[big] / n[big]).var() - (sigma2 / n[big]).mean())
        return sigma2 / tau2 if tau2 > 0 else float("inf")

    kj, kt = k_of(jc, nj, n_j), k_of(tc, nt, n_t)
    a, b = np.zeros(n_j), np.zeros(n_t)
    for _ in range(iters):
        a = np.bincount(jc[mask], weights=(r - b[tc])[mask], minlength=n_j) / (nj + kj)
        b = np.bincount(tc[mask], weights=(r - a[jc])[mask], minlength=n_t) / (nt + kt)
    return a, b, kj, kt, nj, nt


def leave_out_lift(r, jc, tc, pid, pj, pt, n_j: int, n_t: int, mask, sigma2: float):
    """組の上乗せ = 組の平均 −(騎手の分 + 調教師の分)。2 つの分は、その組の騎乗を除いて求め直す。

    戻りは (上乗せ, その組を除いた騎手の分, 同 調教師の分, 縮めの強さ)。騎乗の無い組の上乗せは 0。
    """
    a, b, kj, kt, nj, nt = main_effects(r, jc, tc, n_j, n_t, mask, sigma2)
    n_p = len(pj)
    n = np.bincount(pid[mask], minlength=n_p).astype(float)
    s = np.bincount(pid[mask], weights=r[mask], minlength=n_p)
    sj = np.bincount(jc[mask], weights=(r - b[tc])[mask], minlength=n_j)  # 騎手ごとの Σ(r − 調教師の分)
    st = np.bincount(tc[mask], weights=(r - a[jc])[mask], minlength=n_t)  # 調教師ごとの Σ(r − 騎手の分)
    a_lo = (sj[pj] - (s - n * b[pt])) / (nj[pj] - n + kj)
    b_lo = (st[pt] - (s - n * a[pj])) / (nt[pt] - n + kt)
    lift = np.where(n > 0, s / np.maximum(n, 1.0) - a_lo - b_lo, 0.0)
    return lift, a_lo, b_lo, {"k_jockey": None if np.isinf(kj) else round(kj, 1), "k_trainer": None if np.isinf(kt) else round(kt, 1)}


def nar_market(track, hcb, q, h3, top3, win, half) -> tuple[np.ndarray, np.ndarray]:
    """地方の見込み(phase189 と同じ形)を、前半・後半ごと・場ごとに当てる。戻りは (3着内の見込み, 勝ちの見込み)。"""
    e3, ew = np.zeros(len(q)), np.zeros(len(q))
    for h in (0, 1):
        for tc in np.unique(track):
            m = (track == tc) & (half == h)
            if not m.any():
                continue
            x = np.column_stack([np.ones(int(m.sum())), hcb[m] == 1, hcb[m] == 2]).astype(float)
            lw, l3 = logit(q[m]), logit(h3[m])
            xw, x3 = np.column_stack([x, lw ** 2, lw]), np.column_stack([x, l3 ** 2, l3])
            ew[m] = 1 / (1 + np.exp(-xw @ fit_logistic(xw, win[m])))
            e3[m] = 1 / (1 + np.exp(-x3 @ fit_logistic(x3, top3[m])))
    return e3, ew


# ---- 集計 ---------------------------------------------------------------------------------------------

class Ctx:
    """組の番号・マスの平均を引いた値・期間の印。"""

    def __init__(self, R: Rides):
        self.R = R
        n = len(R.date)
        tu, self.tc = np.unique(R.trainer, return_inverse=True)
        ju, self.jc = np.unique(R.jockey, return_inverse=True)
        self.tu, self.ju, self.n_t, self.n_j = tu, ju, len(tu), len(ju)
        pu, self.pid = np.unique(self.tc.astype(np.int64) * self.n_j + self.jc, return_inverse=True)
        self.pt, self.pj, self.n_p = (pu // self.n_j).astype(int), (pu % self.n_j).astype(int), len(pu)
        ku, kc = np.unique(R.klass, return_inverse=True)
        self.cell = (R.half.astype(np.int64) * len(ku) + kc) * len(BANDS) + R.band
        self.paid = ~np.isnan(R.wret) & ~np.isnan(R.pret)
        self.r3 = R.top3 - R.e3 - self._cell_mean(R.top3 - R.e3, np.ones(n, bool))
        self.rw = R.win - R.ew - self._cell_mean(R.win - R.ew, np.ones(n, bool))
        self.wd = np.where(self.paid, R.wret, 0.0) - self._cell_mean(np.where(self.paid, R.wret, 0.0), self.paid)
        self.pd = np.where(self.paid, R.pret, 0.0) - self._cell_mean(np.where(self.paid, R.pret, 0.0), self.paid)
        self.var = R.e3 * (1 - R.e3)
        self.sigma2 = float(self.var.mean())
        self.first, self.second = R.half == 0, R.half == 1
        self.ones = np.ones(n)
        days = sorted(set(R.date[self.second].tolist()))
        self.boot = Boot(days)
        self.day_idx = np.array([self.boot.pos.get(d, 0) for d in R.date], dtype=np.int64)

    def _cell_mean(self, v, use) -> np.ndarray:
        size = int(self.cell.max()) + 1
        cnt = np.bincount(self.cell[use], minlength=size)
        s = np.bincount(self.cell[use], weights=v[use], minlength=size)
        return (s / np.maximum(cnt, 1))[self.cell]

    def in_set(self, sel) -> np.ndarray:
        flag = np.zeros(self.n_p, bool)
        flag[sel] = True
        return flag[self.pid]


def evaluate(C: Ctx, mask) -> dict:
    """後半の騎乗の群の値(超過は帯でそろえた pt、区間は開催日のまとまり)。"""
    R, n = C.R, int(mask.sum())
    if n == 0:
        return {"n": 0}
    pc = np.bincount(C.pid[mask])
    pc = np.sort(pc[pc > 0])[::-1]
    mp = mask & C.paid
    npaid = int(mp.sum())
    out = {"n": n, "pairs": int(len(pc)), "top5_share": round(float(pc[:5].sum() / n), 3),
           "top3": round(float(R.top3[mask].mean()), 4), "exp3": round(float(R.e3[mask].mean()), 4),
           "win": round(float(R.win[mask].mean()), 4), "expw": round(float(R.ew[mask].mean()), 4),
           "ex3": C.boot.ratio(C.day_idx, mask, C.r3, C.ones, 100.0), "exw": C.boot.ratio(C.day_idx, mask, C.rw, C.ones, 100.0)}
    if npaid:
        out.update({"win_roi": round(float(R.wret[mp].mean()) * 100, 1), "place_roi": round(float(R.pret[mp].mean()) * 100, 1),
                    "win_roi_diff": C.boot.ratio(C.day_idx, mp, C.wd, C.ones, 100.0),
                    "place_roi_diff": C.boot.ratio(C.day_idx, mp, C.pd, C.ones, 100.0)})
    return out


def carry(C: Ctx, cand, mean, se2, n_sel, base, score=None) -> tuple[dict, np.ndarray, np.ndarray]:
    """選ぶ期間の値で上位・下位を選び、後半(base の中)の全騎乗をまとめる。score を渡せばそれで並べる(縮めない)。"""
    info = {"candidates": int(cand.sum()), "measurable": bool(cand.sum() >= MIN_CAND)}
    empty = np.zeros(0, dtype=int)
    if not info["measurable"]:
        return info, empty, empty
    if score is None:
        score, tau2, clamped = shrink(mean, se2, cand)
        info.update({"true_sd_pt": round(float(np.sqrt(tau2)) * 100, 2), "tau_clamped": bool(clamped)})
    plus, minus = pick(score, cand)
    info["selected"] = int(len(plus))
    for key, sel in (("plus", plus), ("minus", minus)):
        w = n_sel[sel]
        info[key] = {"first_rides": int(w.sum()), "first_raw": round(float(np.average(mean[sel], weights=w)) * 100, 2),
                     "first_score": round(float(np.average(score[sel], weights=w)) * 100, 2),
                     **evaluate(C, base & C.second & C.in_set(sel))}
    return info, plus, minus


def analyze(R: Rides, market: str) -> tuple[dict, list[dict]]:
    """見る 6 本(④ は中央だけ)と一覧。戻りは (結果, 全期間で 30 騎乗以上の組の行)。"""
    C = Ctx(R)
    everything = np.ones(len(R.date), bool)
    out: dict = {"rides": {"all": int(len(R.date)), "first": int(C.first.sum()), "second": int(C.second.sum())},
                 "pairs": int(C.n_p), "trainers": int(C.n_t), "jockeys": int(C.n_j), "check": check_block(C)}

    # 1. 組の全体
    n1, _, m1, se1 = pair_stats(C.pid, C.n_p, C.first, C.r3, C.var)
    cand = n1 >= MIN_RIDES
    out["look1"], plus, minus = carry(C, cand, m1, se1, n1, everything)

    # 2. 組の上乗せ(その組を除いた騎手の分・調教師の分を引く)
    lift1, _, _, k1 = leave_out_lift(C.r3, C.jc, C.tc, C.pid, C.pj, C.pt, C.n_j, C.n_t, C.first, C.sigma2)
    look2, plus_l, minus_l = carry(C, cand, lift1, se1, n1, everything)
    _, a2, b2, k2 = leave_out_lift(C.r3, C.jc, C.tc, C.pid, C.pj, C.pt, C.n_j, C.n_t, C.second, C.sigma2)
    adj2 = C.r3 - a2[C.pid] - b2[C.pid]
    for key, sel in (("plus", plus_l), ("minus", minus_l)):
        if look2["measurable"]:
            look2[key]["lift2"] = C.boot.ratio(C.day_idx, C.second & C.in_set(sel), adj2, C.ones, 100.0)
    look2.update({"shrink_first": k1, "shrink_second": k2, "same_as_look1_plus": int(len(set(plus.tolist()) & set(plus_l.tolist()))),
                  "same_as_look1_minus": int(len(set(minus.tolist()) & set(minus_l.tolist())))})
    out["look2"] = look2

    # 3. 乗り替わり(1 の組の後半の騎乗を、前走の騎手で分ける)
    st = prev_status(R.horse, R.jockey, R.date, R.race)
    other = np.setdiff1d(np.flatnonzero(cand), np.concatenate([plus, minus]))
    look3: dict = {}
    for key, sel in (("plus", plus), ("minus", minus), ("other", other)):
        g = C.second & C.in_set(sel)
        look3[key] = {s: slim(evaluate(C, g & (st == s))) for s in STATUSES}
        look3[key]["switch_minus_same"] = C.boot.diff(C.day_idx, g & (st == "switch"), g & (st == "same"), C.r3, C.ones, 100.0)
    out["look3"] = look3

    # 4. 平場と特別(中央だけ)
    if market == "jra":
        look4 = {}
        for k in ("flat", "special"):
            km = R.klass == k
            nk, _, mk, sek = pair_stats(C.pid, C.n_p, C.first & km, C.r3, C.var)
            look4[k], _, _ = carry(C, nk >= MIN_RIDES, mk, sek, nk, km)
        out["look4"] = look4

    # 5. たまに使う騎手(前半のその調教師の出走に占める割合)
    nt1 = np.bincount(C.tc[C.first], minlength=C.n_t).astype(float)
    share1 = n1 / np.maximum(nt1[C.pt], 1.0)
    look5: dict = {"border": SHARE_BORDER}
    for key, sel in (("plus", plus), ("minus", minus)):
        low = sel[share1[sel] < SHARE_BORDER]
        high = sel[share1[sel] >= SHARE_BORDER]
        look5[key] = {"low": {"selected": int(len(low)), **slim(evaluate(C, C.second & C.in_set(low)))},
                      "high": {"selected": int(len(high)), **slim(evaluate(C, C.second & C.in_set(high)))}}
    out["look5"] = look5

    # 6. 素朴な選び方(前半の生の複勝率の上位)
    t1 = np.bincount(C.pid[C.first], weights=R.top3[C.first], minlength=C.n_p)
    raw1 = np.where(n1 > 0, t1 / np.maximum(n1, 1.0), 0.0)
    look6, _, _ = carry(C, cand, raw1, se1, n1, everything, score=raw1)
    look6["all_candidates_second"] = slim(evaluate(C, C.second & C.in_set(np.flatnonzero(cand))))
    out["look6"] = look6

    rows, lst = pair_rows(C, market)
    out["list"] = lst
    if market == "jra":
        out["examples"] = examples(C)
    return out, rows


def slim(d: dict) -> dict:
    keep = ("n", "pairs", "top5_share", "top3", "exp3", "ex3", "exw", "win_roi", "place_roi", "win_roi_diff", "place_roi_diff")
    return {k: d[k] for k in keep if k in d}


def check_block(C: Ctx) -> dict:
    """見込みの当たり具合(マスの平均を引く前)。帯ごとのずれと回収率は、引き算の根拠として並べる。"""
    R, res = C.R, {}
    for h, name in ((0, "first"), (1, "second")):
        m = R.half == h
        mp = m & C.paid
        res[name] = {"n": int(m.sum()), "top3_minus_exp_pt": round(float((R.top3[m] - R.e3[m]).mean()) * 100, 2),
                     "win_roi": round(float(R.wret[mp].mean()) * 100, 1) if mp.any() else None,
                     "place_roi": round(float(R.pret[mp].mean()) * 100, 1) if mp.any() else None,
                     "by_band": [{"band": BAND_NAMES[b], "n": int((m & (R.band == b)).sum()),
                                  "top3_minus_exp_pt": round(float((R.top3 - R.e3)[m & (R.band == b)].mean()) * 100, 2),
                                  "place_roi": round(float(R.pret[mp & (R.band == b)].mean()) * 100, 1)}
                                 for b in range(len(BANDS)) if (mp & (R.band == b)).any()]}
    res["no_payout_rides"] = int((~C.paid).sum())
    return res


def pair_rows(C: Ctx, market: str) -> tuple[list[dict], dict]:
    """全期間で MIN_RIDES 以上の組の行(一覧と pairs.json)。縮めた値・上乗せは全期間の値。"""
    R, everything = C.R, np.ones(len(C.R.date), bool)
    n, _, mean, se2 = pair_stats(C.pid, C.n_p, everything, C.r3, C.var)
    cand = n >= MIN_RIDES
    sh, tau2, clamped = shrink(mean, se2, cand)
    lift, _, _, _ = leave_out_lift(C.r3, C.jc, C.tc, C.pid, C.pj, C.pt, C.n_j, C.n_t, everything, C.sigma2)
    lsh, ltau2, lclamped = shrink(lift, se2, cand)
    nt = np.bincount(C.tc, minlength=C.n_t).astype(float)

    def per(v, mask=everything):
        return np.bincount(C.pid[mask], weights=v[mask], minlength=C.n_p)

    npaid = np.bincount(C.pid[C.paid], minlength=C.n_p).astype(float)
    win, top3, e3 = per(R.win), per(R.top3), per(R.e3)
    wr, pr = per(np.where(C.paid, R.wret, 0.0), C.paid), per(np.where(C.paid, R.pret, 0.0), C.paid)
    halves = [pair_stats(C.pid, C.n_p, m, C.r3, C.var) for m in (C.first, C.second)]
    main_k: dict[int, Counter] = defaultdict(Counter)
    if market == "nar":
        for p, k in zip(C.pid.tolist(), R.klass.tolist()):
            main_k[p][k] += 1
    rows = []
    for p in sorted(np.flatnonzero(cand).tolist(), key=lambda i: (-sh[i], i)):  # 縮めた値の大きい順(丸める前の値で並べる)
        tkey, jid = str(C.tu[C.pt[p]]), str(C.ju[C.pj[p]])
        row = {"tkey": tkey, "jid": jid, "trainer": R.names.get("T:" + tkey, tkey), "jockey": R.names.get("J:" + jid, jid),
               "n": int(n[p]), "share": round(float(n[p] / nt[C.pt[p]]), 3), "win": round(float(win[p] / n[p]), 4),
               "top3": round(float(top3[p] / n[p]), 4), "exp3": round(float(e3[p] / n[p]), 4),
               "ex3": round(float(mean[p]) * 100, 2), "se": round(float(np.sqrt(se2[p])) * 100, 2),
               "shrunk": round(float(sh[p]) * 100, 3), "lift": round(float(lift[p]) * 100, 2), "lift_shrunk": round(float(lsh[p]) * 100, 3),
               "win_roi": round(float(wr[p] / npaid[p]) * 100, 1) if npaid[p] else None,
               "place_roi": round(float(pr[p] / npaid[p]) * 100, 1) if npaid[p] else None,
               "h1": [int(halves[0][0][p]), round(float(halves[0][2][p]) * 100, 2)],
               "h2": [int(halves[1][0][p]), round(float(halves[1][2][p]) * 100, 2)]}
        if market == "nar":
            row["track"] = TRACK.get(main_k[p].most_common(1)[0][0], "")
        rows.append(row)
    lst = {"pairs": len(rows), "true_sd_pt": round(float(np.sqrt(tau2)) * 100, 2), "tau_clamped": bool(clamped),
           "lift_true_sd_pt": round(float(np.sqrt(ltau2)) * 100, 2), "lift_tau_clamped": bool(lclamped),
           "plus": rows[:LIST_N], "minus": rows[::-1][:LIST_N]}
    return rows, lst


def examples(C: Ctx) -> list[dict]:
    """ユーザーの例(騎乗数が少なくても出す)。全部・平場・特別以上。"""
    R, res = C.R, []
    for jid, tcode, label in EXAMPLES:
        base = (R.jockey == jid) & (R.trainer == tcode)
        item = {"label": label, "cuts": {}}
        for name, m in (("all", base), ("flat", base & (R.klass == "flat")), ("special", base & (R.klass == "special"))):
            n = int(m.sum())
            if n == 0:
                item["cuts"][name] = {"n": 0}
                continue
            mp = m & C.paid
            item["cuts"][name] = {"n": n, "first": int((m & C.first).sum()), "second": int((m & C.second).sum()),
                                  "win": round(float(R.win[m].mean()), 4), "top3": round(float(R.top3[m].mean()), 4),
                                  "exp3": round(float(R.e3[m].mean()), 4), "ex3": round(float(C.r3[m].mean()) * 100, 2),
                                  "se": round(float(np.sqrt(C.var[m].sum()) / n) * 100, 2),
                                  "win_roi": round(float(R.wret[mp].mean()) * 100, 1) if mp.any() else None,
                                  "place_roi": round(float(R.pret[mp].mean()) * 100, 1) if mp.any() else None}
        res.append(item)
    return res


# ---- 読み込み -------------------------------------------------------------------------------------------

def _names(counter: dict[str, Counter], prefix: str) -> dict:
    return {prefix + k: v.most_common(1)[0][0] for k, v in counter.items() if v}


def _to_rides(rows: list[tuple], names: dict) -> Rides:
    col = lambda i, t: np.array([r[i] for r in rows], dtype=t)  # noqa: E731
    return Rides(col(0, object), col(1, np.int64), col(2, object), col(3, object), col(4, object), col(5, object), col(6, np.int64),
                 col(7, object), col(8, float), col(9, float), col(10, float), col(11, float), col(12, float), col(13, float), names)


def load_jra(results: bool):
    """results=False は着順・オッズ・払戻を読まない(件数の辞書を返す)。"""
    d0, d1 = JRA_WINDOW
    ch = sources.central_db("research", until=d1)
    conn = _ro(ch.path)
    sel = "e.finish_position, e.win_odds" if results else "NULL, NULL"
    races = {rid: (d, "flat" if not (g or "").strip() else "special") for rid, d, g in conn.execute(
        "SELECT r.race_id, r.date, j.grade_code FROM races r JOIN races_jv j ON j.race_id = r.race_id "
        "WHERE r.date BETWEEN ? AND ? AND r.surface IN ('芝', 'ダート')", (d0, d1)).fetchall()}
    ents = conn.execute(
        f"SELECT e.race_id, e.horse_number, e.horse_id, e.jockey_id, e.jockey_name, e.trainer_name, j.trainer_code, j.abnormal, {sel} "
        "FROM entries e JOIN entries_jv j ON j.race_id = e.race_id AND j.horse_number = e.horse_number "
        "JOIN races r ON r.race_id = e.race_id WHERE r.date BETWEEN ? AND ?", (d0, d1)).fetchall()
    pays: dict[str, dict] = defaultdict(lambda: {"単勝": {}, "複勝": {}})
    if results:
        for rid, bt, comb, yen in conn.execute(
                "SELECT p.race_id, p.bet_type, p.combination, p.payout_yen FROM payouts p JOIN races r ON r.race_id = p.race_id "
                "WHERE r.date BETWEEN ? AND ? AND p.bet_type IN ('単勝', '複勝')", (d0, d1)).fetchall():
            if rid in races and str(comb).strip().isdigit():
                pays[rid][bt][int(comb)] = pays[rid][bt].get(int(comb), 0) + int(yen or 0)
    conn.close()
    dates = [d for d, _ in races.values()]
    if dates and (min(dates) < d0 or max(dates) > d1):
        raise SystemExit(f"中央: 窓の外の日付を読んだ({min(dates)}〜{max(dates)})")
    by_race: dict[str, list] = defaultdict(list)
    for e in ents:
        if e[0] in races and e[1] is not None and e[7] not in NOT_STARTED and (not results or (e[9] and e[9] > 0)):
            by_race[e[0]].append(e)
    src = {"db": ch.record(), "races": len(by_race), "max_date": max(dates) if dates else None}
    if not results:
        keep = {rid: v for rid, v in by_race.items() if len(v) >= MIN_RUNNERS}
        return [(races[rid][0], str(e[6] or "").strip(), str(e[3] or "").strip(), races[rid][1], JRA_SPLIT)
                for rid, v in keep.items() for e in v], src
    fixed = json.loads(P37_MARKET.read_text(encoding="utf-8"))["market"]
    jn, tn = defaultdict(Counter), defaultdict(Counter)
    rows = []
    for rid in sorted(by_race, key=lambda x: (races[x][0], x)):
        v = by_race[rid]
        if len(v) < MIN_RUNNERS:
            continue
        d, klass = races[rid]
        odds = {int(e[1]): float(e[9]) for e in v}
        mk, rk = market_probs(odds, fixed), ranks_of(odds)
        has = bool(pays[rid]["単勝"]) and bool(pays[rid]["複勝"])
        for e in v:
            num, tcode, jid = int(e[1]), str(e[6] or "").strip(), str(e[3] or "").strip()
            if not tcode or not jid:
                continue
            f = e[8] if (e[7] in VALID_FINISH and e[8] and e[8] > 0) else None
            _, ew, e3 = mk[num]
            jn[jid][clean_name(e[4])] += 1
            tn[tcode][e[5] or ""] += 1
            rows.append((d, int(d >= JRA_SPLIT), rid, e[2] or "", tcode, jid, band_of(rk[num]), klass, e3, ew,
                         float(f is not None and f <= 3), float(f == 1),
                         pays[rid]["単勝"].get(num, 0) / 100.0 if has else np.nan, pays[rid]["複勝"].get(num, 0) / 100.0 if has else np.nan))
    src.update({"market": "M-a(phase37 dev の固定の係数)", "market_fixed": fixed})
    return _to_rides(rows, {**_names(jn, "J:"), **_names(tn, "T:")}), src


def load_nar(results: bool):
    """results=False は着順・オッズ・払戻を読まない(件数の辞書を返す。取消・除外を含む)。"""
    d0, d1 = NAR_WINDOW
    tables = {"races": "race_id, date, track_code",
              "entries": "race_id, horse_id, horse_number, jockey_id, jockey_name, trainer_name, affiliation"
                         + (", finish_position, win_odds" if results else ""),
              "payouts": "race_id, bet_type" + (", combination, payout_yen" if results else "")}
    conn = load_window_nar(d0, d1, tables=tables)
    races = {rid: (d, str(tc)) for rid, d, tc in conn.execute("SELECT race_id, date, track_code FROM races") if str(tc) in TRACK}
    sel = "finish_position, win_odds" if results else "NULL, NULL"
    ents = conn.execute(f"SELECT race_id, horse_number, horse_id, jockey_id, jockey_name, trainer_name, affiliation, {sel} FROM entries").fetchall()
    pays: dict[str, dict] = defaultdict(lambda: {"単勝": {}, "複勝": {}})
    paid_races = Counter()
    if results:
        for rid, bt, comb, yen in conn.execute("SELECT race_id, bet_type, combination, payout_yen FROM payouts WHERE bet_type IN ('単勝', '複勝')"):
            if rid in races and str(comb).strip().isdigit():
                pays[rid][bt][int(comb)] = pays[rid][bt].get(int(comb), 0) + int(yen or 0)
    else:
        for rid, bt in conn.execute("SELECT DISTINCT race_id, bet_type FROM payouts WHERE bet_type IN ('単勝', '複勝')"):
            if rid in races:
                paid_races[bt] += 1
    conn.close()
    dates = [d for d, _ in races.values()]
    if dates and (min(dates) < d0 or max(dates) > d1):
        raise SystemExit(f"地方: 窓の外の日付を読んだ({min(dates)}〜{max(dates)})")
    ents = [e for e in ents if e[0] in races and e[1] is not None and (not results or (e[8] and e[8] > 0))]
    tkeys = nar_trainer_keys([e[5] or "" for e in ents], [e[6] for e in ents])
    by_race: dict[str, list] = defaultdict(list)
    for e, tk in zip(ents, tkeys):
        by_race[e[0]].append((e, tk))
    src = {"db": "keiba_nar.db(load_window_nar)", "races": len(by_race), "max_date": max(dates) if dates else None}
    if not results:
        src["races_with_payout_rows"] = dict(paid_races)
        keep = {rid: v for rid, v in by_race.items() if len(v) >= MIN_RUNNERS}
        return [(races[rid][0], tk if (e[5] or "") else "", str(e[3] or "").strip(), races[rid][1], NAR_SPLIT)
                for rid, v in keep.items() for e, tk in v], src
    jn, tn = defaultdict(Counter), defaultdict(Counter)
    rows, track, hcb, qs, h3s = [], [], [], [], []
    for rid in sorted(by_race, key=lambda x: (races[x][0], x)):
        v = by_race[rid]
        if len(v) < MIN_RUNNERS:
            continue
        d, tc = races[rid]
        odds = {int(e[1]): float(e[8]) for e, _ in v}
        nums = [int(e[1]) for e, _ in v]
        inv = np.array([1.0 / odds[n] for n in nums])
        q = inv / inv.sum()
        h3 = harville_top3(q)
        rk = ranks_of(odds)
        has = bool(pays[rid]["単勝"]) and bool(pays[rid]["複勝"])
        hc = 0 if len(v) <= 7 else 1 if len(v) <= 11 else 2
        for (e, tk), qi, hi in zip(v, q, h3):
            num, jid, fin = int(e[1]), str(e[3] or "").strip(), e[7]
            jn[jid][clean_name(e[4])] += 1
            tn[tk][f"{e[5]}({e[6]})" if e[6] else (e[5] or "")] += 1
            rows.append([d, int(d >= NAR_SPLIT), rid, e[2] or "", tk if (e[5] or "") else "", jid, band_of(rk[num]), tc, 0.0, 0.0,
                         float(fin is not None and 0 < fin <= 3), float(fin == 1),
                         pays[rid]["単勝"].get(num, 0) / 100.0 if has else np.nan, pays[rid]["複勝"].get(num, 0) / 100.0 if has else np.nan])
            track.append(tc)
            hcb.append(hc)
            qs.append(qi)
            h3s.append(hi)
    e3, ew = nar_market(np.array(track, dtype=object), np.array(hcb), np.array(qs), np.array(h3s),
                        np.array([r[10] for r in rows]), np.array([r[11] for r in rows]), np.array([r[1] for r in rows]))
    kept = []
    for r, a, b in zip(rows, e3, ew):
        if r[4] and r[5]:  # 調教師名・騎手 ID の無い行は、見込みを当てた後で外す
            r[8], r[9] = float(a), float(b)
            kept.append(tuple(r))
    src.update({"market": "M-a の形(phase189: Harville → 場 × 頭数の区分つきのロジスティック。前半・後半ごと)",
                "dropped_no_key": len(rows) - len(kept)})
    return _to_rides(kept, {**_names(jn, "J:"), **_names(tn, "T:")}), src


# ---- counts(着順・オッズ・払戻を読まない) ---------------------------------------------------------------

def count_body(rows: list[tuple]) -> dict:
    """rows = [(日付, 調教師のキー, 騎手 ID, 区分, 前半と後半の境)]。候補の数と、選ぶ数(候補の 10%)。"""
    rows = [r for r in rows if r[1] and r[2]]
    split = rows[0][4] if rows else ""
    first = [r for r in rows if r[0] < split]

    def cands(sub) -> dict:
        c = Counter((r[1], r[2]) for r in sub)
        n = sum(1 for v in c.values() if v >= MIN_RIDES)
        return {"candidates": n, "selected": int(n * FRAC), "measurable": n >= MIN_CAND}

    body = {"rides": len(rows), "first": len(first), "second": len(rows) - len(first),
            "pairs": len({(r[1], r[2]) for r in rows}), "look1_2_3_5_6": cands(first)}
    klasses = sorted({r[3] for r in rows})
    if set(klasses) <= {"flat", "special"}:
        body["look4"] = {k: cands([r for r in first if r[3] == k]) for k in klasses}
    else:
        body["rides_by_track_half"] = {TRACK.get(k, k): [sum(1 for r in first if r[3] == k), sum(1 for r in rows if r[3] == k and r[0] >= split)]
                                      for k in klasses}
    return body


def run_counts() -> dict:
    jra, js = load_jra(results=False)
    nar, ns = load_nar(results=False)
    return {"made_at": datetime.now(JST).isoformat(timespec="seconds"), "head": git_head(),
            "jra": {"window": list(JRA_WINDOW), "split": JRA_SPLIT, **js, **count_body(jra)},
            "nar": {"window": list(NAR_WINDOW), "split": NAR_SPLIT, "note": "取消・除外を含む数(オッズを読まないため)", **ns, **count_body(nar)}}


# ---- 表 -------------------------------------------------------------------------------------------------

def _ci(d: dict | None, unit: str = "") -> str:
    if not d:
        return "—"
    return f"{d['v']:+.1f}{unit} [{d['ci95'][0]:+.1f}, {d['ci95'][1]:+.1f}]"


def _group_line(name: str, g: dict) -> str:
    if not g or not g.get("n"):
        return f"| {name} | 0 | — | — | — | — | — | — | — |"
    return (f"| {name} | {g['n']:,} | {g.get('pairs', '—')}({g.get('top5_share', 0) * 100:.0f}%) | {g['top3'] * 100:.1f}% / {g['exp3'] * 100:.1f}% | "
            f"{_ci(g.get('ex3'))} | {_ci(g.get('exw'))} | {g.get('win_roi', '—')}% | {_ci(g.get('win_roi_diff'))} | "
            f"{g.get('place_roi', '—')}%({_ci(g.get('place_roi_diff'))}) |")


HEAD = ("| 群 | 後半の騎乗 | 組(上位 5 組の割合) | 複勝率 / 見込み | 3着内の超過 pt | 勝ちの超過 pt | 単勝 | 単勝の差 | 複勝(差) |\n"
        "|---|---|---|---|---|---|---|---|---|")


def tables(res: dict) -> str:
    lines = ["# phase274 調教師 × 騎手の組(表)", "",
             "超過 = 3着内の実際 − 人気からの見込み − 同じ人気の帯の平均(pt)。区間は開催日のまとまりの 95%。回収率の差も同じ帯の平均との差。", ""]
    for mk, title in (("jra", "中央 2020〜2024(前半 2020〜22 → 後半 2023〜24)"), ("nar", "地方 2023-10〜2026-06(前半 〜2025-02 → 後半 2025-03〜)")):
        r = res[mk]
        lines += [f"## {title}", "",
                  f"騎乗 {r['rides']['all']:,}(前半 {r['rides']['first']:,}・後半 {r['rides']['second']:,})、組 {r['pairs']:,}、"
                  f"調教師 {r['trainers']:,}・騎手 {r['jockeys']:,}。", ""]
        for key, name in (("look1", "1. 組の全体"), ("look2", "2. 組の上乗せ"), ("look6", "6. 素朴な選び方(前半の生の複勝率の上位)")):
            g = r[key]
            lines += [f"### {name}", ""]
            if not g.get("measurable"):
                lines += [f"候補 {g['candidates']} 組(100 未満)で測れない。", ""]
                continue
            extra = f"、組の差の大きさ(真の標準偏差の見積もり){g['true_sd_pt']}pt{'(下限に当たった = 偶然の範囲)' if g['tau_clamped'] else ''}" if "true_sd_pt" in g else ""
            lines += [f"候補 {g['candidates']:,} 組 → 上位・下位 {g['selected']} 組ずつ{extra}。", "", HEAD]
            for side, label in (("plus", "+(上位)"), ("minus", "−(下位)")):
                s = g[side]
                if key == "look6":
                    lines.append(_group_line(f"{label} 前半の複勝率 {s['first_raw']:.1f}%", s))
                else:
                    lines.append(_group_line(f"{label} 前半 {s['first_raw']:+.1f}(縮めて {s['first_score']:+.2f})", s))
            if key == "look2":
                lines += ["", f"後半の上乗せ(後半のデータで同じ引き算): + {_ci(g['plus'].get('lift2'))}、− {_ci(g['minus'].get('lift2'))}。"
                          f"1 と同じ組: + {g['same_as_look1_plus']}・− {g['same_as_look1_minus']}。"]
            if key == "look6":
                lines += ["", HEAD.split("\n")[0], HEAD.split("\n")[1], _group_line("候補の全部(後半)", g["all_candidates_second"])]
            lines.append("")
        lines += ["### 3. 乗り替わり(1 の組の後半の騎乗を、前走の騎手で分ける)", "", HEAD]
        for side, label in (("plus", "+"), ("minus", "−"), ("other", "その他の候補")):
            for s, sn in (("switch", "乗り替わり"), ("same", "継続"), ("none", "前走なし")):
                lines.append(_group_line(f"{label} {sn}", r["look3"][side][s]))
            lines.append(f"| {label} 乗り替わり − 継続 | | | | {_ci(r['look3'][side]['switch_minus_same'])} | | | | |")
        lines.append("")
        if "look4" in r:
            lines += ["### 4. 平場と特別以上", ""]
            for k, kn in (("flat", "平場"), ("special", "特別以上")):
                g = r["look4"][k]
                if not g.get("measurable"):
                    lines += [f"{kn}: 候補 {g['candidates']} 組(100 未満)で測れない。", ""]
                    continue
                lines += [f"{kn}: 候補 {g['candidates']:,} 組 → {g['selected']} 組ずつ、組の差の大きさ {g['true_sd_pt']}pt"
                          f"{'(下限に当たった)' if g['tau_clamped'] else ''}。", "", HEAD]
                for side, label in (("plus", "+"), ("minus", "−")):
                    lines.append(_group_line(f"{kn} {label} 前半 {g[side]['first_raw']:+.1f}", g[side]))
                lines.append("")
        lines += [f"### 5. たまに使う騎手(前半の割合 {int(SHARE_BORDER * 100)}% 未満 / 以上)", "", HEAD]
        for side, label in (("plus", "+"), ("minus", "−")):
            for s, sn in (("low", "15% 未満"), ("high", "15% 以上")):
                g = r["look5"][side][s]
                lines.append(_group_line(f"{label} {sn}({g['selected']} 組)", g))
        lines.append("")
        c = r["check"]
        lines += ["### 見込みの当たり具合(引き算の前)", ""]
        for h, hn in (("first", "前半"), ("second", "後半")):
            lines.append(f"- {hn}: 3着内の実際 − 見込み {c[h]['top3_minus_exp_pt']:+.2f}pt、単勝 {c[h]['win_roi']}%・複勝 {c[h]['place_roi']}%。帯ごと: "
                         + "、".join(f"{b['band']} {b['top3_minus_exp_pt']:+.1f}pt・複勝 {b['place_roi']}%" for b in c[h]["by_band"]))
        lines.append("")
        lst = r["list"]
        lines += [f"### 一覧(全期間で 30 騎乗以上の {lst['pairs']:,} 組。組の差の大きさ {lst['true_sd_pt']}pt"
                  f"{'(下限に当たった)' if lst['tau_clamped'] else ''}、上乗せ {lst['lift_true_sd_pt']}pt{'(下限に当たった)' if lst['lift_tau_clamped'] else ''})", ""]
        for side, label in (("plus", "人気より来た側の上位"), ("minus", "人気より来なかった側の上位")):
            lines += [f"#### {label}", "",
                      "| 調教師 | 騎手 | 騎乗 | 割合 | 勝率 | 複勝率 | 見込み | 超過 pt(縮めて) | 上乗せ(縮めて) | 単勝 | 複勝 | 前半 | 後半 |",
                      "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
            for x in lst[side]:
                tr = f"{x['trainer']}" + (f"〔{x['track']}〕" if x.get("track") else "")
                lines.append(f"| {tr} | {x['jockey']} | {x['n']} | {x['share'] * 100:.0f}% | {x['win'] * 100:.1f}% | {x['top3'] * 100:.1f}% | "
                             f"{x['exp3'] * 100:.1f}% | {x['ex3']:+.1f}({x['shrunk']:+.2f}) | {x['lift']:+.1f}({x['lift_shrunk']:+.2f}) | "
                             f"{x['win_roi']}% | {x['place_roi']}% | {x['h1'][1]:+.1f}({x['h1'][0]}) | {x['h2'][1]:+.1f}({x['h2'][0]}) |")
            lines.append("")
        if "examples" in r:
            lines += ["### ユーザーの例", "", "| 組 | 区分 | 騎乗(前半・後半) | 勝率 | 複勝率 | 見込み | 超過 pt(±1.96 se) | 単勝 | 複勝 |", "|---|---|---|---|---|---|---|---|---|"]
            for ex in r["examples"]:
                for k, kn in (("all", "全部"), ("flat", "平場"), ("special", "特別以上")):
                    x = ex["cuts"][k]
                    if not x["n"]:
                        lines.append(f"| {ex['label']} | {kn} | 0 | — | — | — | — | — | — |")
                        continue
                    lines.append(f"| {ex['label']} | {kn} | {x['n']}({x['first']}・{x['second']}) | {x['win'] * 100:.1f}% | {x['top3'] * 100:.1f}% | "
                                 f"{x['exp3'] * 100:.1f}% | {x['ex3']:+.1f}(±{1.96 * x['se']:.1f}) | {x['win_roi']}% | {x['place_roi']}% |")
            lines.append("")
    return "\n".join(lines) + "\n"


# ---- 実行 -----------------------------------------------------------------------------------------------

def git_head() -> str:
    return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def dirty() -> bool:
    r = subprocess.run(["git", "status", "--porcelain", "--", str(THIS.relative_to(ROOT)).replace("\\", "/"), *DEPS],
                       cwd=ROOT, capture_output=True, text=True)
    return bool(r.stdout.strip())


def run_explore() -> tuple[dict, dict]:
    res: dict = {"made_at": datetime.now(JST).isoformat(timespec="seconds"), "head": git_head(),
                 "script_sha256": hashlib.sha256(THIS.read_bytes()).hexdigest(),
                 "params": {"min_rides": MIN_RIDES, "frac": FRAC, "min_cand": MIN_CAND, "share_border": SHARE_BORDER, "min_unit": MIN_UNIT,
                            "bands": BAND_NAMES, "jra": {"window": list(JRA_WINDOW), "split": JRA_SPLIT},
                            "nar": {"window": list(NAR_WINDOW), "split": NAR_SPLIT}}}
    pairs = {}
    for mk, loader in (("jra", load_jra), ("nar", load_nar)):
        rides, src = loader(results=True)
        body, rows = analyze(rides, mk)
        res[mk] = {"source": src, **body}
        pairs[mk] = rows
    return res, pairs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=("counts", "run"))
    a = ap.parse_args(argv)
    LOGS.mkdir(parents=True, exist_ok=True)
    if a.mode == "counts":
        res = run_counts()
        COUNTS.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0
    if OUT.exists():
        raise SystemExit(f"{OUT.name} がある(1 回だけ)")
    if dirty():
        raise SystemExit("このスクリプトか依存(phase214・nar_jockey_track・db_window)に未コミットの変更がある。コミットしてから run")
    res, pairs = run_explore()
    text = json.dumps(res, ensure_ascii=False, indent=1)
    OUT.write_text(text, encoding="utf-8")
    PAIRS.write_text(json.dumps(pairs, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    TABLES_MD.write_text(tables(res), encoding="utf-8")
    print(f"run.json sha256 {hashlib.sha256(text.encode('utf-8')).hexdigest()[:12]} / 表は {TABLES_MD.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
