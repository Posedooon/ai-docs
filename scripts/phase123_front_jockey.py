"""phase123 騎手の「前で残す力」と前の馬の買いかぶり(reports/phase123_front_jockey_design.md)。読み取りのみ・ネットワークなし。

- 探索(α なし、H069・H070 の結果を見た後の分解)。隊列の予想・前走・市場・期間は phase97 と同じ。
- H097(中央)・H098(地方): H069・H070 の差 D(予想で前の 1〜3 番人気、前走で前 vs 前走で前でない)が、
  騎手の物差し J(前にいたときの超過、前日まで)の上の帯で下の帯より小さいか。主の量 DoD = D(上) − D(下)。
- 使い方: python scripts/phase123_front_jockey.py --counts(足切りを含む) / --run(1 回だけ、reports/phase123_logs/explore.json)
"""
from __future__ import annotations

import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import h010_jockey_condition as hj  # noqa: E402
import horse_aptitude as ha  # noqa: E402
import market_lore_check as ml  # noqa: E402
import nar_bias_check as nbc  # noqa: E402
import phase83_lore_explore as le  # noqa: E402
import phase86_formation_market as p86  # noqa: E402
import phase87_front_bias as p87  # noqa: E402
import phase97_front_prev as p97  # noqa: E402
import track_bias_check as tb  # noqa: E402
from keiba_ai import nar_formation as nf  # noqa: E402
from keiba_ai import pace  # noqa: E402
from undervalued_factors import bootstrap  # noqa: E402

OUT_DIR = ROOT / "reports" / "phase123_logs"
THR = pace.FRONT_THRESHOLD
MAIN = ("H097", "H098")  # 多重性 2
REL_MIN = 0.2
MIN_RIDES_HALF = 50     # 前の騎乗は全体の約 1/4 なので H036 の 100 を 50 に
MIN_JOCKEYS = 30
MIN_N = 30              # 帯に入れる前の騎乗数
MIN_N_SENS = 60
BANDS = ("下", "中", "上")
DUMMY_LV = ("x",) * len(hj.DIMS)  # 水準は使わない
N_BOOT, N_HORSE, N_YEAR = 10_000, 1_000, 200
JRA_BURN_END, JRA_REL = "2020-12-31", ("2021-01-01", "2022-12-31")
NAR_BURN_END, NAR_REL = "2023-12-31", ("2024-01-01", "2024-12-31")


# ---- 純粋な関数(テストあり) ------------------------------------------------------------------
def is_front_ride(p4: float | None) -> bool:
    """実際の 4角の位置が FRONT_THRESHOLD 以下か(欠けは False)。"""
    return p4 is not None and p4 <= THR


def excess3(fin, exp3: float) -> float | None:
    """3着内 − 市場の見込み。着順が無い(中止)なら None。"""
    try:
        f = int(fin)
    except (TypeError, ValueError):
        return None
    return float(1 <= f <= 3) - exp3


def jc_of(state: hj.JCState, jid: str) -> tuple[float, int]:
    """(縮めた中心化平均, 騎乗数)。JCState.features の jc_all と同じ式。"""
    n, s = state.j_all.get(jid, (0, 0.0))
    return (s / (n + state.k["all"]) if n else 0.0), int(n)


def band_edges(values: list[float]) -> list[float]:
    """三分位の境目(行の分布)。"""
    if not values:
        return [0.0, 0.0]
    return [float(v) for v in np.quantile(np.asarray(values, float), [1 / 3, 2 / 3])]


def band_of(j: float | None, n: int | None, edges: list[float], min_n: int = MIN_N) -> str | None:
    """上・中・下・少(n < min_n)。J が無ければ None。"""
    if j is None or n is None:
        return None
    if n < min_n:
        return "少"
    return BANDS[0] if j <= edges[0] else BANDS[2] if j > edges[1] else BANDS[1]


