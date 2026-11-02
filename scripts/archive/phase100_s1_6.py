"""phase100 P100-S1 の S1-6(主の候補 A の δ の開発の推定、時間順の拡張窓 6 折)(reports/phase100_nar_bias_forward_design.md 3.5)。
読み取りのみ・ネットワークなし。前向きの記録は開かない。確定オッズ(開発の推定で、前向きの値の予測ではない)。

- 行は nar_model.build_dataset(H026 と同じ)を S1-4 と同じ対象(ダート、帯広・直線・新馬を除く、5 頭以上)に絞る。
- 版: M0 / H = M0 + b_io·c_io / HF = H + b_io·c_io·f / HFB = HF + b_fb·ĉ_fb。主は A-1(H 対 HF)と A-2(M0 対 HF)。
  どちらを主にするかは登録のとき D9 で決める(この値では選ばない)。
- 折ごとに: 位置予測の版を t_k より前で選ぶ(i-a)→ 内側で L2 を検証 3 か月で選ぶ → 節を作り直して学習の全部で当て直す
  → 係数を JSON にしてハッシュ → 評価の段はその JSON だけから確率を作る。
- 使い方: python scripts/phase100_s1_6.py --counts(件数だけ) / --run(1 回だけ、reports/phase100_logs/s1_6.json)
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import sqlite3
import sys
import time
from collections import defaultdict
from pathlib import Path
from statistics import NormalDist

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import market_lore_check as ml  # noqa: E402
import nar_beyond_market as nbm  # noqa: E402
import nar_bias_check as nbc  # noqa: E402
import phase100_s1_4 as s4  # noqa: E402
import phase85_nar_formation_eval as p85  # noqa: E402
import phase86_formation_market as p86  # noqa: E402
import phase87_front_bias as p87  # noqa: E402
import track_bias_check as tb  # noqa: E402
import train_nar as tn  # noqa: E402
import train_nar_market as tm  # noqa: E402
from keiba_ai import nar_formation as nf  # noqa: E402
from keiba_ai import nar_model as nm  # noqa: E402
from keiba_ai.model_v2 import ConditionalLogit, fit_conditional_logit  # noqa: E402
from keiba_ai.probabilities import fit_temperature  # noqa: E402

OUT = ROOT / "reports" / "phase100_logs" / "s1_6.json"
S1_4 = ROOT / "reports" / "phase100_logs" / "s1_4.json"
PERIOD, UNTIL = p87.NAR_PERIOD, p87.NAR_UNTIL
FOLD_STARTS = s4.FOLD_STARTS
EVAL_END = "2026-07-01"  # 最後の折の終わり(含まない)
POS_VERSIONS = ("B_nojra", "B", "A", "B_fallback")  # 同点の固定の順(B_fallback は全期間の測定の後に足した版なので最後)
EPS = 0.002
TERMS = {"M0": (), "H": ("io",), "HF": ("io", "iof"), "HFB": ("io", "iof", "fb")}
CONTRASTS = {"A-1": ("H", "HF"), "A-2": ("M0", "HF"), "副 A-1+前後": ("H", "HFB"), "副 A-2+前後": ("M0", "HFB")}
N_BOOT, SEED = 10_000, 0
QS = (0.0125, 0.025, 0.05, 0.5, 0.95, 0.975, 0.9875)
ALPHAS = (0.05, 0.025, 0.0125)


# ---- 期間 -----------------------------------------------------------------------------------
def months_before(d: str, n: int) -> str:
    y, m = int(d[:4]), int(d[5:7]) - n
    while m <= 0:
        y, m = y - 1, m + 12
    return f"{y:04d}-{m:02d}-01"


def fold_windows(k: int) -> dict[str, tuple[str, str]]:
    """折 k(0 始まり)の期間。どれも [始め, 終わり)。"""
    t = FOLD_STARTS[k]
    end = FOLD_STARTS[k + 1] if k + 1 < len(FOLD_STARTS) else EVAL_END
    v = months_before(t, 3)
    return {"train": (PERIOD[0], t), "inner": (PERIOD[0], v), "valid": (v, t), "eval": (t, end)}


def in_win(items: list[dict], w: tuple[str, str]) -> list[dict]:
    return [it for it in items if w[0] <= it["date"] < w[1]]


# ---- 位置予測の版(i-a) -----------------------------------------------------------------------
def pick_version(metrics: list[dict], until: str) -> dict:
    """until より前のレースの 4角の Spearman の平均が最大の版。差が EPS 未満の間は 3角 → 先頭の的中 → 固定の順。"""
    acc = {v: {"rho4": [], "rho3": [], "lead": []} for v in POS_VERSIONS}
    n = 0
    for m in metrics:
        if m["date"] >= until:
            continue
        n += 1
        for v in POS_VERSIONS:
            r3, r4, ld = m[v]
            if r3 is not None:
                acc[v]["rho3"].append(r3)
            if r4 is not None:
                acc[v]["rho4"].append(r4)
            acc[v]["lead"].append(ld)
    means = {v: {k: float(np.mean(x)) if x else float("-inf") for k, x in a.items()} for v, a in acc.items()}
    cands = list(POS_VERSIONS)
    for key in ("rho4", "rho3", "lead"):
        best = max(means[v][key] for v in cands)
        cands = [v for v in cands if best - means[v][key] < EPS]
        if len(cands) == 1:
            break
    return {"chosen": cands[0], "races": n, "means": means}


def version_values(eng: nf.Engine, race: dict, ents: list[dict], d: str) -> dict[str, tuple[list, list, list]]:
    """版 → (予想の 3角, 予想の 4角, 過去走の有無)。A は phase85 と同じ(直近 3 走の地方の 4角の平均、無ければ 0.5)。"""
    out = {}
    for v, uj in (("B", True), ("B_nojra", False), ("B_fallback", "fallback")):
        e = eng.expect(race, ents, d, use_jra=uj)
        out[v] = (list(e.adj_pos3), list(e.exp_pos4), list(e.has_history))
    a, has = [], []
    for x in ents:
        p4 = [r.pos4 for r in eng.history(x["horse_id"], d, use_jra=False)[-3:] if r.pos4 is not None]
        a.append(sum(p4) / len(p4) if p4 else 0.5)
        has.append(bool(p4))
    out["A"] = (a, a, has)
    return out


def pos_feats(adj3: list, exp4: list, has: list, ids: list[str]) -> tuple[np.ndarray, np.ndarray]:
    """(f = 予想の 3角の帯が前なら 1, ĉ_fb = 予想の 4角の c、予想の無い馬は 0)。"""
    grp = p86.race_formation(adj3, has, ids)
    f = np.array([1.0 if grp[h]["grp"] == "前" else 0.0 for h in ids])
    return f, p87.pred_c([a if h else None for a, h in zip(exp4, has)])


def positions(days: dict, jra: dict) -> tuple[dict, list[dict]]:
    """race_id → {版: (f, ĉ_fb) を馬の ID で引く dict}、と選択の指標(phase85 の run と同じ数え方)。前日までの走だけ。"""
    eng = nf.Engine(days, jra)
    feats, metrics = {}, []
    for d in sorted(days):
        if PERIOD[0] <= d <= PERIOD[1]:
            for race, ents, pos in days[d]:
                idx = [i for i, (p3, p4) in enumerate(pos) if p3 is not None and p4 is not None and ents[i]["horse_number"]]
                if len(idx) >= p85.MIN_HORSES:
                    sub = [ents[i] for i in idx]
                    act3, act4 = [pos[i][0] for i in idx], [pos[i][1] for i in idx]
                    nums = [int(x["horse_number"]) for x in sub]
                    vals = p85.method_values(eng, race, sub, d)
                    metrics.append({"date": d, **{v: (p85.spearman(vals[v][0], act3), p85.spearman(vals[v][1], act4),
                                                      p85.lead_hit(vals[v][0], act3, nums)) for v in POS_VERSIONS}})
                st = [x for x in ents if x.get("win_odds") and x["horse_id"] and x["horse_number"]]
                if len(st) >= 2:
                    ids = [x["horse_id"] for x in st]
                    vv = version_values(eng, race, st, d)
                    feats[race["race_id"]] = {v: dict(zip(ids, zip(*pos_feats(*vv[v], ids)))) for v in POS_VERSIONS}
        eng.update_day(d)
    return feats, metrics


# ---- 前後の b(S1-4 の折ごとの版、R−2) ----------------------------------------------------------
def fb_values(rows: list[dict], k: float, w: float, lag: int = 2) -> dict[str, float]:
    """race_id → E2 の予測(S1-4 の build_preds と同じ作り。y の無いレースにも出す)。"""
    by_day = defaultdict(list)
    for x in rows:
        by_day[(x["date"], x["track"])].append(x)
    day_bs = defaultdict(dict)
    for (d, t), v in by_day.items():
        b = s4.day_b([x["y"] for x in v if x["y"] is not None])
        if b is not None:
            day_bs[t][d] = b
    out = {}
    for (d, t), v in by_day.items():
        bp = s4.prev_b(day_bs, t, d)
        for x in v:
            out[x["race_id"]] = s4.predict([y["y"] for y in v if y["R"] <= x["R"] - lag and y["y"] is not None], bp, k, w)
    return out


def fb_versions() -> dict[int, str]:
    """折(1 始まり)→ S1-4 で選んだ版の名前(R−2)。"""
    d = json.loads(S1_4.read_text(encoding="utf-8"))
    return {f["fold"]: f["chosen"] for f in d["s1_4"]["R-2(主)"]["folds(S1-6 の副)"]}


# ---- 設計の行・当てはめ -----------------------------------------------------------------------
def design_rows(items: list[dict], knots: np.ndarray, terms: tuple, ver: str, fbname: str) -> list:
    out = []
    for it in items:
        parts = [tm.market_cols(it["lq"], knots)]
        b = it["b_io"] or 0.0
        f, chat = it["pos"][ver]
        extra = []
        if "io" in terms:
            extra.append(b * it["c_io"])
        if "iof" in terms:
            extra.append(b * it["c_io"] * f)
        if "fb" in terms:
            extra.append(it["b_fb"][fbname] * chat)
        if extra:
            parts.append(np.column_stack(extra))
        out.append(dataclasses.replace(it["r"], X=np.hstack(parts)))
    return out


def knots_of(items: list[dict]) -> np.ndarray:
    return tm.knots_of([(it["r"], it["lq"]) for it in items])


def fit(rows: list, l2: float) -> ConditionalLogit:
    return fit_conditional_logit(rows, l2, feature_names=[f"c{i}" for i in range(rows[0].X.shape[1])], stage_weights=tn.STAGE_WEIGHTS)


def fit_model(inner: list[dict], valid: list[dict], train: list[dict], terms: tuple, ver: str, fbname: str) -> dict:
    """内側で L2 を選び(厳密に小さいときだけ更新)、τ(副)も同じ検証で選ぶ → 節を学習の全部で作り直して当て直す。"""
    kn_in = knots_of(inner)
    tr_in, va = design_rows(inner, kn_in, terms, ver, fbname), design_rows(valid, kn_in, terms, ver, fbname)
    best, scores = None, {}
    for l2 in tm.L2_GRID:
        m = fit(tr_in, l2)
        ll = float(tn.race_ll(tn.probs_of(m, va), va).mean())
        scores[str(l2)] = ll
        if best is None or ll < best[1]:
            best = (l2, ll, m)
    p = tn.probs_of(best[2], va)
    tau = float(fit_temperature([({i: float(x) for i, x in enumerate(pp)}, tn.winner_idx(r)) for pp, r in zip(p, va)]))
    kn = knots_of(train)
    m = fit(design_rows(train, kn, terms, ver, fbname), best[0])
    return {"l2": best[0], "valid_ll": scores, "tau": tau, "knots_inner": [float(x) for x in kn_in], "knots": [float(x) for x in kn],
            "coef": [float(x) for x in m.coef], "mean": [float(x) for x in m.mean], "std": [float(x) for x in m.std]}


def sha_of(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=True).encode("ascii")).hexdigest()


def learn_fold(items: list[dict], metrics: list[dict], k: int, fbname: str) -> dict:
    """学習の段。t_k より前の行・指標だけを読む(満たさなければ止める)。"""
    w = fold_windows(k)
    t = w["eval"][0]
    sel = pick_version(metrics, t)
    inner, valid, train = in_win(items, w["inner"]), in_win(items, w["valid"]), in_win(items, w["train"])
    used = [it["date"] for it in inner + valid + train]
    if not used or max(used) >= t:
        raise SystemExit(f"折 {k + 1}: 学習の行が評価の初日 {t} 以降を含む")
    params = {"fold": k + 1, "windows": w, "version": sel["chosen"], "fb": fbname,
              "models": {name: fit_model(inner, valid, train, terms, sel["chosen"], fbname) for name, terms in TERMS.items()}}
    return {"params": params, "sha256": sha_of(params), "version_select": sel,
            "rows": {"inner": len(inner), "valid": len(valid), "train": len(train)},
            "dates": {"inner": [min(x["date"] for x in inner), max(x["date"] for x in inner)],
                      "valid": [min(x["date"] for x in valid), max(x["date"] for x in valid)]}}


def eval_fold(items: list[dict], learned: dict) -> list[dict]:
    """評価の段。学習の段の JSON(ハッシュを確かめる)だけから確率を作る。"""
    params = learned["params"]
    if sha_of(params) != learned["sha256"]:
        raise SystemExit("学習の段の出力が変わった")
    ev = in_win(items, params["windows"]["eval"])
    out = [{"date": it["date"], "race_id": it["race_id"], "has_io": it["b_io"] is not None, "ll": {}, "ll_tau": {}} for it in ev]
    for name, mp in params["models"].items():
        model = ConditionalLogit(mp["coef"], mp["mean"], mp["std"], [f"c{i}" for i in range(len(mp["coef"]))], mp["l2"])
        rows = design_rows(ev, np.array(mp["knots"]), TERMS[name], params["version"], params["fb"])
        for o, ll, llt in zip(out, tn.race_ll(tn.probs_of(model, rows), rows), tn.race_ll(tn.probs_of(model, rows, mp["tau"]), rows)):
            o["ll"][name], o["ll_tau"][name] = float(ll), float(llt)
    return out


# ---- 集計 ------------------------------------------------------------------------------------
def days_needed(sd: float, delta: float) -> dict:
    nd = NormalDist()
    if not delta > 0:
        return {"note": "δ ≤ 0(正の δ を置けない)"}
    return {f"片側{a}": {f"{int(p * 100)}%": round(((nd.inv_cdf(1 - a) + (nd.inv_cdf(p) if p > 0.5 else 0.0)) * sd / delta) ** 2)
                         for p in (0.5, 0.8)} for a in ALPHAS}


def summarize(per: list[dict], llkey: str = "ll", n_boot: int = N_BOOT, seed: int = SEED) -> dict:
    """比べごとの Δ(正 = 項を足した方が良い)。開催日ブロックの抽出は全部の比べで同じ。"""
    days = sorted({p["date"] for p in per})
    pos = {d: i for i, d in enumerate(days)}
    di = np.array([pos[p["date"]] for p in per])
    cnt = np.bincount(di, minlength=len(days)).astype(float)
    c = np.random.default_rng(seed).multinomial(len(days), np.full(len(days), 1 / len(days)), size=n_boot).astype(float)
    out = {"races": len(per), "days": len(days)}
    nd = NormalDist()
    for name, (a, b) in CONTRASTS.items():
        d = np.array([p[llkey][a] - p[llkey][b] for p in per])
        sums = np.bincount(di, weights=d, minlength=len(days))
        boot = (c @ sums) / (c @ cnt)
        sd = float((sums / cnt).std(ddof=1))
        mean = float(d.mean())
        lower = float(np.quantile(boot, 0.05))
        out[name] = {"mean": mean, "quantiles": {str(q): float(np.quantile(boot, q)) for q in QS}, "day_sd": sd,
                     "delta_lower(主)": lower, "delta_half(参考)": mean / 2,
                     "days_lower": days_needed(sd, lower), "days_half": days_needed(sd, mean / 2),
                     "min_delta_364d_80%": {f"片側{al}": (nd.inv_cdf(1 - al) + nd.inv_cdf(0.8)) * sd / 364 ** 0.5 for al in ALPHAS}}
    return out


def by_fold(per: list[dict]) -> dict:
    out = {}
    for k in range(len(FOLD_STARTS)):
        w = fold_windows(k)["eval"]
        sub = [p for p in per if w[0] <= p["date"] < w[1]]
        out[str(k + 1)] = {"races": len(sub), **{n: float(np.mean([p["ll"][a] - p["ll"][b] for p in sub])) if sub else None
                                                for n, (a, b) in CONTRASTS.items()}}
    return out


# ---- 作る ---------------------------------------------------------------------------------
def load() -> tuple[list[dict], list[dict], dict]:
    fb_rows, loaded_fb = s4.load()  # 対象(ダート、帯広・直線・新馬を除く、5 頭以上)と前後の y
    target = {x["race_id"] for x in fb_rows if PERIOD[0] <= x["date"] <= PERIOD[1]}
    fbn = fb_versions()
    cands = {n: (k, w) for n, k, w in s4.CANDS}
    fbv = {n: fb_values(fb_rows, *cands[n]) for n in set(fbn.values())}
    bio = nbm.c1_bday(PERIOD[1])
    rows = nm.build_dataset(end=PERIOD[1], rows_from=PERIOD[0])
    pairs, dropped_odds = tm.prepare(rows)
    conn = sqlite3.connect(f"file:{nm.NAR_DB.as_posix()}?mode=ro", uri=True)
    days = nf.load_nar(conn, until=UNTIL)
    conn.close()
    if max(days) > PERIOD[1] or max(r.date for r in rows) > PERIOD[1]:
        raise SystemExit("期間の外を読んだ")
    ids = {x["horse_id"] for v in days.values() for _r, ents, _p in v for x in ents if x["horse_id"]}
    feats, metrics = positions(days, nf.load_jra(ids))
    items, miss_pos = [], 0
    for r, lq in pairs:
        if r.race_id not in target:
            continue
        pf = feats.get(r.race_id)
        if pf is None or any(h not in pf[v] for v in POS_VERSIONS for h in r.keys):
            miss_pos += 1
            continue
        items.append({"race_id": r.race_id, "date": r.date, "r": r, "lq": lq, "b_io": bio.get(r.race_id),
                      "c_io": tb.positions([r.horse_numbers[k] for k in r.keys]),
                      "pos": {v: (np.array([pf[v][h][0] for h in r.keys]), np.array([pf[v][h][1] for h in r.keys])) for v in POS_VERSIONS},
                      "b_fb": {n: fbv[n].get(r.race_id, 0.0) for n in fbv}})
    loaded = {"fb": loaded_fb, "nar_formation_max_date": max(days), "dataset_rows": len(rows), "dropped_odds": dropped_odds,
              "target_races": len(target), "target_days": len({x["date"] for x in fb_rows if x["race_id"] in target}),
              "missing_position": miss_pos, "fb_versions": fbn}
    return items, metrics, loaded


def counts(items: list[dict], loaded: dict) -> dict:
    out = {"items": len(items), "days": len({it["date"] for it in items}), "with_b_io": sum(it["b_io"] is not None for it in items),
           "target_races(S1-4 と一致すること)": loaded["target_races"], "target_days": loaded["target_days"]}
    for k in range(len(FOLD_STARTS)):
        ev = in_win(items, fold_windows(k)["eval"])
        out[f"fold{k + 1}_eval"] = {"races": len(ev), "with_b_io": sum(it["b_io"] is not None for it in ev)}
    return out


def input_sha() -> str:
    conn = sqlite3.connect(f"file:{nm.NAR_DB.as_posix()}?mode=ro", uri=True)
    try:
        return nbc.period_hash(conn, ("2023-10-01", PERIOD[1]))
    finally:
        conn.close()


def run(counts_only: bool = False) -> dict:
    if not counts_only and OUT.exists():
        raise SystemExit("s1_6.json がある(1 回だけ)")
    tn.check_central_freeze()
    t0 = time.time()
    items, metrics, loaded = load()
    cn = counts(items, loaded)
    if counts_only:
        return {"loaded": loaded, "counts": cn, "elapsed_sec": round(time.time() - t0, 1)}
    if (loaded["target_races"], loaded["target_days"]) != (33_220, 910):
        raise SystemExit(f"対象の件数が S1-4 と合わない: {loaded['target_races']}, {loaded['target_days']}")
    fbn = loaded["fb_versions"]
    learned = [learn_fold(items, metrics, k, fbn[k + 1]) for k in range(len(FOLD_STARTS))]
    per = [p for k, lr in enumerate(learned) for p in eval_fold(items, lr)]
    main = [p for p in per if p["has_io"]]
    out = {"commit": ml.git_head(), "period": PERIOD, "input_sha256(2023-10〜)": input_sha(), "loaded": loaded, "counts": cn,
           "folds": learned,
           "s1_6": {"主(b_io のあるレース)": summarize(main), "副 τ": summarize(main, "ll_tau"), "副 全レース": summarize(per),
                    "折ごと(記述)": by_fold(main)},
           "note": "探索(開発の再使用、α なし)。確定オッズでの開発の推定で、前向きの値の予測ではない。A-1・A-2 のどちらを主にするかは登録のとき D9 で決める。"}
    out["elapsed_sec"] = round(time.time() - t0, 1)
    tn.check_central_freeze()
    OUT.parent.mkdir(parents=True, exist_ok=True)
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
