"""H4 血統 × 馬場(reports/phase44_h004_pedigree_going_design.md v2、8章を優先)。読み取りのみ・ネットワークなし。Issue: Posedooon/ai-docs #4。

- 父(母父)の産駒の「重・不良の超過 − 良の超過」d を、**レースの年の前の年の終わりまで**の産駒の騎乗(本人を除く・中心化した超過)から作り、縮小する
  (2024 のレース → 2023 以前のデータだけ。評価年のレース・それ以降のレースは血統の値に入らない)。
- 主の特徴 ped_wet = [今回が重・不良] × d(父・母父の分かる方の平均)。
- 全モデル共通の対照: 市場2列・血統の欠けの印・父母父の主効果・[重・不良] × log 期待3着内率。
- M1 Market / M2 + A1 / M3 + ped_wet / M4 + A1 + ped_wet。G-A(M3 vs M1)→ G-B(M4 vs M2)。
- 評価: 拡大窓の3年(学習 2021→評価 2022、2021〜22→2023、2021〜23→2024)の重・不良のレースの3着内の対数損失の差をまとめる。

使い方:
  python scripts/h004_pedigree_going.py --counts   品質・k・安定性(まとめの値だけ)・検出力 → 検定できるか
  python scripts/h004_pedigree_going.py --dev      開発期間(1回だけ)
"""
from __future__ import annotations

import copy
import json
import math
import pickle
import sqlite3
import sys
from collections import defaultdict
from datetime import date as _date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import h009_escape_pressure as hp  # noqa: E402
import horse_aptitude as ha  # noqa: E402
import market_lore_check as ml  # noqa: E402
from fade_check import materialize  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402
from keiba_ai.model import HorseRaceAdvisor  # noqa: E402

DEV = ("2021-01-01", "2024-12-31")
WINDOWS = ((("2021-01-01", "2021-12-31"), ("2022-01-01", "2022-12-31")),
           (("2021-01-01", "2022-12-31"), ("2023-01-01", "2023-12-31")),
           (("2021-01-01", "2023-12-31"), ("2024-01-01", "2024-12-31")))
K_END_MAX = "2023-12-31"  # k の推定に使う騎乗の最後(評価年ごとに、その前の年の終わりまでで推定する。案B、2026-10-09 ユーザーの決定)
MARKET_FIT = ("2020-01-01", "2021-12-31")
LAST_ALLOWED = "2025-12-31"
OUT_DIR = ROOT / "reports" / "phase44_logs"
CACHE_DIR = ROOT / "data" / "cache"
P37 = ROOT / "reports" / "phase37_logs" / "dev.json"
EXTRA_DB = ROOT / "keiba_extra.db"
HEAVY = ("重", "不良")
DEC_EDGES = (0.03, 0.05, 0.07, 0.10, 0.14, 0.20, 0.28, 0.38, 0.52)  # 期待3着内率の十分位の目安(phase42 counts の値を丸めた、市場だけの量)
K_DEFAULT = 1000.0
K_MIN_H = 20
K_MIN_G = 20
K_MIN_MAIN = 50
MIN_COVERAGE = 0.9
REL_MIN = 0.2
REL_MIN_SIRES = 30
REL_SIRE_RIDES = 50
POWER_MIN = 0.5
N_BOOT = 10_000
N_NULL = 200
N_INJECT = 100


# ---- 部品(テストあり) -------------------------------------------------------------
def going3(cond: str | None) -> str:
    return "重" if cond in HEAVY else ("稍" if cond == "稍重" else "良")


def dec_of(exp3: float) -> int:
    return int(np.searchsorted(DEC_EDGES, exp3))


class SireStats:
    """(親, 芝ダ) ごとの産駒の中心化した超過。本人の分を引けるよう (親, 芝ダ, 馬) も持つ。update_day は日の終わりだけ。"""

    def __init__(self):
        self.par = defaultdict(lambda: np.zeros(8))  # (親, 芝ダ) → [n良, Σ良, n稍, Σ稍, n重, Σ重, n全, Σ全]
        self.own = defaultdict(lambda: np.zeros(8))  # (親, 芝ダ, 馬)

    @staticmethod
    def _vec(g: str, ec: float) -> np.ndarray:
        v = np.zeros(8)
        j = {"良": 0, "稍": 2, "重": 4}[g]
        v[j], v[j + 1], v[6], v[7] = 1.0, ec, 1.0, ec
        return v

    def add(self, parent, surface, horse, g, ec):
        v = self._vec(g, ec)
        self.par[(parent, surface)] += v
        self.own[(parent, surface, horse)] += v

    def raw(self, parent, surface, horse) -> np.ndarray:
        """本人を除いた合計。親が無ければ None。"""
        if not parent:
            return None
        p = self.par.get((parent, surface))
        if p is None:
            return np.zeros(8)
        o = self.own.get((parent, surface, horse))
        return p - o if o is not None else p.copy()


