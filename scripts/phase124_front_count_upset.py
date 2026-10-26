"""phase124 逃げ候補の数と荒れ方(reports/phase124_front_count_upset_design.md、H099 地方・H100 中央)。読み取りのみ・ネットワークなし。

- 探索(α なし)。隊列の予想・逃げ候補・争いの区分・期間・市場は phase88 と同じ。人気は確定の単勝オッズの順位(phase116 pop_ranks)。
- 主: D = 争いあり(逃げ候補 ≥ 3)のレースの f の平均 − 争いなし(≤ 1)のレースの f の平均(頭数ごとに争いありの頭数の分布で重みづけ)。
  f = そのレースの 1〜3 番人気の (3着内 − exp3) の平均。区間は開催日ブロックの復元抽出。
- 使い方: python scripts/phase124_front_count_upset.py --counts / --run(1 回だけ、reports/phase124_logs/explore.json)
"""
from __future__ import annotations

import hashlib
import json
import statistics
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

LOG = ROOT / "reports" / "phase124_logs"
OUT = LOG / "explore.json"
MIN_HEADS = 6  # 5 頭以下は外す
FAV_POPS = (1, 2, 3)
BIG_PAY = 10_000  # 3連複の払戻(100 円あたり)が 100 倍以上
N_BOOT, N_BAND, N_YEAR = 10_000, 1_000, 200
HEADS_BANDS = ("<=10", "11-14", "15+")
NAR_OUT_OF_FIT = "2025-07-01"  # 地方の市場の推定期間(〜2025-06)の外


# ---- 判定と集計(テストあり。読み込みに依存しない) ------------------------------------------------
def battle(n_front: int) -> str | None:
    """phase88 と同じ: 3 頭以上 = many、1 頭以下 = few、2 頭 = None。"""
    return "many" if n_front >= 3 else ("few" if n_front <= 1 else None)


def heads_band(n: int) -> str:
    return "<=10" if n <= 10 else ("11-14" if n <= 14 else "15+")


def race_record(rid: str, date: str, runners: list[dict], n_front: int, pay3: int | None, has3: bool) -> dict | None:
    """1 レースの記録。runners は {num, odds, exp3, top3, front}(front は True / False / None)。
    5 頭以下・1〜3 番人気がそろわないレースは None。"""
    heads = len(runners)
    if heads < MIN_HEADS:
        return None
    order = sorted(range(heads), key=lambda i: (runners[i]["odds"], runners[i]["num"]))  # phase116 pop_ranks と同じ
    favs = [dict(runners[i], pop=k) for k, i in enumerate(order, 1) if k in FAV_POPS]
    if len(favs) != len(FAV_POPS):
        return None
    ex = [float(x["top3"]) - x["exp3"] for x in favs]
    return {"rid": rid, "date": date, "year": date[:4], "heads": heads, "n_front": n_front, "grp": battle(n_front),
            "f": sum(ex) / len(ex), "fav1_top3": bool(favs[0]["top3"]), "fav1_e": ex[0],
            "favs": [{"front": x["front"], "e": e} for x, e in zip(favs, ex)],
            "pay3": pay3 if has3 else None}


def _arrays(rows: list[tuple], heads_list: list) -> tuple[np.ndarray, list[str]]:
    """rows = (date, grp, 層, value)。層は頭数(主)か (頭数, 前の頭数)(分解)。開催日 × (many の数・和、few の数・和)× 層 の合計。"""
    hp = {h: i for i, h in enumerate(heads_list)}
    days = sorted({d for d, _g, _h, _v in rows})
    dp = {d: i for i, d in enumerate(days)}
    nh = len(heads_list)
    arr = np.zeros((len(days), 4 * nh))
    for d, g, h, v in rows:
        k = 0 if g == "many" else 2
        arr[dp[d], nh * k + hp[h]] += 1.0
        arr[dp[d], nh * (k + 1) + hp[h]] += v
    return arr, days


