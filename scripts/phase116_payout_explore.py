"""phase116 配当特化(買い目V)のベース作り(reports/phase116_payout_focus_design.md、Issue #49)。読み取りのみ・ネットワークなし。

- Stage 1 探索(α なし、開発の再使用、結果を見た後の組み合わせ)。確定オッズ基準の「上限値」。
- E1 価値の帯(H089): モデル÷市場の帯ごとの単勝・複勝の回収率。
- E2 危険度(H090): 既知の材料 R1〜R7 の当たった本数 R を 1 番人気に当て、R ごとの 3着内の 実際 − 見込み と複勝の回収率。
- E3 買い目V(H091): 1 番人気の R ≥ r のレースで (a) 2〜4 番人気の複勝 (b) 2〜5 番人気のワイド BOX (c) 2〜6 番人気の 3連複 BOX
  (d) 対照 = 1 番人気を軸にしたワイド 2〜4 番人気。主 = 地方 (b) r = 2・2026-01〜06。
- 使い方: python scripts/phase116_payout_explore.py --counts / --run(1 回だけ、reports/phase116_logs/explore.json)
"""
from __future__ import annotations

import hashlib
import itertools
import json
import sqlite3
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
import phase110_big_loss as p110  # noqa: E402
import phase111_front_signals as p111  # noqa: E402
import phase114_nar_transfer as p114  # noqa: E402
import track_bias_check as tb  # noqa: E402
from keiba_ai import nar_formation as nf  # noqa: E402
from keiba_ai.payouts import combination_key  # noqa: E402

LOG = ROOT / "reports" / "phase116_logs"
OUT, COUNTS = LOG / "explore.json", LOG / "counts.json"
NAR_PERIOD, NAR_UNTIL = p86.PERIOD, p86.UNTIL  # 2024-01-01〜2026-06-30(2026-07 以降は読まない)
NAR_MAIN, NAR_REF = ("2026-01-01", "2026-06-30"), ("2024-01-01", "2025-12-31")
JRA_PERIOD = p87.JRA_PERIOD  # 2021〜2024
RATIO_BANDS = ((0, 0.7, "<0.7"), (0.7, 0.9, "0.7-0.9"), (0.9, 1.1, "0.9-1.1"), (1.1, 1.3, "1.1-1.3"), (1.3, 1.6, "1.3-1.6"), (1.6, 1e9, ">=1.6"))
POP_BANDS = ((1, 4, "1-3"), (4, 8, "4-7"), (8, 100, "8+"))  # band_of は半開区間 [lo, hi)
PAY_BANDS = ((0, 10, "<10"), (10, 30, "10-30"), (30, 1e9, ">=30"))  # 的中 1 点の払戻 ÷ 100(倍)
REST_LONG = p114.REST_LONG  # 90 日
R_NAMES_NAR = ("R1", "R2", "R3", "R4", "R5", "R6", "R7")
R_NAMES_JRA = ("R1", "R2", "R3", "R4")
R_THRESHOLDS = (1, 2, 3)
FORMS = {"a": ("複勝", (2, 3, 4), 1, 4), "b": ("ワイド", (2, 3, 4, 5), 2, 5), "c": ("3連複", (2, 3, 4, 5, 6), 3, 6), "d": ("ワイド", (1, 2, 3, 4), 2, 4)}
# 形: (券種, 使う人気, 組の大きさ, 頭数の下限)。(d) は 1 番人気を軸にしたワイド(2〜4 番人気の 3 点)
MAIN = {"region": "nar", "form": "b", "r": 2, "period": "main"}
SEED, N_BOOT = 0, 2_000
SS = p114.SS


# ---- 判定(テストあり。結果の列は使わない) --------------------------------------------------
def pop_ranks(odds: list[float], numbers: list[int]) -> list[int]:
    """確定の単勝オッズの昇順の人気(同じオッズは馬番の小さい方を上)。"""
    order = sorted(range(len(odds)), key=lambda i: (odds[i], numbers[i]))
    out = [0] * len(odds)
    for rank, i in enumerate(order, 1):
        out[i] = rank
    return out


def band_of(v: float, bands) -> str | None:
    for lo, hi, nm in bands:
        if lo <= v < hi:
            return nm
    return None


