"""phase87 当日の前後の偏り(前残り・差し)× 隊列の予想(reports/phase87_front_bias_design.md)。読み取りのみ・ネットワークなし。

- 1 レースの前後の偏り r = Σ e·c / Σ c²(e = 超過 3着内、c = 実際の4角の順位から作った位置 −0.5〜+0.5。r < 0 = 前が来た)。
  内外の偏り(phase38 の track_bias_check)の c を馬番の順位から4角の順位に替えただけ。普段の差・当日の偏り b・持ち越しの傾き γ も同じ式。
- 主: H049(中央)・H050(地方)= 続くか(後のレースの実際の位置で γ)、H051(中央)・H052(地方)= 予想で使えるか(隊列の予想の位置で γ)。
- 参考: H053 = 内外の偏りの γ を、隊列の予想の「前」の馬と「中・後」の馬に分けて比べる(記述)。
- 期間: 中央 2021〜2024(開発の再使用、市場は phase37 の固定値)、地方 2024-01〜2026-06(ダート、市場は 2023-10〜2025-06)。
- 使い方: python scripts/phase87_front_bias.py --counts(件数だけ) / --run(1 回だけ、reports/phase87_logs/explore.json)
"""
from __future__ import annotations

import json
import sys
import time
from collections import defaultdict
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
import track_bias_check as tb  # noqa: E402
from keiba_ai import nar_formation as nf  # noqa: E402
from keiba_ai import pace  # noqa: E402

OUT = ROOT / "reports" / "phase87_logs" / "explore.json"
JRA_PERIOD, JRA_FROM, JRA_UNTIL = ("2021-01-01", "2024-12-31"), "2020-01-01", "2025-01-01"
NAR_PERIOD, NAR_UNTIL = p86.PERIOD, p86.UNTIL
MAIN = ("H049", "H050", "H051", "H052")  # 多重性 4
N_BOOT, N_YEAR = 10_000, 200


# ---- 位置(テストあり) -----------------------------------------------------------------------
def centered_rank(values: list[float | None]) -> np.ndarray | None:
    """順位を −0.5〜+0.5 に(小さい = 前、同値は平均順位)。欠けが 1 つでもあれば None。"""
    if not values or any(v is None for v in values):
        return None
    return np.array(pace._rank_norm(values)) - 0.5


def pred_c(pred: list[float | None]) -> np.ndarray:
    """隊列の予想の位置。予想の無い馬は 0(真ん中、γ に寄与しない)。予想のある馬の中で順位化。"""
    idx = [i for i, v in enumerate(pred) if v is not None]
    out = np.zeros(len(pred))
    if len(idx) >= 2:
        rk = pace._rank_norm([pred[i] for i in idx])
        for k, i in enumerate(idx):
            out[i] = rk[k] - 0.5
    return out


def b_from_prior(prior_resid: list[float]) -> float | None:
    return sum(prior_resid) / (len(prior_resid) + tb.K) if prior_resid else None


# ---- 作る ---------------------------------------------------------------------------------
def formation_pred(days: dict, start: str, end: str) -> dict[tuple[str, str], float | None]:
    """(race_id, horse_id) → 予想の3角の位置(adj_pos3、過去走が無ければ None)。前日までの走だけ。"""
    eng = nf.Engine(days)
    out = {}
    for d in sorted(days):
        if start <= d <= end:
            for race, ents, _pos in days[d]:
                st = [x for x in ents if x.get("win_odds") and x["horse_id"] and x["horse_number"]]
                if len(st) < 2:
                    continue
                exp = eng.expect(race, st, d, use_jra=True)
                for x, a, h in zip(st, exp.adj_pos3, exp.has_history):
                    out[(race["race_id"], x["horse_id"])] = a if h else None
        eng.update_day(d)
    return out