def d_and_main(v: np.ndarray | None, k_d: float, k_main: float, soft: bool = False) -> tuple[float, float, float] | None:
    """(縮小した d, 縮小した主効果, 重の件数)。soft = True は稍重も道悪に入れる版(参考)。"""
    if v is None:
        return None
    ng, sg, ns, ss, nh, sh, na, sa = v
    if soft:
        nh, sh = nh + ns, sh + ss
    d = ((sh / nh - sg / ng) * nh / (nh + k_d)) if (nh > 0 and ng > 0) else 0.0
    main = sa / (na + k_main) if na > 0 else 0.0
    return float(d), float(main), float(nh)


def combine(a, b):
    """父・母父の分かる方の平均(片方だけなら、その値)。両方無ければ None。"""
    vals = [x for x in (a, b) if x is not None]
    return float(np.mean(vals)) if vals else None


def estimate_k(rides: list[tuple], end: str = K_END_MAX) -> dict:
    """rides: [(日付, 親, 芝ダ, 良/稍/重, ec)]。end までの騎乗で推定。d は差の分散 σ²(1/n重 + 1/n良) で τ² を出す。"""
    rides = [r[1:] for r in rides if r[0] <= end]
    by = defaultdict(lambda: {"良": [], "稍": [], "重": []})
    for p, s, g, ec in rides:
        by[(p, s)][g].append(ec)
    allv = np.array([r[3] for r in rides]) if rides else np.zeros(1)
    sigma2 = float(allv.var()) if len(allv) > 1 else 0.13
    ds, vs, means, mv = [], [], [], []
    for v in by.values():
        h, g = v["重"], v["良"]
        if len(h) >= K_MIN_H and len(g) >= K_MIN_G:
            ds.append(np.mean(h) - np.mean(g))
            vs.append(sigma2 * (1 / len(h) + 1 / len(g)))
        a = h + g + v["稍"]
        if len(a) >= K_MIN_MAIN:
            means.append(np.mean(a))
            mv.append(sigma2 / len(a))

    def k_of(xs, vv, nm):
        if len(xs) < 5:
            return {"k": K_DEFAULT, "tau2": None, "groups": len(xs), "note": "群が少ない"}
        tau2 = float(np.var(xs) - np.mean(vv))
        return {"k": float(sigma2 / tau2) if tau2 > 0 else K_DEFAULT, "tau2": tau2, "groups": len(xs), "sigma2": sigma2,
                "note": None if tau2 > 0 else "本当のばらつきを確認できない(τ² ≤ 0)"}
    return {"d": k_of(ds, vs, "d"), "main": k_of(means, mv, "main")}


# ---- データを作る -------------------------------------------------------------------
class Race:
    __slots__ = ("race_id", "date", "keys", "finish", "horse_numbers", "X", "a1", "exp3", "qwin", "top3", "surface", "going",
                 "raw_s", "raw_d", "raw_s_odd", "raw_d_odd", "raw_s_even", "raw_d_even", "own_heavy", "sire", "dsire", "v3ped")


def load_ped(path: Path = EXTRA_DB) -> dict:
    if not path.exists():
        return {}
    c = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    return {h: (s, d) for h, s, d in c.execute("SELECT horse_id, sire_id, dam_sire_id FROM pedigree WHERE status='ok'")}