def pearson(a, b) -> float | None:
    a, b = np.asarray(a, float), np.asarray(b, float)
    if len(a) < 3 or a.std() == 0 or b.std() == 0:
        return None
    return float(np.corrcoef(a, b)[0, 1])


def _block_arr(rows, hyp: str, deciles: np.ndarray, blk: np.ndarray) -> np.ndarray:
    """matched_diff と同じ形のブロック別の合計(十分位 × [当てはまる件数, 当てはまる合計, 対照の件数, 対照の合計])。"""
    nd = len(deciles) + 1
    m = np.array([bool(rw.flags[hyp]) for rw in rows])
    exp3 = np.array([rw.exp3 for rw in rows])
    val = np.array([rw.top3 for rw in rows], float) - exp3
    dec = np.searchsorted(deciles, exp3)
    arr = np.zeros((int(blk.max()) + 1 if len(blk) else 1, nd * 4))
    for k, (mask, use_val) in enumerate(((m, False), (m, True), (~m, False), (~m, True))):
        np.add.at(arr, (blk[mask], dec[mask] + nd * k), val[mask] if use_val else 1.0)
    return arr


def _diff(tot: np.ndarray, nd: int) -> np.ndarray:
    tot = np.atleast_2d(tot)
    mc, ms, cc, cs = (tot[:, nd * j:nd * (j + 1)] for j in range(4))
    mean_m = ms.sum(1) / np.maximum(mc.sum(1), 1)
    w = mc / np.maximum(mc.sum(1, keepdims=True), 1)
    return mean_m - (w * (cs / np.maximum(cc, 1))).sum(1)


def dod(rows, hyp: str, band_key: str, deciles: np.ndarray, rng, n_boot: int, cluster: str = "date",
        hi: str = BANDS[2], lo: str = BANDS[0]) -> dict:
    """差の差 D(hi) − D(lo)。上・下を同じブロックの再抽出で同時に計算する。"""
    sel_hi = [rw for rw in rows if rw.flags.get(hyp) is not None and rw.flags.get(band_key) == hi]
    sel_lo = [rw for rw in rows if rw.flags.get(hyp) is not None and rw.flags.get(band_key) == lo]
    if not sel_hi or not sel_lo:
        return {"n_hi": len(sel_hi), "n_lo": len(sel_lo)}
    keyf = {"date": lambda rw: rw.date, "horse": lambda rw: rw.horse_id, "jockey": lambda rw: rw.flags["jid"]}[cluster]
    keys = sorted({keyf(rw) for rw in sel_hi + sel_lo})
    pos = {k: i for i, k in enumerate(keys)}
    nd = len(deciles) + 1
    a_hi = _block_arr(sel_hi, hyp, deciles, np.array([pos[keyf(rw)] for rw in sel_hi]))
    a_lo = _block_arr(sel_lo, hyp, deciles, np.array([pos[keyf(rw)] for rw in sel_lo]))
    arr = np.zeros((len(keys), nd * 8))
    arr[:a_hi.shape[0], :nd * 4] = a_hi
    arr[:a_lo.shape[0], nd * 4:] = a_lo
    point = float(_diff(arr.sum(0)[:nd * 4], nd)[0] - _diff(arr.sum(0)[nd * 4:], nd)[0])
    b = bootstrap(arr, rng, n_boot)
    d = _diff(b[:, :nd * 4], nd) - _diff(b[:, nd * 4:], nd)
    return {"n_hi": len(sel_hi), "n_lo": len(sel_lo), "n_flag_hi": sum(bool(rw.flags[hyp]) for rw in sel_hi),
            "n_flag_lo": sum(bool(rw.flags[hyp]) for rw in sel_lo), "dod": point,
            "ci95": [float(np.quantile(d, 0.025)), float(np.quantile(d, 0.975))],
            "p_two_sided": float(min(1.0, 2 * min((d <= 0).mean(), (d >= 0).mean())))}


