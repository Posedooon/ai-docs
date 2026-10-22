"""phase88 ポジション争い・中央の前の馬・内外の偏りの効き方の差(reports/phase88_position_battle_design.md)。読み取りのみ・ネットワークなし。

- 探索(α なし)。隊列の予想は phase85(地方)・phase87(中央の再計算)と同じ。市場は 中央 phase37 の固定値、地方 2023-10〜2025-06。
- H054(地方)・H055(中央): 差の差 = 逃げ候補が 3 頭以上のレースでの「前 − 中・後」 − 逃げ候補が 1 頭以下のレースでの同じ差。
  逃げ候補 = 予想の3角の位置(adj_pos3)が pace.FRONT_THRESHOLD(0.25)以下の馬(phase7 の「前に行きたい馬」と同じ値)。
- H056(中央): H045 の中央版(予想の前 vs 同じレースの中・後)。
- H057(中央)・H058(地方): 内外の偏りの持ち越し γ の「前の馬 − 中・後の馬」(phase87 H053 の差に開催日ブロックの区間を付ける)。
- 使い方: python scripts/phase88_position_battle.py --counts / --run(1 回だけ、reports/phase88_logs/explore.json)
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

import horse_aptitude as ha  # noqa: E402
import market_lore_check as ml  # noqa: E402
import nar_bias_check as nbc  # noqa: E402
import phase83_lore_explore as le  # noqa: E402
import phase86_formation_market as p86  # noqa: E402
import phase87_front_bias as p87  # noqa: E402
import track_bias_check as tb  # noqa: E402
from keiba_ai import nar_formation as nf  # noqa: E402
from keiba_ai import pace  # noqa: E402
from undervalued_factors import bootstrap  # noqa: E402

OUT = ROOT / "reports" / "phase88_logs" / "explore.json"
MANY, FEW = 3, 1  # 逃げ候補が MANY 頭以上 = 争いあり、FEW 頭以下 = 争いなし(2 頭は外す)
MAIN = ("H054", "H055", "H056", "H057", "H058")  # 多重性 5
N_BOOT, N_YEAR = 10_000, 200


# ---- 判定(テストあり) ----------------------------------------------------------------------
def race_info(adj: list[float | None], ids: list[str]) -> tuple[dict[str, dict], int]:
    """1 レースの (馬ごとの {grp, leader, lone}, 逃げ候補の頭数)。予想の無い馬は grp None。"""
    has = [a is not None for a in adj]
    f = p86.race_formation([a if a is not None else 1.0 for a in adj], has, ids)
    return f, sum(1 for a in adj if a is not None and a <= pace.FRONT_THRESHOLD)


def battle(n_front: int) -> str | None:
    return "many" if n_front >= MANY else ("few" if n_front <= FEW else None)


def j_front_battle(f: dict | None, n_front: int, want: str) -> bool | None:
    """H054・H055 の部品: 争いの区分が want のレースだけの H045(前 vs 中・後)。"""
    return p86.j_front(f) if battle(n_front) == want else None


def _did_arrays(rows, flags: tuple[str, str], deciles) -> tuple[np.ndarray, int]:
    """開催日 × (2 群 × (当てはまる数・和・対照の数・和) × 十分位) の合計。ha.matched_diff と同じ量を 2 群まとめて作る。"""
    nd = len(deciles) + 1
    days = sorted({rw.date for rw in rows if any(rw.flags.get(f) is not None for f in flags)})
    pos = {d: i for i, d in enumerate(days)}
    arr = np.zeros((len(days), 2 * 4 * nd))
    for j, f in enumerate(flags):
        for rw in rows:
            v = rw.flags.get(f)
            if v is None:
                continue
            dec = int(np.searchsorted(deciles, rw.exp3))
            k = (0 if v else 2)
            base = j * 4 * nd
            arr[pos[rw.date], base + nd * k + dec] += 1.0
            arr[pos[rw.date], base + nd * (k + 1) + dec] += float(rw.top3) - rw.exp3
    return arr, nd


def _matched(tot: np.ndarray, nd: int) -> np.ndarray:
    """ha.matched_diff の stat と同じ: 当てはまる馬の平均 − 対照(十分位を当てはまる馬の分布で重みづけ)。"""
    tot = np.atleast_2d(tot)
    mc, ms, cc, cs = (tot[:, nd * j:nd * (j + 1)] for j in range(4))
    mean_m = ms.sum(1) / np.maximum(mc.sum(1), 1)
    w = mc / np.maximum(mc.sum(1, keepdims=True), 1)
    return mean_m - (w * (cs / np.maximum(cc, 1))).sum(1)


def joint_did(rows, flag_a: str, flag_b: str, deciles, rng, n_boot: int) -> dict:
    """レビュー 1: 差の差(a − b)を、開催日ごとに 4 群をまとめて復元抽出した区間で(主)。"""
    arr, nd = _did_arrays(rows, (flag_a, flag_b), deciles)
    if not len(arr):
        return {}
    w = 4 * nd
    tot = arr.sum(0)
    d = float(_matched(tot[:w], nd)[0] - _matched(tot[w:], nd)[0])
    b = bootstrap(arr, rng, n_boot)
    db = _matched(b[:, :w], nd) - _matched(b[:, w:], nd)
    return {"diff": d, "ci95": [float(np.quantile(db, 0.025)), float(np.quantile(db, 0.975))], "n_days": int(arr.shape[0])}


def heads_band(n: int) -> str:
    return "<=10" if n <= 10 else ("11-14" if n <= 14 else "15+")


def lane_diff(front: list[dict], back: list[dict], rng, n_boot: int) -> dict:
    """H057・H058: 内外の γ(前の馬だけ)− γ(中・後の馬だけ)。同じ開催日を一緒に復元抽出する。"""
    days = sorted({x["date"] for x in front} | {x["date"] for x in back})
    if not days:
        return {}
    pos = {d: i for i, d in enumerate(days)}
    arr = np.zeros((len(days), 4))
    for j, rs in enumerate((front, back)):
        for x in rs:
            xx = x["b_day"] * x["c"]
            y = x["e"] - x["base"] * x["c"]
            arr[pos[x["date"]], 2 * j] += float((xx * y).sum())
            arr[pos[x["date"]], 2 * j + 1] += float((xx * xx).sum())
    tot = arr.sum(0)
    d = tot[0] / tot[1] - tot[2] / tot[3]
    b = bootstrap(arr, rng, n_boot)
    db = b[:, 0] / b[:, 1] - b[:, 2] / b[:, 3]
    return {"diff": float(d), "gamma_front": float(tot[0] / tot[1]), "gamma_back": float(tot[2] / tot[3]), "n_days": len(days),
            "ci95": [float(np.quantile(db, 0.025)), float(np.quantile(db, 0.975))]}


# ---- 作る ---------------------------------------------------------------------------------
def info_map(races, pred: dict) -> dict[tuple[str, str], tuple[dict, int]]:
    out = {}
    for r in races:
        ids = [x.horse_id for x in r.runners]
        f, nfr = race_info([pred.get((r.race_id, h)) for h in ids], ids)
        for h in ids:
            out[(r.race_id, h)] = (f[h], nfr)
    return out


def market_rows(races, period, ents, info) -> tuple[list, dict]:
    g = lambda r, x: info.get((r.race_id, x.horse_id), (None, 0))  # noqa: E731
    fns = {
        "front": lambda r, x, e, s, p: p86.j_front(g(r, x)[0]),
        "front_many": lambda r, x, e, s, p: j_front_battle(g(r, x)[0], g(r, x)[1], "many"),
        "front_few": lambda r, x, e, s, p: j_front_battle(g(r, x)[0], g(r, x)[1], "few"),
    }
    for k in range(5):
        fns[f"front_nf{k}"] = (lambda r, x, e, s, p, k=k: p86.j_front(g(r, x)[0]) if min(g(r, x)[1], 4) == k else None)
    for hb in ("<=10", "11-14", "15+"):  # レビュー 2: 頭数の帯ごとの差の差
        for want in ("many", "few"):
            fns[f"front_{want}_h{hb}"] = (lambda r, x, e, s, p, hb=hb, want=want:
                                          j_front_battle(g(r, x)[0], g(r, x)[1], want) if heads_band(len(r.runners)) == hb else None)
    return le.make_rows(races, period, ents, None, fns), fns


def lane_parts(races, period, dirs, conds, pred):
    lane = tb.build(races, period, dirs, conds)["races"]
    hid = {r.race_id: [x.horse_id for x in r.runners] for r in races}
    for x in lane:
        x["horse_ids"] = hid[x["race_id"]]
    return p87.lane_split(lane, pred, True), p87.lane_split(lane, pred, False)


def load_jra():
    conn, races, mk = ml.prepare(p87.JRA_PERIOD[1], fixed_market=tb._market(tb.P37_MARKET, "market"))
    dirs, conds = tb.load_meta(conn)
    ents = ml.load_entries(conn)
    days = nf.load_days(conn, p87.JRA_FROM, p87.JRA_UNTIL, jra=True)
    pred = p87.formation_pred(days, *p87.JRA_PERIOD)
    races_p = [r for r in races if p87.JRA_PERIOD[0] <= r.date <= p87.JRA_PERIOD[1]]
    rows, fns = market_rows(races_p, p87.JRA_PERIOD, ents, info_map(races_p, pred))
    return {"rows": rows, "fns": fns, "lane": lane_parts(races, p87.JRA_PERIOD, dirs, conds, pred),
            "nfront": nfront_dist(races_p, pred), "max_date": max(days) if days else None}


def load_nar():
    conn, races, dirs, conds = nbc.load(p86.PERIOD[1])
    ha.market(races, fit_period=le.NAR_FIT)
    ents = ml.load_entries(conn)
    days = nf.load_nar(conn, until=p86.UNTIL)
    ids = {x["horse_id"] for v in days.values() for _r, es, _p in v for x in es if x["horse_id"]}
    pred = p87.formation_pred_nar(days, ids)
    races_p = [r for r in races if p86.PERIOD[0] <= r.date <= p86.PERIOD[1]]
    rows, fns = market_rows(races_p, p86.PERIOD, ents, info_map(races_p, pred))
    return {"rows": rows, "fns": fns, "lane": lane_parts(races, p86.PERIOD, dirs, conds, pred),
            "nfront": nfront_dist(races_p, pred), "max_date": max(days) if days else None}


def nfront_dist(races, pred) -> dict:
    c = Counter()
    for r in races:
        _f, n = race_info([pred.get((r.race_id, x.horse_id)) for x in r.runners], [x.horse_id for x in r.runners])
        c[min(n, 4)] += 1
    return {str(k): c[k] for k in sorted(c)}


def counts(reg: dict) -> dict:
    out = {"n_front_races(4 = 4 以上)": reg["nfront"]}
    for h in reg["fns"]:
        cc = Counter(rw.flags.get(h) for rw in reg["rows"])
        out[h] = {"true": cc[True], "false": cc[False]}
    fr, bk = reg["lane"]
    out["lane_races"] = len(fr)
    return out


def market_part(reg: dict) -> dict:
    rows = reg["rows"]
    deciles = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
    res = {h: le.summarize(rows, h, deciles, by_pop=h in ("front", "front_many", "front_few")) for h in reg["fns"]
           if not h.startswith(("front_many_h", "front_few_h"))}
    mny, few = res["front_many"], res["front_few"]
    rng = lambda: np.random.default_rng(0)  # noqa: E731
    res["battle_did"] = {
        "did_top3_joint(主)": joint_did(rows, "front_many", "front_few", deciles, rng(), N_BOOT),
        "by_heads_joint": {hb: joint_did(rows, f"front_many_h{hb}", f"front_few_h{hb}", deciles, rng(), 1_000)
                           for hb in ("<=10", "11-14", "15+")},
        "did_top3": p86.did(mny["matched"].get("excess_top3"), few["matched"].get("excess_top3")),
        "did_horse_block": p86.did(mny["matched_horse_block"], few["matched_horse_block"]),
        "by_year_did": {y: (mny["by_year"][y]["diff"] - few["by_year"][y]["diff"])
                        if mny["by_year"].get(y, {}).get("diff") is not None and few["by_year"].get(y, {}).get("diff") is not None
                        else None for y in sorted(set(mny["by_year"]) | set(few["by_year"]))}}
    return res


def lane_part(reg: dict) -> dict:
    fr, bk = reg["lane"]
    out = lane_diff(fr, bk, np.random.default_rng(0), N_BOOT)
    out["by_year"] = {}
    for y in sorted({x["date"][:4] for x in fr}):
        d = lane_diff([x for x in fr if x["date"][:4] == y], [x for x in bk if x["date"][:4] == y], np.random.default_rng(0), N_YEAR)
        out["by_year"][y] = d.get("diff")
    return out


def run(counts_only: bool = False) -> dict:
    if not counts_only and OUT.exists():
        raise SystemExit("explore.json がある(1 回だけ)")
    t0 = time.time()
    jra, nar = load_jra(), load_nar()
    loaded = {"jra_formation_max_date": jra["max_date"], "nar_formation_max_date": nar["max_date"],
              "jra_rows_max_date": max(rw.date for rw in jra["rows"]), "nar_rows_max_date": max(rw.date for rw in nar["rows"])}
    if max(loaded["jra_formation_max_date"] or "", loaded["jra_rows_max_date"]) > p87.JRA_PERIOD[1] or \
            max(loaded["nar_formation_max_date"] or "", loaded["nar_rows_max_date"]) > p86.PERIOD[1]:
        raise SystemExit(f"期間の外を読んだ: {loaded}")
    if counts_only:
        return {"loaded": loaded, "jra": counts(jra), "nar": counts(nar)}
    out = {"commit": ml.git_head(), "jra_period": p87.JRA_PERIOD, "nar_period": p86.PERIOD, "loaded": loaded,
           "counts": {"jra": counts(jra), "nar": counts(nar)},
           "results": {"jra": {"market": market_part(jra), "lane": lane_part(jra)},
                       "nar": {"market": market_part(nar), "lane": lane_part(nar)}},
           "map": {"H054": "nar.market.battle_did", "H055": "jra.market.battle_did", "H056": "jra.market.front",
                   "H057": "jra.lane", "H058": "nar.lane"},
           "note": "探索(α なし)。単位は割合(0.01 = 1pt)、lane は持ち越しの傾き γ の差"}
    out["elapsed_sec"] = round(time.time() - t0, 1)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    if "--counts" in sys.argv:
        print(json.dumps(run(counts_only=True), ensure_ascii=False))
    elif "--run" in sys.argv:
        run()
        print("ok", OUT)
    else:
        print(__doc__)