def build(end: str, market: str = "fit", refresh: bool = False):
    """(Dev 以降のレース, 2020〜2023 の騎乗 [(日付, 親, 芝ダ, 馬場, ec)])。market = 'fit'(2020〜2021 で推定)/ 'p37'(phase31 の固定の値、感度)。"""
    if end > LAST_ALLOWED:
        raise RuntimeError("2026 は読まない(v3 の最終の検証の期間)")
    cache = CACHE_DIR / f"phase44_rows_{end}_{market}.pkl"
    if cache.exists() and not refresh:
        return pickle.loads(cache.read_bytes())
    import v3_features as v3f
    conn = materialize(end=end)
    hr = ha.load_races(conn, end=end)
    if market == "fit":
        ha.market(hr, fit_period=MARKET_FIT)
    else:
        ha.market(hr, fit_period=DEV, fixed=json.loads(P37.read_text(encoding="utf-8"))["market"])
    mk = {r.race_id: {x.horse_id: (x.exp3, x.q) for x in r.runners} for r in hr}
    meta = {rid: (sf, cond, conds, name) for rid, sf, cond, conds, name in conn.execute(
        "SELECT race_id, surface, track_condition, conditions, race_name FROM races")}
    ped = load_ped()
    v3ped = v3f.pedigree_features(conn, end, v3f.load_pedigree())
    score = HorseRaceAdvisor().score
    hist = m2.HorseHistoryV2()
    st, so, se = SireStats(), SireStats(), SireStats()
    cen = defaultdict(lambda: [0, 0.0])  # (芝ダ, 馬場, 十分位) → [n, Σe]
    own_heavy = defaultdict(int)  # (馬, 芝ダ) → 重・不良の過去走の数
    k_rides, out = [], []
    cur_year, fz = None, None
    for di, (d, race_ids) in enumerate(m2._races_by_date(conn)):
        if d[:4] != cur_year:
            # 血統の値は「評価年の前の年の終わり」で固定する(2026-10-09 ユーザーの決定: 2024 評価 → 2023 以前で作る)
            cur_year = d[:4]
            fz = (copy.deepcopy(st), copy.deepcopy(so), copy.deepcopy(se))
        loaded, day = [], []
        for rid in race_ids:
            race = m2.storage.get_race(conn, rid) or {}
            entries = m2.storage.get_entries_for_race(conn, rid)
            keys = [e.get("horse_id") or str(e.get("horse_number")) for e in entries]
            loaded.append((rid, race, entries, keys))
            sf, cond, conds, name = meta[rid]
            if m2.is_jump_race(conds) or m2.is_debut_race(conds) or "新馬" in (name or "") or sf not in ("芝", "ダート"):
                continue
            runners, _ = m2.split_runners(entries)
            rkeys = [k for k, e in zip(keys, entries) if e in runners]
            m = mk.get(rid)
            if m is None or set(m) != set(rkeys) or len(rkeys) < 5 or len(set(rkeys)) != len(rkeys) \
                    or not all(e.get("horse_number") for e in runners):
                continue
            finish = [e.get("finish_position") or m2.DNF_POSITION for e in runners]
            g = going3(cond)
            exp3 = np.array([m[k][0] for k in rkeys])
            top3 = np.array([1.0 if f <= 3 else 0.0 for f in finish])
            for k, y, ex in zip(rkeys, top3, exp3):
                day.append((k, sf, g, float(y - ex), dec_of(float(ex))))
            if d < DEV[0] or finish.count(1) != 1:
                continue
            feats = hist.features_for_race(race, runners, rkeys)
            r = Race()
            r.race_id, r.date, r.keys = rid, d, rkeys
            r.finish = dict(zip(rkeys, finish))
            r.horse_numbers = {k: e["horse_number"] for k, e in zip(rkeys, runners)}
            r.X = np.array([[f[nm] for nm in hp.V2N] for f in feats], dtype=float)
            r.a1 = np.array([score({n: f[n] for n in m2.A1_FEATURES}) for f in feats])
            r.exp3, r.qwin, r.top3 = exp3, np.array([m[k][1] for k in rkeys]), top3
            r.surface, r.going = sf, g
            sires = [ped.get(k, (None, None)) for k in rkeys]
            r.sire, r.dsire = [s for s, _ in sires], [x for _, x in sires]
            f_st, f_so, f_se = fz  # 前の年の終わりの時点の血統の集計(今の年のレースは入らない)
            r.raw_s = [f_st.raw(s, sf, k) for (s, _), k in zip(sires, rkeys)]
            r.raw_d = [f_st.raw(x, sf, k) for (_, x), k in zip(sires, rkeys)]
            r.raw_s_odd = [f_so.raw(s, sf, k) for (s, _), k in zip(sires, rkeys)]
            r.raw_d_odd = [f_so.raw(x, sf, k) for (_, x), k in zip(sires, rkeys)]
            r.raw_s_even = [f_se.raw(s, sf, k) for (s, _), k in zip(sires, rkeys)]
            r.raw_d_even = [f_se.raw(x, sf, k) for (_, x), k in zip(sires, rkeys)]
            r.own_heavy = np.array([own_heavy[(k, sf)] for k in rkeys])
            r.v3ped = np.array([v3ped.get((rid, k), np.r_[np.zeros(len(v3f.PED_FEATURES) - 1), 1.0]) for k in rkeys])
            out.append(r)
        hist.update_day([(race, entries, keys) for _rid, race, entries, keys in loaded])
        # 中心化は前の日までの平均で(その日の騎乗を足す前に)
        recs = []
        for k, sf, g, e, dc in day:
            n, s = cen[(sf, g, dc)]
            ec = e - (s / n if n else 0.0)
            recs.append((k, sf, g, ec))
        for k, sf, g, e, dc in day:
            cen[(sf, g, dc)][0] += 1
            cen[(sf, g, dc)][1] += e
        target = so if di % 2 else se
        for k, sf, g, ec in recs:
            s, x = ped.get(k, (None, None))
            for parent in (s, x):
                if parent:
                    st.add(parent, sf, k, g, ec)
                    target.add(parent, sf, k, g, ec)
                    if d <= K_END_MAX:
                        k_rides.append((d, parent, sf, g, ec))
            if g == "重":
                own_heavy[(k, sf)] += 1
    res = (out, k_rides)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(pickle.dumps(res))
    return res