# ---- 物差し J を作る ------------------------------------------------------------------------
def prev_front(hs: list, d: str) -> bool:
    """事前の情報で選ぶ版(レビュー 1): その走の前走(Engine の履歴の最後、前日まで)の 4角が前だったか。"""
    if not hs:
        return False
    last = hs[-1]
    if not last.date < d:
        raise ValueError(f"前走の日付が対象の日以降: {last.date} >= {d}")
    return is_front_ride(last.pos4)


def build_j(days: dict, mk: dict, period: tuple[str, str], burn_end: str, rel: tuple[str, str], use_jra, jra_runs=None) -> dict:
    """日ごとに前日までの J を付ける。feat[(race_id, horse_id)] = {jf, nf, ja, na, jp, np, jid}。
    足切り用: rel の期間の騎乗ごとの (jf_odd, jf_even, n_odd, n_even, jid)。"""
    st = {k: hj.JCState() for k in ("front", "all", "prev", "front_odd", "front_even")}
    burn = {"front": [], "all": [], "prev": []}
    k_info, feat, rel_rows = None, {}, []
    key_kind = Counter()
    eng = nf.Engine(days, jra_runs)
    for di, d in enumerate(sorted(days)):
        if d > burn_end and k_info is None:
            k_info = {k: hj.estimate_k(burn[k])["all"] for k in burn}
            for k, s in st.items():
                s.k["all"] = k_info["front" if k.startswith("front") else k]["k"]
        day = defaultdict(list)
        for race, ents, pos in days[d]:
            m = mk.get(race["race_id"])
            if m is None:
                continue
            for x, (p3, p4) in zip(ents, pos):
                hid, jid = x.get("horse_id"), x.get("jockey_name")
                if not hid or not jid or hid not in m:
                    continue
                jid = str(jid)
                key_kind["numeric" if jid.isdigit() else "name"] += 1
                if period[0] <= d <= period[1]:
                    jf, n_f = jc_of(st["front"], jid)
                    ja, n_a = jc_of(st["all"], jid)
                    jp, n_p = jc_of(st["prev"], jid)
                    feat[(race["race_id"], hid)] = {"jf": jf, "nf": n_f, "ja": ja, "na": n_a, "jp": jp, "np": n_p, "jid": jid}
                if rel[0] <= d <= rel[1]:
                    jo, no = jc_of(st["front_odd"], jid)
                    je, ne = jc_of(st["front_even"], jid)
                    rel_rows.append((jo, je, no, ne, jid))
                e = excess3(x.get("finish_position"), m[hid])
                if e is None:
                    continue
                ride = (jid, DUMMY_LV, e)
                day["all"].append(ride)
                if is_front_ride(p4):
                    day["front"].append(ride)
                    day["front_odd" if di % 2 else "front_even"].append(ride)
                if prev_front(eng.history(hid, d, use_jra), d):
                    day["prev"].append(ride)
                if d <= burn_end:
                    for k in burn:
                        if ride in day[k]:
                            burn[k].append(ride)
        for k, s in st.items():
            s.update_day(day[k])
    return {"feat": feat, "rel_rows": rel_rows, "k": k_info or {}, "jockey_key": dict(key_kind)}


def reliability(rel_rows: list) -> dict:
    """奇数日 / 偶数日の J の相関(騎乗の行ごと)と、件数不足の数え方。"""
    r_all = pearson([r[0] for r in rel_rows], [r[1] for r in rel_rows])
    both = [r for r in rel_rows if r[2] >= MIN_RIDES_HALF and r[3] >= MIN_RIDES_HALF]
    r_both = pearson([r[0] for r in both], [r[1] for r in both])
    last = {}
    for jo, je, no, ne, jid in rel_rows:
        last[jid] = (no, ne)
    nj = sum(1 for no, ne in last.values() if no >= MIN_RIDES_HALF and ne >= MIN_RIDES_HALF)
    return {"rows": len(rel_rows), "r_front": r_all, "r_front_both_ge50(感度)": r_both, "rows_both_ge50": len(both),
            "jockeys_both_halves_ge50": nj, "enough_jockeys": nj >= MIN_JOCKEYS,
            "pass": r_all is not None and r_all >= REL_MIN and nj >= MIN_JOCKEYS}