def build_fb(races, period, dirs: dict, pred: dict, base_by_year: bool = False) -> list[dict]:
    """レースごとの e・c_act・c_pred・前後の偏り r・普段の差(その日を除く)・当日の偏り b_fb。
    base_by_year = True は普段の差を同じ年の中だけで作る感度の版(レビュー 1)。"""
    rs = []
    for r in races:
        if not (period[0] <= r.date <= period[1]) or dirs.get(r.race_id) == "直":
            continue
        ca = centered_rank([x.corner for x in r.runners])
        e = np.array([float(x.top3) - x.exp3 for x in r.runners])
        top3_ok = sum(1 for x in r.runners if x.finish is not None and x.finish <= 3) == 3
        rs.append({"race_id": r.race_id, "date": r.date, "track": r.track, "surface": r.surface, "distance": r.distance,
                   "R": tb.rnum(r.race_id), "e": e, "c_act": ca, "c_pred": pred_c([pred.get((r.race_id, x.horse_id)) for x in r.runners]),
                   "horse_ids": [x.horse_id for x in r.runners],
                   "r": tb.race_slope(e, ca) if (top3_ok and ca is not None) else None})
    tot, day = defaultdict(lambda: [0.0, 0]), defaultdict(lambda: [0.0, 0])
    for x in rs:
        if x["r"] is None:
            continue
        k = (x["track"], x["surface"], x["distance"]) + ((x["date"][:4],) if base_by_year else ())
        tot[k][0] += x["r"]
        tot[k][1] += 1
        day[(k, x["date"])][0] += x["r"]
        day[(k, x["date"])][1] += 1
    for x in rs:
        k = (x["track"], x["surface"], x["distance"]) + ((x["date"][:4],) if base_by_year else ())
        s, n = tot[k]
        ds, dn = day[(k, x["date"])]
        x["base"] = (s - ds) / (n - dn) if n - dn > 0 else 0.0
        x["resid"] = (x["r"] - x["base"]) if x["r"] is not None else None
    by_day = defaultdict(list)
    for x in rs:
        by_day[(x["date"], x["track"], x["surface"])].append(x)
    for v in by_day.values():
        for x in v:
            x["b_fb"] = b_from_prior([y["resid"] for y in v if y["R"] < x["R"] and y["resid"] is not None])
    return rs


def variant(rs: list[dict], c_key: str) -> list[dict]:
    """tb.carry に渡す形(c を差し替え)。c_act が無いレース(位置の欠け)は外す。"""
    out = []
    for x in rs:
        c = x[c_key]
        if c is None or x["b_fb"] is None:
            continue
        out.append({"date": x["date"], "track": x["track"], "surface": x["surface"], "R": x["R"],
                    "c": c, "e": x["e"], "base": x["base"], "b_fb": x["b_fb"]})
    return out


def lane_split(lane_rs: list[dict], pred: dict, want_front: bool) -> list[dict]:
    """H053: 内外の偏り(phase38 の build)の c を、予想の前(または中・後)の馬だけ残して他を 0 に。"""
    out = []
    for x in lane_rs:
        if x.get("b_day") is None:
            continue
        ids = x["horse_ids"]
        pv = [pred.get((x["race_id"], h)) for h in ids]
        known = [i for i, v in enumerate(pv) if v is not None]
        if len(known) < 2:
            continue
        order = sorted(known, key=lambda i: (pv[i], i))
        grp = {i: p86.pos_group(k + 1, len(order)) for k, i in enumerate(order)}
        mask = np.array([1.0 if (i in grp and (grp[i] == "前") == want_front) else 0.0 for i in range(len(ids))])
        out.append({**x, "c": x["c"] * mask})
    return out


def by_year(rs: list[dict], key: str) -> dict:
    out = {}
    for y in sorted({x["date"][:4] for x in rs}):
        sub = [x for x in rs if x["date"][:4] == y]
        out[y] = tb.carry(sub, key, np.random.default_rng(0), N_YEAR).get("gamma")
    return out


def region(races, period, dirs, conds, pred) -> dict:
    rs = build_fb(races, period, dirs, pred)
    ry = build_fb(races, period, dirs, pred, base_by_year=True)
    lane = tb.build(races, period, dirs, conds)["races"]
    hid = {r.race_id: [x.horse_id for x in r.runners] for r in races}
    for x in lane:
        x["horse_ids"] = hid[x["race_id"]]
    return {"fb": rs, "act": variant(rs, "c_act"), "pred": variant(rs, "c_pred"),
            "act_base_year": variant(ry, "c_act"), "pred_base_year": variant(ry, "c_pred"),
            "lane_front": lane_split(lane, pred, True), "lane_back": lane_split(lane, pred, False)}


def missing_corner(races, period, dirs) -> dict:
    """4角の位置が欠けて r を作れないレースの割合(場・年ごと、レビュー 5)。"""
    acc = defaultdict(lambda: [0, 0])
    for r in races:
        if not (period[0] <= r.date <= period[1]) or dirs.get(r.race_id) == "直":
            continue
        miss = any(x.corner is None for x in r.runners)
        for k in (f"track_{r.track}", f"year_{r.date[:4]}", "all"):
            acc[k][0] += miss
            acc[k][1] += 1
    return {k: {"missing": m, "races": n, "rate": round(m / n, 4)} for k, (m, n) in sorted(acc.items())}