def _stat(tot: np.ndarray, nh: int, fallback: np.ndarray) -> np.ndarray:
    """many の平均 − few の頭数ごとの平均を many の頭数の分布で重みづけた値。few の数が 0 の頭数は全体の few の平均で埋める。"""
    tot = np.atleast_2d(tot)
    mc, ms, fc, fs = (tot[:, nh * j:nh * (j + 1)] for j in range(4))
    mean_m = ms.sum(1) / np.maximum(mc.sum(1), 1e-12)
    few_h = np.where(fc > 0, fs / np.maximum(fc, 1e-12), fallback)
    w = mc / np.maximum(mc.sum(1, keepdims=True), 1e-12)
    return mean_m - (w * few_h).sum(1)


def strat_diff(rows: list[tuple[str, str, int, float]], rng, n_boot: int) -> dict:
    """頭数でそろえた many − few と、開催日ブロックの 95% 区間。同じ頭数の few が無い many の行は外す(件数を出す)。"""
    few_heads = {h for _d, g, h, _v in rows if g == "few"}
    dropped = sum(1 for _d, g, h, _v in rows if g == "many" and h not in few_heads)
    rows = [r for r in rows if r[1] in ("many", "few") and r[2] in few_heads]
    n_many = sum(1 for r in rows if r[1] == "many")
    n_few = len(rows) - n_many
    if not n_many or not n_few:
        return {"n_many": n_many, "n_few": n_few, "dropped_many": dropped}
    heads_list = sorted(few_heads)
    nh = len(heads_list)
    arr, days = _arrays(rows, heads_list)
    tot = arr.sum(0)
    fallback = tot[3 * nh:4 * nh] / np.maximum(tot[2 * nh:3 * nh], 1e-12)
    d = float(_stat(tot, nh, fallback)[0])
    out = {"diff": d, "n_many": n_many, "n_few": n_few, "dropped_many": dropped, "n_days": len(days)}
    if n_boot:
        from undervalued_factors import bootstrap
        b = _stat(bootstrap(arr, rng, n_boot), nh, fallback)
        out["ci95"] = [float(np.quantile(b, 0.025)), float(np.quantile(b, 0.975))]
    return out


def main_rows(recs: list[dict]) -> list[tuple[str, str, int, float]]:
    return [(r["date"], r["grp"], r["heads"], r["f"]) for r in recs if r["grp"]]


def n_front_favs(r: dict) -> int:
    return sum(1 for x in r["favs"] if x["front"] is True)


def fav_rows(recs: list[dict], front: bool) -> list[tuple]:
    """分解: 1〜3 番人気のうち予想で前(front=True)/ 中・後(False)の馬の行。判定できない馬は入れない。
    層は (頭数, 1〜3 番人気の前の頭数)(レビュー 2: 争いありでは人気馬に前が多く入る)。"""
    return [(r["date"], r["grp"], (r["heads"], n_front_favs(r)), x["e"])
            for r in recs if r["grp"] for x in r["favs"] if x["front"] is front]


def fav_front_dist(recs: list[dict]) -> dict:
    """記述: 争いあり・なしごとの 1〜3 番人気の前の頭数(0〜3)の分布。"""
    out = {}
    for g in ("many", "few"):
        c = Counter(n_front_favs(r) for r in recs if r["grp"] == g)
        tot = sum(c.values())
        out[g] = {str(k): (c[k] / tot if tot else None) for k in range(4)}
    return out


def fav1_rows(recs: list[dict]) -> list[tuple[str, str, int, float]]:
    return [(r["date"], r["grp"], r["heads"], r["fav1_e"]) for r in recs if r["grp"]]


def big_pay_rows(recs: list[dict]) -> list[tuple[str, str, int, float]]:
    return [(r["date"], r["grp"], r["heads"], float(r["pay3"] >= BIG_PAY)) for r in recs if r["grp"] and r["pay3"]]