# ---- 行に付ける ------------------------------------------------------------------------------
def attach(rows, feat: dict) -> dict:
    """J・n・騎手を行に付け、帯(主の行の三分位)を割り当てる。境目を返す。"""
    for rw in rows:
        f = feat.get((rw.race_id, rw.horse_id)) or {}
        rw.flags.update({k: f.get(k) for k in ("jf", "nf", "ja", "na", "jp", "np", "jid")})
    main = [rw for rw in rows if rw.flags.get("main") is not None and rw.flags["jf"] is not None]
    e_f = band_edges([rw.flags["jf"] for rw in main if rw.flags["nf"] >= MIN_N])
    e_a = band_edges([rw.flags["ja"] for rw in main if rw.flags["na"] >= MIN_N])
    e_p = band_edges([rw.flags["jp"] for rw in main if rw.flags["np"] >= MIN_N])
    # レビュー 3: n の三分位の層の中で帯を切る
    ns = [rw.flags["nf"] for rw in main if rw.flags["nf"] >= MIN_N]
    n_edges = band_edges(ns)
    strat_of = lambda n: band_of(float(n), MIN_N, n_edges)  # noqa: E731  # 層の名前(下・中・上)
    e_s = {s: band_edges([rw.flags["jf"] for rw in main if rw.flags["nf"] >= MIN_N and strat_of(rw.flags["nf"]) == s]) for s in BANDS}
    # 騎手単位: 主の行での J の平均を騎手ごとに取り、その三分位
    by_j = defaultdict(list)
    for rw in main:
        if rw.flags["nf"] >= MIN_N:
            by_j[rw.flags["jid"]].append(rw.flags["jf"])
    jmean = {j: float(np.mean(v)) for j, v in by_j.items()}
    e_j = band_edges(list(jmean.values()))
    for rw in rows:
        f = rw.flags
        f["band"] = band_of(f["jf"], f["nf"], e_f)
        f["band60"] = band_of(f["jf"], f["nf"], e_f, MIN_N_SENS)
        f["band_all"] = band_of(f["ja"], f["na"], e_a)
        f["band_prev"] = band_of(f["jp"], f["np"], e_p)
        f["band_j"] = band_of(jmean.get(f["jid"]), f["nf"], e_j) if f["jid"] in jmean else None
        f["band_strat"] = band_of(f["jf"], f["nf"], e_s[strat_of(f["nf"])]) if f["nf"] is not None and f["nf"] >= MIN_N else f["band"]
    return {"front": e_f, "all": e_a, "prev": e_p, "jockey": e_j, "n_strata": n_edges, "jockeys_in_bands": len(jmean)}


def load_jra(check: bool = False) -> dict:
    conn, races, _mk = ml.prepare(p87.JRA_PERIOD[1], fixed_market=tb._market(tb.P37_MARKET, "market"))
    ents = ml.load_entries(conn)
    days = nf.load_days(conn, p87.JRA_FROM, p87.JRA_UNTIL, jra=True)
    pred, prev = p97.formation_prev(days, p87.JRA_PERIOD, True)
    if check and pred != p87.formation_pred(days, *p87.JRA_PERIOD):
        raise SystemExit("中央の隊列の予想が phase87 と一致しない")
    races_p = [r for r in races if p87.JRA_PERIOD[0] <= r.date <= p87.JRA_PERIOD[1]]
    rows, _fns = p97.make_rows(races_p, p87.JRA_PERIOD, ents, pred, prev)
    mk = {r.race_id: {x.horse_id: x.exp3 for x in r.runners} for r in races}
    j = build_j(days, mk, p87.JRA_PERIOD, JRA_BURN_END, JRA_REL, True)
    edges = attach(rows, j["feat"])
    return {"rows": rows, "k": j["k"], "rel": reliability(j["rel_rows"]), "edges": edges, "max_date": max(days) if days else None,
            "period": p87.JRA_PERIOD, "jockey_key": j["jockey_key"]}