def lead_win(pv111: dict | None) -> bool | None:
    """R2: 前走の通過順の最初が 1 かつ 1着、365 日以内(phase111 の L・graded_special.prev_front_win と同じ)。"""
    if not pv111 or pv111.get("missing"):
        return None
    return bool(pv111["win"] and pv111["first"] == 1 and pv111["gap"] <= p111.LEAD_DAYS)


def r_flags(front: bool | None, n_front: int, pv111: dict | None, pv110: dict | None, gap: int | None,
            ti: dict | None, sire: str | None, nar: bool) -> dict[str, bool | None]:
    """R1〜R7(設計 2.1)。None = 判定できない(R の和では 0)。入力はすべて前走までの情報(当日の着順・オッズは受け取らない)。"""
    out: dict[str, bool | None] = {"R1": front}
    out["R2"] = lead_win(pv111)
    out["R3"] = None if not pv110 or pv110.get("missing") or pv110.get("fin") != "4+" else p110.loss_kind(pv110) == "big"
    out["R4"] = None if gap is None else gap >= REST_LONG
    if nar:
        if ti is None:
            out["R5"] = False
        elif not ti["in_window"]:
            out["R5"] = None
        else:
            # 2026-10-26 訂正: H088 の当てはまる側は中央の人気 ≤ 5(設計 2.1 は ≥ 6 と逆に書き写していた。explore.json は旧定義)
            out["R5"] = ti["k"] == 1 or (ti["k"] <= 3 and ti["j_pop"] is not None and ti["j_pop"] <= p114.HI)
        out["R6"] = None if ti is None else (sire == SS if sire else None)
        out["R7"] = None if front is None else (front and n_front >= p88.MANY)
    return out


def r_sum(flags: dict[str, bool | None], names) -> int:
    return sum(1 for k in names if flags.get(k))


def bets_for(form: str, runners: list[dict]) -> list[tuple[str, tuple[int, ...]]] | None:
    """形ごとの買い目 [(券種, 馬番の組)]。頭数が足りなければ None。runners は pop を持つ。"""
    bt, pops, size, min_heads = FORMS[form]
    if len(runners) < min_heads:
        return None
    by_pop = {x["pop"]: x["num"] for x in runners}
    if any(p not in by_pop for p in pops):
        return None
    if form == "d":
        return [(bt, (by_pop[1], by_pop[p])) for p in (2, 3, 4)]
    nums = [by_pop[p] for p in pops]
    return [(bt, tuple(c)) for c in itertools.combinations(nums, size)]


def settle(bets: list[tuple[str, tuple[int, ...]]], pays: dict[tuple[str, str], int], have: set[str]) -> dict | None:
    """払戻の照合。券種の払戻の記録が無いレースは None(外す。補わない)。"""
    bt = bets[0][0]
    if bt not in have:
        return None
    hits = []
    for b, nums in bets:
        y = pays.get((b, combination_key(list(nums), b)), 0)
        if y:
            hits.append(y)
    return {"points": len(bets), "yen": sum(hits), "hit": bool(hits), "hits": hits}


# ---- 回収率と区間 ----------------------------------------------------------------------------
def boot_ratio(num: dict[str, float], den: dict[str, float], rng, n_boot: int = N_BOOT) -> dict:
    """開催日のブロックのブートストラップで 合計(num) ÷ 合計(den) の 95% 区間。"""
    keys = sorted(den)
    if not keys:
        return {"n_days": 0}
    a = np.array([num.get(k, 0.0) for k in keys])
    b = np.array([den[k] for k in keys])
    point = float(a.sum() / b.sum()) if b.sum() else None
    idx = rng.integers(0, len(keys), size=(n_boot, len(keys)))
    bs = a[idx].sum(axis=1) / np.maximum(b[idx].sum(axis=1), 1e-9)
    return {"point": point, "ci95": [float(np.quantile(bs, 0.025)), float(np.quantile(bs, 0.975))], "n_days": len(keys)}


