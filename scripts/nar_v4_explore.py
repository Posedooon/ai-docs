"""phase122 地方 v4 の開発(Stage 1、reports/phase122_nar_v4_design.md 2 章)。読み取りのみ・ネットワークなし。

使い方:
  python scripts/nar_v4_explore.py --counts   件数だけ(レース数・オッズの欠け・群ごとの欠けの印。着順は読まない)
  python scripts/nar_v4_explore.py --run      1 回だけ(reports/phase122_logs/explore.json があれば止まる)

- 慣らし 2023-10〜12、学習 2024-01〜2025-12、検証の前半 2026-01〜03(群の選択・L2)、後半 2026-04〜06(効果量の見積もり、1 回)。
  2026-07-01 以降は読まない(nar_bias_check.load の守りと同じ)。確定オッズ。
- 比べる相手 M0 = 市場の項だけ(train_nar_market と同じ節・当てはめ方)。群は固定の順序 G2→G3→G4→G5→G6→G7→G1 で前進選択。
  前半の対数損失の改善(開催日ブロックの 95% 区間)の下限 > 0 の群だけ残す。
- 出力: explore.json と config/nar_v4_model.json(採った群・係数・節・τ・λ。学習 + 検証で当てはめ直した版)。
"""
from __future__ import annotations

import hashlib
import json
import math
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
from scipy.stats import norm

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import nar_beyond_market as nbm  # noqa: E402
import nar_bias_check as nbc  # noqa: E402
import phase114_nar_transfer as p114  # noqa: E402
import phase116_payout_explore as p116  # noqa: E402
import train_nar as tn  # noqa: E402
import train_nar_market as tm  # noqa: E402
from keiba_ai import nar_model as nm  # noqa: E402
from keiba_ai import nar_v4 as v4  # noqa: E402
from keiba_ai.model_v2 import fit_conditional_logit  # noqa: E402
from keiba_ai.probabilities import fit_temperature  # noqa: E402

JST = timezone(timedelta(hours=9))
TRAIN = ("2024-01-01", "2025-12-31")
VALID_A = ("2026-01-01", "2026-03-31")  # 群の選択・L2
VALID_B = ("2026-04-01", "2026-06-30")  # 効果量の見積もり(選択に使わない)
UNTIL = "2026-06-30"
DEV_PERIOD = (TRAIN[0], UNTIL)
L2_GRID = tm.L2_GRID
LOG = ROOT / "reports" / "phase122_logs"
OUT, COUNTS = LOG / "explore.json", LOG / "counts.json"
MODEL_PATH = ROOT / "config" / "nar_v4_model.json"
FORWARD_RACES = 7_500  # 6 か月の見込み(月 1,260R)
Z_ONE_SIDED = norm.ppf(0.975)


# ---- 材料の読み込み(着順は群の値には使わない) ---------------------------------------------
def rflags_map(period=DEV_PERIOD, until: str = p116.NAR_UNTIL) -> tuple[dict, dict]:
    """(race_id, horse_id) → R1〜R7(phase116.load_nar と同じ手順。モデル・払戻は読まない)。"""
    import sqlite3

    from keiba_ai import nar_formation as nf

    conn, races_all, _d, _c = nbc.load(period[1])
    races = [r for r in races_all if period[0] <= r.date <= period[1]]
    days = nf.load_nar(conn, until=until)
    ids = {x["horse_id"] for v in days.values() for _r, es, _p in v for x in es if x["horse_id"]}
    jra_runs = {h: [x for x in rs if x.date < until] for h, rs in nf.load_jra(ids).items()}
    common = p116._flags_common(races, days, period, "fallback", jra_runs, True)
    nar_hist = p114.load_nar_hist(conn, until)
    jra, jra_hash = p114.load_jra(until)
    ex = sqlite3.connect(f"file:{(ROOT / 'keiba_extra.db').as_posix()}?mode=ro", uri=True)
    sires = {h: s for h, s in ex.execute("SELECT horse_id, sire_name FROM pedigree WHERE sire_name IS NOT NULL")}
    ex.close()
    period_hash = nbc.period_hash(conn, period)
    conn.close()
    nar_dates = {h: [x[0] for x in v] for h, v in nar_hist.items()}
    jra_dates = {h: [x[0] for x in v] for h, v in jra.items()}
    out = {}
    for r in races:
        for x in r.runners:
            c = common[(r.race_id, x.horse_id)]
            ti = p114.transfer_info(r.date, jra.get(x.horse_id, []), nar_dates.get(x.horse_id, []))
            lr = p114.last_run(r.date, jra_dates.get(x.horse_id, []), nar_hist.get(x.horse_id, []))
            gap = p114.days_between(lr[0], r.date) if lr else None
            out[(r.race_id, x.horse_id)] = p116.r_flags(c["front"], c["n_front"], c["pv111"], c["pv110"], gap, ti, sires.get(x.horse_id), True)
    info = {"races": len(races), "max_date": max((r.date for r in races), default=None), "nar_period_hash": period_hash,
            "jra_runs_hash": jra_hash}
    return out, info