def load_nar(check: bool = False) -> dict:
    conn, races, _dirs, _conds = nbc.load(p86.PERIOD[1])
    ha.market(races, fit_period=le.NAR_FIT)
    ents = ml.load_entries(conn)
    days = nf.load_nar(conn, until=p86.UNTIL)
    ids = {x["horse_id"] for v in days.values() for _r, es, _p in v for x in es if x["horse_id"]}
    jra_runs = nf.load_jra(ids)
    pred, prev = p97.formation_prev(days, p86.PERIOD, "fallback", jra_runs)
    if check and pred != p87.formation_pred_nar(days, ids):
        raise SystemExit("地方の隊列の予想が phase87 と一致しない")
    races_p = [r for r in races if p86.PERIOD[0] <= r.date <= p86.PERIOD[1]]
    rows, _fns = p97.make_rows(races_p, p86.PERIOD, ents, pred, prev)
    mk = {r.race_id: {x.horse_id: x.exp3 for x in r.runners} for r in races}
    j = build_j(days, mk, p86.PERIOD, NAR_BURN_END, NAR_REL, "fallback", jra_runs)
    edges = attach(rows, j["feat"])
    return {"rows": rows, "k": j["k"], "rel": reliability(j["rel_rows"]), "edges": edges, "max_date": max(days) if days else None,
            "period": p86.PERIOD, "jockey_key": j["jockey_key"]}


# ---- まとめ ----------------------------------------------------------------------------------
def counts(reg: dict) -> dict:
    rows = reg["rows"]
    kk = reg["jockey_key"]
    out = {"k": reg["k"], "reliability": reg["rel"], "jockeys_in_bands": reg["edges"]["jockeys_in_bands"], "bands": {},
           "jockey_key": kk | {"name_share": kk.get("name", 0) / max(1, sum(kk.values()))}}
    main = [rw for rw in rows if rw.flags.get("main") is not None]
    for key in ("band", "band60", "band_all", "band_prev", "band_j", "band_strat"):
        c = Counter((rw.flags.get(key), rw.flags.get("main")) for rw in main)
        out["bands"][key] = {}
        for b in (*BANDS, "少", None):
            sub = [rw for rw in main if rw.flags.get(key) == b]
            ns = [rw.flags["nf"] for rw in sub if rw.flags.get("nf") is not None]
            out["bands"][key][str(b)] = {"P": c[(b, True)], "notP": c[(b, False)], "jockeys": len({rw.flags["jid"] for rw in sub}),
                                         "n_quartiles": [float(v) for v in np.quantile(ns, [0.25, 0.5, 0.75])] if ns else None}
    out["main_rows_without_j"] = sum(1 for rw in main if rw.flags.get("jf") is None)
    return out