# ---- 特徴とモデル -------------------------------------------------------------------
def features(r: Race, k: dict, odd_even: str | None = None, soft: bool = False, only: str | None = None,
             drop_sires: set | None = None) -> dict:
    rs = r.raw_s if odd_even is None else (r.raw_s_odd if odd_even == "odd" else r.raw_s_even)
    rd = r.raw_d if odd_even is None else (r.raw_d_odd if odd_even == "odd" else r.raw_d_even)
    kd, km = k["d"]["k"], k["main"]["k"]
    wet = 1.0 if (r.going == "重" or (soft and r.going == "稍")) else 0.0
    wsc = (0.5 if r.going == "稍" else 1.0) if soft else 1.0
    dd, mm, miss = [], [], []
    for i in range(len(r.keys)):
        a = d_and_main(rs[i], kd, km, soft) if only != "dsire" else None
        b = d_and_main(rd[i], kd, km, soft) if only != "sire" else None
        if drop_sires and r.sire[i] in drop_sires:
            a = None
        dv = combine(a[0] if a else None, b[0] if b else None)
        mv = combine(a[1] if a else None, b[1] if b else None)
        dd.append(0.0 if dv is None else dv)
        mm.append(0.0 if mv is None else mv)
        miss.append(1.0 if (r.sire[i] is None and r.dsire[i] is None) else 0.0)
    dd = np.array(dd)
    return {"ped_wet": wet * wsc * dd, "d": dd, "main": np.array(mm), "miss": np.array(miss), "wet": wet}


def model_X(r: Race, f: dict, kind: str) -> np.ndarray:
    lg = np.log(np.clip(r.exp3, 1e-6, None))
    cols = [hp.mkt_cols(r), f["miss"][:, None], f["main"][:, None], (f["wet"] * lg)[:, None]]
    if kind in ("M2", "M4"):
        cols.append(r.a1[:, None])
    if kind in ("V2", "V4"):
        cols.append(r.X)
    if kind in ("P0", "P1"):
        cols.append(r.v3ped)
    if kind in ("M3", "M4", "V4", "P1"):
        cols.append(f["ped_wet"][:, None])
    return np.hstack(cols)


def period(races, p):
    return [r for r in races if p[0] <= r.date <= p[1]]


def window_ks(k_by_year: dict) -> list[dict]:
    """counts.json の k(評価年 → k)を窓の順に。"""
    return [k_by_year[ep[0][:4]] for _, ep in WINDOWS]


def make_fmaps(races, ks: list[dict], **kw) -> list[dict]:
    """窓ごとの特徴(その窓の k で作る。案B: k は評価年の前の年の終わりまでで推定)。"""
    return [{r.race_id: features(r, k, **kw) for r in races} for k in ks]


def window_ll(races, fmaps, kinds, finishes=None, w0=None):
    """3つの窓で学習・評価。fmaps は窓ごとの特徴の辞書のリスト。返り値: {kind: [(評価年のレース, 損失, 予想, 3着内)...]}。
    重・不良のレースだけを評価に残す。"""
    out = {kd: [] for kd in kinds}
    for wi, (tp, ep) in enumerate(WINDOWS):
        fmap = fmaps[wi]
        tr, ev = period(races, tp), period(races, ep)
        evh = [r for r in ev if r.going == "重"]
        for kd in kinds:
            Xtr = [model_X(r, fmap[r.race_id], kd) for r in tr]
            fin = None if finishes is None else [finishes[r.race_id] for r in tr]
            mdl = hp.fit_cl(hp.stack(tr, Xtr, fin), w0=None if w0 is None else w0.get(kd))
            ys = [r.top3 for r in evh] if finishes is None else hp.top3_from_finishes(evh, [finishes[r.race_id] for r in evh])
            ps = hp.top3_probs(mdl, [model_X(r, fmap[r.race_id], kd) for r in evh])
            ll = np.array([hp.binary_ll(p, y).sum() for p, y in zip(ps, ys)])
            out[kd].append((evh, ll, ps, ys))
    return out