def load_aux(rows) -> tuple[dict, dict]:
    rflags, info = rflags_map()
    bday = nbm.c1_bday(UNTIL)
    pedmap = v4.pedigree_map(rows, v4.load_pedigree())
    return {"rflags": rflags, "bday": bday, "pedmap": pedmap}, info


# ---- 設計行列 ---------------------------------------------------------------------------
def prepare(rows):
    out, dropped = [], 0
    for r in rows:
        q = v4.market_q(r)
        if q is None:
            dropped += 1
            continue
        out.append((r, q))
    return out, dropped


def as_rows(pairs, knots, groups, aux) -> list:
    import dataclasses

    return [dataclasses.replace(r, X=v4.design(r, q, tm.market_cols(np.log(q), knots), groups, aux)) for r, q in pairs]


def fit_l2(train_rows, valid_rows):
    best, scores = None, {}
    names = [f"c{i}" for i in range(train_rows[0].X.shape[1])]
    for l2 in L2_GRID:
        m = fit_conditional_logit(train_rows, l2, feature_names=names, stage_weights=tn.STAGE_WEIGHTS)
        ll = float(tn.race_ll(tn.probs_of(m, valid_rows), valid_rows).mean())
        scores[l2] = ll
        if best is None or ll < best[1]:
            best = (l2, ll, m)
    return best[0], best[2], scores


def ll_of(model, rows) -> np.ndarray:
    return tn.race_ll(tn.probs_of(model, rows), rows)


def diff_stats(ll_base: np.ndarray, ll_new: np.ndarray, dates: list[str]) -> dict:
    d = ll_base - ll_new  # 正 = 新しい方が良い
    lo, hi = tn.block_ci(d, dates)
    return {"mean": float(d.mean()), "ci95": [lo, hi], "n": int(len(d)), "days": len(set(dates))}


def power_forward(point: float, ci95: list[float], n_now: int, n_forward: int = FORWARD_RACES) -> dict:
    """後半の区間から SE を逆算し、Forward の件数での検出力(片側 0.025)。効果は点推定の半分と区間の 0 に近い側。"""
    se_now = (ci95[1] - ci95[0]) / (2 * Z_ONE_SIDED)
    se_fw = se_now * math.sqrt(n_now / n_forward) if n_now else float("nan")
    effects = {"half": point / 2, "ci_near_zero": max(min(ci95[0], ci95[1]), 0.0) if point > 0 else min(max(ci95[0], ci95[1]), 0.0)}
    out = {"se_now": se_now, "se_forward": se_fw, "mde_80": 2.80 * se_fw, "mde_50": Z_ONE_SIDED * se_fw, "power": {}}
    for k, e in effects.items():
        out["power"][k] = {"effect": e, "power": float(norm.cdf(e / se_fw - Z_ONE_SIDED)) if se_fw > 0 else None}
    return out


# ---- 守り -------------------------------------------------------------------------------
def git_head() -> tuple[str, bool]:
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain", "--", "scripts", "src", "config"], cwd=ROOT,
                           capture_output=True, text=True).stdout.strip()
    return head, bool(dirty)


def code_hash() -> str:
    h = hashlib.sha256()
    for p in (Path(__file__), ROOT / "src" / "keiba_ai" / "nar_v4.py", ROOT / "scripts" / "train_nar_market.py",
              ROOT / "scripts" / "phase116_payout_explore.py", ROOT / "src" / "keiba_ai" / "nar_model.py"):
        h.update(p.read_bytes())
    return h.hexdigest()


