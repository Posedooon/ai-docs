"""phase146 下調べ: 0B41 O1 の複勝の最低・最高オッズと複勝票数(百円)から、各馬の複勝の票を逆算する。

純粋関数だけ(DB・ファイル・ネットワークなし)。結果の列(着順・払戻)は使わない。
他の担当の使い方:
    import sys; sys.path.insert(0, r'<この folder>')
    from place_invert import estimate_place_votes, estimate_place_votes_detail
    votes, f = estimate_place_votes(rec.place, rec.place_sold, rec.n_runners)   # rec = scripts.jvodds.o1.O1Record
    d = estimate_place_votes_detail(...)   # f_min / f_max(表示と矛盾しない f の範囲)、exact(表示の再現率)も返す

払戻の式(倍率、切り捨て・床の前):
  "T": R * (W_i + D/P) / W_i          依頼の式。D = 的中馬以外の票の合計。既定(2020 の O1 の表示を再現した。synth_place.py の D 節)
  "J": 1 + (R*T - S_hit) / (P * W_i)  一般のパリミュチュエルの複勝の式。比較用(2020 の表示とは合わなかった)
表示の最低 = 他の的中馬が「i 以外で票の多い P-1 頭」の場合、最高 = 「票の少ない P-1 頭」の場合。
0.1 倍未満は切り捨て、上限 999.9。P = 3(8 頭以上)/ 2(7 頭以下)。
表示の床: 2020 の O1 では、計算が 1.0 未満の人気馬の表示が 1.1(プラス10 が表示に入る)だった。
  このため表示 1.0 と 1.1 はどちらも「真の値は 表示 + 0.1 未満」の片側の制約としてだけ使う(1.0 の床・1.1 の床のどちらでも正しい)。
"""
from __future__ import annotations

import numpy as np
from scipy.optimize import least_squares, linprog

R_PLACE = 0.8
DEFAULT_FORMULA = "T"
CAP = 999.9
FLOOR_LIKE = 1.1  # この値以下の表示は片側の制約(床の可能性)
_EPS = 1e-9


def n_places(n_runners: int) -> int:
    return 3 if n_runners >= 8 else 2


def raw_pay(w_i, s_hit, total, P, R=R_PLACE, formula=DEFAULT_FORMULA):
    """切り捨て・床の前の倍率。w_i, s_hit(的中馬の票の合計), total は同じ単位(numpy 可)。"""
    if formula == "T":
        return R * (w_i + (total - s_hit) / P) / w_i
    if formula == "J":
        return 1.0 + (R * total - s_hit) / (P * w_i)
    raise ValueError(f"formula は T か J: {formula!r}")


def trunc01(x):
    """0.1 倍未満の切り捨て(= 100 円あたり 10 円未満の切り捨て)。"""
    return np.floor(np.asarray(x, float) * 10 + _EPS) / 10


def _partner_sums(w: np.ndarray, P: int):
    """各馬 i について、i 以外で票の多い P-1 頭の和(big)と少ない P-1 頭の和(small)。"""
    n, k = len(w), P - 1
    desc = np.argsort(-w, kind="stable")
    asc = desc[::-1]
    rank_d = np.empty(n, int)
    rank_d[desc] = np.arange(n)
    rank_a = np.empty(n, int)
    rank_a[asc] = np.arange(n)
    big = np.where(rank_d < k, w[desc[:k + 1]].sum() - w, w[desc[:k]].sum())
    small = np.where(rank_a < k, w[asc[:k + 1]].sum() - w, w[asc[:k]].sum())
    return big, small


def display_min_max(w, P, R=R_PLACE, formula=DEFAULT_FORMULA, cap=CAP, floor=1.0):
    """各馬の表示の (最低, 最高)。w は票(単位自由。0 は無投票 → nan)。floor = 表示の床(1.0、プラス10 を表示に入れるなら 1.1)。"""
    w = np.asarray(w, float)
    total = w.sum()
    big, small = _partner_sums(w, P)
    with np.errstate(divide="ignore", invalid="ignore"):
        lo = raw_pay(w, w + big, total, P, R, formula)
        hi = raw_pay(w, w + small, total, P, R, formula)
    lo = np.clip(trunc01(lo), floor, cap)
    hi = np.clip(trunc01(hi), floor, cap)
    lo[w <= 0] = np.nan
    hi[w <= 0] = np.nan
    return lo, hi


def _coef(o, P, R, formula):
    """倍率 g(x) >= o  <=>  c(o) * x_i + x_Q <= rhs(x_Q は相手の P-1 頭の割合の和、割合の合計は 1)。"""
    if formula == "T":
        return (o - R) * P / R + 1.0, 1.0
    return (o - 1.0) * P + 1.0, R


def _val(v):
    """OddsValue(value, flag) か float を (値, flag) に。"""
    if hasattr(v, "flag"):
        return v.value, v.flag
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return None, "blank"
    v = float(v)
    return v, ("cap" if v >= CAP - _EPS else "ok")