def pooled_gain(res, a, b, n_boot=N_BOOT, per_window=False) -> dict:
    races = [r for (evh, _, _, _) in res[a] for r in evh]
    la = np.concatenate([x[1] for x in res[a]])
    lb = np.concatenate([x[1] for x in res[b]])
    den = np.array([len(r.keys) for r in races], float)
    bb, nb = hp.day_blocks([r.date for r in races])
    rr = hp.ratio_ci((la - lb) * 1000, den, bb, nb, 0, n_boot)
    out = {"gain_x1000": rr["est"], "ci95": rr["ci95"], "ci90": rr["ci90"], "p_two_sided": rr["p_two_sided"],
           "races": len(races), "horses": int(den.sum()), "days": int(nb)}
    if per_window:
        out["by_window"] = []
        for (evh, l1, _, _), (_, l2, _, _) in zip(res[a], res[b]):
            dn = sum(len(r.keys) for r in evh)
            out["by_window"].append({"eval_year": evh[0].date[:4] if evh else None, "races": len(evh),
                                     "gain_x1000": float((l1 - l2).sum() / max(dn, 1) * 1000)})
    return out


def _write(name, obj):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")


# ---- --counts -----------------------------------------------------------------------
def coverage(races) -> dict:
    hv = [i for r in races if r.going == "重" for i in range(len(r.keys))]
    rs = [r for r in races if r.going == "重"]
    n = sum(len(r.keys) for r in rs)
    s = sum(1 for r in rs for x in r.sire if x)
    d = sum(1 for r in rs for x in r.dsire if x)
    return {"heavy_races": len(rs), "heavy_horses": n, "sire_known": s / max(n, 1), "dsire_known": d / max(n, 1), "_": len(hv) == n}


def reliability(races, k) -> dict:
    rs = [r for r in races if r.going == "重" and DEV[0] <= r.date <= DEV[1]]
    fo = [features(r, k, "odd") for r in rs]
    fe = [features(r, k, "even") for r in rs]
    a, b = np.concatenate([f["ped_wet"] for f in fo]), np.concatenate([f["ped_wet"] for f in fe])
    ma, mb = np.concatenate([f["main"] for f in fo]), np.concatenate([f["main"] for f in fe])
    # 片方の半分で重・不良の産駒の騎乗が 50 以上の父の数(最後の行の時点の累積で数える)
    last = {}
    for r in rs:
        for s, v in zip(r.sire, r.raw_s_odd):
            if s and v is not None:
                last[(s, r.surface)] = v[4]
    n_sires = sum(1 for v in last.values() if v >= REL_SIRE_RIDES)
    ok = (np.abs(a) > 0) | (np.abs(b) > 0)
    return {"rows": int(len(a)), "rows_nonzero": int(ok.sum()), "sires_ge50_heavy_odd_half": n_sires,
            "r_ped_wet": float(np.corrcoef(a[ok], b[ok])[0, 1]) if ok.sum() > 10 else None,
            "r_main": float(np.corrcoef(ma, mb)[0, 1])}