def by_nfront(recs: list[dict]) -> dict:
    """記述: 逃げ候補 0・1・2・3・4+ ごと。"""
    g: dict[int, list] = defaultdict(list)
    for r in recs:
        g[min(r["n_front"], 4)].append(r)
    out = {}
    for k in sorted(g):
        rs = g[k]
        pays = [r["pay3"] for r in rs if r["pay3"]]
        out["4+" if k == 4 else str(k)] = {
            "races": len(rs), "heads_mean": statistics.fmean(r["heads"] for r in rs),
            "f_mean_pt": 100 * statistics.fmean(r["f"] for r in rs),
            "fav1_top3_rate": statistics.fmean(float(r["fav1_top3"]) for r in rs),
            "fav1_e_pt": 100 * statistics.fmean(r["fav1_e"] for r in rs),
            "pay3_median_yen": statistics.median(pays) if pays else None,
            "pay3_big_share": (sum(p >= BIG_PAY for p in pays) / len(pays)) if pays else None,
            "pay3_missing": len(rs) - len(pays)}
    return out


def analyze(recs: list[dict], nar: bool) -> dict:
    rng = lambda: np.random.default_rng(0)  # noqa: E731
    rows = main_rows(recs)
    res = {"main_D": strat_diff(rows, rng(), N_BOOT),
           "by_year": {y: strat_diff([x for x in rows if x[0][:4] == y], rng(), N_YEAR).get("diff")
                       for y in sorted({x[0][:4] for x in rows})},
           "by_heads": {hb: strat_diff([x for x in rows if heads_band(x[2]) == hb], rng(), N_BAND) for hb in HEADS_BANDS},
           "D_front": strat_diff(fav_rows(recs, True), rng(), N_BOOT),
           "D_rest": strat_diff(fav_rows(recs, False), rng(), N_BOOT),
           "fav_front_dist": fav_front_dist(recs),
           "D_fav1": strat_diff(fav1_rows(recs), rng(), N_BAND),
           "big_pay_share_diff": strat_diff(big_pay_rows(recs), rng(), N_BAND),
           "by_nfront": by_nfront(recs)}
    if nar:
        res["main_D_out_of_fit"] = strat_diff([x for x in rows if x[0] >= NAR_OUT_OF_FIT], rng(), N_BAND)
    return res


# ---- 読む ---------------------------------------------------------------------------------
def _pay3(pays: dict) -> int | None:
    v = [y for (bt, _c), y in pays.items() if bt == "3連複"]
    return max(v) if v else None  # 同着で複数あるときは大きい方(まれ)


def build(races, info: dict, pays: dict, have: dict) -> tuple[list[dict], Counter]:
    import phase86_formation_market as p86
    recs, skip = [], Counter()
    for r in races:
        if not r.runners:
            continue
        nfr = info.get((r.race_id, r.runners[0].horse_id), (None, 0))[1]
        runners = [{"num": x.number, "odds": x.odds, "exp3": x.exp3, "top3": x.top3,
                    "front": p86.j_front(info.get((r.race_id, x.horse_id), (None, 0))[0])} for x in r.runners]
        rec = race_record(r.race_id, r.date, runners, nfr, _pay3(pays.get(r.race_id, {})), "3連複" in have.get(r.race_id, set()))
        if rec is None:
            skip["heads<6 or favs"] += 1
            continue
        recs.append(rec)
    return recs, skip


def load_jra() -> dict:
    import market_lore_check as ml
    import phase87_front_bias as p87
    import phase88_position_battle as p88
    import phase116_payout_explore as p116
    import track_bias_check as tb
    from keiba_ai import nar_formation as nf
    conn, races, _mk = ml.prepare(p87.JRA_PERIOD[1], fixed_market=tb._market(tb.P37_MARKET, "market"))
    days = nf.load_days(conn, p87.JRA_FROM, p87.JRA_UNTIL, jra=True)
    pred = p87.formation_pred(days, *p87.JRA_PERIOD)
    races_p = [r for r in races if p87.JRA_PERIOD[0] <= r.date <= p87.JRA_PERIOD[1]]
    pays, have = p116._payouts(conn, {r.race_id for r in races_p})
    conn.close()
    recs, skip = build(races_p, p88.info_map(races_p, pred), pays, have)
    return {"recs": recs, "skip": dict(skip), "period": p87.JRA_PERIOD,
            "max_date": max(max(days) if days else "", max(r.date for r in races_p)), "hash": None}