def _rows(lo, hi, unk):
    """(馬, 種類, 表示の値, 型)。型: eq = 真は [o, o+0.1)、floor = 表示 1.1 以下で真は o+0.1 未満だけ、cap = 999.9 以上。"""
    out = []
    for i in unk:
        for kind, arr in (("lo", lo), ("hi", hi)):
            o = arr[i]
            if not np.isfinite(o):
                continue
            if o <= FLOOR_LIKE + _EPS:
                out.append((i, kind, o, "floor"))
            elif o >= CAP - _EPS:
                out.append((i, kind, CAP, "cap"))
            else:
                out.append((i, kind, o, "eq"))
    return out


def _partners(x, i, kind, P):
    others = [j for j in np.argsort(-x, kind="stable") if j != i]
    return others[:P - 1] if kind == "lo" else others[-(P - 1):]


def _pred_g(x, i, Q, P, R, formula):
    return raw_pay(x[i], x[i] + x[Q].sum(), 1.0, P, R, formula)


def _score(x, rows, P, R, formula):
    """(区間からのはみ出し(倍率の単位)の二乗和, 中点からのずれの二乗和)。"""
    viol = mid = 0.0
    for (i, kind, o, t) in rows:
        if x[i] <= 0:
            return np.inf, np.inf
        g = _pred_g(x, i, _partners(x, i, kind, P), P, R, formula)
        if t == "eq":
            v = max(0.0, o - g) + max(0.0, g - (o + 0.1))
            mid += (g - o - 0.05) ** 2
        elif t == "floor":
            v = max(0.0, g - (o + 0.1))
        else:
            v = max(0.0, CAP - g) / CAP
        viol += v * v
    return viol, mid


_SD = 0.1 / np.sqrt(12.0)  # 0.1 倍の切り捨ての一様な誤差の標準偏差


def _fit_ls(lo, hi, zero, P, R, formula, x0):
    """点の推定: 非線形の最小二乗(割合は softmax、残差はオッズの単位 / 0.029)。
    両側の区間の表示は中点に合わせ、床(表示 +0.1 未満)と上限(999.9 以上)は片側のはみ出しだけを罰する。"""
    n = len(lo)
    unk = np.where(~zero)[0]
    rows = _rows(lo, hi, unk)
    ri = np.array([r[0] for r in rows], int)
    rlo = np.array([r[1] == "lo" for r in rows], bool)
    ro = np.array([r[2] for r in rows], float)
    rt = np.array([{"eq": 0, "floor": 1, "cap": 2}[r[3]] for r in rows], int)

    def shares(theta):
        th = np.concatenate([[0.0], theta])
        e = np.exp(th - th.max())
        x = np.zeros(n)
        x[unk] = e / e.sum()
        return x

    def resid(theta):
        x = shares(theta)
        big, small = _partner_sums(x, P)
        part = np.where(rlo, big[ri], small[ri])
        g = raw_pay(x[ri], x[ri] + part, 1.0, P, R, formula)
        r = np.where(rt == 0, g - ro - 0.05, np.where(rt == 1, np.maximum(0.0, g - (ro + 0.1)), np.maximum(0.0, CAP - g)))
        return r / _SD

    if len(rows) == 0:
        return x0, rows
    th0 = np.log(np.maximum(x0[unk], 1e-8))
    th0 = th0[1:] - th0[0]
    sol = least_squares(resid, th0, method="trf", max_nfev=400 if formula == "T" else 100, xtol=1e-12, ftol=1e-12, gtol=1e-12)
    return shares(sol.x), rows


def _starts(lo, hi, zero, P=3, R=R_PLACE, formula=DEFAULT_FORMULA):
    """初期値の候補: (1) 最高の式で相手を 0 と置いた割合、残りは床の馬で等分 (2) 最高・最低・その幾何平均の逆数。"""
    out = []
    x = np.zeros(len(lo))
    rest = []
    for i in range(len(lo)):
        if zero[i]:
            continue
        o = hi[i]
        if np.isfinite(o) and FLOOR_LIKE + _EPS < o < CAP - _EPS:
            c, rhs = _coef(o + 0.05, P, R, formula)
            x[i] = rhs / c
        elif np.isfinite(o) and o >= CAP - _EPS:
            x[i] = 1e-6
        else:
            rest.append(i)
    if rest and x.sum() < 1.0:
        x[rest] = (1.0 - x.sum()) / len(rest)
    if x.sum() > 0:
        out.append(x / x.sum())
    for o in (hi, lo, np.sqrt(np.where(np.isfinite(lo), lo, hi) * np.where(np.isfinite(hi), hi, lo))):
        o0 = np.where(np.isfinite(o), np.maximum(o, 1.05), 1.05)
        x = np.where(zero, 0.0, 1.0 / o0)
        out.append(x / x.sum())
    return out


