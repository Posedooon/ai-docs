"""phase332 地方の予想1 を直した別の版(探索 A2。設計 reports/phase332_nar_v1b_design.md v0.4)。

使い方:
  python scripts/phase332_nar_v1b.py counts           件数・ハッシュ・木の本数・τ・λ・今の予想の記録の再現(新しい 2 本の評価の期間の値は出さない)
  python scripts/phase332_nar_v1b.py run [--attempt 2] 1 回だけ(台帳 6 章に開始の行がちょうど 1 つ・counts.json をコミットした後)

- 地方は keiba_nar.db の 2023-10-01〜2026-06-30 を月ごとの短い読みで写し(phase295 の copy_nar)、中央は keiba.db・keiba_hist.db の
  2022-01-01〜2026-06-30 を写して(phase295 の copy_jra)、写しだけを読む。写しは終わりに消す。2026-06-30 より後は読まない。
- 期間: 当てはめ 2024-01〜2025-06・校正 2025-07〜12(木の本数・τ・λ2・λ3・a・b)・評価 2026-01〜06(run で 1 回だけ)。
- 3 本: 基準(今の 32 列)・直した 1 次式(nar_v1b.FIXED_COLS)・直した木(土台 = 直した 1 次式の点、phase191 の B7 の設定)。
- 出力: reports/phase332_logs/counts.json・run.json(run2.json)だけ。台帳・設定・画面は書かない。
"""
from __future__ import annotations

import argparse
import datetime as dt
import gc
import hashlib
import json
import math
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import nar_market_base as nmb  # noqa: E402  呼ぶだけ
import phase191_nar_tree_residual as p191  # noqa: E402  呼ぶだけ(fit_b・score_b・race_ll・race_meta・B7 の設定)
import phase295_nar_multi_view as p295  # noqa: E402  呼ぶだけ(写し・読む時間の守り)
import train_nar as tn  # noqa: E402  呼ぶだけ(STAGE_WEIGHTS・probs_of・winner_idx・calibration_groups)
from db_window import WindowError  # noqa: E402
from db_window_nar import NAR_DB, NAR_LIMIT  # noqa: E402
from hist_recheck import TABLES  # noqa: E402
from keiba_ai import nar_model as nm  # noqa: E402
from keiba_ai import nar_v1b as nv  # noqa: E402
from keiba_ai.model_v2 import ConditionalLogit, fit_conditional_logit  # noqa: E402
from keiba_ai.probabilities import fit_temperature  # noqa: E402

LOGS = ROOT / "reports" / "phase332_logs"
TMP = LOGS / "tmp"
COUNTS = LOGS / "counts.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
CODE_FILES = ("src/keiba_ai/nar_model.py", "scripts/train_nar.py", "config/nar_model.json", "src/keiba_ai/nar_v1b.py",
              "scripts/phase332_nar_v1b.py")

# ---- 期間(2 章) -------------------------------------------------------------------------------------
HIST_FROM = "2023-10-01"                       # 地方の履歴を読む始め
JRA_FROM = "2022-01-01"                        # 中央の履歴を読む始め
FIT = ("2024-01-01", "2025-06-30")
CAL = ("2025-07-01", "2025-12-31")
CAL_A, CAL_B = ("2025-07-01", "2025-09-30"), ("2025-10-01", "2025-12-31")   # 2.1 の記録の 1 行だけに使う
EVAL = ("2026-01-01", "2026-06-30")
LEARN_LIMIT = "2026-01-01"                     # 当てはめ・校正の行はこれより前だけ
REPRO_FIT = ("2024-01-01", "2025-12-31")       # 今の予想の作り方(train_nar と同じ: 2024-01〜2025-12 で当て、2026-01〜06 で τ・λ)
RECORD = {"races": 6462, "honmei_top3": 0.702878365831012, "favorite_top3": 0.7641597028783659}   # config/nar_model.json の記録

# ---- 設定(固定。選び直さない) -------------------------------------------------------------------------
L2 = 0.001
B7 = dict(p191.B_GRID[2])                      # 葉の数 31・葉の最小の件数 400
TREE_COLS = nv.FIXED_COLS + tuple(f"c_{c}" for c in nv.FIXED_COLS) + ("field_n", "distance_m", "is_turf", "track")
TREE_CAT = np.array([c == "track" for c in TREE_COLS])
N_BOOT, SEED = 2000, 0
GOOD_PT = 0.010                                # 読み: 点が +1.0pt 以上
ABLATIONS = {"lin_minus_1.1": nv.DROP_11_COLS, "lin_minus_1.2": nv.DROP_12_COLS, "lin_minus_1.3": nv.DROP_13_COLS}
TOL = {"rel": 1e-9, "abs": 1e-12}              # counts と照らすときの小数の許容(整数は完全一致)