def boot_diff(num1, den1, num2, den2, rng, n_boot: int = N_BOOT) -> dict:
    """同じ開催日の並びで 2 つの比の差(1 − 2)の区間。"""
    keys = sorted(set(den1) | set(den2))
    if not keys:
        return {"n_days": 0}
    a1 = np.array([num1.get(k, 0.0) for k in keys]); b1 = np.array([den1.get(k, 0.0) for k in keys])
    a2 = np.array([num2.get(k, 0.0) for k in keys]); b2 = np.array([den2.get(k, 0.0) for k in keys])
    idx = rng.integers(0, len(keys), size=(n_boot, len(keys)))
    r1 = a1[idx].sum(axis=1) / np.maximum(b1[idx].sum(axis=1), 1e-9)
    r2 = a2[idx].sum(axis=1) / np.maximum(b2[idx].sum(axis=1), 1e-9)
    d = r1 - r2
    pt = (a1.sum() / b1.sum() if b1.sum() else np.nan) - (a2.sum() / b2.sum() if b2.sum() else np.nan)
    return {"point": float(pt), "ci95": [float(np.quantile(d, 0.025)), float(np.quantile(d, 0.975))], "n_days": len(keys)}


# ---- 読む ---------------------------------------------------------------------------------
def _race_struct(r: ha.RaceRec, pays: dict, have: set, pw: dict, pt3: dict) -> dict:
    nums = [x.number for x in r.runners]
    odds = [x.odds for x in r.runners]
    pops = pop_ranks(odds, nums)
    runners = []
    for x, pop in zip(r.runners, pops):
        runners.append({"hid": x.horse_id, "num": x.number, "odds": x.odds, "q": x.q, "exp3": x.exp3, "pop": pop,
                        "fin": x.finish, "top3": x.top3, "win": x.win,
                        "p_win": pw.get((r.race_id, x.horse_id)), "p_top3": pt3.get((r.race_id, x.horse_id)),
                        "win_ret": (r.win_pay.get(x.number, 0) / 100.0) if r.has_win_pay else None,
                        "place_ret": (r.place_pay.get(x.number, 0) / 100.0) if r.has_place_pay else None})
    return {"rid": r.race_id, "date": r.date, "year": r.date[:4], "runners": runners, "pays": pays, "have": have}


def _payouts(conn, rids: set[str]) -> tuple[dict, dict]:
    pays: dict[str, dict] = defaultdict(dict)
    have: dict[str, set] = defaultdict(set)
    for rid, bt, comb, yen in conn.execute("SELECT race_id, bet_type, combination, payout_yen FROM payouts"):
        if rid in rids:
            pays[rid][(bt, str(comb).strip())] = pays[rid].get((bt, str(comb).strip()), 0) + (yen or 0)
            have[rid].add(bt)
    return pays, have


def _flags_common(races, days, period, use_jra, jra_runs, nar: bool) -> dict:
    pred, prev = p97.formation_prev(days, period, use_jra, jra_runs)
    info = p88.info_map(races, pred)
    tagged = p109.tag_prev(prev, days)
    res111, res110 = p111.prev_results(days), p110.prev_results(days)
    out = {}
    for r in races:
        for x in r.runners:
            key = (r.race_id, x.horse_id)
            f, nfr = info.get(key, (None, 0))
            front = p86.j_front(f)
            tg = tagged.get(key)
            e111 = p111.enrich(tg, res111, r.date)
            e110 = p110.enrich(tg, res110, {})
            gap = None
            if tg is not None and not tg.get("missing"):
                gap = p111.days_between(r.date, tg["date"])
            out[key] = {"front": front, "n_front": nfr, "pv111": e111, "pv110": e110, "gap_prev": gap}
    return out


def _check_nar_artifact() -> tuple:
    from keiba_ai import nar_model as nm
    art = nm.load_artifact()
    sha = hashlib.sha256((ROOT / "config" / "nar_model.json").read_bytes()).hexdigest()
    rules = json.loads((ROOT / "config" / "nar_betting_rules.json").read_text(encoding="utf-8"))
    expect = rules["versions"][-1]["model_sha256"]
    if sha != expect:
        raise RuntimeError(f"config/nar_model.json の sha256 が nar_betting_rules.json の model_sha256 と違う({sha[:12]} ≠ {expect[:12]})")
    return art, sha