def _f_range(x, lo, hi, zero, P, R, formula, fav, tol=1e-7):
    """表示と矛盾しない fav の割合の範囲(線形計画。相手の並びは点の推定の並びで固定)。矛盾すれば (None, None)。"""
    unk = np.where(~zero)[0]
    col = {h: c for c, h in enumerate(unk)}
    m = len(unk)
    A, b = [], []
    for (i, kind, o, t) in _rows(lo, hi, unk):
        Q = [j for j in _partners(x, i, kind, P) if j in col]
        if t == "eq":
            bounds = [("le", o), ("ge", o + 0.1)]      # o <= g < o + 0.1
        elif t == "floor":
            bounds = [("ge", o + 0.1)]                 # g < o + 0.1
        else:
            bounds = [("le", CAP)]                     # g >= 999.9
        for sense, oo in bounds:
            c, rhs = _coef(oo, P, R, formula)
            row = np.zeros(m)
            row[col[i]] += c
            for j in Q:
                row[col[j]] += 1.0
            if sense == "le":
                A.append(row); b.append(rhs + tol)
            else:
                A.append(-row); b.append(-rhs + tol)
    if not A:
        return None, None
    A, b = np.array(A), np.array(b)
    out = []
    for sgn in (1.0, -1.0):
        cvec = np.zeros(m)
        cvec[col[fav]] = sgn
        res = linprog(cvec, A_ub=A, b_ub=b, A_eq=np.ones((1, m)), b_eq=[1.0], bounds=[(0, 1)] * m, method="highs")
        if res.status != 0:
            return None, None
        out.append(float(res.x[col[fav]]))
    return out[0], out[1]


def estimate_place_votes_detail(place_list, place_sold_100yen, n_runners=None, formula=DEFAULT_FORMULA, R=R_PLACE,
                                with_range=True):
    """逆算の本体。返り値 dict:
    votes(馬番 → 票、百円単位)、shares(馬番 → 割合)、f(最大の割合、点の推定)、fav(その馬番)、
    f_min / f_max(表示と矛盾しない f の範囲。並びは点の推定で固定。矛盾すれば None)、P、n_eq(両側の区間の式の数)、
    exact(1.1 以下・上限以外の表示のうち、推定から作った表示が一致した割合)、rmse01(そのずれ、0.1 倍単位の RMS)。"""
    nums, lo, hi, zero = [], [], [], []
    for item in place_list:
        num, lo_v, hi_v = item[0], item[1], item[2]
        lv, lf = _val(lo_v)
        hv, hf = _val(hi_v)
        if {lf, hf} & {"scratched_before", "scratched_after", "blank"}:
            continue  # 取消・登録なしは走らない
        z = lf == "no_vote" or hf == "no_vote"
        nums.append(int(num))
        zero.append(z)
        lo.append(np.nan if (z or lv is None) else (CAP if lf == "cap" else lv))
        hi.append(np.nan if (z or hv is None) else (CAP if hf == "cap" else hv))
    lo, hi, zero = np.array(lo, float), np.array(hi, float), np.array(zero, bool)
    P = n_places(n_runners if n_runners else len(nums))
    empty = {"votes": {}, "shares": {}, "f": None, "fav": None, "f_min": None, "f_max": None,
             "P": P, "n_eq": 0, "exact": None, "rmse01": None}
    if len(nums) < P + 1 or (~zero).sum() < 2:
        return empty
    best = None
    for x0 in _starts(lo, hi, zero, P, R, formula):
        x, rows = _fit_ls(lo, hi, zero, P, R, formula, x0)
        viol, mid = _score(x, rows, P, R, formula)
        sc = viol + 1e-3 * mid
        if best is None or sc < best[0]:
            best = (sc, x, rows)
        if viol < 1e-12:
            break
    _sc, x, rows = best
    n_eq = sum(1 for r in rows if r[3] == "eq")
    fav = int(np.argmax(x))
    f_min = f_max = None
    if with_range:
        f_min, f_max = _f_range(x, lo, hi, zero, P, R, formula, fav)
    plo, phi = display_min_max(x, P, R, formula)
    disp, pred = np.concatenate([lo, hi]), np.concatenate([plo, phi])
    ok = np.isfinite(disp) & (disp > FLOOR_LIKE + _EPS) & (disp < CAP - _EPS)
    exact = float(np.mean(np.abs(pred[ok] - disp[ok]) < 0.05)) if ok.any() else None
    rmse = float(np.sqrt(np.mean(((pred[ok] - disp[ok]) / 0.1) ** 2))) if ok.any() else None
    total = float(place_sold_100yen) if place_sold_100yen else float("nan")
    return {
        "votes": {nums[k]: float(x[k] * total) for k in range(len(nums))},
        "shares": {nums[k]: float(x[k]) for k in range(len(nums))},
        "f": float(x[fav]), "fav": nums[fav], "f_min": f_min, "f_max": f_max,
        "P": P, "n_eq": n_eq, "exact": exact, "rmse01": rmse,
    }


def estimate_place_votes(place_list, place_sold_100yen, n_runners=None, formula=DEFAULT_FORMULA, R=R_PLACE):
    """O1Record.place((馬番, OddsValue 最低, OddsValue 最高, 人気) の並び)と複勝票数(百円)から
    (馬番 → 推定の票(百円単位) の dict, f = 最大の票の割合) を返す。逆算できないときは ({}, None)。"""
    d = estimate_place_votes_detail(place_list, place_sold_100yen, n_runners, formula, R, with_range=False)
    return d["votes"], d["f"]