def log(msg: str) -> None:
    print(f"[{dt.datetime.now():%H:%M:%S}] {msg}", flush=True)


def sha_file(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def code_sha() -> dict:
    return {f: sha_file(ROOT / f) for f in CODE_FILES}


def in_period(rows, p):
    return [r for r in rows if p[0] <= r.date <= p[1]]


# ---- 期間の守り(テスト 5) -----------------------------------------------------------------------------
def split_periods(rows, fit=FIT, cal=CAL):
    """当てはめ・校正の行。どちらかに 2026 年(LEARN_LIMIT 以降)の行が入れば止まる。"""
    f, c = in_period(rows, fit), in_period(rows, cal)
    bad = [r.date for r in f + c if r.date >= LEARN_LIMIT]
    if bad or fit[1] >= LEARN_LIMIT or cal[1] >= LEARN_LIMIT:
        raise WindowError(f"当てはめ・校正に {LEARN_LIMIT} 以降の行・期間がある: {sorted(set(bad))[:3]} {fit} {cal}")
    return f, c


# ---- 読み込み(3 章) -----------------------------------------------------------------------------------
def _sorted_sha(rows) -> str:
    h = hashlib.sha256()
    for r in sorted(map(repr, rows)):
        h.update(r.encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()


def nar_month_sha(db: Path) -> dict:
    """地方の写しの月ごとのハッシュ(races・entries・payouts の行。並びに依らない)。"""
    conn = p295._ro(db)
    try:
        out = {}
        for (m,) in conn.execute("SELECT DISTINCT substr(date, 1, 7) FROM races ORDER BY 1").fetchall():
            rows = []
            for t, cols in TABLES.items():
                where = "substr(date, 1, 7) = ?" if t == "races" else "race_id IN (SELECT race_id FROM races WHERE substr(date, 1, 7) = ?)"
                rows += [(t,) + r for r in conn.execute(f"SELECT {cols} FROM {t} WHERE {where}", (m,))]
            out[m] = _sorted_sha(rows)
        return out
    finally:
        conn.close()


def jra_sha(db: Path) -> str:
    """中央の写しで読んだ中身(馬・日付・着順・通過順・上がり・人気・単勝と、レース・距離)のハッシュ。"""
    conn = p295._ro(db)
    try:
        return _sorted_sha(conn.execute("SELECT r.race_id, r.date, r.distance_m, e.horse_id, e.finish_position, e.passing_order, "
                                        "e.final_3f, e.popularity, e.win_odds FROM entries e JOIN races r ON r.race_id = e.race_id"))
    finally:
        conn.close()


def month_races(db: Path) -> dict:
    conn = p295._ro(db)
    try:
        return {m: n for m, n in conn.execute("SELECT substr(date, 1, 7), count(*) FROM races WHERE substr(race_id, 5, 2) <> ? "
                                              "GROUP BY 1 ORDER BY 1", (nm.BANEI,))}
    finally:
        conn.close()


def place_payouts(db: Path) -> dict:
    conn = p295._ro(db)
    try:
        out: dict = {}
        for rid, comb, pay in conn.execute("SELECT race_id, combination, payout_yen FROM payouts WHERE bet_type = '複勝'"):
            try:
                out.setdefault(rid, {})[int(str(comb).strip())] = float(pay)
            except (TypeError, ValueError):
                continue
        return out
    finally:
        conn.close()


def load_inputs(nar_db: Path = NAR_DB, jra_dbs=nm.JRA_DBS, tmp: Path = TMP) -> dict:
    """本物の DB → 写し → 写しから行を作る → 写しを消す。読む上限を越えるなら接続を開く前に止まる。"""
    p295.check_hi(EVAL[1], NAR_LIMIT)          # 地方・中央とも同じ上限(設計 3 章)
    tmp.mkdir(parents=True, exist_ok=True)
    files = [tmp / "nar_window.db"] + [tmp / f"jra_window_{i}.db" for i in range(len(jra_dbs))]
    for p in files:
        p.unlink(missing_ok=True)
    t0 = time.time()
    try:
        conn = p295._ro(nar_db)
        try:
            first = conn.execute("SELECT min(date) FROM races WHERE substr(race_id, 5, 2) <> ? AND date <= ?",
                                 (nm.BANEI, NAR_LIMIT)).fetchone()[0]
        finally:
            conn.close()
        info = {"nar_first_date_in_db": first, "nar_copy": p295.copy_nar(nar_db, files[0], HIST_FROM, EVAL[1], NAR_LIMIT)}
        c = p295._ro(files[0])
        hids = {r[0] for r in c.execute("SELECT DISTINCT horse_id FROM entries WHERE horse_id IS NOT NULL")}
        c.close()
        info["jra_copy"] = [p295.copy_jra(db, files[1 + i], hids, start=JRA_FROM, end=EVAL[1], limit=EVAL[1]) if Path(db).exists() else None
                            for i, db in enumerate(jra_dbs)]
        jra_files = tuple(p for p in files[1:] if p.exists())
        sha = {"nar_by_month": nar_month_sha(files[0]), "jra_runs": {p.name: jra_sha(p) for p in jra_files}}
        info["nar_races_by_month"] = month_races(files[0])
        rows, binfo, hist = nv.build_rows(files[0], jra_files, EVAL[1], FIT[0])
        meta = p191.race_meta(files[0])
        place = place_payouts(files[0])
    finally:
        gc.collect()
        for p in files:
            try:
                p.unlink(missing_ok=True)
            except OSError as e:
                log(f"写しを消せなかった({p.name}): {e}")
    if rows and max(r.date for r in rows) > NAR_LIMIT:
        raise WindowError("行に 2026-06-30 より後がある")
    info.update({"build": binfo, "load_sec": round(time.time() - t0, 1)})
    moves = {f"{a}→{b}": n for (a, b), n in sorted(hist.move_total.items(), key=lambda x: -x[1])} if hist else {}
    return {"rows": rows, "meta": meta, "place": place, "sha256": sha, "info": info, "move_events_by_pair": moves}


# ---- 当てはめ・校正(2 章・1.4) ---------------------------------------------------------------------------
def fit_linear(rows, cols) -> ConditionalLogit:
    return fit_conditional_logit(nv.subset_cols(rows, cols), L2, feature_names=list(cols), stage_weights=tn.STAGE_WEIGHTS)


def calibrate(win: list, rows) -> tuple[float, dict]:
    """τ は勝ちの対数損失(train_nar と同じ fit_temperature)、λ2・λ3・a・b は方法 2(nar_model の同じ関数)。3 本とも同じ道。"""
    tau = fit_temperature([({i: float(x) for i, x in enumerate(p)}, tn.winner_idx(r)) for p, r in zip(win, rows)])
    calib = nm.fit_top3_calibration([nm.apply_tau(p, tau) for p in win], rows, nm.METHOD_LOGISTIC)
    return tau, calib


def calib_record(tau: float, calib: dict) -> dict:
    return {"tau": tau, "lam2": calib["lam2"], "lam3": calib["lam3"], "a": calib["a"], "b": calib["b"]}


def track_codes(rows) -> list[str]:
    return sorted({r.course.split("|")[0] for r in rows})


def tree_pack(rows, lin: ConditionalLogit, codes: list[str], meta: dict) -> dict:
    """fit_b・score_b に渡す束。列 = 直した列 + レースの中で中心化した列 + 頭数・距離・芝ダ・場(今日のオッズ・人気・馬場は入れない)。
    土台の点 s0 = 直した 1 次式の点(τ をかける前)。"""
    idx = [nv.ALL_COLS.index(c) for c in nv.FIXED_COLS]
    pos = {c: float(i) for i, c in enumerate(codes)}
    Xs, s0 = [], []
    for r in rows:
        x = r.X[:, idx]
        n = len(r.keys)
        tc, dist, surf, _cond = meta.get(r.race_id, (r.course.split("|")[0], None, None, None))
        rc = np.column_stack([np.full(n, float(n)), np.full(n, float(dist) if dist else np.nan),
                              np.full(n, (1.0 if surf == "芝" else 0.0) if surf else np.nan), np.full(n, pos.get(str(tc), np.nan))])
        Xs.append(np.hstack([x, x - x.mean(axis=0), rc]))
        s0.append(lin.scores(x))
    sizes = np.array([len(r.keys) for r in rows])
    starts = np.concatenate([[0], np.cumsum(sizes)[:-1]]).astype(int)
    win = starts + np.array([tn.winner_idx(r) for r in rows])
    y = np.zeros(int(sizes.sum()))
    y[win] = 1.0
    return {"X": np.vstack(Xs), "y": y, "s0": np.concatenate(s0), "cat": TREE_CAT, "starts": starts,
            "race_of": np.repeat(np.arange(len(rows)), sizes), "win": win, "R": len(rows)}


def tree_win(trees, d: dict) -> list[np.ndarray]:
    p = nmb.softmax_by_race(p191.score_b(trees, d), d)
    return np.split(p, d["starts"][1:])


def fit_tree(fit, cal, lin, meta) -> dict:
    codes = track_codes(fit + cal)
    dfit, dcal = tree_pack(fit, lin, codes, meta), tree_pack(cal, lin, codes, meta)
    trees, info = p191.fit_b(dfit, dcal, B7, nu=p191.B_NU, rounds=p191.B_ROUNDS, patience=p191.B_PATIENCE, l2=p191.B_L2)
    s, curve = dcal["s0"].copy(), [round(float(p191.race_ll(dcal["s0"], dcal).mean()), 6)]
    for t in trees:                            # 採用の本数までの回ごとの曲線(それより後は fit_b の 10 回おき)
        s += p191.B_NU * t.predict(dcal["X"])
        curve.append(round(float(p191.race_ll(s, dcal).mean()), 6))
    # 2.1 の記録の 1 行(選び直しには使わない): 本数を 2025-07〜09 だけで決めたら何本か、その本数と採用の本数の 2025-10〜12 の対数損失
    ca, cb = in_period(cal, CAL_A), in_period(cal, CAL_B)
    da, db = tree_pack(ca, lin, codes, meta), tree_pack(cb, lin, codes, meta)
    trees_a, info_a = p191.fit_b(dfit, da, B7, nu=p191.B_NU, rounds=p191.B_ROUNDS, patience=p191.B_PATIENCE, l2=p191.B_L2)
    ll_adopt = float(p191.race_ll(p191.score_b(trees, db), db).mean())
    ll_a = float(p191.race_ll(p191.score_b(trees_a, db), db).mean())
    return {"trees": trees, "codes": codes, "info": info, "curve_to_best": curve, "win_cal": tree_win(trees, dcal),
            "record_2_1": {"rounds_if_2025_07_09_only": int(info_a["best_rounds"]), "rounds_adopted": int(info["best_rounds"]),
                           "logloss_2025_10_12_adopted": round(ll_adopt, 7), "logloss_2025_10_12_if_07_09": round(ll_a, 7),
                           "diff_if_minus_adopted": round(ll_a - ll_adopt, 7)}}


def reproduce_record(rows) -> dict:
    """今の予想の作り方をこの読み込みで再現(2024-01〜2025-12 で当て、2026-01〜06 で τ・λ、同じ期間で ◎ と 1 番人気)。"""
    fit, ev = in_period(rows, REPRO_FIT), in_period(rows, EVAL)
    m = fit_linear(fit, nv.V1_COLS)
    evs = nv.subset_cols(ev, nv.V1_COLS)
    win = tn.probs_of(m, evs)
    tau, calib = calibrate(win, evs)
    hon, fav = hits(win, tau, calib, evs), fav_hits(evs)
    return {"races": len(evs), "honmei_hits": int(hon.sum()), "favorite_hits": int(fav.sum()),
            "honmei_top3": float(hon.mean()), "favorite_top3": float(fav.mean())}


def rebuild(data: dict, with_ablation: bool = False) -> dict:
    """当てはめと校正を作る(counts と run で同じ)。評価の期間に点を付けるのは再現の記録だけ。"""
    rows, meta = data["rows"], data["meta"]
    fit, cal = split_periods(rows)
    models, calibs = {}, {}
    for ver, cols in (("base", nv.V1_COLS), ("lin", nv.FIXED_COLS)) + (tuple(ABLATIONS.items()) if with_ablation else ()):
        m = fit_linear(fit, cols)
        models[ver] = (m, cols)
        calibs[ver] = calibrate(tn.probs_of(m, nv.subset_cols(cal, cols)), cal)
    tree = fit_tree(fit, cal, models["lin"][0], meta)
    calibs["tree"] = calibrate(tree["win_cal"], cal)
    common, excl = common_eval(rows)
    repro = reproduce_record(rows)
    checks = {"tree_rounds": int(tree["info"]["best_rounds"]), "common_races": len(common),
              "calib": {v: calib_record(*calibs[v]) for v in ("base", "lin", "tree")},
              "repro": {k: repro[k] for k in ("races", "honmei_hits", "favorite_hits")}}
    return {"models": models, "calibs": calibs, "tree": tree, "common": common, "excluded": excl, "repro": repro, "checks": checks,
            "rows_fit": len(fit), "rows_cal": len(cal)}


def common_eval(rows) -> tuple[list, dict]:
    """共通のレース: 読み込みの条件(build の中)を通り、3 本とも点が付くレース(直した列・今の列に欠けが無い)。"""
    ev = in_period(rows, EVAL)
    idx = [nv.ALL_COLS.index(c) for c in nv.V1_COLS + nv.FIXED_COLS]
    keep = [r for r in ev if np.isfinite(r.X[:, idx]).all()]
    return keep, {"nonfinite_features": len(ev) - len(keep)}


# ---- 評価(run だけ) --------------------------------------------------------------------------------
def hits(win: list, tau: float, calib: dict, rows) -> np.ndarray:
    out = []
    for p, r in zip(win, rows):
        q = nm.apply_tau(p, tau)
        h = nm.honmei_index(nm.top3_from_win(q, calib), q)
        out.append(1.0 if r.finish[r.keys[h]] <= 3 else 0.0)
    return np.array(out)


def fav_hits(rows) -> np.ndarray:
    return np.array([1.0 if r.finish[min(r.keys, key=lambda k: (r.win_odds[k], r.horse_numbers[k]))] <= 3 else 0.0 for r in rows])


def day_ci(values: np.ndarray, dates: list[str], n_boot: int = N_BOOT, seed: int = SEED) -> list[float]:
    """開催日(同じ日の全場で 1 つ)をまとまりにした引き直しの 2.5%・97.5% の分位点。"""
    ud = sorted(set(dates))
    pos = {d: i for i, d in enumerate(ud)}
    di = np.array([pos[d] for d in dates])
    sums = np.bincount(di, weights=np.asarray(values, dtype=float), minlength=len(ud))
    cnts = np.bincount(di, minlength=len(ud)).astype(float)
    c = np.random.default_rng(seed).multinomial(len(ud), np.full(len(ud), 1 / len(ud)), size=n_boot).astype(float)
    b = (c @ sums) / (c @ cnts)
    return [float(np.quantile(b, 0.025)), float(np.quantile(b, 0.975))]


def reading(point: float, lo: float, hi: float) -> str:
    """2 章の読み(先に固定)。どれにも当てはまらない形は、そのまま書く(設計に無い)。"""
    if point >= GOOD_PT and lo > 0:
        return "良くなる見込みあり"
    if point > 0 and lo <= 0 <= hi:
        return "今回のデータからは差を確認できない"
    if point <= 0:
        return "見込みなし"
    return "良い側だが線に届かない(点は +1.0pt 未満・区間は 0 を含まない。「見込みあり」とは言わない)"


def evaluate(data: dict, rb: dict) -> dict:
    """評価の期間(2026-01〜06)に 1 回だけ点を付ける。主 = 共通のレースでの ◎ の 3着内率の差「直した木 − 基準」。"""
    E, place = rb["common"], data["place"]
    dates = [r.date for r in E]
    win, hit, hon = {}, {}, {}
    for ver, (m, cols) in rb["models"].items():
        win[ver] = tn.probs_of(m, nv.subset_cols(E, cols))
    win["tree"] = tree_win(rb["tree"]["trees"], tree_pack(E, rb["models"]["lin"][0], rb["tree"]["codes"], data["meta"]))
    for ver, w in win.items():
        tau, calib = rb["calibs"][ver]
        q = [nm.apply_tau(p, tau) for p in w]
        win[ver] = q
        hon[ver] = np.array([nm.honmei_index(nm.top3_from_win(p, calib), p) for p in q])
        hit[ver] = np.array([1.0 if r.finish[r.keys[h]] <= 3 else 0.0 for r, h in zip(E, hon[ver])])
    fav = fav_hits(E)

    def diff(a, b):
        v = a - b
        lo, hi = day_ci(v, dates)
        return {"point": float(v.mean()), "ci95": [lo, hi]}

    main = diff(hit["tree"], hit["base"])
    main["reading"] = reading(main["point"], *main["ci95"])
    sub = {"lin_minus_base": diff(hit["lin"], hit["base"]),
           "honmei_minus_favorite": {v: diff(hit[v], fav) for v in ("base", "lin", "tree")},
           "win_logloss": {v: float(np.mean([-math.log(max(float(p[tn.winner_idx(r)]), 1e-12)) for p, r in zip(win[v], E)]))
                           for v in ("base", "lin", "tree")},
           "calibration_bands": {}, "place_roi_honmei": {}, "honmei_changed_share_vs_base": {},
           "ablations(直した 1 次式から 1 つずつ抜く)": {}}
    act_w = np.concatenate([[1.0 if r.finish[k] == 1 else 0.0 for k in r.keys] for r in E])
    act_3 = np.concatenate([[1.0 if r.finish[k] <= 3 else 0.0 for k in r.keys] for r in E])
    for v in ("base", "lin", "tree"):
        tau, calib = rb["calibs"][v]
        t3 = np.concatenate([nm.top3_from_win(p, calib) for p in win[v]])
        sub["calibration_bands"][v] = {"win": tn.calibration_groups(np.concatenate(win[v]), act_w),
                                       "top3": tn.calibration_groups(t3, act_3)}
        ok = [i for i, r in enumerate(E) if place.get(r.race_id)]
        ret = np.array([place[E[i].race_id].get(int(E[i].horse_numbers[E[i].keys[hon[v][i]]]), 0.0) for i in ok])
        sub["place_roi_honmei"][v] = {"races": len(ok), "roi": float(ret.sum() / (100.0 * len(ok))) if ok else None}
        if v != "base":
            sub["honmei_changed_share_vs_base"][v] = float(np.mean(hon[v] != hon["base"]))
    for v in ABLATIONS:
        if v in hit:
            sub["ablations(直した 1 次式から 1 つずつ抜く)"][v] = {"honmei_top3": float(hit[v].mean()), "minus_lin": diff(hit[v], hit["lin"]),
                                                          "calib": calib_record(*rb["calibs"][v])}
    ref = None
    art = nm.load_artifact()
    if art is not None:                        # 参考(比べに使わない): config の係数そのまま(学びに評価の窓を含む)
        cm = ConditionalLogit(**art.model)
        ecal = {k: v for k, v in art.calibration.items() if k != "tau"}
        rh = []
        for r in nv.subset_cols(E, nv.V1_COLS):
            p = nm.apply_tau(cm.win_probabilities(r.X), art.calibration["tau"])
            rh.append(1.0 if r.finish[r.keys[nm.honmei_index(nm.top3_from_win(p, ecal, r.X), p)]] <= 3 else 0.0)
        ref = {"honmei_top3": float(np.mean(rh)), "note": "config の係数は 2026-01〜06 を学びに含む。比べに使わない"}
    return {"common_races": len(E), "eval_days": len(set(dates)),
            "honmei_top3": {v: float(hit[v].mean()) for v in ("base", "lin", "tree")}, "favorite_top3": float(fav.mean()),
            "main(直した木 − 基準)": main, "sub(探索の診断。主の読みを変えない)": sub, "reference_config_coef": ref,
            "notes": ["主が示すのは版全体の差(列の直し・木・中心化した列・レースの列が同時に替わる)。どの直しが効いたかは言わない。",
                      "「見込みなし」のときも 1.2(取得期間の限り)・1.3b(立ち上がりのずれ)を付け、「直しは効かない」と言い切らない。",
                      "木の版だけ本数と τ・λ を同じ 2025-07〜12 で決めた(2.1 案 A)。副の対数損失と帯はこの不ぞろいを断って読む。",
                      "探索(A2)・使用済みの窓。「確認」とは書かない。"]}


# ---- counts と照らす・run の守り(4 章、テスト 6) ----------------------------------------------------------------
def partial_of(out: Path) -> Path:
    return out.with_name(out.name + ".partial")


def guard_run(out: Path, counts_path: Path, ledger: Path, mark: str, check_git: bool = True, code_sha_fn=code_sha) -> dict:
    """出力・.partial があれば止まる/counts が要る/台帳の開始の行がちょうど 1 つ/コード・設定のハッシュが counts と同じ。"""
    if out.exists() or partial_of(out).exists():
        raise SystemExit(f"{out.name} か {partial_of(out).name} がある。上書きしない")
    if not counts_path.exists():
        raise SystemExit("counts.json が無い。先に counts")
    n = (ledger.read_text(encoding="utf-8") if ledger.exists() else "").count(mark)
    if n != 1:
        raise SystemExit(f"台帳に「{mark}」が {n} 個(ちょうど 1 つのときだけ進む)")
    c = json.loads(counts_path.read_text(encoding="utf-8"))
    if check_git:
        rel = counts_path.resolve().relative_to(ROOT).as_posix()
        if subprocess.run(["git", "ls-files", "--error-unmatch", rel], cwd=ROOT, capture_output=True).returncode != 0:
            raise SystemExit("counts.json がコミットされていない")
        if subprocess.run(["git", "status", "--porcelain", "--", *CODE_FILES, rel], cwd=ROOT, capture_output=True, text=True).stdout.strip():
            raise SystemExit("コミットしていない変更がある(コード・設定・counts.json)")
    if c["sha256"]["code"] != code_sha_fn():
        raise SystemExit("コード・設定のハッシュが counts の時と違う")
    return c


def _same(a, b, path: str, bad: list) -> None:
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            _same(a.get(k), b.get(k), f"{path}.{k}", bad)
    elif isinstance(a, float) or isinstance(b, float):
        if a is None or b is None or not math.isclose(float(a), float(b), rel_tol=TOL["rel"], abs_tol=TOL["abs"]):
            bad.append(path)
    elif a != b:
        bad.append(path)


def check_against_counts(want: dict, got: dict, what: str) -> None:
    bad: list = []
    _same(want, got, what, bad)
    if bad:
        raise SystemExit(f"counts の値と違う({len(bad)} か所: {bad[:5]})。評価の値は出さずに止まる")


def write_checked(out: Path, obj: dict) -> str:
    """.partial に書き、読み戻して件数と自分のハッシュを確かめてから改名する。"""
    text = json.dumps(obj, ensure_ascii=False, indent=1, default=p295._json_default)
    want = hashlib.sha256(text.encode("utf-8")).hexdigest()
    part = partial_of(out)
    part.parent.mkdir(parents=True, exist_ok=True)
    part.write_bytes(text.encode("utf-8"))   # 改行を変えずに書く(読み戻しのハッシュと合わせる)
    back = part.read_bytes()
    if hashlib.sha256(back).hexdigest() != want or json.loads(back.decode("utf-8")).get("common_races") != obj.get("common_races"):
        raise SystemExit(f"{part.name} の読み戻しが合わない(成功として扱わない)")
    part.replace(out)
    return want


def run_pipeline(out: Path, counts_path: Path, ledger: Path, mark: str, load_fn, rebuild_fn, eval_fn, check_git: bool = True,
                 code_sha_fn=code_sha) -> str:
    """順: 守り → 読み込みのハッシュ → 当てはめと校正の作り直し → counts と照らす → 評価 → .partial → 改名。"""
    c = guard_run(out, counts_path, ledger, mark, check_git, code_sha_fn)
    data = load_fn()
    check_against_counts(c["sha256"]["inputs"], data["sha256"], "inputs")
    rb = rebuild_fn(data)
    check_against_counts(c["checks"], rb["checks"], "checks")
    res = eval_fn(data, rb)                   # ここまで評価の値は作らない
    obj = {"phase": "phase332", "made_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
           "counts_sha256": sha_file(counts_path), "sha256": {"code": code_sha_fn(), "inputs": data["sha256"]},
           "checks": rb["checks"], **res}
    return write_checked(out, obj)


# ---- counts の量 ------------------------------------------------------------------------------------------
def monthly_features(rows) -> dict:
    """月ごと: 頭数・「観測履歴なし」・「1 年以上の休み明け」の頭数。当てはめと校正の月だけ、1.1 の列が 0 でない割合と値の幅・
    1.3 の走の数の分布(1.3b の立ち上がりのずれ)。評価の月は件数だけ。"""
    col = {c: nv.ALL_COLS.index(c) for c in ("no_obs_history", "rest_1y", "move_track", "track_runs_log", "band_runs_log")}
    by: dict = {}
    for r in rows:
        by.setdefault(r.date[:7], []).append(r.X)
    out = {}
    q = (0.0, 0.05, 0.5, 0.95, 1.0)
    for m, xs in sorted(by.items()):
        X = np.vstack(xs)
        o = {"races": len(xs), "horses": int(len(X)), "no_obs_history": int(X[:, col["no_obs_history"]].sum()),
             "rest_1y": int(X[:, col["rest_1y"]].sum())}
        if m <= CAL[1][:7]:
            mv = X[:, col["move_track"]]
            nz = mv[mv != 0]
            o["move_track_nonzero_share"] = round(float(len(nz) / len(mv)), 5)
            o["move_track_nonzero_quantiles"] = [round(float(v), 5) for v in np.quantile(nz, q)] if len(nz) else None
            for name in ("track", "band"):
                n = np.rint(np.expm1(X[:, col[f"{name}_runs_log"]]))
                o[f"{name}_runs_quantiles"] = [float(v) for v in np.quantile(n, q)]
                o[f"{name}_runs_zero_share"] = round(float((n == 0).mean()), 5)
        out[m] = o
    return out


def cmd_counts() -> None:
    p295.check_clock()
    t0 = time.time()
    data = load_inputs()
    rows = data["rows"]
    log(f"読み込み: 行 {len(rows)}・{data['info']['load_sec']} 秒")
    rb = rebuild(data)
    tr = rb["tree"]
    rp = rb["repro"]
    drop_ev = {}
    for m, c in data["info"]["build"]["dropped_by_month"].items():
        if EVAL[0][:7] <= m <= EVAL[1][:7]:
            for k, v in c.items():
                drop_ev[k] = drop_ev.get(k, 0) + v
    out = {"phase": "phase332", "made_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
           "periods": {"nar_hist_from": HIST_FROM, "jra_hist_from": JRA_FROM, "fit": FIT, "cal": CAL, "eval": EVAL, "limit": NAR_LIMIT},
           "settings": {"l2": L2, "b7": B7, "nu": p191.B_NU, "rounds": p191.B_ROUNDS, "patience": p191.B_PATIENCE, "tree_l2": p191.B_L2,
                        "seed": p191.SEED, "fixed_cols": nv.FIXED_COLS, "tree_cols": TREE_COLS},
           "sha256": {"code": code_sha(), "inputs": data["sha256"]},
           "checks": rb["checks"],
           "inputs": data["info"], "rows": {"fit": rb["rows_fit"], "cal": rb["rows_cal"]},
           "common_eval": {"races": len(rb["common"]), "excluded_after_build": rb["excluded"], "dropped_in_build(2026-01〜06)": drop_ev},
           "move_events_by_pair(全期間の数)": data["move_events_by_pair"],
           "monthly_features": monthly_features(rows),
           "tree_process": {"rounds_run": tr["info"]["rounds_run"], "best_rounds": tr["info"]["best_rounds"],
                            "curve_to_best(2025-07〜12、温度なし)": tr["curve_to_best"], "curve_every10(fit_b)": tr["info"]["curve_every10"],
                            "fit_b_T(記録だけ。τ は別に当てる)": tr["info"]["T"], "track_codes": tr["codes"],
                            "zero_trees": tr["info"]["best_rounds"] == 0},
           "record_2_1(選び直しには使わない)": tr["record_2_1"],
           "repro(今の予想の記録の再現)": {**rp, "record": RECORD,
                                       "match": bool(rp["races"] == RECORD["races"]
                                                     and rp["honmei_hits"] == round(RECORD["honmei_top3"] * RECORD["races"])
                                                     and rp["favorite_hits"] == round(RECORD["favorite_top3"] * RECORD["races"]))},
           "runtime_sec": round(time.time() - t0, 1),
           "note": "新しい 2 本の評価の期間(2026-01〜06)の成績は出していない(件数だけ)。評価の期間の値は今の予想の記録の再現だけ。"}
    if out["tree_process"]["zero_trees"]:
        out["tree_process"]["note"] = "木の版は直した 1 次式と同じ物(1.4)"
    LOGS.mkdir(parents=True, exist_ok=True)
    COUNTS.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=p295._json_default), encoding="utf-8")
    log(f"counts.json(sha256 {sha_file(COUNTS)[:12]})・木 {tr['info']['best_rounds']} 本・共通のレース {len(rb['common'])}・"
        f"再現 {rp['races']} レース ◎ {rp['honmei_top3']:.4f} 1 番人気 {rp['favorite_top3']:.4f}")


def cmd_run(attempt: int) -> None:
    p295.check_clock()
    name = "run.json" if attempt == 1 else f"run{attempt}.json"
    mark = "phase332 run の開始の行" if attempt == 1 else f"phase332 run{attempt} の開始の行"
    sha = run_pipeline(LOGS / name, COUNTS, LEDGER, mark, load_inputs, lambda d: rebuild(d, with_ablation=True), evaluate)
    res = json.loads((LOGS / name).read_text(encoding="utf-8"))
    log(f"{name}(sha256 {sha[:12]})")
    print(json.dumps({k: res[k] for k in ("common_races", "honmei_top3", "favorite_top3", "main(直した木 − 基準)")}, ensure_ascii=False, indent=1))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("counts")
    sub.add_parser("run").add_argument("--attempt", type=int, default=1, help="やり直し(ユーザーの承認の後)は 2 で run2.json")
    a = ap.parse_args()
    if a.cmd == "counts":
        cmd_counts()
    else:
        cmd_run(a.attempt)


if __name__ == "__main__":
    main()