def nar_model_probs(art) -> tuple[dict, dict, dict]:
    """地方モデル(今の artifact、読むだけ)の勝率・3着内率。表示の補正・経験則の補正は掛けない。"""
    import nar_predict as npd
    from keiba_ai import nar_model as nm
    pw, pt3 = {}, {}
    n, mx = 0, None
    for r in nm.build_dataset(end=NAR_PERIOD[1], rows_from=NAR_PERIOD[0]):
        if not (NAR_PERIOD[0] <= r.date <= NAR_PERIOD[1]):
            continue
        win, _top2, top3 = npd.race_probs(art, r.X)
        for k, w, t in zip(r.keys, win, top3):
            pw[(r.race_id, k)], pt3[(r.race_id, k)] = float(w), float(t)
        n += 1
        mx = r.date if mx is None or r.date > mx else mx
    return pw, pt3, {"model_races": n, "max_date": mx}


def load_nar(with_model: bool = True) -> dict:
    conn, races_all, _dirs, _conds = nbc.load(NAR_PERIOD[1])
    ha.market(races_all, fit_period=le.NAR_FIT)
    races = [r for r in races_all if NAR_PERIOD[0] <= r.date <= NAR_PERIOD[1]]
    days = nf.load_nar(conn, until=NAR_UNTIL)
    ids = {x["horse_id"] for v in days.values() for _r, es, _p in v for x in es if x["horse_id"]}
    jra_runs = {h: [x for x in rs if x.date < NAR_UNTIL] for h, rs in nf.load_jra(ids).items()}
    common = _flags_common(races, days, NAR_PERIOD, "fallback", jra_runs, True)
    nar_hist = p114.load_nar_hist(conn, NAR_UNTIL)
    jra, jra_hash = p114.load_jra(NAR_UNTIL)
    ex = sqlite3.connect(f"file:{(ROOT / 'keiba_extra.db').as_posix()}?mode=ro", uri=True)
    sires = {h: s for h, s in ex.execute("SELECT horse_id, sire_name FROM pedigree WHERE sire_name IS NOT NULL")}
    ex.close()
    nar_dates = {h: [x[0] for x in v] for h, v in nar_hist.items()}
    jra_dates = {h: [x[0] for x in v] for h, v in jra.items()}
    pays, have = _payouts(conn, {r.race_id for r in races})
    period_hash = nbc.period_hash(conn, NAR_PERIOD)
    conn.close()
    pw, pt3, minfo = ({}, {}, {})
    sha = None
    if with_model:
        art, sha = _check_nar_artifact()
        pw, pt3, minfo = nar_model_probs(art)
    out = []
    for r in races:
        s = _race_struct(r, pays.get(r.race_id, {}), have.get(r.race_id, set()), pw, pt3)
        for x in s["runners"]:
            c = common[(r.race_id, x["hid"])]
            ti = p114.transfer_info(r.date, jra.get(x["hid"], []), nar_dates.get(x["hid"], []))
            lr = p114.last_run(r.date, jra_dates.get(x["hid"], []), nar_hist.get(x["hid"], []))
            gap = p114.days_between(lr[0], r.date) if lr else None
            x["R"] = r_flags(c["front"], c["n_front"], c["pv111"], c["pv110"], gap, ti, sires.get(x["hid"]), True)
            x["R_sum"] = r_sum(x["R"], R_NAMES_NAR)
        out.append(s)
    loaded = {"races_max_date": max(r.date for r in races), "days_max_date": max(days) if days else None,
              "jra_runs_max_date": max((x.date for rs in jra_runs.values() for x in rs), default=None),
              "jra_hist_max_date": max((x[0] for v in jra.values() for x in v), default=None)}
    return {"races": out, "names": R_NAMES_NAR, "loaded": loaded, "hash": {"nar_period": period_hash, "jra_runs": jra_hash, "nar_model_json": sha},
            "model": minfo}


