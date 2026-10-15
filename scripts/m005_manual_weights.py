"""H030: 手動の重みの比較(phase70、探索・Stage 1)。A = 本番の A1(汎用の重み)、B・C・D = 群を重視した表。

- 特徴量は optimize.build_training_rows(A1 の校正と同じ逐次の経路)、点数は HorseRaceAdvisor(feature_weights=表).score。
- 主の量: LL(市場 + A) − LL(市場 + X)(3着内の二値の対数損失、×1000/頭、正 = X が良い)。市場の項と学び方は M003 と同じ。
- 読み込みは db_window.load_window("1900-01-01", "2024-12-31")。2025 年以降は読まない。凍結の物は変えない。

使い方:
  python scripts/m005_manual_weights.py --check   A の一致と重視の強さの確認(成績を見ない、check.json)
  python scripts/m005_manual_weights.py --run     本番(1回だけ、run.json)
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
import time
from pathlib import Path

import numpy as np
from scipy.optimize import minimize_scalar

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import db_window as dw  # noqa: E402
import m003_group_compare as mg  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402
from keiba_ai.betting import scores_to_win_probabilities  # noqa: E402
from keiba_ai.model import HorseRaceAdvisor  # noqa: E402
from keiba_ai.optimize import build_training_rows  # noqa: E402
from keiba_ai.probabilities import (apply_temperature, compute_finish_probabilities, fit_place_lambdas,  # noqa: E402
                                    fit_temperature, validate_finish_probabilities)

OUT_DIR = ROOT / "reports" / "m005_logs"
WEIGHTS = OUT_DIR / "weights.json"
LOAD = ("1900-01-01", "2024-12-31")
YEARS = ("2021", "2022", "2023", "2024")
VERS = ("A", "B", "C", "D")
EMPH_MIN_RATIO = 1.2
UNDER_RATIO = 1.5
EV_MIN = 1.10
TOP_PAYOUT_SHARE = 0.01
POP_BANDS = ((1, 3), (4, 6), (7, 9), (10, 99))
A1_FROZEN_BETA_KEY = "a1:general"


def weights_sha() -> str:
    return hashlib.sha256(WEIGHTS.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def load_weights() -> dict:
    return json.loads(WEIGHTS.read_text(encoding="utf-8"))


# ---- データ ------------------------------------------------------------------------------
def load() -> tuple[list[dict], dict]:
    """評価の行(2021〜2024、芝・ダート、5 頭以上、全馬に確定単勝オッズ)。features は A1 の特徴の辞書。"""
    conn = dw.load_window(*LOAD)
    info = dw.describe(conn, *LOAD)
    meta = {rid: (s, d) for rid, s, d in conn.execute("SELECT race_id, surface, distance_m FROM races")}
    rows = build_training_rows(conn)
    conn.close()
    by_race: dict[str, list] = {}
    for r in rows:
        if r.date and r.date[:4] in YEARS:
            by_race.setdefault(r.race_id, []).append(r)
    races, excl = [], {"surface": 0, "small": 0, "odds": 0, "winner": 0}
    for rid, rs in by_race.items():
        surface, dist = meta.get(rid, (None, None))
        if surface not in ("芝", "ダート"):
            excl["surface"] += 1
            continue
        if len(rs) < 5:
            excl["small"] += 1
            continue
        odds = np.array([r.win_odds or 0.0 for r in rs], dtype=float)
        if not (odds > 0).all():
            excl["odds"] += 1
            continue
        if not any(r.finish_position == 1 for r in rs):
            excl["winner"] += 1
            continue
        keys = [r.horse_key for r in rs]
        inv = 1.0 / odds
        row = m2.RaceRow(race_id=rid, date=rs[0].date, keys=keys, X=np.zeros((len(rs), 1)),
                         finish={k: r.finish_position for k, r in zip(keys, rs)},
                         horse_numbers={k: i + 1 for i, k in enumerate(keys)}, win_odds=dict(zip(keys, odds.tolist())),
                         conditions=None, race_name=None, no_history_share=0.0, a1_scores=[0.0] * len(rs))
        pop = np.argsort(np.argsort(odds, kind="stable"), kind="stable") + 1
        races.append({"row": row, "year": rs[0].date[:4], "date": rs[0].date, "odds": odds, "pop": pop,
                      "logq": np.log(inv / inv.sum()), "n": len(rs), "dirt": int(surface == "ダート"),
                      "features": [r.features for r in rs],
                      "y": np.array([1.0 if r.finish_position <= 3 else 0.0 for r in rs]),
                      "y_win": np.array([1.0 if r.finish_position == 1 else 0.0 for r in rs])})
    races.sort(key=lambda r: (r["date"], r["row"].race_id))
    return races, {"window": info, "excluded_races": excl, "training_rows_all": len(rows)}


def add_scores(races: list[dict], weights: dict) -> None:
    advisors = {v: HorseRaceAdvisor(feature_weights=weights[v]) for v in VERS}
    for r in races:
        r["score"] = {v: np.array([advisors[v].score(f) for f in r["features"]]) for v in VERS}


# ---- 確認(成績を見ない) -------------------------------------------------------------------
def group_share(r: dict, w: dict, feats) -> float | None:
    tot = np.array([sum(x * f.get(k, 0.0) for k, x in w.items() if k in f) for f in r["features"]])
    grp = np.array([sum(w.get(k, 0.0) * f.get(k, 0.0) for k in feats if k in f) for f in r["features"]])
    vt = tot.var()
    return None if vt <= 1e-15 else float(grp.var() / vt)


def run_check() -> dict:
    weights = load_weights()
    races, info = load()
    add_scores(races, weights)
    base = HorseRaceAdvisor()
    mism = sum(int(not np.array_equal(r["score"]["A"], np.array([base.score(f) for f in r["features"]]))) for r in races)
    shares = {}
    for v in ("B", "C", "D"):
        feats = weights["emphasis"][v]
        sa = [s for s in (group_share(r, weights["A"], feats) for r in races) if s is not None]
        sx = [s for s in (group_share(r, weights[v], feats) for r in races) if s is not None]
        shares[v] = {"A_share_mean": float(np.mean(sa)), "X_share_mean": float(np.mean(sx)),
                     "ratio": float(np.mean(sx) / np.mean(sa)) if np.mean(sa) > 0 else None}
    ok = mism == 0 and all(s["ratio"] is None or s["ratio"] >= EMPH_MIN_RATIO for s in shares.values())
    out = {"at": mg.now_iso(), "commit": mg.git_head(), "weights_sha256_lf": weights_sha(), "load": info,
           "races_by_year": {y: sum(1 for r in races if r["year"] == y) for y in YEARS},
           "a_score_mismatch_races": mism, "emphasis_share": shares, "passed": ok,
           "freeze_mismatch": mg.freeze_mismatches()}
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "check.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


# ---- 学びと予測 ------------------------------------------------------------------------------
def design(race: dict, spec, knots) -> np.ndarray:
    """spec = (True, 版 or None)。市場の列(M003)+ 版の点数 1 列(標準化は fit の中で行う)。"""
    cols = mg.market_cols(race["logq"], race["n"], race["dirt"], knots)
    if spec[1] is None:
        return cols
    return np.hstack([cols, race["score"][spec[1]][:, None]])


def fit_mkt(train, evals, ver) -> dict:
    """mg.fit_version と同じ手順。3着内の確率の整合をレースごとに確かめる。"""
    spec = (True, ver)
    years = sorted({r["year"] for r in train})
    hold = [r for r in train if r["year"] == years[-1]]
    inner = [r for r in train if r["year"] != years[-1]]
    k_in = mg.knots_of(inner)
    m_in = mg.fit(inner, spec, k_in, design)
    raw_h = [(r, mg.raw_win(m_in, r, spec, k_in, design)) for r in hold]
    tau = fit_temperature([(p, mg._winner(r)) for r, p in raw_h])
    lam2, lam3 = fit_place_lambdas([(apply_temperature(p, tau), mg._top3(r)) for r, p in raw_h])
    k_all = mg.knots_of(train)
    model = mg.fit(train, spec, k_all, design)
    p3, pw = [], []
    for r in evals:
        fp = compute_finish_probabilities(apply_temperature(mg.raw_win(model, r, spec, k_all, design), tau), lam2, lam3)
        validate_finish_probabilities(fp)
        p3.append(np.array([fp.top3[k] for k in r["row"].keys]))
        pw.append(np.array([fp.win[k] for k in r["row"].keys]))
    return {"p3": p3, "pw": pw, "calib": {"tau": tau, "lam2": lam2, "lam3": lam3}}


def fit_beta(train, ver) -> float:
    def nll(b):
        tot = 0.0
        for r in train:
            s = b * r["score"][ver]
            s = s - s.max()
            tot -= s[np.argmax(r["y_win"])] - math.log(np.exp(s).sum())
        return tot
    return float(minimize_scalar(nll, bounds=(0.0, 100.0), method="bounded").x)


def single(evals, ver, beta) -> dict:
    p3, pw = [], []
    for r in evals:
        keys = r["row"].keys
        win = scores_to_win_probabilities(dict(zip(keys, r["score"][ver].tolist())), beta=beta)
        fp = compute_finish_probabilities(win, 1.0, 1.0)
        validate_finish_probabilities(fp)
        p3.append(np.array([fp.top3[k] for k in keys]))
        pw.append(np.array([fp.win[k] for k in keys]))
    return {"p3": p3, "pw": pw}


# ---- 指標 -------------------------------------------------------------------------------
def pop_band(pop: np.ndarray) -> np.ndarray:
    out = np.zeros(len(pop), dtype=int)
    for i, (lo, hi) in enumerate(POP_BANDS):
        out[(pop >= lo) & (pop <= hi)] = i
    return out


def primary(races_ev, preds, M) -> dict:
    y = np.concatenate([r["y"] for r in races_ev])
    dates = [r["date"] for r in races_ev for _ in range(r["n"])]
    bh, nbh = mg.day_blocks(dates)
    years = np.array([d[:4] for d in dates])
    band = pop_band(np.concatenate([r["pop"] for r in races_ev]))
    ll = {v: mg.binary_ll(np.concatenate(preds[f"mkt_{v}"]["p3"]), y) for v in VERS}
    ll["mkt"] = mg.binary_ll(np.concatenate(preds["mkt"]["p3"]), y)
    out = {"ll_x1000": {k: float(v.mean() * 1000) for k, v in ll.items()},
           "mkt_A_vs_mkt": mg.boot_ratio(ll["mkt"] - ll["A"], np.ones(len(y)), bh, nbh, bonf_m=1)}
    for v in ("B", "C", "D"):
        d = ll["A"] - ll[v]
        b = mg.boot_ratio(d, np.ones(len(y)), bh, nbh, bonf_m=3)
        b.update(mg.axes(b["ci_bonf"], M))
        b["by_year_x1000"] = {yy: float(d[years == yy].mean() * 1000) for yy in YEARS}
        b["by_pop_band_x1000"] = {f"{lo}-{hi}": float(d[band == i].mean() * 1000) for i, (lo, hi) in enumerate(POP_BANDS)}
        contrib = {i: float(d[band == i].sum()) for i in range(len(POP_BANDS))}
        top = max(contrib, key=contrib.get)
        keep = band != top
        bh2, nbh2 = mg.day_blocks([dd for dd, k in zip(dates, keep) if k])
        b["drop_top_band"] = {"band": "{}-{}".format(*POP_BANDS[top]),
                              **mg.boot_ratio(d[keep], np.ones(int(keep.sum())), bh2, nbh2, bonf_m=3)}
        all_years_pos = all(b["by_year_x1000"][yy] > 0 for yy in YEARS)
        b["p_promising_rule"] = bool(b["ci_bonf"][0] > 0 and b["est"] >= M and all_years_pos
                                     and b["drop_top_band"]["ci_bonf"][0] > 0)
        out[v] = b
    return out


def undervalued(races_ev, preds) -> dict:
    y = np.concatenate([r["y"] for r in races_ev])
    bh, nbh = mg.day_blocks([r["date"] for r in races_ev for _ in range(r["n"])])
    q = np.concatenate(preds["mkt"]["p3"])
    flag = {v: np.concatenate(preds[f"mkt_{v}"]["p3"]) / q >= UNDER_RATIO for v in VERS}
    out = {"A": {"flagged": int(flag["A"].sum())}}
    for v in ("B", "C", "D"):
        new = flag[v] & ~flag["A"]
        o = {"flagged": int(flag[v].sum()), "overlap_with_A": int((flag[v] & flag["A"]).sum()), "new_only": int(new.sum())}
        if new.any():
            o["new_excess_top3"] = mg.boot_ratio((y - q) * new, new.astype(float), bh, nbh, bonf_m=3)
            o["new_actual_rate"] = float(y[new].mean())
            o["new_market_rate"] = float(q[new].mean())
        out[v] = o
    return out


def accuracy(races_ev, preds) -> dict:
    y = np.concatenate([r["y"] for r in races_ev])
    out = {}
    for k, p in preds.items():
        wl = np.mean([-math.log(max(float(pw[np.argmax(r["y_win"])]), 1e-12)) for pw, r in zip(p["pw"], races_ev)])
        out[k] = {"win_ll": float(wl), "top3_ll_x1000": float(mg.binary_ll(np.concatenate(p["p3"]), y).mean() * 1000)}
    return out


def roi(races_ev, preds) -> dict:
    """参考: (市場 + 版)の勝率 × 確定オッズ ≥ 1.10 の単勝 100 円。確定オッズで選んだ試算で、収益性の根拠にしない。"""
    out = {}
    dates = [r["date"] for r in races_ev]
    for k in ["mkt"] + [f"mkt_{v}" for v in VERS]:
        stake, ret, ds, hit_odds = [], [], [], []
        for pw, r in zip(preds[k]["pw"], races_ev):
            buy = pw * r["odds"] >= EV_MIN
            for i in np.flatnonzero(buy):
                stake.append(100.0)
                ret.append(100.0 * r["odds"][i] if r["y_win"][i] == 1 else 0.0)
                ds.append(r["date"])
        stake, ret = np.array(stake), np.array(ret)
        if not len(stake):
            out[k] = {"bets": 0}
            continue
        bl, nb = mg.day_blocks(ds)
        o = {"bets": int(len(stake)), "hits": int((ret > 0).sum()), "roi": float(ret.sum() / stake.sum()),
             "ci95": mg.boot_ratio(ret, stake, bl, nb, bonf_m=1)["ci95"],
             "by_year": {yy: float(ret[[d[:4] == yy for d in ds]].sum() / max(stake[[d[:4] == yy for d in ds]].sum(), 1))
                         for yy in YEARS}}
        hits = np.sort(ret[ret > 0])
        if len(hits):
            cut = hits[-max(1, int(math.ceil(len(hits) * TOP_PAYOUT_SHARE)))]
            keep = ret < cut
            o["roi_without_top1pct"] = float(ret[keep].sum() / stake[keep].sum())
        out[k] = o
    out["note"] = "確定オッズで買う・買わないを決めた参考。購入時点の回収率ではなく、収益性の根拠にしない"
    return out


# ---- 本番 ------------------------------------------------------------------------------------
def run() -> dict:
    started, result = OUT_DIR / "run_started.json", OUT_DIR / "run.json"
    chk = OUT_DIR / "check.json"
    if not chk.exists() or not json.loads(chk.read_text(encoding="utf-8"))["passed"]:
        raise RuntimeError("check.json が無いか不合格(先に --check)")
    if started.exists() or result.exists():
        raise RuntimeError("run_started.json か run.json が既にあります(1回だけ)")
    c = json.loads(chk.read_text(encoding="utf-8"))
    if c["weights_sha256_lf"] != weights_sha():
        raise RuntimeError("weights.json が check の時点と違う")
    bad = mg.freeze_mismatches()
    if bad:
        raise RuntimeError(f"凍結のハッシュが違う: {bad}")
    M = float(json.loads((mg.OUT_DIR / "counts.json").read_text(encoding="utf-8"))["M"]["M"])
    (OUT_DIR / "run_started.json").write_text(json.dumps({"at": mg.now_iso(), "commit": mg.git_head()}), encoding="utf-8")
    t0 = time.monotonic()
    weights = load_weights()
    races, info = load()
    if info["window"]["race_id_sha256"] != c["load"]["window"]["race_id_sha256"]:
        raise RuntimeError("race_id の集合が check の時点と違う")
    add_scores(races, weights)
    frozen_beta = json.loads((ROOT / "config" / "calibration.json").read_text(encoding="utf-8"))[A1_FROZEN_BETA_KEY]["beta"]
    names = ["mkt"] + [f"mkt_{v}" for v in VERS] + [f"single_{v}" for v in VERS] + ["single_A_frozen_beta"]
    preds = {n: {"p3": [], "pw": []} for n in names}
    races_ev, meta = [], {}
    for ev_year in YEARS:
        train = [r for r in races if r["year"] != ev_year]
        ev = [r for r in races if r["year"] == ev_year]
        races_ev += ev
        meta[ev_year] = {"calib": {}, "beta": {}}
        fold = {"mkt": fit_mkt(train, ev, None)}
        for v in VERS:
            fold[f"mkt_{v}"] = fit_mkt(train, ev, v)
            meta[ev_year]["calib"][v] = fold[f"mkt_{v}"]["calib"]
            meta[ev_year]["beta"][v] = fit_beta(train, v)
            fold[f"single_{v}"] = single(ev, v, meta[ev_year]["beta"][v])
        fold["single_A_frozen_beta"] = single(ev, "A", frozen_beta)
        for n in names:
            preds[n]["p3"] += fold[n]["p3"]
            preds[n]["pw"] += fold[n]["pw"]
        print(f"評価 {ev_year} 済み({round(time.monotonic() - t0)} 秒)", flush=True)
    out = {"commit": mg.git_head(), "weights_sha256_lf": weights_sha(), "M": M, "M_x1000": M * 1000, "load": info,
           "n_races": len(races_ev), "n_horses": int(sum(r["n"] for r in races_ev)),
           "primary": primary(races_ev, preds, M), "undervalued": undervalued(races_ev, preds),
           "accuracy": accuracy(races_ev, preds), "roi_reference": roi(races_ev, preds),
           "fold_meta": meta, "frozen_beta": frozen_beta, "elapsed_sec": round(time.monotonic() - t0, 1),
           "freeze_mismatch_after": mg.freeze_mismatches(), "finished_at": mg.now_iso()}
    result.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        o = run_check()
        print(json.dumps({k: o[k] for k in ("races_by_year", "a_score_mismatch_races", "emphasis_share", "passed")},
                         ensure_ascii=False, indent=1))
    elif sys.argv[1:] == ["--run"]:
        o = run()
        print(f"run.json を書いた({o['elapsed_sec']} 秒)")
    else:
        print(__doc__)