def analysis(reg: dict, fit_end: str | None = None) -> dict:
    rows = reg["rows"]
    deciles = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
    rng = lambda s=0: np.random.default_rng(s)  # noqa: E731
    out = {"edges": reg["edges"], "main": dod(rows, "main", "band", deciles, rng(), N_BOOT),
           "main_horse_block": dod(rows, "main", "band", deciles, rng(), N_HORSE, cluster="horse"),
           "main_jockey_block": dod(rows, "main", "band", deciles, rng(), N_HORSE, cluster="jockey"),
           "by_year": {}, "by_band": {}, "all_pop": dod(rows, "split_all_pop", "band", deciles, rng(), N_BOOT),
           "sens": {k: dod(rows, "main", k, deciles, rng(), N_BOOT) for k in ("band_all", "band60", "band_j", "band_prev", "band_strat")}}
    out["sens"]["band_prev_jockey_block"] = dod(rows, "main", "band_prev", deciles, rng(), N_HORSE, cluster="jockey")
    for y in sorted({rw.flags["year"] for rw in rows if rw.flags.get("main") is not None}):
        sub = [rw for rw in rows if rw.flags["year"] == y]
        r = dod(sub, "main", "band", deciles, rng(), N_YEAR)
        out["by_year"][y] = {"n_hi": r.get("n_hi"), "n_lo": r.get("n_lo"), "dod": r.get("dod")}
    for b in (*BANDS, "少"):
        sub = [rw for rw in rows if rw.flags.get("band") == b]
        md = ha.matched_diff(sub, "main", deciles, rng(), N_BOOT)
        cell = {}
        for nm, want in (("P", True), ("notP", False)):
            v = [float(rw.top3) - rw.exp3 for rw in sub if rw.flags.get("main") is want]
            cell[nm] = ml.block_mean_ci(np.array(v), [rw.date for rw in sub if rw.flags.get("main") is want], rng(), N_BOOT) if v else {"n": 0}
        out["by_band"][b] = {"n": md.get("n", 0), "jockeys": len({rw.flags["jid"] for rw in sub if rw.flags.get("main") is not None}),
                             "D": md.get("excess_top3"), "excess": cell}
    if fit_end:
        out["after_fit"] = dod([rw for rw in rows if rw.date > fit_end], "main", "band", deciles, rng(), N_BOOT)
    return out


def run(counts_only: bool = False) -> dict:
    out_path = OUT_DIR / ("counts.json" if counts_only else "explore.json")
    if out_path.exists():
        raise SystemExit(f"{out_path.name} がある(1 回だけ)")
    t0 = time.time()
    jra, nar = load_jra(check=counts_only), load_nar(check=counts_only)
    loaded = {"jra_max_date": jra["max_date"], "nar_max_date": nar["max_date"],
              "jra_rows_max_date": max(rw.date for rw in jra["rows"]), "nar_rows_max_date": max(rw.date for rw in nar["rows"])}
    if max(loaded["jra_max_date"] or "", loaded["jra_rows_max_date"]) > p87.JRA_PERIOD[1] or \
            max(loaded["nar_max_date"] or "", loaded["nar_rows_max_date"]) > p86.PERIOD[1]:
        raise SystemExit(f"期間の外を読んだ: {loaded}")
    out = {"commit": ml.git_head(), "jra_period": p87.JRA_PERIOD, "nar_period": p86.PERIOD, "loaded": loaded,
           "counts": {"jra": counts(jra), "nar": counts(nar)}, "formation_matches_phase87": counts_only}
    if counts_only:
        out["gate"] = {"jra": jra["rel"]["pass"], "nar": nar["rel"]["pass"]}
    else:
        cj = json.loads((OUT_DIR / "counts.json").read_text(encoding="utf-8"))
        for reg_name in ("jra", "nar"):
            if not cj["gate"][reg_name]:
                raise SystemExit(f"{reg_name} は足切りを通っていない(counts.json)")
        out["results"] = {"jra": analysis(jra), "nar": analysis(nar, fit_end=le.NAR_FIT[1])}
        out["map"] = {"H097": "jra.main", "H098": "nar.main"}
        out["note"] = "探索(α なし、結果を見た後の分解)。単位は割合(0.01 = 1pt)。DoD = D(上) − D(下)、仮説の向きは > 0"
    out["elapsed_sec"] = round(time.time() - t0, 1)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    if "--counts" in sys.argv:
        print(json.dumps(run(counts_only=True), ensure_ascii=False))
    elif "--run" in sys.argv:
        run()
        print("ok", OUT_DIR / "explore.json")
    else:
        print(__doc__)