# ---- 件数だけ ---------------------------------------------------------------------------
def run_counts() -> dict:
    t0 = time.time()
    rows = nm.build_dataset(end=UNTIL, rows_from=TRAIN[0])
    aux, info = load_aux(rows)
    out = {"made_at": datetime.now(JST).isoformat(timespec="seconds"), "periods": {"train": TRAIN, "valid_a": VALID_A, "valid_b": VALID_B}}
    for name, p in (("train", TRAIN), ("valid_a", VALID_A), ("valid_b", VALID_B)):
        sub = tn.in_period(rows, p)
        pairs, dropped = prepare(sub)
        keys = [(r.race_id, k) for r, _q in pairs for k in r.keys]
        r_miss = {n: sum(1 for key in keys if (aux["rflags"].get(key) or {}).get(n) is None) for n in v4.R_NAMES}
        out[name] = {"races": len(sub), "dropped_no_odds": dropped, "runners": len(keys), "r_missing": r_miss,
                     "r_not_found": sum(1 for key in keys if key not in aux["rflags"]),
                     "ped_missing": sum(1 for key in keys if (aux["pedmap"].get(key) or [0, 0, 0, 1.0])[3] == 1.0),
                     "bday_missing": sum(1 for r, _q in pairs if aux["bday"].get(r.race_id) is None)}
    out["loaded"] = info
    out["max_date_rows"] = max(r.date for r in rows)
    out["seconds"] = round(time.time() - t0)
    LOG.mkdir(parents=True, exist_ok=True)
    COUNTS.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