def jra_model_probs(conn, beta: float) -> tuple[dict, dict, dict]:
    """A1(本番の既定、walk-forward)の勝率 = softmax(beta × スコア)、3着内率 = Harville(λ = 1)。"""
    from keiba_ai.backtest_bets import load_race_cases
    from keiba_ai.betting import scores_to_win_probabilities
    from keiba_ai.model import HorseRaceAdvisor
    from keiba_ai.probabilities import compute_finish_probabilities
    pw, pt3 = {}, {}
    n = 0
    for c in load_race_cases(conn, HorseRaceAdvisor().score):
        if not (JRA_PERIOD[0] <= c.date <= JRA_PERIOD[1]):
            continue
        probs = scores_to_win_probabilities(dict(zip(c.keys, c.scores)), beta=beta)
        fp = compute_finish_probabilities(probs)
        for k in c.keys:
            pw[(c.race_id, k)], pt3[(c.race_id, k)] = float(probs[k]), float(fp.top3[k])
        n += 1
    return pw, pt3, {"model_races": n, "beta": beta}


def load_jra(with_model: bool = True) -> dict:
    conn, races_all, _mk = ml.prepare(JRA_PERIOD[1], fixed_market=tb._market(tb.P37_MARKET, "market"))
    races = [r for r in races_all if JRA_PERIOD[0] <= r.date <= JRA_PERIOD[1]]
    days = nf.load_days(conn, p87.JRA_FROM, p87.JRA_UNTIL, jra=True)
    common = _flags_common(races, days, JRA_PERIOD, True, None, False)
    pays, have = _payouts(conn, {r.race_id for r in races})
    pw, pt3, minfo = ({}, {}, {})
    if with_model:
        cal = json.loads((ROOT / "config" / "calibration.json").read_text(encoding="utf-8"))
        pw, pt3, minfo = jra_model_probs(conn, float(cal["a1:general"]["beta"]))
    conn.close()
    out = []
    for r in races:
        s = _race_struct(r, pays.get(r.race_id, {}), have.get(r.race_id, set()), pw, pt3)
        for x in s["runners"]:
            c = common[(r.race_id, x["hid"])]
            x["R"] = r_flags(c["front"], c["n_front"], c["pv111"], c["pv110"], c["gap_prev"], None, None, False)
            x["R_sum"] = r_sum(x["R"], R_NAMES_JRA)
        out.append(s)
    loaded = {"races_max_date": max(r.date for r in races), "days_max_date": max(days) if days else None}
    return {"races": out, "names": R_NAMES_JRA, "loaded": loaded, "hash": {}, "model": minfo}


# ---- 集計 ---------------------------------------------------------------------------------
def in_period(s: dict, period) -> bool:
    return period[0] <= s["date"] <= period[1]


def e1_value_bands(races: list[dict], rng) -> dict:
    """E1: p_win ÷ q の帯ごとの単勝・複勝の回収率(払戻の記録のある馬だけ)。副: p_top3 ÷ exp3 の帯の複勝。"""
    out = {}
    for key, num_f, den_f in (("win_ratio", lambda x: x["p_win"] / x["q"] if x["p_win"] and x["q"] else None, None),
                              ("top3_ratio", lambda x: x["p_top3"] / x["exp3"] if x["p_top3"] and x["exp3"] else None, None)):
        acc: dict = defaultdict(lambda: {"n": 0, "win": defaultdict(float), "wn": defaultdict(float), "pl": defaultdict(float), "pn": defaultdict(float),
                                         "by_pop": defaultdict(lambda: [0, 0.0, 0.0])})
        for s in races:
            for x in s["runners"]:
                v = num_f(x)
                if v is None:
                    continue
                b = band_of(v, RATIO_BANDS)
                a = acc[b]
                a["n"] += 1
                pb = band_of(x["pop"], POP_BANDS)
                if x["win_ret"] is not None:
                    a["win"][s["date"]] += x["win_ret"]; a["wn"][s["date"]] += 1
                if x["place_ret"] is not None:
                    a["pl"][s["date"]] += x["place_ret"]; a["pn"][s["date"]] += 1
                    a["by_pop"][pb][0] += 1; a["by_pop"][pb][1] += x["place_ret"]; a["by_pop"][pb][2] += x["win_ret"] or 0.0
        res = {}
        for b in [nm for _lo, _hi, nm in RATIO_BANDS]:
            if b not in acc:
                continue
            a = acc[b]
            res[b] = {"n": a["n"], "win_roi": boot_ratio(a["win"], a["wn"], rng), "place_roi": boot_ratio(a["pl"], a["pn"], rng),
                      "by_pop": {k: {"n": n, "place_roi": pl / n, "win_roi": w / n} for k, (n, pl, w) in sorted(a["by_pop"].items())}}
        out[key] = res
    return out


