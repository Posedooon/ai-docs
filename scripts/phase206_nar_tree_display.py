"""phase206 地方の木(phase191 の B7)を、サイトの表示の目安「人気のわりに来そう」に使う前の調べ(記述だけ)。

使い方:
  python scripts/phase206_nar_tree_display.py run [--cache PATH]      調べ(下の 1〜3)。出力 reports/phase206_logs/run.json
  python scripts/phase206_nar_tree_display.py export [--cache PATH]   サイト用の木 config/nar_tree_display.json を書き出し、
      sklearn の予測とサイトの形(site_nar_value)の一致を評価の期間の全馬と 3) の発走前の入力で確かめる(reports/phase206_logs/export.json)
  python scripts/phase206_nar_tree_display.py counts   札の記録(data/nar_value)の件数だけ(設計 7 章。600 頭で 1 回見る)

1) 作り直し: phase191 と同じ読み込み(keiba_nar.db 2023-10-01〜2026-06-30 を db_window_nar の写しで)・同じ組み立てで、
   B7(差の列あり・葉 31・最小 400、木の数と温度は検証 2025-07〜12 で決める、乱数の種 0)だけを当てはめ直す。
   評価 2026-01〜06 の勝ちの対数損失と評価のレースの一覧が phase191 の run.json と同じかを確かめる(違えば止める)。
2) 校正(2026-01〜06、確定の単勝オッズ。多くの phase が見た期間なので記述): v = B7 の勝率 ÷ M0* の勝率 の帯ごとに、
   勝ちと3着内の実際 ÷ 見込み。札の候補(v ≥ TAG_V)の人気の帯・月ごと、レースあたりの頭数、馬場を欠けにしたときの一致。
3) 発走前の入力(2026-10-11〜11-02): nar_predictions の発走前の予想の行(features_json・race_json。サイトと同じ latest_rows)と、
   site_signals.nar_live_odds(発走 60 分前〜発走の最後の出馬表の単勝)だけを読む。着順・確定オッズ・払戻(races・entries・
   payouts)は読まない(Forward の期間の結果は見ない。db_window_nar の決め)。芝・ダートは 2) の期間の場と距離の多数で決める。
   札の出る割合と v の帯の割合を 2) と比べる。
- 取り置き(地方 2026-07〜09)の行は読まない(発走前の特徴量は予想の時点で作られた物を読むだけ。その中の履歴に過去走として入る)。
- 登録の物・台帳・サイトは変えない。書くのは reports/phase206_logs/ と、export のときの config/nar_tree_display.json だけ。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pickle
import sqlite3
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import nar_market_base as nmb  # noqa: E402
import phase191_nar_tree_residual as p191  # noqa: E402
from db_window import WindowError  # noqa: E402
from db_window_nar import NAR_DB, NAR_LIMIT  # noqa: E402
from keiba_ai import nar_model as nm  # noqa: E402

LOG_DIR = ROOT / "reports" / "phase206_logs"
LOG_OUT = LOG_DIR / "run.json"
P191_RUN = ROOT / "reports" / "phase191_logs" / "run.json"
B7_FEATS = "base+centered"
B7_PARAMS = {"max_leaf_nodes": 31, "min_samples_leaf": 400}
COLS = p191.FEATSETS[B7_FEATS]
TAG_V = 1.25  # 札の候補: B7 の勝率が M0* の 1.25 倍以上(phase191 の帯の境。新しく選ばない)
TAG_POP_MAX = 8  # 表示の案: 1〜8 番人気だけ(1 回目の run で人気の帯を見た後に足した条件。9 番人気以下は M0* の裾の少なめの見込みと区別できない)
EDGES = (0.0, 0.8, 0.9, 1.0, 1.1, 1.25, 1.5, float("inf"))
POP_BANDS = ((1, 3), (4, 8), (9, 99))
LIVE = ("2026-10-11", "2026-11-02")
EPS = 1e-12


# ---- 当てはめと点数 ---------------------------------------------------------------------------
def fit_b7(fit_r: list[dict], val_r: list[dict]):
    return p191.fit_b(p191.stack(fit_r, COLS), p191.stack(val_r, COLS), B7_PARAMS)


def score_races(Xs: list[np.ndarray], p0s: list[np.ndarray], trees: list, T: float) -> list[np.ndarray]:
    """レースごとの B7 の勝率(サイトで使う形: 列 COLS の X と M0* の勝率 p0 から)。"""
    X = np.vstack(Xs)
    f = np.zeros(len(X))
    for t in trees:
        f += p191.B_NU * t.predict(X)
    out, s = [], 0
    for p0 in p0s:
        z = T * (np.log(np.clip(p0, EPS, None)) + f[s:s + len(p0)])
        e = np.exp(z - z.max())
        out.append(e / e.sum())
        s += len(p0)
    return out


def market_cols(p0: np.ndarray, q: np.ndarray, pop: np.ndarray, dist, is_turf: float, cond, track: float) -> np.ndarray:
    """p191.assemble と同じ並び(MKT)。"""
    n = len(q)
    return np.column_stack([np.log(p0) - np.log1p(-p0), np.log(q), pop.astype(float), np.full(n, float(n)),
                            np.full(n, float(dist) if dist else np.nan), np.full(n, is_turf),
                            np.full(n, p191.COND_ORD.get(cond, np.nan)), np.full(n, track)])


def pop_ranks(q: np.ndarray, hn: np.ndarray) -> np.ndarray:
    order = sorted(range(len(q)), key=lambda i: (-q[i], hn[i]))  # nar_market_base.load_races と同じ
    pop = np.empty(len(q), dtype=int)
    pop[order] = np.arange(1, len(q) + 1)
    return pop


def band_index(v: np.ndarray) -> np.ndarray:
    return np.clip(np.searchsorted(EDGES, v, side="right") - 1, 0, len(EDGES) - 2)


def band_names() -> list[str]:
    return [f"{lo}–{hi}" for lo, hi in zip(EDGES[:-1], EDGES[1:])]


# ---- 校正(2026-01〜06) -------------------------------------------------------------------------
def flat_eval(ev: list[dict], pb: list[np.ndarray], cfg: dict) -> dict:
    lam2, lam3 = cfg["calib"]["lam2"], cfg["calib"]["lam3"]
    p0l = [r["p0"] for r in ev]
    _t2, t3_0 = nmb.top23(p0l, lam2, lam3)
    _t2, t3_b = nmb.top23(pb, lam2, lam3)
    sizes = np.array([r["n"] for r in ev])
    H = {"R": len(ev), "race_of": np.repeat(np.arange(len(ev)), sizes), "p0": np.concatenate(p0l), "pb": np.concatenate(pb),
         "t3_0": t3_0, "t3_b": t3_b, "yw": np.concatenate([nmb.win_act(r) for r in ev]),
         "y3": np.concatenate([nmb.top3_act(r) for r in ev]), "pop": np.concatenate([r["pop"] for r in ev]),
         "odds": np.concatenate([r["odds"] for r in ev]), "month": np.repeat(np.array([r["date"][:7] for r in ev]), sizes),
         "has_place": np.repeat(np.array([bool(r["place"]) for r in ev]), sizes),
         "place_pay": np.concatenate([np.array([(r["place"] or {}).get(int(h), 0.0) for h in r["hn"]]) for r in ev])}
    H["v"] = H["pb"] / H["p0"]
    return H


def summarize(mask: np.ndarray, H: dict, boot: nmb.DayBoot) -> dict:
    """mask の馬の、レースごとの合計の比(開催日のブロックの 95% 区間)。回収率は確定オッズ・各馬 100 円で参考。"""
    if not mask.any():
        return {"horses": 0}
    R = H["R"]

    def S(x):
        return np.bincount(H["race_of"][mask], weights=np.asarray(x, dtype=float)[mask], minlength=R)
    one = np.ones(len(mask))
    cnt, aw, e0, eb = S(one), S(H["yw"]), S(H["p0"]), S(H["pb"])
    a3, e30, e3b = S(H["y3"]), S(H["t3_0"]), S(H["t3_b"])
    wret = S(100.0 * H["odds"] * H["yw"])
    hp = H["has_place"].astype(float)
    pst, pret = S(100.0 * hp), S(H["place_pay"] * hp)
    r3 = lambda a, b: round(float(a.sum() / b.sum()), 3) if b.sum() else None  # noqa: E731
    ci = lambda a, b: [round(x, 3) for x in boot.ratio_ci(a, b)] if b.sum() else None  # noqa: E731
    return {"horses": int(mask.sum()), "share": round(float(mask.mean()), 4), "mean_v": round(float(H["v"][mask].mean()), 3),
            "wins": int(aw.sum()), "win_rate": round(float(aw.sum() / cnt.sum()), 4),
            "act_over_M0star": r3(aw, e0), "act_over_M0star_ci95": ci(aw, e0),
            "act_over_B7": r3(aw, eb), "act_over_B7_ci95": ci(aw, eb),
            "top3_rate": round(float(a3.sum() / cnt.sum()), 4), "top3_act_over_M0star_lam": r3(a3, e30),
            "top3_act_over_M0star_lam_ci95": ci(a3, e30), "top3_act_over_B7_lam": r3(a3, e3b),
            "win_roi": r3(wret, 100.0 * cnt), "win_roi_ci95": ci(wret, 100.0 * cnt),
            "place_roi": r3(pret, pst), "place_roi_ci95": ci(pret, pst)}


def per_race_counts(mask: np.ndarray, H: dict) -> dict:
    c = np.bincount(H["race_of"][mask], minlength=H["R"])
    return {"races": int(H["R"]), "mean_per_race": round(float(c.mean()), 3),
            "share_races": {k: round(float(v), 4) for k, v in (("0", (c == 0).mean()), ("1", (c == 1).mean()),
                                                               ("2", (c == 2).mean()), ("3+", (c >= 3).mean()))}}


def calibration(ev: list[dict], pb: list[np.ndarray], cfg: dict) -> tuple[dict, dict]:
    H = flat_eval(ev, pb, cfg)
    boot = nmb.DayBoot([r["date"] for r in ev])
    bi = band_index(H["v"])
    tag = H["v"] >= TAG_V
    show = tag & (H["pop"] <= TAG_POP_MAX)
    out = {"bands": {nm_: summarize(bi == i, H, boot) for i, nm_ in enumerate(band_names())},
           "tag": summarize(tag, H, boot),
           "show(1〜8 番人気、表示の案)": {"all": summarize(show, H, boot), "per_race": per_race_counts(show, H),
                                      "by_month": {m: summarize(show & (H["month"] == m), H, boot) for m in sorted(set(H["month"]))}},
           "tag_by_pop": {f"{lo}-{hi}" if hi < 99 else f"{lo}+": summarize(tag & (H["pop"] >= lo) & (H["pop"] <= hi), H, boot)
                          for lo, hi in POP_BANDS},
           "all_by_pop(比べる相手)": {f"{lo}-{hi}" if hi < 99 else f"{lo}+": summarize((H["pop"] >= lo) & (H["pop"] <= hi), H, boot)
                                    for lo, hi in POP_BANDS},
           "tag_by_month": {m: summarize(tag & (H["month"] == m), H, boot) for m in sorted(set(H["month"]))},
           "tag_per_race": per_race_counts(tag, H),
           "v_quantiles": {str(q): round(float(np.quantile(H["v"], q)), 3) for q in (0.01, 0.05, 0.5, 0.95, 0.99)}}
    return out, H


def cond_sensitivity(ev: list[dict], trees: list, T: float, v_ref: np.ndarray) -> dict:
    """馬場(cond_ord)を欠けにしたときの v と札の一致(発走前に馬場が無いときの備え)。"""
    ci = COLS.index("cond_ord")
    Xs = []
    for r in ev:
        X = r["X"].copy()
        X[:, ci] = np.nan
        Xs.append(X)
    v = np.concatenate([p / r["p0"] for p, r in zip(score_races(Xs, [r["p0"] for r in ev], trees, T), ev)])
    a, b = v_ref >= TAG_V, v >= TAG_V
    return {"corr_log_v": round(float(np.corrcoef(np.log(v_ref), np.log(v))[0, 1]), 5),
            "max_abs_diff_v": round(float(np.abs(v - v_ref).max()), 5),
            "tag_both": int((a & b).sum()), "tag_only_with_cond": int((a & ~b).sum()), "tag_only_without_cond": int((~a & b).sum())}


# ---- 発走前の入力(2026-10-11〜) -----------------------------------------------------------------
def surface_majority(meta: dict) -> dict:
    """(場, 距離) → 芝なら 1・ダートなら 0(2) の期間の races の多数。発走前の芝・ダートに使う(Forward の races は読まない)。"""
    cnt: dict = {}
    for tc, dist, surf, _cond in meta.values():
        if surf in ("芝", "ダート"):
            c = cnt.setdefault((str(tc), dist), Counter())
            c[surf] += 1
    return {k: (1.0 if c.most_common(1)[0][0] == "芝" else 0.0) for k, c in cnt.items()}


def live_rows(conn: sqlite3.Connection, start: str, end: str) -> list[dict]:
    """サイトと同じ選び方(nar_predict.latest_rows)の行のうち、発走前の ok で帯広でない物。読むのは nar_predictions だけ。"""
    import nar_predict
    days = [d for (d,) in conn.execute("SELECT DISTINCT race_date FROM nar_predictions WHERE race_date BETWEEN ? AND ? ORDER BY 1",
                                       (start, end))]
    out = []
    for d in days:
        for r in nar_predict.latest_rows(conn, d):
            r = dict(r)
            if r["status"] in ("ok", "ok_stale") and not r["post_hoc"] and r["track_code"] != nm.BANEI and r.get("features_json"):
                out.append(r)
    conn.row_factory = None
    return out


def live_race(row: dict, odds: dict, cfg: dict, codes: list[str], surf_major: dict) -> tuple[dict | None, str | None]:
    """発走前の 1 レースの X(列 COLS)と M0*。odds = {馬番: 単勝}(出馬表の写し)。"""
    fj = json.loads(row["features_json"])
    if list(fj["names"]) != list(nm.FEATURES):
        return None, "feature_names_mismatch"
    hns = [int(h) for h in fj["horse_numbers"]]
    X1all = np.asarray(fj["X"], dtype=float)
    keep = [i for i, h in enumerate(hns) if isinstance(odds.get(h), (int, float)) and odds[h] > 0]
    if len(keep) < nmb.MIN_RUNNERS:
        return None, "lt5_with_odds"
    hn = np.array([hns[i] for i in keep])
    o = np.array([float(odds[h]) for h in hn])
    q = (1.0 / o) / (1.0 / o).sum()
    pop = pop_ranks(q, hn)
    p0 = nmb.race_win_probs(cfg, q)
    race = json.loads(row["race_json"] or "{}")
    tc = str(race.get("track_code") or row["race_id"][4:6])
    dist = race.get("distance_m")
    track = float(codes.index(tc)) if tc in codes else np.nan
    X1 = X1all[keep]
    X = np.hstack([X1, market_cols(p0, q, pop, dist, surf_major.get((tc, dist), np.nan), race.get("track_condition"), track),
                   X1 - X1.mean(axis=0)])
    return {"rid": row["race_id"], "date": row["race_date"], "hn": hn, "q": q, "p0": p0, "pop": pop, "X": X,
            "dropped_no_odds": len(hns) - len(keep), "cond": race.get("track_condition"), "track_known": tc in codes,
            "finite": bool(np.isfinite(X1).all())}, None


def live_part(cfg: dict, codes: list[str], surf_major: dict, trees: list, T: float, eval_cal: dict, H: dict,
              nar_db: Path = NAR_DB, odds_fn=None) -> dict:
    import site_signals
    odds_fn = odds_fn or site_signals.nar_live_odds
    conn = sqlite3.connect(f"file:{Path(nar_db).as_posix()}?mode=ro", uri=True)
    try:
        rows = live_rows(conn, *LIVE)
        races, skip, leads = [], Counter(), []
        for row in rows:
            odds, at = odds_fn(conn, row["race_id"], row.get("post_time"))
            if not odds:
                skip["no_snapshot_in_60min"] += 1
                continue
            lr, why = live_race(row, odds, cfg, codes, surf_major)
            if lr is None:
                skip[why] += 1
                continue
            if at and row.get("post_time"):
                leads.append((datetime.fromisoformat(row["post_time"]) - datetime.fromisoformat(at)).total_seconds() / 60.0)
            races.append(lr)
    finally:
        conn.close()
    if not races:
        return {"rows": len(rows), "skipped": dict(skip), "races": 0}
    pb = score_races([r["X"] for r in races], [r["p0"] for r in races], trees, T)
    v = np.concatenate([p / r["p0"] for p, r in zip(pb, races)])
    pop = np.concatenate([r["pop"] for r in races])
    sizes = np.array([len(r["p0"]) for r in races])
    race_of = np.repeat(np.arange(len(races)), sizes)
    tag = v >= TAG_V
    c = np.bincount(race_of[tag], minlength=len(races))
    show = tag & (pop <= TAG_POP_MAX)
    cs = np.bincount(race_of[show], minlength=len(races))
    ev_show = per_race_counts((H["v"] >= TAG_V) & (H["pop"] <= TAG_POP_MAX), H) if "race_of" in H else None
    bi = band_index(v)
    ev_bi = band_index(H["v"])
    return {"window": list(LIVE), "rows_pre_race_ok": len(rows), "skipped": dict(skip), "races": len(races),
            "horses": int(len(v)), "horses_dropped_no_odds": int(sum(r["dropped_no_odds"] for r in races)),
            "cond_present_share": round(float(np.mean([r["cond"] in p191.COND_ORD for r in races])), 4),
            "cond_values": dict(Counter(str(r["cond"]) for r in races)),
            "track_unknown_races": int(sum(not r["track_known"] for r in races)),
            "features_all_finite": bool(all(r["finite"] for r in races)),
            "snapshot_minutes_before_post": {str(q): round(float(np.quantile(leads, q)), 1) for q in (0.05, 0.25, 0.5, 0.75, 0.95)}
            if leads else None,
            "band_share_live_vs_eval": {nm_: [round(float((bi == i).mean()), 4), round(float((ev_bi == i).mean()), 4)]
                                        for i, nm_ in enumerate(band_names())},
            "tag": {"horses": int(tag.sum()), "share": round(float(tag.mean()), 4), "mean_per_race": round(float(c.mean()), 3),
                    "share_races_with_1plus": round(float((c >= 1).mean()), 4),
                    "eval_share(比べる相手)": eval_cal["tag"]["share"],
                    "eval_share_races_with_1plus(比べる相手)": round(1 - eval_cal["tag_per_race"]["share_races"]["0"], 4),
                    "by_pop_live_vs_eval": {f"{lo}-{hi}" if hi < 99 else f"{lo}+":
                                            [int((tag & (pop >= lo) & (pop <= hi)).sum()),
                                             int(((H["v"] >= TAG_V) & (H["pop"] >= lo) & (H["pop"] <= hi)).sum())]
                                            for lo, hi in POP_BANDS}},
            "show(1〜8 番人気、表示の案)": {"horses": int(show.sum()), "mean_per_race": round(float(cs.mean()), 3),
                                       "share_races_with_1plus": round(float((cs >= 1).mean()), 4),
                                       "eval_per_race(比べる相手)": ev_show},
            "v_quantiles": {str(q): round(float(np.quantile(v, q)), 3) for q in (0.01, 0.05, 0.5, 0.95, 0.99)},
            "reads": "nar_predictions(latest_rows)・nar_shutuba(site_signals.nar_live_odds)だけ。races・entries・payouts は読まない"}


# ---- 本体 -----------------------------------------------------------------------------------
def sha_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def prepare(cache: Path | None, t0: float) -> dict:
    """読み込み → 組み立て → B7 の当てはめ。phase191 と同じ値にならなければ止める(run・export で共通)。"""
    cfg = json.loads(p191.CFG_PATH.read_text(encoding="utf-8"))
    ref = json.loads(P191_RUN.read_text(encoding="utf-8"))
    if cache and cache.exists():
        races, rows, meta, load_info = pickle.loads(cache.read_bytes())
    else:
        races, rows, meta, load_info = p191.load_all()
        if cache:
            cache.write_bytes(pickle.dumps((races, rows, meta, load_info)))
    print(f"[{time.time() - t0:.0f}s] 読み込み: レース {len(races)}", flush=True)
    allr, drop = p191.assemble(races, rows, meta, cfg)
    if max(r["date"] for r in allr) > NAR_LIMIT:
        raise WindowError("2026-06-30 より後の行がある")
    fit_r = [r for r in allr if p191.FIT[0] <= r["date"] <= p191.FIT[1]]
    val_r = [r for r in allr if p191.VAL[0] <= r["date"] <= p191.VAL[1]]
    ev = [r for r in allr if p191.EVAL[0] <= r["date"] <= p191.EVAL[1]]
    codes = sorted({r["track"] for r in fit_r + val_r})
    p191.encode_track(allr, codes)
    trees, info = fit_b7(fit_r, val_r)
    T = info["T"]
    print(f"[{time.time() - t0:.0f}s] B7: 木 {info['best_rounds']}・温度 {T}", flush=True)
    de = p191.stack(ev, COLS)
    pb = nmb.race_split(nmb.softmax_by_race(T * p191.score_b(trees, de), de), ev)
    ll = float(nmb.winner_ll(ev, pb).mean())
    ll0 = float(nmb.winner_ll(ev, [r["p0"] for r in ev]).mean())
    ref_b7 = [s for s in ref["val"]["settings"] if s["id"] == "B7"][0]["val"]
    reproduce = {"eval_ll_B7": round(ll, 5), "phase191_eval_ll_B7": ref["eval"]["win_logloss"]["B(B7)"]["mean"],
                 "eval_ll_M0star": round(ll0, 5), "best_rounds": info["best_rounds"], "phase191_best_rounds": ref_b7["best_rounds"],
                 "T": T, "phase191_T": ref_b7["T"], "eval_ids_sha256_match": nmb.fingerprint(ev) == ref["data"]["eval_ids_sha256"],
                 "track_codes_match": codes == ref["track_codes"]}
    if (reproduce["eval_ll_B7"] != reproduce["phase191_eval_ll_B7"] or info["best_rounds"] != ref_b7["best_rounds"]
            or not reproduce["eval_ids_sha256_match"] or not reproduce["track_codes_match"]):
        raise RuntimeError(f"phase191 の B7 を作り直せない: {reproduce}")
    return {"cfg": cfg, "meta": meta, "load_info": load_info, "drop": drop, "ev": ev, "codes": codes, "trees": trees, "info": info,
            "T": T, "pb": pb, "reproduce": reproduce}


# ---- 書き出し(サイト用の JSON) ------------------------------------------------------------------
MODEL_OUT = ROOT / "config" / "nar_tree_display.json"
EXPORT_LOG = LOG_DIR / "export.json"
NODE_KEYS = ("value", "feature_idx", "num_threshold", "missing_go_to_left", "left", "right", "is_leaf", "is_categorical", "bitset_idx")


def export_tree(reg) -> dict:
    """HistGradientBoostingRegressor(木 1 本)を JSON の形に(sklearn の内部の TreePredictor と既知のカテゴリの bitset)。"""
    p = reg._predictors[0][0]
    kb, fmap = reg._bin_mapper.make_known_categories_bitsets()
    is_cat = np.asarray(reg.is_categorical_ if reg.is_categorical_ is not None else np.zeros(reg.n_features_in_, bool), dtype=bool)
    cats = []
    if is_cat.any():  # sklearn は カテゴリの列を前に移して OrdinalEncoder で 0..K−1 にしてから木に渡す(知らない値・欠けは NaN)
        enc = reg._preprocessor.named_transformers_["encoder"]
        cats = [[float(c) for c in cs if not (isinstance(c, float) and np.isnan(c))] for cs in enc.categories_]
    return {"baseline": float(np.asarray(reg._baseline_prediction).ravel()[0]),
            "cat_cols": np.flatnonzero(is_cat).tolist(), "num_cols": np.flatnonzero(~is_cat).tolist(), "categories": cats,
            "nodes": {k: p.nodes[k].tolist() for k in NODE_KEYS},
            "raw_left_cat_bitsets": p.raw_left_cat_bitsets.tolist(), "known_cat_bitsets": kb.tolist(), "f_idx_map": fmap.tolist()}


def export(cache: Path | None = None, out_path: Path = MODEL_OUT) -> dict:
    import sklearn

    import site_nar_value as snv
    t0 = time.time()
    P = prepare(cache, t0)
    sm = surface_majority(P["meta"])
    art = {"name": "地方の札「人気のわりに来そう」の木(phase191 の B7、phase206 で書き出し)",
           "status": "表示と記録だけ。予想の確率・判定・買い目・本命には使わない(2026-11-04 ユーザーの了承、phase206)",
           "cols": list(COLS), "v1_features": list(nm.FEATURES), "nu": p191.B_NU, "T": P["T"], "tag_v": TAG_V, "tag_pop_max": TAG_POP_MAX,
           "track_codes": P["codes"], "surface_major": {f"{tc}|{dist}": v for (tc, dist), v in sorted(sm.items(), key=str)},
           "m0_config_sha256": sha_file(p191.CFG_PATH), "fit": list(p191.FIT), "val": list(p191.VAL), "params": B7_PARAMS,
           "best_rounds": P["info"]["best_rounds"], "sklearn": sklearn.__version__, "reproduce": P["reproduce"],
           "script_sha256": sha_file(Path(__file__)), "trees": [export_tree(t) for t in P["trees"]]}
    out_path.write_text(json.dumps(art, ensure_ascii=False, indent=0), encoding="utf-8")
    snv._cache.clear()
    loaded = snv.load(out_path)
    if loaded is None:
        raise RuntimeError("書き出した JSON を site_nar_value.load で読めない")
    # 1) 評価の期間の全馬: sklearn の木の和と JSON の木の和
    X = np.vstack([r["X"] for r in P["ev"]])
    f_sk = np.zeros(len(X))
    for t in P["trees"]:
        f_sk += p191.B_NU * t.predict(X)
    d_eval = float(np.abs(snv.tree_scores(loaded, X) - f_sk).max())
    # 2) 発走前の入力(run の 3) と同じ行): phase206 の live_race + sklearn と、サイトの race_input + race_value の v
    import site_signals
    conn = sqlite3.connect(f"file:{Path(NAR_DB).as_posix()}?mode=ro", uri=True)
    d_live, n_live, show_diff, n_show = 0.0, 0, 0, 0
    try:
        for row in live_rows(conn, *LIVE):
            odds, _at = site_signals.nar_live_odds(conn, row["race_id"], row.get("post_time"))
            if not odds:
                continue
            lr, _why = live_race(row, odds, P["cfg"], P["codes"], sm)
            inp, _why2 = snv.race_input(loaded, row["features_json"], odds, json.loads(row["race_json"] or "{}"), row["race_id"])
            if lr is None or inp is None:
                if (lr is None) != (inp is None):
                    show_diff += 1
                continue
            v_ref = score_races([lr["X"]], [lr["p0"]], P["trees"], P["T"])[0] / lr["p0"]
            got = snv.race_value(loaded, inp)
            v_site = np.array([got["v"][int(h)] for h in lr["hn"]])
            d_live = max(d_live, float(np.abs(v_site - v_ref).max()))
            ref_show = {int(h) for h, vv, pp in zip(lr["hn"], v_ref, lr["pop"]) if vv >= TAG_V and pp <= TAG_POP_MAX}
            show_diff += ref_show != set(got["show"])
            n_live += 1
            n_show += len(got["show"])
    finally:
        conn.close()
    checks = {"eval_horses": int(len(X)), "eval_max_abs_diff_tree_sum": d_eval, "live_races": n_live, "live_show_horses": n_show,
              "live_max_abs_diff_v": d_live, "live_races_show_mismatch": int(show_diff), "model_sha256": loaded["_sha256"],
              "reproduce": P["reproduce"], "runtime_sec": round(time.time() - t0, 1), "script_sha256": sha_file(Path(__file__))}
    if d_eval > 1e-9 or d_live > 1e-9 or show_diff:
        raise RuntimeError(f"書き出した木がサイトの形で合わない: {checks}")
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    EXPORT_LOG.write_text(json.dumps(checks, ensure_ascii=False, indent=1), encoding="utf-8")
    return checks


LOOK_AT = 600  # 札の馬がこの数に届いたら 1 回だけ見る(設計 7 章)
COUNT_FROM = "2026-11-05"  # 数え始め: 台帳 6 章の札の行(2026-11-04)の翌日以後の開催日(reviewer 3)
COUNT_MODEL_SHA = "fe70b19279835852e3555fcb6e4fd21281a4eb66b716bd87c67ab34a474c6eda"  # 数える書き出しの版(commit 393e7f4)


def counts(log_dir: Path | None = None, count_from: str = COUNT_FROM, model_sha: str = COUNT_MODEL_SHA) -> dict:
    """記録(data/nar_value)の件数だけ。レースごとに発走前の最後の行を使い、数え始めの日以後・決めた版の行だけを数える。
    結果・DB は読まない(設計 7 章)。"""
    import site_nar_value as snv
    log_dir = Path(log_dir or snv.LOG_DIR)
    last: dict[str, dict] = {}
    for p in sorted(log_dir.glob("*.jsonl")):
        with p.open(encoding="utf-8") as f:
            for line in f:
                try:
                    x = json.loads(line)
                except ValueError:
                    continue
                if x.get("race_id") and (x["race_id"] not in last or x.get("built_at", "") >= last[x["race_id"]].get("built_at", "")):
                    last[x["race_id"]] = x
    use = {k: x for k, x in last.items() if x.get("date", "") >= count_from and x.get("model_sha256") == model_sha}
    shown = sum(sum(1 for h in x["horses"].values() if h.get("show")) for x in use.values())
    dates = sorted({x["date"] for x in use.values()})
    return {"races": len(use), "shown_horses": shown, "look_at": LOOK_AT, "reached": shown >= LOOK_AT,
            "first_date": dates[0] if dates else None, "last_date": dates[-1] if dates else None, "count_from": count_from,
            "model_sha256": model_sha, "races_not_counted(前の日・別の版)": len(last) - len(use)}


def run(cache: Path | None = None) -> dict:
    t0 = time.time()
    P = prepare(cache, t0)
    cfg, meta, load_info, drop, ev, codes = P["cfg"], P["meta"], P["load_info"], P["drop"], P["ev"], P["codes"]
    trees, T, pb, reproduce = P["trees"], P["T"], P["pb"], P["reproduce"]
    # サイトで使う形(レースごとの X と p0)でも同じ確率になるか
    pb2 = score_races([r["X"] for r in ev], [r["p0"] for r in ev], trees, T)
    path_diff = float(max(np.abs(a - b).max() for a, b in zip(pb, pb2)))

    cal, H = calibration(ev, pb, cfg)
    sens = cond_sensitivity(ev, trees, T, H["v"])
    print(f"[{time.time() - t0:.0f}s] 校正: 札 {cal['tag']['horses']} 頭", flush=True)
    live = live_part(cfg, codes, surface_majority(meta), trees, T, cal, H)
    print(f"[{time.time() - t0:.0f}s] 発走前: {live.get('races')} レース", flush=True)

    out = {"phase": "phase206",
           "reads": {"keiba_nar.db(研究の窓)": [p191.HIST_FROM, p191.EVAL[1]], "keiba_nar.db(発走前の入力)": live.get("reads"),
                     "inputs_read_only": {"config/nar_market_base.json": sha_file(p191.CFG_PATH),
                                          "reports/phase191_logs/run.json": sha_file(P191_RUN),
                                          "scripts/phase191_nar_tree_residual.py": sha_file(ROOT / "scripts" / "phase191_nar_tree_residual.py")}},
           "model": {"id": "B7", "features": B7_FEATS, "params": B7_PARAMS, "trees": len(trees), "T": T, "fit": list(p191.FIT),
                     "val": list(p191.VAL), "track_codes": codes},
           "load": load_info, "assemble_dropped": drop, "tag_rule": f"v = B7 ÷ M0* ≥ {TAG_V}",
           "show_rule(表示の案)": f"v ≥ {TAG_V} かつ発走前の人気が {TAG_POP_MAX} 番以内(人気の条件は 1 回目の run の後に足した)",
           "reproduce": reproduce, "site_path_max_abs_diff_prob": path_diff,
           "eval_2026_01_06(確定オッズ・記述)": cal, "cond_missing_sensitivity": sens, "pre_race_2026_10_11_11_02(発走前の入力だけ)": live,
           "runtime_sec": round(time.time() - t0, 1), "script_sha256": sha_file(Path(__file__))}
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    LOG_OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "export", "counts"])
    ap.add_argument("--cache", type=Path, default=None, help="読み込んだ物の pickle(開発用。無ければ作る)")
    a = ap.parse_args(argv)
    if a.cmd == "counts":
        print(json.dumps(counts(), ensure_ascii=False, indent=1))
        return 0
    if a.cmd == "export":
        print(json.dumps(export(a.cache), ensure_ascii=False, indent=1))
        return 0
    out = run(a.cache)
    c = out["eval_2026_01_06(確定オッズ・記述)"]
    print(json.dumps({"reproduce": out["reproduce"], "tag": c["tag"], "tag_per_race": c["tag_per_race"],
                      "live_tag": out["pre_race_2026_10_11_11_02(発走前の入力だけ)"].get("tag")}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