def power_sims(races, ks) -> dict:
    """ks: 窓ごとの k。真の値のモデルは最後の窓(学習 2021〜2023)の特徴で作る。"""
    dev = period(races, DEV)
    fmaps = make_fmaps(dev, ks)
    fmap = fmaps[-1]
    big_tr = period(races, WINDOWS[-1][0])
    base = hp.fit_cl(hp.stack(big_tr, [model_X(r, fmap[r.race_id], "M2") for r in big_tr]))
    S = {r.race_id: hp.scores(base, model_X(r, fmap[r.race_id], "M2")) for r in dev}
    zall = np.concatenate([fmap[r.race_id]["ped_wet"] for r in dev if r.going == "重"])
    mu, sd = zall.mean(), (zall.std() or 1.0)
    Z = {r.race_id: ((fmap[r.race_id]["ped_wet"] - mu) / sd) * (1.0 if r.going == "重" else 0.0) for r in dev}
    # 効果の大きさ: 重・不良の馬の Δp の上位・下位 10% の平均が ±1pt になる delta
    dps = []
    for r in dev:
        if r.going != "重":
            continue
        s0 = S[r.race_id]
        p0 = hp.harville_top3(np.exp(s0 - s0.max()) / np.exp(s0 - s0.max()).sum())
        s1 = s0 + 0.1 * Z[r.race_id]
        p1 = hp.harville_top3(np.exp(s1 - s1.max()) / np.exp(s1 - s1.max()).sum())
        dps.append(p1 - p0)
    dp = np.concatenate(dps)
    a0 = (dp[dp >= np.quantile(dp, 0.9)].mean() - dp[dp <= np.quantile(dp, 0.1)].mean()) / 2
    delta = 0.1 * 0.01 / a0 if a0 > 1e-9 else 0.1
    w0 = {"M2": base["coef"], "M4": np.concatenate([base["coef"], [0.0]])}
    sizes = np.array([len(r.keys) for r in dev])
    starts = np.concatenate([[0], np.cumsum(sizes)[:-1]])
    race_of = np.repeat(np.arange(len(dev)), sizes)
    Sall = np.concatenate([S[r.race_id] for r in dev])
    Zall = np.concatenate([Z[r.race_id] for r in dev])

    def one(rng, dl):
        fin = hp.sample_top3(Sall + dl * Zall, race_of, starts, rng)
        fins = {r.race_id: f for r, f in zip(dev, fin)}
        res = window_ll(dev, fmaps, ("M2", "M4"), fins, w0)
        races_ = [r for (evh, _, _, _) in res["M2"] for r in evh]
        l2 = np.concatenate([x[1] for x in res["M2"]])
        l4 = np.concatenate([x[1] for x in res["M4"]])
        den = np.array([len(r.keys) for r in races_], float)
        bb, nb = hp.day_blocks([r.date for r in races_])
        g, s = hp._quick_se(l2 - l4, den, bb, nb)
        return g * 1000, s * 1000

    def many(rng, dl, n, label):
        res = []
        for i in range(n):
            res.append(one(rng, dl))
            if (i + 1) % 10 == 0:
                print(f"[sim] {label} {i + 1}/{n}", file=sys.stderr, flush=True)
        return np.array(res)
    rng = np.random.default_rng(0)
    null = many(rng, 0.0, N_NULL, "null")
    inj = many(rng, delta, N_INJECT, "inject")
    return {"delta": float(delta), "null_GB_mean_x1000": float(null[:, 0].mean()), "null_GB_sd_x1000": float(null[:, 0].std()),
            "GB_mde_x1000": float(2.8 * null[:, 0].std()), "null_GB_false_pass": float((null[:, 0] - 1.96 * null[:, 1] > 0).mean()),
            "inject_GB_gain_mean_x1000": float(inj[:, 0].mean()), "GB_power": float((inj[:, 0] - 1.96 * inj[:, 1] > 0).mean()),
            "n_null": N_NULL, "n_inject": N_INJECT, "note": "効果は ped_wet に入れた(重・不良の馬の Δp の上位・下位 10% で ±1pt)"}


def run_counts() -> dict:
    if (OUT_DIR / "counts.json").exists():
        raise RuntimeError("counts.json が既にあります(1回だけ)")
    races, k_rides = build(DEV[1])
    cov = coverage(period(races, DEV))
    cov.pop("_", None)
    k_by_year = {ep[0][:4]: estimate_k(k_rides, tp[1]) for tp, ep in WINDOWS}  # 案B: 評価年 → その前の年の終わりまでで推定
    ks = window_ks(k_by_year)
    out = {"commit": ml.git_head(), "races_dev": len(period(races, DEV)), "coverage_heavy": cov, "k": k_by_year,
           "heavy_races_by_year": {y: sum(1 for r in races if r.date.startswith(y) and r.going == "重") for y in ("2021", "2022", "2023", "2024")}}
    if cov["sire_known"] < MIN_COVERAGE:
        out["status"] = "実行しない(重・不良の出走馬で父が分かる割合が 90% 未満)"
        _write("counts.json", out)
        return out
    rel = reliability(races, ks[-1])
    out["reliability(まとめの値だけ)"] = rel
    if rel["sires_ge50_heavy_odd_half"] < REL_MIN_SIRES:
        out["status"] = "判定不能(折半の片方で重・不良の産駒の騎乗 50 以上の父が 30 頭未満)"
    elif rel["r_ped_wet"] is None or rel["r_ped_wet"] < REL_MIN:
        out["status"] = "探索(ped_wet の折半の信頼性が 0.2 未満)"
    else:
        out["status"] = None
    out["power"] = power_sims(races, ks)
    if out["status"] is None:
        out["status"] = "検定する" if out["power"]["GB_power"] >= POWER_MIN else "探索(G-B の検出力が 50% 未満)"
    out["power_note"] = "80% 未満は判定不能になり得る" if out["power"]["GB_power"] < 0.8 else None
    _write("counts.json", out)
    return out


