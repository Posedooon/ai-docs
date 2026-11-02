"""phase100 P100-S1 の S1-1(位置の品質 κ)と S1-3(位置の精度と γ の SE)(reports/phase100_nar_bias_forward_design.md 3.1)。
読み取りのみ・ネットワークなし。前向きの記録は開かない。

- データ・e・r・b・普段の差は phase87 の build_fb と同じ(地方 2024-01〜2026-06、ダート)。位置予測は phase85 の B_fallback。
- 主は 4角(予想 exp_pos4・実際は最後のコーナー)、副は 3角(予想 adj_pos3・実際は最後から 2 つ目)。
- S1-1 は位置だけ(e を読まない)。S1-3 は c_w = (1 − w)·c_予想 + w·c_実際 で γ と SE。
- 使い方: python scripts/phase100_s1.py --counts(件数だけ) / --run(1 回だけ、reports/phase100_logs/s1.json)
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
import phase87_front_bias as p87  # noqa: E402
import track_bias_check as tb  # noqa: E402
from keiba_ai import nar_formation as nf  # noqa: E402

OUT = ROOT / "reports" / "phase100_logs" / "s1.json"
PERIOD, UNTIL = p87.NAR_PERIOD, p87.NAR_UNTIL
WS = (0.0, 0.25, 0.5, 0.75, 1.0)
N_BOOT, SEED = 10_000, 0
Z_ALPHA, Z_POWER = 1.6449, {"50%": 0.0, "80%": 0.8416}
HEAD_BINS = ((5, 8, "5-8"), (9, 12, "9-12"), (13, 99, "13+"))
CORNERS = ("c4", "c3")  # 主 4角・副 3角


# ---- 位置(テストあり) -----------------------------------------------------------------------
def kappa_parts(c_pred: np.ndarray, c_act: np.ndarray) -> tuple[float, float]:
    """κ = Σc_予想·c_実際 / Σc_予想² の分子と分母。"""
    return float((c_pred * c_act).sum()), float((c_pred * c_pred).sum())


def rerank_known(pred: list[float | None], act: list[float | None]) -> tuple[np.ndarray, np.ndarray] | None:
    """版 (b): 予想のある馬だけ残し、予想・実際の両方を順位化し直す。2 頭未満か実際の欠けは None。"""
    idx = [i for i, v in enumerate(pred) if v is not None]
    if len(idx) < 2 or any(act[i] is None for i in idx):
        return None
    return p87.centered_rank([pred[i] for i in idx]), p87.centered_rank([act[i] for i in idx])


def bands(values: list[float]) -> list[str]:
    """値の小さい順(同値は並びの順)に前・中・後(phase86 の pos_group)。"""
    order = sorted(range(len(values)), key=lambda i: (values[i], i))
    out = [""] * len(values)
    for k, i in enumerate(order):
        out[i] = p86.pos_group(k + 1, len(values))
    return out


def head_bin(n: int) -> str | None:
    return next((name for lo, hi, name in HEAD_BINS if lo <= n <= hi), None)


def boot_ratio(parts: list[tuple[str, float, float]], n_boot: int = N_BOOT, seed: int = SEED) -> dict:
    """(日付, 分子, 分母) → 比と開催日ブロックの 95% 区間。"""
    days = sorted({d for d, _, _ in parts})
    pos = {d: i for i, d in enumerate(days)}
    arr = np.zeros((len(days), 2))
    for d, a, b in parts:
        arr[pos[d]] += (a, b)
    pick = np.random.default_rng(seed).integers(0, len(days), size=(n_boot, len(days)))
    est = arr[pick, 0].sum(axis=1) / arr[pick, 1].sum(axis=1)
    return {"value": float(arr[:, 0].sum() / arr[:, 1].sum()), "ci95": [float(np.quantile(est, 0.025)), float(np.quantile(est, 0.975))],
            "days": len(days)}


def days_needed(se: float, delta: float, k_days: int) -> dict:
    """仕様 8.2 の式 n = K·((z_α + z_β)·SE/δ)²(片側 0.05)。"""
    if not delta:
        return {k: None for k in Z_POWER}
    return {k: round(k_days * ((Z_ALPHA + z) * se / delta) ** 2) for k, z in Z_POWER.items()}


def mix(c_pred: np.ndarray, c_act: np.ndarray, w: float) -> np.ndarray:
    return (1 - w) * c_pred + w * c_act


def b_r2(rs: list[dict]) -> None:
    """R−2 版の b(同じ日・場・芝ダで R − 2 以前の残り、(n + 2) で縮む)を b_r2 に書く。"""
    by_day = defaultdict(list)
    for x in rs:
        by_day[(x["date"], x["track"], x["surface"])].append(x)
    for v in by_day.values():
        for x in v:
            x["b_r2"] = p87.b_from_prior([y["resid"] for y in v if y["R"] <= x["R"] - 2 and y["resid"] is not None])


# ---- 作る ---------------------------------------------------------------------------------
def formation_pred2(days: dict, ids: set) -> dict[tuple[str, str], tuple[float | None, float | None]]:
    """(race_id, horse_id) → (予想の 3角 adj_pos3, 予想の 4角 exp_pos4)。phase87 の formation_pred_nar と同じ作り。"""
    eng = nf.Engine(days, nf.load_jra(ids))
    out = {}
    for d in sorted(days):
        if PERIOD[0] <= d <= PERIOD[1]:
            for race, ents, _pos in days[d]:
                st = [x for x in ents if x.get("win_odds") and x["horse_id"] and x["horse_number"]]
                if len(st) < 2:
                    continue
                exp = eng.expect(race, st, d)
                for x, a3, a4, h in zip(st, exp.adj_pos3, exp.exp_pos4, exp.has_history):
                    out[(race["race_id"], x["horse_id"])] = (a3, a4) if h else (None, None)
        eng.update_day(d)
    return out


def load() -> tuple[list[dict], dict]:
    conn, races, dirs, _conds = nbc.load(PERIOD[1])
    ha.market(races, fit_period=le.NAR_FIT)
    days = nf.load_nar(conn, until=UNTIL)
    loaded = {"nar_formation_max_date": max(days) if days else None}
    if (loaded["nar_formation_max_date"] or "") > PERIOD[1]:
        raise SystemExit(f"期間の外を読んだ: {loaded}")
    ids = {x["horse_id"] for v in days.values() for _r, ents, _p in v for x in ents if x["horse_id"]}
    pred = formation_pred2(days, ids)
    act3 = {(race["race_id"], x["horse_id"]): p[0] for v in days.values() for race, ents, pos in v for x, p in zip(ents, pos)}
    raw4 = {(r.race_id, x.horse_id): x.corner for r in races for x in r.runners}
    rs = p87.build_fb(races, PERIOD, dirs, {k: v[0] for k, v in pred.items()})
    b_r2(rs)
    for x in rs:
        hs = x["horse_ids"]
        x["pred"] = {"c3": [pred.get((x["race_id"], h), (None, None))[0] for h in hs],
                     "c4": [pred.get((x["race_id"], h), (None, None))[1] for h in hs]}
        x["act"] = {"c3": [act3.get((x["race_id"], h)) for h in hs], "c4": [raw4.get((x["race_id"], h)) for h in hs]}
        x["cp"] = {k: p87.pred_c(x["pred"][k]) for k in CORNERS}
        x["ca"] = {"c4": x["c_act"], "c3": p87.centered_rank(x["act"]["c3"])}
    return rs, loaded


# ---- S1-1 -----------------------------------------------------------------------------------
def s1_1(rs: list[dict]) -> dict:
    out = {}
    for cn in CORNERS:
        parts_a, parts_b, sp, agree, cal = [], [], [], defaultdict(lambda: [0, 0]), defaultdict(lambda: [0, 0])
        grp = defaultdict(lambda: {"a": [0.0, 0.0], "agree": [0, 0]})
        n_horse = n_nopred = 0
        for x in rs:
            ca = x["ca"][cn]
            if ca is None:
                continue
            cp = x["cp"][cn]
            na, da = kappa_parts(cp, ca)
            parts_a.append((x["date"], na, da))
            n_horse += len(cp)
            n_nopred += sum(1 for v in x["pred"][cn] if v is None)
            for g in (f"track_{x['track']}", f"head_{head_bin(len(cp))}"):
                grp[g]["a"][0] += na
                grp[g]["a"][1] += da
            rb = rerank_known(x["pred"][cn], x["act"][cn])
            if rb is None:
                continue
            pb, ab = rb
            parts_b.append((x["date"], *kappa_parts(pb, ab)))
            if len(pb) >= 5:
                sp.append(float(np.corrcoef(pb, ab)[0, 1]))
            known = [i for i, v in enumerate(x["pred"][cn]) if v is not None]
            bp, bk = bands([x["pred"][cn][i] for i in known]), bands([x["act"][cn][i] for i in known])
            act_all = bands(list(x["act"][cn]))
            for j, i in enumerate(known):
                ok = int(bp[j] == bk[j])
                agree[bp[j]][0] += ok
                agree[bp[j]][1] += 1
                cal[bp[j]][0] += int(act_all[i] == "前")
                cal[bp[j]][1] += 1
                for g in (f"track_{x['track']}", f"head_{head_bin(len(cp))}"):
                    grp[g]["agree"][0] += ok
                    grp[g]["agree"][1] += 1
        tot = [sum(v[0] for v in agree.values()), sum(v[1] for v in agree.values())]
        out[cn] = {"kappa_c0(主)": boot_ratio(parts_a), "kappa_rerank": boot_ratio(parts_b),
                   "spearman_mean": float(np.mean(sp)) if sp else None, "spearman_races": len(sp),
                   "band_agreement": tot[0] / tot[1] if tot[1] else None,
                   "band_agreement_by_pred_band": {k: v[0] / v[1] for k, v in sorted(agree.items()) if v[1]},
                   "actual_front_share_by_pred_band": {k: {"share": v[0] / v[1], "horses": v[1]} for k, v in sorted(cal.items()) if v[1]},
                   "no_prediction_share": n_nopred / n_horse if n_horse else None, "races": len(parts_a), "horses": n_horse,
                   "by_group": {g: {"kappa": v["a"][0] / v["a"][1] if v["a"][1] else None,
                                    "band_agreement": v["agree"][0] / v["agree"][1] if v["agree"][1] else None,
                                    "horses_agree": v["agree"][1]} for g, v in sorted(grp.items())}}
    return out


# ---- S1-3 -----------------------------------------------------------------------------------
def s1_3_rows(rs: list[dict], cn: str, bkey: str, w: float, need_act: bool = True) -> list[dict]:
    out = []
    for x in rs:
        ca = x["ca"][cn]
        if x.get(bkey) is None or (need_act and ca is None):
            continue
        c = mix(x["cp"][cn], ca, w) if ca is not None else x["cp"][cn]
        out.append({"date": x["date"], "c": c, "c_act": ca, "e": x["e"], "base": x["base"], bkey: x[bkey]})
    return out


def s1_3(rs: list[dict], n_boot: int = N_BOOT) -> dict:
    out = {}
    for cn in CORNERS:
        for bkey in ("b_fb", "b_r2"):
            res = {}
            for w in WS:
                rows = s1_3_rows(rs, cn, bkey, w)
                g = tb.carry(rows, bkey, np.random.default_rng(SEED), n_boot, alphas=(0.05,))
                c = np.concatenate([r["c"] for r in rows])
                a = np.concatenate([r["c_act"] for r in rows])
                se_w = (g["ci95"][1] - g["ci95"][0]) / 3.92
                half = abs(g["gamma"]) / 2
                near0 = min(abs(g["ci95"][0]), abs(g["ci95"][1])) if g["ci95"][0] * g["ci95"][1] > 0 else 0.0
                res[str(w)] = {"gamma": g["gamma"], "ci95": g["ci95"], "se_boot": g["se_boot"], "se_width": se_w,
                               "n_races": g["n_races"], "n_days": g["n_days"],
                               "corr_with_actual": float(np.corrcoef(c, a)[0, 1]), "kappa_w": float((c * a).sum() / (c * c).sum()),
                               "days_needed(δ = |γ|/2)": days_needed(g["se_boot"], half, g["n_days"]),
                               "days_needed(δ = 区間の 0 に近い側)": days_needed(g["se_boot"], near0, g["n_days"])}
            ref = tb.carry(s1_3_rows(rs, cn, bkey, 0.0, need_act=False), bkey, np.random.default_rng(SEED), n_boot, alphas=(0.05,))
            res["w0_all_races(参考)"] = {k: ref.get(k) for k in ("gamma", "ci95", "se_boot", "n_races", "n_days")}
            out[f"{cn}_{bkey}"] = res
    return out


def counts(rs: list[dict]) -> dict:
    out = {"fb_races": len(rs), "days": len({x["date"] for x in rs})}
    for cn in CORNERS:
        full = [x for x in rs if x["ca"][cn] is not None]
        out[cn] = {"races_actual_full": len(full),
                   **{f"with_{b}": sum(1 for x in full if x.get(b) is not None) for b in ("b_fb", "b_r2")}}
    return out


def run(counts_only: bool = False) -> dict:
    if not counts_only and OUT.exists():
        raise SystemExit("s1.json がある(1 回だけ)")
    t0 = time.time()
    rs, loaded = load()
    if counts_only:
        return {"loaded": loaded, "counts": counts(rs)}
    out = {"commit": ml.git_head(), "period": PERIOD, "loaded": loaded, "counts": counts(rs),
           "s1_1": s1_1(rs), "s1_3": s1_3(rs),
           "note": "探索(開発の再使用、α なし)。κ・相関は位置だけ。γ > 0 = 前のレースの偏りの向きに後のレースも偏る。w > 0 は発走後の位置を混ぜた架空の品質"}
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