def load_jra():
    conn, races, mk = ml.prepare(JRA_PERIOD[1], fixed_market=tb._market(tb.P37_MARKET, "market"))
    dirs, conds = tb.load_meta(conn)
    days = nf.load_days(conn, JRA_FROM, JRA_UNTIL, jra=True)
    pred = formation_pred(days, *JRA_PERIOD)
    reg = region(races, JRA_PERIOD, dirs, conds, pred)
    reg["missing_corner"] = missing_corner(races, JRA_PERIOD, dirs)
    return reg, max(days) if days else None


def load_nar():
    conn, races, dirs, conds = nbc.load(NAR_PERIOD[1])
    ha.market(races, fit_period=le.NAR_FIT)
    days = nf.load_nar(conn, until=NAR_UNTIL)
    ids = {x["horse_id"] for v in days.values() for _r, ents, _p in v for x in ents if x["horse_id"]}
    pred = formation_pred_nar(days, ids)
    reg = region(races, NAR_PERIOD, dirs, conds, pred)
    reg["missing_corner"] = missing_corner(races, NAR_PERIOD, dirs)
    return reg, max(days) if days else None


def formation_pred_nar(days: dict, ids: set) -> dict:
    """地方は phase85 と同じ作り(地方の走が無い転入馬だけ中央の走)。"""
    eng = nf.Engine(days, nf.load_jra(ids))
    out = {}
    for d in sorted(days):
        if NAR_PERIOD[0] <= d <= NAR_PERIOD[1]:
            for race, ents, _pos in days[d]:
                st = [x for x in ents if x.get("win_odds") and x["horse_id"] and x["horse_number"]]
                if len(st) < 2:
                    continue
                exp = eng.expect(race, st, d)
                for x, a, h in zip(st, exp.adj_pos3, exp.has_history):
                    out[(race["race_id"], x["horse_id"])] = a if h else None
        eng.update_day(d)
    return out


def counts(reg: dict) -> dict:
    out = {}
    for k in ("act", "pred", "lane_front", "lane_back"):
        key = "b_day" if k.startswith("lane") else "b_fb"
        v = [x for x in reg[k] if x.get(key) is not None]
        out[k] = {"races": len(v), "days": len({x["date"] for x in v})}
    out["fb_races_with_r"] = sum(1 for x in reg["fb"] if x["r"] is not None)
    out["missing_corner"] = reg.get("missing_corner")
    return out


def summarize(reg: dict) -> dict:
    rng = lambda: np.random.default_rng(0)  # noqa: E731
    res = {}
    for k, key in (("act", "b_fb"), ("pred", "b_fb"), ("lane_front", "b_day"), ("lane_back", "b_day")):
        res[k] = {**tb.carry(reg[k], key, rng(), N_BOOT), "by_year": by_year(reg[k], key)}
    for k in ("act", "pred"):  # レビュー 1: 別の日の b のプラセボ・普段の差を年ごとに作る感度
        res[k]["placebo_other_day"] = tb.placebo(reg[k], "b_fb", res[k]["gamma"])
        res[k]["base_by_year"] = tb.carry(reg[f"{k}_base_year"], "b_fb", rng(), 1_000)
    fr, bk = res["lane_front"], res["lane_back"]
    res["lane_front_minus_back(記述)"] = fr.get("gamma", 0) - bk.get("gamma", 0)
    bs = [x["b_fb"] for x in reg["fb"] if x["b_fb"] is not None]
    res["b_fb_quantiles"] = [float(q) for q in np.quantile(bs, [0.1, 0.25, 0.5, 0.75, 0.9])] if bs else None
    return res


def run(counts_only: bool = False) -> dict:
    if not counts_only and OUT.exists():
        raise SystemExit("explore.json がある(1 回だけ)")
    t0 = time.time()
    jra, jra_max = load_jra()
    nar, nar_max = load_nar()
    loaded = {"jra_formation_max_date": jra_max, "nar_formation_max_date": nar_max}
    if (jra_max or "") > JRA_PERIOD[1] or (nar_max or "") > NAR_PERIOD[1]:
        raise SystemExit(f"期間の外を読んだ: {loaded}")
    if counts_only:
        return {"loaded": loaded, "jra": counts(jra), "nar": counts(nar)}
    out = {"commit": ml.git_head(), "jra_period": JRA_PERIOD, "nar_period": NAR_PERIOD, "loaded": loaded,
           "counts": {"jra": counts(jra), "nar": counts(nar)},
           "results": {"jra": summarize(jra), "nar": summarize(nar)},
           "map": {"H049": "jra.act", "H050": "nar.act", "H051": "jra.pred", "H052": "nar.pred", "H053": "*.lane_front / lane_back"},
           "note": "探索(α なし)。γ > 0 = 前のレースの偏りの向きに後のレースも偏る。単位は傾き(b·c に対する超過 3着内)"}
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