# ---- --dev --------------------------------------------------------------------------
def practical(res) -> dict:
    p2 = np.concatenate([np.concatenate(x[2]) for x in res["M2"]])
    p4 = np.concatenate([np.concatenate(x[2]) for x in res["M4"]])
    y = np.concatenate([np.concatenate(x[3]) for x in res["M2"]])
    dp = p4 - p2
    out = {"mean_abs_dp_pt": float(np.abs(dp).mean() * 100)}
    for nm, sel in (("上げた側", dp >= np.quantile(dp, 0.9)), ("下げた側", dp <= np.quantile(dp, 0.1))):
        mdp, real = float(dp[sel].mean()), y[sel] - p2[sel]
        se = float(real.std() / math.sqrt(sel.sum()))
        out[nm] = {"n": int(sel.sum()), "mean_dp_pt": mdp * 100, "realized_pt": float(real.mean() * 100),
                   "realized_ci95_pt": [float((real.mean() - 1.96 * se) * 100), float((real.mean() + 1.96 * se) * 100)],
                   "i_ok": abs(mdp) >= 0.01, "ii_ok": bool(real.mean() * np.sign(mdp) >= 0.5 * abs(mdp))}
    s2, s4 = hp.calib_slope(p2, y), hp.calib_slope(p4, y)
    out["calibration"] = {"slope_M2": s2, "slope_M4": s4, "worsening": abs(1 - s4) - abs(1 - s2)}
    return out


def phase31_like(races, k) -> dict:
    """副の記述: 今回が重・不良・本人は同じ芝ダの重・不良の経験なし・d が上位 20% の馬の超過(十分位の重みづけの対照との差)。"""
    rows = []
    for r in period(races, DEV):
        if r.going != "重":
            continue
        f = features(r, k)
        for i in range(len(r.keys)):
            if r.own_heavy[i] == 0 and not f["miss"][i]:
                rows.append((r.date, f["d"][i], r.top3[i] - r.exp3[i], dec_of(float(r.exp3[i]))))
    if len(rows) < 50:
        return {"n": len(rows), "note": "件数不足"}
    thr = np.quantile([x[1] for x in rows], 0.8)
    flag = np.array([x[1] >= thr for x in rows])
    e = np.array([x[2] for x in rows])
    dec = np.array([x[3] for x in rows])
    dates = [x[0] for x in rows]
    bb, nb = hp.day_blocks(dates)

    def diff(cnt=None):
        tot, wsum = 0.0, 0.0
        for dcl in np.unique(dec):
            m1, m0 = flag & (dec == dcl), (~flag) & (dec == dcl)
            if cnt is None:
                n1, s1, n0, s0 = m1.sum(), e[m1].sum(), m0.sum(), e[m0].sum()
            else:
                w = cnt[bb]
                n1, s1, n0, s0 = w[m1].sum(), (w * e)[m1].sum(), w[m0].sum(), (w * e)[m0].sum()
            if n1 > 0 and n0 > 0:
                tot += n1 * (s1 / n1 - s0 / n0)
                wsum += n1
        return tot / wsum if wsum else float("nan")
    est = diff()
    rng = np.random.default_rng(0)
    bs = [diff(rng.multinomial(nb, np.full(nb, 1 / nb))) for _ in range(1000)]
    return {"n": len(rows), "n_flag": int(flag.sum()), "diff_pt": est * 100,
            "ci95_pt": [float(np.nanquantile(bs, 0.025) * 100), float(np.nanquantile(bs, 0.975) * 100)]}