def load_nar() -> dict:
    import horse_aptitude as ha
    import nar_bias_check as nbc
    import phase83_lore_explore as le
    import phase86_formation_market as p86
    import phase87_front_bias as p87
    import phase88_position_battle as p88
    import phase116_payout_explore as p116
    from keiba_ai import nar_formation as nf
    conn, races, _dirs, _conds = nbc.load(p86.PERIOD[1])
    ha.market(races, fit_period=le.NAR_FIT)
    days = nf.load_nar(conn, until=p86.UNTIL)
    ids = {x["horse_id"] for v in days.values() for _r, es, _p in v for x in es if x["horse_id"]}
    pred = p87.formation_pred_nar(days, ids)
    races_p = [r for r in races if p86.PERIOD[0] <= r.date <= p86.PERIOD[1]]
    pays, have = p116._payouts(conn, {r.race_id for r in races_p})
    h = nbc.period_hash(conn, p86.PERIOD)
    conn.close()
    recs, skip = build(races_p, p88.info_map(races_p, pred), pays, have)
    return {"recs": recs, "skip": dict(skip), "period": p86.PERIOD,
            "max_date": max(max(days) if days else "", max(r.date for r in races_p)), "hash": h}


def counts(reg: dict) -> dict:
    recs = reg["recs"]
    grp = Counter(r["grp"] for r in recs)
    nf_ = Counter(min(r["n_front"], 4) for r in recs)
    return {"races": len(recs), "skip": reg["skip"], "many": grp["many"], "few": grp["few"], "two": grp[None],
            "n_front(4 = 4 以上)": {str(k): nf_[k] for k in sorted(nf_)},
            "fav_front": Counter(str(x["front"]) for r in recs if r["grp"] for x in r["favs"]),
            "pay3_missing_share": sum(1 for r in recs if not r["pay3"]) / len(recs) if recs else None,
            "max_date": reg["max_date"]}


def code_hash() -> str:
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def run(counts_only: bool = False) -> dict:
    if not counts_only and OUT.exists():
        raise SystemExit("explore.json がある(1 回だけ)")
    import market_lore_check as ml
    t0 = time.time()
    jra, nar = load_jra(), load_nar()
    if jra["max_date"] > jra["period"][1] or nar["max_date"] > nar["period"][1]:
        raise SystemExit(f"期間の外を読んだ: 中央 {jra['max_date']}・地方 {nar['max_date']}")
    c = {"jra": counts(jra), "nar": counts(nar)}
    if counts_only:
        return c
    out = {"commit": ml.git_head(), "code_sha256": code_hash(), "nar_period_hash": nar["hash"],
           "jra_period": jra["period"], "nar_period": nar["period"], "counts": c,
           "results": {"jra": analyze(jra["recs"], False), "nar": analyze(nar["recs"], True)},
           "map": {"H099": "nar.main_D", "H100": "jra.main_D"},
           "note": "探索(α なし)。単位は割合(0.01 = 1pt)。big_pay_share_diff は 3連複 100 倍以上の割合の差。人気・exp3 は確定オッズ"}
    out["elapsed_sec"] = round(time.time() - t0, 1)
    LOG.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    if "--counts" in sys.argv:
        print(json.dumps(run(counts_only=True), ensure_ascii=False, default=str))
    elif "--run" in sys.argv:
        run()
        print("ok", OUT, hashlib.sha256(OUT.read_bytes()).hexdigest())
    else:
        print(__doc__)