# ---- 本番(1 回) --------------------------------------------------------------------------
def run_explore() -> dict:
    if OUT.exists():
        raise SystemExit(f"{OUT} があるので止める(1 回だけ)")
    head, dirty = git_head()
    if dirty:
        raise SystemExit("scripts・src・config に未コミットの変更がある")
    t0 = time.time()
    tn.check_central_freeze()
    rows = nm.build_dataset(end=UNTIL, rows_from=TRAIN[0])
    aux, info = load_aux(rows)
    tr_pairs, drop_tr = prepare(tn.in_period(rows, TRAIN))
    a_pairs, drop_a = prepare(tn.in_period(rows, VALID_A))
    b_pairs, drop_b = prepare(tn.in_period(rows, VALID_B))
    knots = tm.knots_of(tr_pairs)
    dates_a, dates_b = [r.date for r, _ in a_pairs], [r.date for r, _ in b_pairs]
    # M0
    chosen: tuple[str, ...] = ()
    l2_0, m0, sc0 = fit_l2(as_rows(tr_pairs, knots, (), aux), as_rows(a_pairs, knots, (), aux))
    ll_a_cur = ll_of(m0, as_rows(a_pairs, knots, (), aux))
    steps = [{"groups": [], "l2": l2_0, "l2_scores": sc0, "logloss_a": float(ll_a_cur.mean())}]
    cur_model, cur_l2 = m0, l2_0
    # 前進選択(前半だけ)
    for g in v4.GROUPS:
        trial = chosen + (g,)
        l2, m, sc = fit_l2(as_rows(tr_pairs, knots, trial, aux), as_rows(a_pairs, knots, trial, aux))
        ll_a = ll_of(m, as_rows(a_pairs, knots, trial, aux))
        st = diff_stats(ll_a_cur, ll_a, dates_a)
        keep = st["ci95"][0] > 0
        steps.append({"groups": list(trial), "l2": l2, "l2_scores": sc, "logloss_a": float(ll_a.mean()), "diff_vs_current": st, "kept": keep,
                      "width": v4.group_width(g, len(nm.FEATURES))})
        if keep:
            chosen, cur_model, cur_l2, ll_a_cur = trial, m, l2, ll_a
    # 後半で効果量(1 回)。M0 も同じ後半で
    rows_b0, rows_b = as_rows(b_pairs, knots, (), aux), as_rows(b_pairs, knots, chosen, aux)
    ll_b0, ll_b = ll_of(m0, rows_b0), ll_of(cur_model, rows_b)
    effect = diff_stats(ll_b0, ll_b, dates_b)
    power = power_forward(effect["mean"], effect["ci95"], effect["n"])
    go = bool(power["power"]["half"]["power"] is not None and power["power"]["half"]["power"] >= 0.5 and chosen)
    # 校正・◎(後半、記述)
    p_b = tn.probs_of(cur_model, rows_b)
    tau = fit_temperature([({i: float(x) for i, x in enumerate(pp)}, tn.winner_idx(r)) for pp, r in zip(p_b, rows_b)])
    p_b = tn.probs_of(cur_model, rows_b, tau)
    calib = nm.fit_top3_calibration(p_b, rows_b, nm.METHOD_LAMBDA)
    raw_b = [r for r, _ in b_pairs]
    win_act = np.concatenate([[1.0 if r.finish[k] == 1 else 0.0 for k in r.keys] for r in raw_b])
    t3_act = np.concatenate([[1.0 if r.finish[k] <= 3 else 0.0 for k in r.keys] for r in raw_b])
    t3 = [nm.top3_from_win(pp, calib) for pp in p_b]
    hon = float(np.mean([1.0 if r.finish[r.keys[nm.honmei_index(t, pp)]] <= 3 else 0.0 for r, t, pp in zip(raw_b, t3, p_b)]))
    fav = float(np.mean([1.0 if r.finish[min(r.keys, key=lambda k: (r.win_odds[k], r.horse_numbers[k]))] <= 3 else 0.0 for r in raw_b]))
    desc = {"tau": tau, "lam": {k: calib[k] for k in ("lam2", "lam3")}, "calibration_win": tn.calibration_groups(np.concatenate(p_b), win_act),
            "calibration_top3": tn.calibration_groups(np.concatenate(t3), t3_act), "honmei_top3": hon, "favorite_top3": fav,
            "logloss_b": {"M0": float(ll_b0.mean()), "v4": float(ll_b.mean())}}
    # 学習 + 検証で当てはめ直す(L2 は前半で選んだ値)。Forward の固定のモデル
    both = as_rows(tr_pairs + a_pairs + b_pairs, knots, chosen, aux)
    final = fit_conditional_logit(both, cur_l2, feature_names=[f"c{i}" for i in range(both[0].X.shape[1])], stage_weights=tn.STAGE_WEIGHTS)
    both0 = as_rows(tr_pairs + a_pairs + b_pairs, knots, (), aux)
    final0 = fit_conditional_logit(both0, l2_0, feature_names=[f"c{i}" for i in range(both0[0].X.shape[1])], stage_weights=tn.STAGE_WEIGHTS)
    out = {"made_at": datetime.now(JST).isoformat(timespec="seconds"), "commit": head, "code_sha256": code_hash(), "seconds": round(time.time() - t0),
           "periods": {"train": TRAIN, "valid_a": VALID_A, "valid_b": VALID_B, "until": UNTIL},
           "rows": {"train": len(tr_pairs), "valid_a": len(a_pairs), "valid_b": len(b_pairs)},
           "dropped_no_odds": {"train": drop_tr, "valid_a": drop_a, "valid_b": drop_b}, "max_date_rows": max(r.date for r in rows),
           "loaded": info, "knots": knots.tolist(), "steps": steps, "chosen": list(chosen), "n_fits": len(steps) * len(L2_GRID),
           "effect_b": effect, "power": power, "proceed_to_forward": go, "describe_b": desc, "data": tn.db_info(),
           "note": "開発の探索(汚染あり)。結論は優先度だけ。Forward に進む条件 = 半分の効果で検出力 ≥ 50%"}
    LOG.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    dump = lambda o: o.tolist() if hasattr(o, "tolist") else str(o)  # noqa: E731
    MODEL_PATH.write_text(json.dumps({"knots": knots.tolist(), "groups": list(chosen), "features": list(nm.FEATURES), "l2": cur_l2,
                                      "model": final.__dict__, "m0": {"l2": l2_0, "model": final0.__dict__}, "tau": tau, "calib": calib,
                                      "fit_period": [TRAIN[0], UNTIL], "made_at": out["made_at"], "explore_commit": head,
                                      "status": "provisional(phase122、登録の前)"}, ensure_ascii=False, default=dump), encoding="utf-8")
    tn.check_central_freeze()
    return out


def main(argv: list[str]) -> int:
    if argv == ["--counts"]:
        out = run_counts()
        print(json.dumps({k: out[k] for k in ("train", "valid_a", "valid_b", "max_date_rows", "seconds")}, ensure_ascii=False))
        return 0
    if argv == ["--run"]:
        out = run_explore()
        print(json.dumps({"chosen": out["chosen"], "effect_b": out["effect_b"], "power": out["power"]["power"], "mde": [out["power"]["mde_80"], out["power"]["mde_50"]],
                          "proceed": out["proceed_to_forward"], "seconds": out["seconds"]}, ensure_ascii=False))
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