def e2_danger(races: list[dict], names, rng) -> dict:
    """E2: 1 番人気の R ごとの 3着内の 実際 − 見込み と複勝の回収率。材料ごとの別も。"""
    favs = [(s, next(x for x in s["runners"] if x["pop"] == 1)) for s in races]
    out = {"by_R": {}, "by_material": {}, "R_dist": dict(Counter(min(x["R_sum"], 3) for _s, x in favs))}
    groups = {"0": lambda k: k == 0, "1": lambda k: k == 1, "2": lambda k: k == 2, "3+": lambda k: k >= 3, "2+": lambda k: k >= 2}
    for g, cond in groups.items():
        sel = [(s, x) for s, x in favs if cond(x["R_sum"])]
        out["by_R"][g] = _fav_stats(sel, rng)
    for nm in names:
        sel = [(s, x) for s, x in favs if x["R"].get(nm)]
        out["by_material"][nm] = _fav_stats(sel, rng, light=True)
    return out


def _fav_stats(sel, rng, light: bool = False) -> dict:
    if not sel:
        return {"n": 0}
    ex_num, ex_den, pl, pn = defaultdict(float), defaultdict(float), defaultdict(float), defaultdict(float)
    for s, x in sel:
        ex_num[s["date"]] += (1.0 if x["top3"] else 0.0) - x["exp3"]; ex_den[s["date"]] += 1
        if x["place_ret"] is not None:
            pl[s["date"]] += x["place_ret"]; pn[s["date"]] += 1
    nb = 500 if light else N_BOOT
    ex = boot_ratio(ex_num, ex_den, rng, nb)
    out = {"n": len(sel), "excess_top3_pt": {"point": ex["point"] * 100 if ex.get("point") is not None else None,
                                            "ci95": [v * 100 for v in ex["ci95"]] if "ci95" in ex else None},
           "place_roi": boot_ratio(pl, pn, rng, nb), "actual_top3": float(np.mean([x["top3"] for _s, x in sel])),
           "mean_odds": float(np.mean([x["odds"] for _s, x in sel]))}
    if not light:
        by: dict[str, list[float]] = defaultdict(list)
        for s, x in sel:
            by[s["year"]].append((1.0 if x["top3"] else 0.0) - x["exp3"])
        out["by_year"] = {y: {"n": len(v), "excess_top3_pt": float(np.mean(v)) * 100} for y, v in sorted(by.items())}
    return out


def e3_forms(races: list[dict], rng, r_values=R_THRESHOLDS) -> dict:
    """E3: 1 番人気の R ≥ r のレースで形 (a)〜(d) の回収率・的中率・配当の帯。r = 0 は全レース(参考)。"""
    out = {}
    for r in (0,) + tuple(r_values):
        sel = [s for s in races if next(x for x in s["runners"] if x["pop"] == 1)["R_sum"] >= r]
        per_form = {}
        sums = {}
        for form in FORMS:
            yen, pts, hits, n, no_pay, few = defaultdict(float), defaultdict(float), 0, 0, 0, 0
            bands = Counter()
            per_hit = []
            for s in sel:
                bets = bets_for(form, s["runners"])
                if bets is None:
                    few += 1
                    continue
                st = settle(bets, s["pays"], s["have"])
                if st is None:
                    no_pay += 1
                    continue
                n += 1
                yen[s["date"]] += st["yen"]; pts[s["date"]] += st["points"] * 100
                if st["hit"]:
                    hits += 1
                    for y in st["hits"]:
                        bands[band_of(y / 100.0, PAY_BANDS)] += 1
                        per_hit.append((s["date"], y))
            roi = boot_ratio(yen, pts, rng) if n else {"n_days": 0}
            # 上位 1% の払戻を除いた感度
            sens = None
            if per_hit:
                thr = np.quantile([y for _d, y in per_hit], 0.99)
                yen2 = dict(yen)
                for d, y in per_hit:
                    if y > thr:
                        yen2[d] -= y
                sens = boot_ratio(yen2, pts, rng, 500).get("point")
            per_form[form] = {"races": n, "hit_rate": hits / n if n else None, "roi": roi, "roi_excl_top1pct": sens,
                              "pay_bands_hits": dict(bands), "excluded_no_payout": no_pay, "excluded_few_heads": few,
                              "points_per_race": (sum(pts.values()) / 100 / n) if n else None}
            sums[form] = (yen, pts)
        for form in ("a", "b", "c"):
            per_form[f"{form}_minus_d"] = boot_diff(*sums[form], *sums["d"], rng)
        out[f"r>={r}"] = {"races_selected": len(sel), "forms": per_form}
    return out


