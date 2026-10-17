"""H036 騎手の「人気を上回る」「人気馬を人気どおりに走らせる」力(reports/phase77_h036_jockey_market_excess_design.md v5)。

- Stage 1(探索)の `--counts` だけ: H010 の再現テスト 2 つ・件数・k・要る騎乗数・A・B1・B2 の jc_all・jc_comp の信頼性
  (判定は 2021〜2022、2023〜2024 は記述)・セルの相関(まとめだけ)・記述・M_A・M_B・全馬の M。
- スクリーニング(`--screen`)は counts の後のユーザーの確認の後(ここには無い)。
- 読み取りだけ・ネットワークなし。DB は scripts/db_window で 2020-01-01〜2024-12-31 だけ読む(2025 以降は読まない)。
- 1 回だけ: counts.json か counts_started.json があれば止まる。セルごとの値は出さない。

使い方: python scripts/h036_jockey_market_excess.py --counts
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import db_window as dw  # noqa: E402
import h010_jockey_condition as hj  # noqa: E402
import horse_aptitude as ha  # noqa: E402
import m003_group_compare as mg  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402

LOAD = ("2020-01-01", "2024-12-31")
LAST_ALLOWED = "2024-12-31"          # 2025 は使い切り、2026-01〜09 は取り置き(読まない)
DEV0 = "2021-01-01"
JUDGE = ("2021-01-01", "2022-12-31")  # 1 段目の判定の行(設計 4.2)
DESC = ("2023-01-01", "2024-12-31")   # 記述だけ
METRICS = ("A", "B1", "B2")
VARIANTS = ("main", "tie1", "tie2", "cal", "std")  # 主・S-tie1・S-tie2・S-cal・標準化(設計 3.1・3.3)
N_PL = 2000
A_SMOOTH = 20.0
E_CLIP = (0.001, 0.999)
REL_MIN = 0.2
MIN_RIDES_HALF = 100                  # 件数不足の数え方(設計 4.2)
MIN_JOCKEYS = 30
CELL_RULES = {"A": (300, 200), "B1": (100, 50), "B2": (100, 50)}  # 騎手の騎乗・セルの騎乗(設計 4.4)
MIN_STAB_CELLS = 100
D1_IDX, D8_IDX = 0, 7                 # hj.levels_of の並び(競馬場・…・芝ダ|距離帯)
H010_REL = 0.19676798493264652        # reports/phase43_logs/counts.json の layer_G_reliability.jc_all
TOL = 1e-6
OUT_DIR = ROOT / "reports" / "h036_logs"


class StopError(RuntimeError):
    pass


def check_end(end: str) -> None:
    if end > LAST_ALLOWED:
        raise StopError("2025 以降は読まない(H036 は開発の期間だけ)")


# ---- 小さな部品(テストあり) ------------------------------------------------------------
def field_band(n: int) -> str:
    return "<=11" if n <= 11 else ("12-15" if n <= 15 else "16+")


def has_tie(finish: list) -> bool:
    """記録の着順に同着があるか(中止の None は数えない)。"""
    f = [x for x in finish if x]
    return len(f) != len(set(f))


def tie_pessimistic(finish: list) -> list:
    """S-tie1: k 頭が p 着で並べば全員 p + k − 1 着。中止(None)はそのまま(設計 3.1)。"""
    c = Counter(x for x in finish if x)
    return [x + c[x] - 1 if x else x for x in finish]


def effective_finish(finish: list, variant: str) -> list[int]:
    """主・感度の着順。中止は最下位 n 着。"""
    n = len(finish)
    f = tie_pessimistic(finish) if variant == "tie1" else list(finish)
    return [x if x else n for x in f]


def in_target(metric: str, pop: int) -> bool:
    return pop >= 2 if metric == "A" else pop <= 3


def y_of(metric: str, f: int, pop: int) -> int:
    if metric == "A":
        return int(f < pop)
    if metric == "B1":
        return int(f <= pop)
    return int(f == 1)


def pl_ranks(q: np.ndarray, lam2: float, lam3: float, seed: int, n_draw: int = N_PL) -> np.ndarray:
    """位置 k で残りの馬から ∝ q^{λ_k}(λ_1 = 1、λ_2 = λ2、k ≥ 3 は λ3)で選ぶ抽選。戻り値は (抽選, 馬) の着順 1〜n。"""
    rng = np.random.default_rng(seed)
    n = len(q)
    w = [q, q ** lam2, q ** lam3]
    avail = np.ones((n_draw, n), dtype=bool)
    ranks = np.zeros((n_draw, n), dtype=np.int16)
    rows = np.arange(n_draw)
    for k in range(n):
        wk = w[min(k, 2)][None, :] * avail
        cum = wk.cumsum(axis=1)
        u = rng.random(n_draw) * cum[:, -1]
        idx = np.minimum((cum < u[:, None]).sum(axis=1), n - 1)
        ranks[rows, idx] = k + 1
        avail[rows, idx] = False
    return ranks


def event_probs(ranks: np.ndarray, pops: list[int], n_draw: int = N_PL) -> dict[str, np.ndarray]:
    """馬ごとの生の期待 Ẽ(A: 着順 < 人気、B1: 着順 ≤ 人気、B2: 1着)。[1/(2N), 1 − 1/(2N)] に切る。"""
    p = np.asarray(pops)[None, :]
    lo, hi = 1 / (2 * n_draw), 1 - 1 / (2 * n_draw)
    return {"A": np.clip((ranks < p).mean(axis=0), lo, hi), "B1": np.clip((ranks <= p).mean(axis=0), lo, hi),
            "B2": np.clip((ranks == 1).mean(axis=0), lo, hi)}


class Calib:
    """階級ごとの (Σy + a) / (ΣẼ + a)。日の終わりにだけ足す(前の日までの情報だけ、設計 3.3)。"""

    def __init__(self, a: float = A_SMOOTH):
        self.a = a
        self.s = defaultdict(lambda: [0.0, 0.0])
        self.buf: list = []

    def ratio(self, cell) -> float:
        sy, se = self.s.get(cell, (0.0, 0.0))
        return (sy + self.a) / (se + self.a)

    def add(self, cell, y: float, e_raw: float) -> None:
        self.buf.append((cell, y, e_raw))

    def end_day(self) -> None:
        for cell, y, e in self.buf:
            self.s[cell][0] += y
            self.s[cell][1] += e
        self.buf = []


def expected(e_raw: float, ratio: float) -> float:
    return float(min(max(ratio * e_raw, E_CLIP[0]), E_CLIP[1]))


def excess(y: int, E: float, variant: str) -> float:
    e = y - E
    return e / math.sqrt(E * (1 - E)) if variant == "std" else e


def pearson(a, b) -> float | None:
    a, b = np.asarray(a, float), np.asarray(b, float)
    if len(a) < 3 or a.std() == 0 or b.std() == 0:
        return None
    return float(np.corrcoef(a, b)[0, 1])


def comp_of(feat: np.ndarray) -> float:
    """H036 の jc_comp = D1 と D8 の jc_D の平均(features の並びは [jc_all, jc_comp(8 次元), D1..D8])。"""
    return float((feat[2 + D1_IDX] + feat[2 + D8_IDX]) / 2)


def required_rides(k_all: dict) -> float | None:
    """信頼性 0.2 に要る 1 騎手あたりの騎乗数の見積もり(折半の各半分 n/2: τ²/(τ² + σ²/(n/2)) = 0.2 → n = 0.5σ²/τ²)。"""
    tau2, s2 = k_all.get("tau2"), k_all.get("sigma2")
    if tau2 is None or s2 is None or tau2 <= 0:
        return None
    return float(0.5 * s2 / tau2)


# ---- データを作る ---------------------------------------------------------------------------
def _p37() -> dict:
    return json.loads(hj.P37.read_text(encoding="utf-8"))["market"]


def build(conn, mode: str = "h036") -> dict:
    """mode="h010": h010.build と同じ物差し・同じ行(再現テスト 2)。mode="h036": A・B1・B2 × 主・感度の騎手の列。
    どちらも履歴は前の日まで(状態は日の終わりにだけ足す)。"""
    check_end(LOAD[1])
    market = _p37()
    hr = ha.load_races(conn, end=LOAD[1])
    ha.market(hr, fit_period=hj.DEV, fixed=market)
    mk = {r.race_id: {x.horse_id: (x.exp3, x.q) for x in r.runners} for r in hr}
    q2020 = np.array([x.q for r in hr if r.date <= "2020-12-31" for x in r.runners])
    qedges = np.quantile(q2020, np.linspace(0.1, 0.9, 9)) if len(q2020) else np.array([])
    meta = {rid: (tr, sf, dist, cond, conds, name) for rid, tr, sf, dist, cond, conds, name in conn.execute(
        "SELECT race_id, track_code, surface, distance_m, track_condition, conditions, race_name FROM races")}
    jid_of, pop_of = {}, {}
    for rid, hid, num, j, pop in conn.execute("SELECT race_id, horse_id, horse_number, jockey_id, popularity FROM entries"):
        jid_of[(rid, hid)] = j  # h010.build と同じく horse_id で引く(馬番では引かない)
        pop_of[(rid, hid or str(num))] = pop
    hist = m2.HorseHistoryV2() if mode == "h010" else None
    keys_sm = [("h010",)] if mode == "h010" else [(v, m) for v in VARIANTS for m in METRICS]
    st = {sm: (hj.JCState(), hj.JCState(), hj.JCState()) for sm in keys_sm}
    cal = {sm: Calib() for sm in keys_sm if sm != ("h010",)}
    burn = defaultdict(list)
    rows = defaultdict(list)
    cell_rides = defaultdict(list)
    info = Counter()
    k_info = None
    for di, (d, race_ids) in enumerate(m2._races_by_date(conn)):
        if d >= DEV0 and k_info is None:
            k_info = {sm: hj.estimate_k(burn[sm]) for sm in keys_sm}
            for sm in keys_sm:
                for s in st[sm]:
                    s.k = {kk: v["k"] for kk, v in k_info[sm].items()}
        loaded, day = [], defaultdict(list)
        for rid in race_ids:
            race = m2.storage.get_race(conn, rid) or {}
            entries = m2.storage.get_entries_for_race(conn, rid)
            keys = [e.get("horse_id") or str(e.get("horse_number")) for e in entries]
            loaded.append((rid, race, entries, keys))
            tr, sf, dist, cond, conds, name = meta[rid]
            if m2.is_jump_race(conds) or m2.is_debut_race(conds) or "新馬" in (name or "") or sf not in ("芝", "ダート"):
                continue
            runners, _ = m2.split_runners(entries)
            rkeys = [k for k, e in zip(keys, entries) if e in runners]
            m = mk.get(rid)
            if m is None or set(m) != set(rkeys) or len(rkeys) < 5 or len(set(rkeys)) != len(rkeys) \
                    or not all(e.get("horse_number") for e in runners):
                continue
            raw = [e.get("finish_position") for e in runners]
            win_once = [f or m2.DNF_POSITION for f in raw].count(1) == 1
            jids = [str(jid_of.get((rid, k)) or "") for k in rkeys]
            if mode == "h010":
                _race_h010(d, di, rid, race, runners, rkeys, raw, win_once, m, jids, tr, sf, dist, cond, hist, st, day, burn, rows)
                continue
            pops = [pop_of.get((rid, k)) for k in rkeys]
            if any(p is None for p in pops):
                info["skip_no_popularity"] += 1
                continue
            _race_h036(d, di, rid, rkeys, raw, win_once, m, jids, pops, tr, sf, dist, cond, qedges, market, st, cal, day,
                       burn, rows, cell_rides, info)
        if hist is not None:
            hist.update_day([(race, entries, keys) for _rid, race, entries, keys in loaded])
        for sm in keys_sm:
            jc, jo, je = st[sm]
            jc.update_day(day[sm])
            (jo if di % 2 else je).update_day(day[sm])
        for c in cal.values():
            c.end_day()
    return {"rows": rows, "k": k_info or {}, "cell_rides": cell_rides, "info": dict(info), "qedges": qedges.tolist()}


def _race_h010(d, di, rid, race, runners, rkeys, raw, win_once, m, jids, tr, sf, dist, cond, hist, st, day, burn, rows):
    """h010.build と同じ作り(e = 3着内 − exp3、水準は q の順の人気帯と予想 3 角位置)。"""
    finish = [f or m2.DNF_POSITION for f in raw]
    feats = hist.features_for_race(race, runners, rkeys)
    styles = hj.style_levels(np.array([f["pos3_pred"] for f in feats]))
    qwin = np.array([m[k][1] for k in rkeys])
    prank = np.argsort(np.argsort(-qwin, kind="stable"), kind="stable") + 1
    exp3 = np.array([m[k][0] for k in rkeys])
    top3 = [1.0 if f <= 3 else 0.0 for f in finish]
    lv = [hj.levels_of(tr, sf, dist, cond, int(pr), s) for pr, s in zip(prank, styles)]
    sm = ("h010",)
    for j, L, y, ex in zip(jids, lv, top3, exp3):
        if j:
            day[sm].append((j, L, float(y - ex)))
            if d <= "2020-12-31":
                burn[sm].append((j, L, float(y - ex)))
    if d < DEV0 or not win_once:
        return
    jc, jo, je = st[sm]
    rows[sm].append({"race_id": rid, "date": d, "keys": rkeys, "finish": dict(zip(rkeys, finish)),
                     "jc": np.array([jc.features(j, L) for j, L in zip(jids, lv)]),
                     "jc_odd": np.array([jo.features(j, L)[:2] for j, L in zip(jids, lv)]),
                     "jc_even": np.array([je.features(j, L)[:2] for j, L in zip(jids, lv)])})


def _race_h036(d, di, rid, rkeys, raw, win_once, m, jids, pops, tr, sf, dist, cond, qedges, market, st, cal, day, burn,
               rows, cell_rides, info):
    n = len(rkeys)
    q = np.array([m[k][1] for k in rkeys])
    tie = has_tie(raw)
    ranks = pl_ranks(q, market["lam2"], market["lam3"], int(rid))
    er = event_probs(ranks, pops)
    fb = field_band(n)
    qc = np.searchsorted(qedges, q, side="right") if len(qedges) else np.zeros(n, int)
    lv = [hj.levels_of(tr, sf, dist, cond, int(p), "中") for p in pops]  # D1・D8 だけを使う(他の次元は使わない)
    info["races"] += 1
    info["races_with_tie"] += int(tie)
    for v in VARIANTS:
        if v == "tie2" and tie:
            continue
        f = effective_finish(raw, v)
        for mt in METRICS:
            sm = (v, mt)
            jc, jo, je = st[sm]
            for i in range(n):
                if not in_target(mt, pops[i]):
                    continue
                cell = (min(pops[i], 10), fb) if v == "cal" else (int(qc[i]), fb)
                y = y_of(mt, f[i], pops[i])
                E = expected(float(er[mt][i]), cal[sm].ratio(cell))
                e = excess(y, E, v)
                cal[sm].add(cell, y, float(er[mt][i]))
                j, L = jids[i], lv[i]
                if j:
                    day[sm].append((j, L, e))
                    if d <= "2020-12-31":
                        burn[sm].append((j, L, e))
                    if v == "main" and JUDGE[0] <= d <= JUDGE[1]:
                        cell_rides[mt].append((di, j, L[D1_IDX], L[D8_IDX], e))
                if d < DEV0 or not win_once:
                    continue
                fa, fo, fe = jc.features(j, L), jo.features(j, L), je.features(j, L)
                rows[sm].append((d, di, j, float(q[i]), pops[i], fa[0], fo[0], fe[0], comp_of(fa), comp_of(fo), comp_of(fe),
                                 int(raw[i] is None), int(tie)))


# ---- まとめ ---------------------------------------------------------------------------------
def reliability(rows: list, period: tuple[str, str]) -> dict:
    sel = [r for r in rows if period[0] <= r[0] <= period[1]]
    return {"rows": len(sel), "jc_all": pearson([r[6] for r in sel], [r[7] for r in sel]),
            "jc_comp": pearson([r[9] for r in sel], [r[10] for r in sel])}


def enough_jockeys(rows: list, period: tuple[str, str]) -> dict:
    c = defaultdict(lambda: [0, 0])
    for r in rows:
        if period[0] <= r[0] <= period[1]:
            c[r[2]][r[1] % 2] += 1
    n = sum(1 for a, b in c.values() if a >= MIN_RIDES_HALF and b >= MIN_RIDES_HALF)
    return {"jockeys_both_halves_ge100": n, "enough": n >= MIN_JOCKEYS}


def cell_stability(rides: list, metric: str) -> dict:
    """セル = 騎手 × 水準(D1・D8)。奇数日 / 偶数日の超過の相関と交互作用の相関(まとめだけ、hj.wcorr)。"""
    min_j, min_c = CELL_RULES[metric]
    min_half = math.ceil(min_c / 4)
    jn = Counter(r[1] for r in rides)
    cells = defaultdict(list)
    jix = defaultdict(list)
    for i, (di, j, l1, l8, e) in enumerate(rides):
        jix[j].append(i)
        if jn[j] >= min_j:
            cells[(j, "D1", l1)].append(i)
            cells[(j, "D8", l8)].append(i)
    e = np.array([r[4] for r in rides]) if rides else np.array([])
    odd = np.array([r[0] % 2 == 1 for r in rides]) if rides else np.array([], bool)
    a, b, ia, ib, w = [], [], [], [], []
    for (j, _d, _lv), ix in cells.items():
        if len(ix) < min_c:
            continue
        ix = np.array(ix)
        h1, h2 = ix[odd[ix]], ix[~odd[ix]]
        if len(h1) < min_half or len(h2) < min_half:
            continue
        ja = np.array(jix[j])
        a.append(e[h1].mean())
        b.append(e[h2].mean())
        ia.append(e[h1].mean() - e[ja[odd[ja]]].mean())
        ib.append(e[h2].mean() - e[ja[~odd[ja]]].mean())
        w.append(min(len(h1), len(h2)))
    if len(a) < MIN_STAB_CELLS:
        return {"cells": len(a), "r_excess": None, "r_interaction": None, "note": "件数不足", "jc_comp_insufficient": True}
    return {"cells": len(a), "r_excess": hj.wcorr(a, b, w), "r_interaction": hj.wcorr(ia, ib, w), "jc_comp_insufficient": False}


def jockey_q_corr(rows: list, period: tuple[str, str]) -> dict:
    by = defaultdict(list)
    for r in rows:
        if period[0] <= r[0] <= period[1] and r[2]:
            by[r[2]].append((r[5], r[3]))
    pts = [(np.mean([x[0] for x in v]), np.mean([x[1] for x in v])) for v in by.values() if len(v) >= MIN_RIDES_HALF]
    return {"jockeys": len(pts), "corr_jc_all_vs_mean_q": pearson([p[0] for p in pts], [p[1] for p in pts]) if pts else None}


def tie_dnf_rates(rows_main: dict) -> dict:
    out = {}
    for mt in METRICS:
        c = defaultdict(lambda: [0, 0, 0])
        for r in rows_main[mt]:
            pb = hj.pop_band(r[4])
            c[pb][0] += 1
            c[pb][1] += r[11]
            c[pb][2] += r[12]
        out[mt] = {pb: {"rows": n, "dnf_share": dn / n if n else None, "in_race_with_tie_share": t / n if n else None}
                   for pb, (n, dn, t) in sorted(c.items())}
    return out


# ---- H010 の再現テスト ---------------------------------------------------------------------
def repro_check1() -> dict:
    """h010.build の出力(キャッシュ)をそのまま H036 の信頼性の関数(pearson)に通す。"""
    races, _k, _r = hj.build(hj.DEV[1])
    rr = [r for r in races if hj.DEV[0] <= r.date <= hj.DEV[1]]
    jo = np.concatenate([r.jc_odd for r in rr])
    je = np.concatenate([r.jc_even for r in rr])
    rel = pearson(jo[:, 0], je[:, 0])
    return {"rel_jc_all": rel, "h010_value": H010_REL, "ok": rel is not None and abs(rel - H010_REL) < TOL, "rows": int(len(jo))}


def repro_check2(conn) -> dict:
    """H036 の build を H010 の物差しで動かした行が h010.build と行単位で一致し、0.197 を再現するか。"""
    ref = {r.race_id: r for r in hj.build(hj.DEV[1])[0] if hj.DEV[0] <= r.date <= hj.DEV[1]}
    mine = {r["race_id"]: r for r in build(conn, "h010")["rows"][("h010",)]}
    bad = Counter()
    for rid in set(ref) & set(mine):
        x, y = mine[rid], ref[rid]
        if x["keys"] != y.keys or x["date"] != y.date or x["finish"] != y.finish:
            bad["keys_or_meta"] += 1
            continue
        for col, refcol in (("jc", y.jc), ("jc_odd", y.jc_odd), ("jc_even", y.jc_even)):
            if np.max(np.abs(np.asarray(x[col]) - np.asarray(refcol))) >= TOL:
                bad[col] += 1
    jo = np.concatenate([mine[r]["jc_odd"] for r in sorted(mine)])
    je = np.concatenate([mine[r]["jc_even"] for r in sorted(mine)])
    rel = pearson(jo[:, 0], je[:, 0])
    ok = (not bad and set(ref) == set(mine) and rel is not None and abs(rel - H010_REL) < TOL)
    return {"races_mine": len(mine), "races_ref": len(ref), "only_mine": len(set(mine) - set(ref)),
            "only_ref": len(set(ref) - set(mine)), "mismatch": dict(bad), "rel_jc_all": rel, "ok": bool(ok)}


# ---- M(設計 5.1) ---------------------------------------------------------------------------
def pop_indicators(pops: np.ndarray) -> np.ndarray:
    return np.column_stack([(pops == 1).astype(float), (pops <= 3).astype(float)])


def m_values() -> dict:
    """市場だけの版(市場の項 + 人気の印 2 列)を E1 の 2 折で当て、評価の行の 3着内の確率で M_A・M_B・全馬の M。"""
    races, info = mg.load_races()
    conn = dw.load_window(*LOAD)
    popm = {}
    for rid, hid, num, pop in conn.execute("SELECT race_id, horse_id, horse_number, popularity FROM entries"):
        popm[(rid, hid or str(num))] = pop
    conn.close()
    missing = 0
    for r in races:
        p = [popm.get((r["row"].race_id, k)) for k in r["row"].keys]
        missing += sum(1 for x in p if x is None)
        r["pop"] = np.array([x if x is not None else 99 for x in p])

    def design(race, spec, knots):
        return np.hstack([mg.market_cols(race["logq"], race["n"], race["dirt"], knots), pop_indicators(race["pop"])])

    by_year = {y: [r for r in races if r["year"] == y] for y in mg.YEARS}
    ps, pops = [], []
    for ev, tr in (("2023", ("2021", "2022", "2024")), ("2024", ("2021", "2022", "2023"))):
        res = mg.fit_version([r for r in races if r["year"] in tr], by_year[ev], (True, ()), design_fn=design)
        ps += res["p3"]
        pops += [r["pop"] for r in by_year[ev]]
    p, pop = np.concatenate(ps), np.concatenate(pops)
    out = {"eval_races": {y: len(by_year[y]) for y in ("2023", "2024")}, "pop_missing_horses": missing}
    for name, sel in (("A", pop >= 2), ("B", pop <= 3), ("all", np.ones(len(p), bool))):
        try:
            out[f"M_{name}"] = {**mg.m_threshold(p[sel]), "n_S": int(sel.sum()), "status": "固定"}
        except RuntimeError as exc:
            out[f"M_{name}"] = {"status": "判定できない", "why": str(exc), "n_S": int(sel.sum())}
    out["load_info"] = info
    return out


# ---- 実行 -----------------------------------------------------------------------------------
def _write(name: str, obj) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


def run_counts() -> dict:
    if (OUT_DIR / "counts.json").exists() or (OUT_DIR / "counts_started.json").exists():
        raise StopError("counts は 1 回だけ(counts.json か counts_started.json がある)")
    bad = mg.freeze_mismatches()
    if bad:
        raise StopError(f"凍結のハッシュが合わない: {bad}")
    head = mg.git_head()
    _write("counts_started.json", {"started_at": mg.now_iso(), "commit": head})
    out = {"started_at": mg.now_iso(), "commit": head, "code_sha256": {p.name: mg._sha(p) for p in (Path(__file__).resolve(),
           ROOT / "scripts" / "db_window.py", ROOT / "scripts" / "h010_jockey_condition.py", ROOT / "scripts" / "m003_group_compare.py")}}
    out["repro_1"] = repro_check1()
    conn = dw.load_window(*LOAD)
    out["window"] = dw.describe(conn, *LOAD)
    out["repro_2"] = repro_check2(conn)
    if not (out["repro_1"]["ok"] and out["repro_2"]["ok"]):
        conn.close()
        out["stopped"] = "H010 の再現テストが一致しない(設計 4.3)。H036 の計算に進まない"
        out["finished_at"] = mg.now_iso()
        _write("counts.json", out)
        return out
    b = build(conn, "h036")
    conn.close()
    out["build_info"] = b["info"]
    out["q_decile_edges_2020"] = b["qedges"]
    res = {}
    for v in VARIANTS:
        for mt in METRICS:
            rows = b["rows"][(v, mt)]
            k_all = b["k"][(v, mt)]["all"]
            r = {"k_all": k_all, "k_D1": b["k"][(v, mt)]["D1"], "k_D8": b["k"][(v, mt)]["D8"],
                 "required_rides_for_0.2": required_rides(k_all),
                 "judge_2021_2022": reliability(rows, JUDGE), "desc_2023_2024": reliability(rows, DESC),
                 "jockeys": enough_jockeys(rows, JUDGE)}
            rel = r["judge_2021_2022"]
            if not r["jockeys"]["enough"]:
                r["gate"] = "件数が足りず確認できない"
            elif rel["jc_all"] is not None and rel["jc_all"] >= REL_MIN:
                r["gate"] = "通過(jc_all)" + ("、jc_comp も 0.2 以上" if (rel["jc_comp"] or 0) >= REL_MIN else "")
            else:
                r["gate"] = "探索(条件別だけの安定)" if (rel["jc_comp"] or 0) >= REL_MIN else "不通過(jc_all の信頼性が 0.2 未満)"
            if v == "main":
                r["jockey_q_corr"] = jockey_q_corr(rows, JUDGE)
            res[f"{v}|{mt}"] = r
    out["metrics"] = res
    out["cell_stability_2021_2022"] = {mt: cell_stability(b["cell_rides"][mt], mt) for mt in METRICS}
    out["tie_dnf_rates_2021_2024"] = tie_dnf_rates({mt: b["rows"][("main", mt)] for mt in METRICS})
    out["M"] = m_values()
    out["freeze_mismatch_after"] = mg.freeze_mismatches()
    out["finished_at"] = mg.now_iso()
    _write("counts.json", out)
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--counts", action="store_true")
    a = ap.parse_args(argv)
    if not a.counts:
        ap.print_help()
        return 2
    out = run_counts()
    print(json.dumps({k: out[k] for k in ("repro_1", "repro_2") if k in out}, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