def run_dev() -> dict:
    if (OUT_DIR / "dev.json").exists():
        raise RuntimeError("dev.json が既にあります(1回だけ)")
    cnt = json.loads((OUT_DIR / "counts.json").read_text(encoding="utf-8"))
    if cnt["status"] != "検定する":
        raise RuntimeError(f"counts.json の判定は「{cnt['status']}」。検定しない(ユーザーの判断を仰ぐ)")
    races, _ = build(DEV[1])
    ks = window_ks(cnt["k"])
    dev = period(races, DEV)
    res = window_ll(dev, make_fmaps(dev, ks), ("M1", "M2", "M3", "M4", "V2", "V4", "P0", "P1"))
    GA = pooled_gain(res, "M1", "M3", per_window=True)
    GB = pooled_gain(res, "M2", "M4", per_window=True)
    GA["pass"] = bool(GA["p_two_sided"] < 0.05 and GA["gain_x1000"] > 0)
    GB["pass"] = bool(GA["pass"] and GB["p_two_sided"] < 0.05 and GB["gain_x1000"] > 0)
    GB["status"] = "検定した" if GA["pass"] else "G-A が通らないため検定しない(数値は参考)"
    prac = practical(res)
    years_pos = sum(1 for w in GB["by_window"] if w["gain_x1000"] > 0)
    ref = {"M2_vs_M1(A1 の増分)": pooled_gain(res, "M1", "M2", 1000), "V4_vs_V2(v2 の 41 特徴に対して)": pooled_gain(res, "V2", "V4", 1000),
           "P1_vs_P0(v3 の血統特徴に対して)": pooled_gain(res, "P0", "P1", 1000)}
    for nm, kw in (("稍重込み(w 稍重 0.5)", {"soft": True}), ("父だけ", {"only": "sire"}), ("母父だけ", {"only": "dsire"})):
        fm = make_fmaps(dev, ks, **kw)
        rr = window_ll(dev, fm, ("M2", "M4")) if not kw.get("soft") else _soft_ll(dev, fm)
        ref[nm] = pooled_gain(rr, "M2", "M4", 1000)
    # 寄与の大きい父の上位5頭(評価年の重・不良の産駒の頭数)を除く
    cntr = defaultdict(int)
    for r in dev:
        if r.going == "重" and r.date >= WINDOWS[0][1][0]:
            for s in r.sire:
                if s:
                    cntr[s] += 1
    top5 = {s for s, _ in sorted(cntr.items(), key=lambda x: -x[1])[:5]}
    fm = make_fmaps(dev, ks, drop_sires=top5)
    ref["父の上位5頭を除く"] = pooled_gain(window_ll(dev, fm, ("M2", "M4")), "M2", "M4", 1000)
    for sf in ("芝", "ダート"):
        sub = {kd: [([r for r in evh if r.surface == sf], ll[[i for i, r in enumerate(evh) if r.surface == sf]],
                     [p for p, r in zip(ps, evh) if r.surface == sf], [y for y, r in zip(ys, evh) if r.surface == sf])
                    for (evh, ll, ps, ys) in res[kd]] for kd in ("M2", "M4")}
        ref[f"芝ダ別_{sf}"] = pooled_gain(sub, "M2", "M4", 1000)
    races_p, _ = build(DEV[1], market="p37")
    dev_p = period(races_p, DEV)
    fm = make_fmaps(dev_p, ks)
    sens_market = pooled_gain(window_ll(dev_p, fm, ("M2", "M4")), "M2", "M4", 1000)
    crit = {"G-A": GA["pass"], "G-B": GB["pass"], "実用(i)": prac["上げた側"]["i_ok"] and prac["下げた側"]["i_ok"],
            "実用(ii)": prac["上げた側"]["ii_ok"] and prac["下げた側"]["ii_ok"], "実用(iii)校正": prac["calibration"]["worsening"] <= 0.05,
            "年ごとの向き(3年中2年以上)": years_pos >= 2}
    if not GA["pass"]:
        verdict = "今回のデータからは、血統×馬場が市場に対して追加の情報を持つことを確認できない"
    elif not GB["pass"]:
        verdict = "市場に対しては情報を持つが、A1 に対する追加は確認できない"
    elif all(crit.values()):
        verdict = "Dev を通過(OOS 2025 はユーザーの確認の後)"
    else:
        verdict = "G-A・G-B は通ったが、実用・年ごとの向きの基準を満たさない(不採用。理由は criteria)"
    out = {"commit": ml.git_head(), "k": cnt["k"], "G-A": GA, "G-B": GB, "practical": prac, "reference": ref,
           "sensitivity_market_phase31_fixed": sens_market, "phase31_like(記述)": phase31_like(races, ks[-1]), "criteria": crit,
           "verdict": verdict,
           "note": "評価: 拡大窓の3年(2022・2023・2024)の重・不良のレースの3着内の対数損失(1頭あたり ×1000、正 = 改善)。"
                   "A1 は本番の既定の重み。市場の物差しは 2020〜2021 で推定。"}
    _write("dev.json", out)
    return out


def _soft_ll(dev, fm):
    """稍重込みの版: 評価も稍重・重・不良のレースで行う(参考)。"""
    out = {kd: [] for kd in ("M2", "M4")}
    for wi, (tp, ep) in enumerate(WINDOWS):
        tr, ev = period(dev, tp), period(dev, ep)
        evh = [r for r in ev if r.going in ("重", "稍")]
        fmw = fm[wi]
        for kd in ("M2", "M4"):
            mdl = hp.fit_cl(hp.stack(tr, [model_X(r, fmw[r.race_id], kd) for r in tr]))
            ps = hp.top3_probs(mdl, [model_X(r, fmw[r.race_id], kd) for r in evh])
            ys = [r.top3 for r in evh]
            out[kd].append((evh, np.array([hp.binary_ll(p, y).sum() for p, y in zip(ps, ys)]), ps, ys))
    return out


def main(argv):
    if "--counts" in argv:
        res = run_counts()
    elif "--dev" in argv:
        res = run_dev()
    elif "--build" in argv:
        rs, kr = build(DEV[1], refresh=True)
        res = {"races": len(rs), "k_rides": len(kr), "coverage": coverage(period(rs, DEV))}
    else:
        print(__doc__)
        return
    print(json.dumps(res, ensure_ascii=False, indent=1, default=float)[:15000])


if __name__ == "__main__":
    import h004_pedigree_going as _mod  # キャッシュのクラスをモジュール名で保存するため

    _mod.main(sys.argv[1:])