def analyze(reg: dict, periods: dict[str, tuple]) -> dict:
    out = {}
    for pname, period in periods.items():
        rng = np.random.default_rng(SEED)
        sub = [s for s in reg["races"] if in_period(s, period)]
        out[pname] = {"races": len(sub), "E1": e1_value_bands(sub, rng), "E2": e2_danger(sub, reg["names"], rng), "E3": e3_forms(sub, rng)}
    return out


def counts(reg: dict, periods: dict[str, tuple]) -> dict:
    """件数だけ(着順・払戻の額は読まない)。"""
    out = {}
    for pname, period in periods.items():
        sub = [s for s in reg["races"] if in_period(s, period)]
        favs = [next(x for x in s["runners"] if x["pop"] == 1) for s in sub]
        rc = Counter(min(x["R_sum"], 3) for x in favs)
        mat = {nm: sum(1 for x in favs if x["R"].get(nm)) for nm in reg["names"]}
        none_ = {nm: sum(1 for x in favs if x["R"].get(nm) is None) for nm in reg["names"]}
        pay_missing = {bt: sum(1 for s in sub if bt not in s["have"]) for bt in ("単勝", "複勝", "ワイド", "3連複")}
        model_missing = sum(1 for s in sub for x in s["runners"] if x["p_win"] is None)
        out[pname] = {"races": len(sub), "fav_R_dist": {str(k): v for k, v in sorted(rc.items())}, "fav_material_true": mat,
                      "fav_material_none": none_, "payout_missing_races": pay_missing,
                      "payout_missing_share": {bt: (v / len(sub) if sub else None) for bt, v in pay_missing.items()},
                      "runners_without_model_prob": model_missing,
                      "e3_races_by_r": {f"r>={r}": sum(1 for x in favs if x["R_sum"] >= r) for r in R_THRESHOLDS}}
    return out


def code_hash() -> str:
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def run(counts_only: bool = False) -> dict:
    t0 = time.time()
    LOG.mkdir(parents=True, exist_ok=True)
    if not counts_only and OUT.exists():
        raise RuntimeError(f"{OUT} があるので止める(1 回だけ)")
    nar = load_nar()
    jra = load_jra()
    nar_periods = {"main": NAR_MAIN, "ref": NAR_REF}
    jra_periods = {"all": JRA_PERIOD, **{y: (f"{y}-01-01", f"{y}-12-31") for y in ("2021", "2022", "2023", "2024")}}
    base = {"commit": ml.git_head(), "code_sha256": code_hash(), "loaded": {"nar": nar["loaded"], "jra": jra["loaded"]},
            "hash": nar["hash"], "model": {"nar": nar["model"], "jra": jra["model"]}, "main": MAIN,
            "counts": {"nar": counts(nar, nar_periods), "jra": counts(jra, jra_periods)}}
    if counts_only:
        base["seconds"] = round(time.time() - t0, 1)
        COUNTS.write_text(json.dumps(base, ensure_ascii=False, indent=1), encoding="utf-8")
        return base
    base["results"] = {"nar": analyze(nar, nar_periods), "jra": analyze(jra, jra_periods)}
    base["seconds"] = round(time.time() - t0, 1)
    OUT.write_text(json.dumps(base, ensure_ascii=False, indent=1), encoding="utf-8")
    return base


if __name__ == "__main__":
    if "--counts" in sys.argv:
        res = run(counts_only=True)
        print(json.dumps({k: res[k] for k in ("counts", "loaded", "model", "seconds")}, ensure_ascii=False, indent=1))
    elif "--run" in sys.argv:
        res = run()
        print(json.dumps({"seconds": res["seconds"], "commit": res["commit"]}, ensure_ascii=False))
    else:
        print(__doc__)
