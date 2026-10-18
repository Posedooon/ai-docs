"""phase78 騎手補正の仮組み込み実験の段 B(reports/phase78_jockey_trial_plan.md 3.5・8.5)。

- --fix: 開発 2021〜2024 で土台(M0 = M003 の市場 + v2 の 41、MA = それに騎手全体 A)を 1 回学習して固定し、
  係数・節・τ・λ・候補の一覧・合成の定数・コードの sha256 を reports/phase78_logs/stage_b_fixed.json に書く。
- --set-period START END: 段 B の期間を 1 回だけ書く(sha256 を oos_ledger に記録する)。
- --evaluate: 期間の終わり + 21 日以降に 1 回だけ。主の市場 = 最後の auto の予想の発走前のオッズ、副 = 確定オッズ。
- 騎手全体 A の列は h036.build をそのまま使うので、騎乗の状態は 2024-12-31 で止まる(2025 以降の騎乗は A に入れない。
  2025・2026-01〜09 を A の履歴に使わない。8.5 の実装の判断、計画書 8.6 に記録)。
- 読み取りだけ・ネットワークなし。予想・凍結・DB は変えない。

使い方:
  python scripts/phase78_stage_b.py --fix
  python scripts/phase78_stage_b.py --set-period YYYY-MM-DD YYYY-MM-DD
  python scripts/phase78_stage_b.py --evaluate
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import sqlite3
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import m003_group_compare as mg  # noqa: E402
import phase78_jockey_trial as tr  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402

OUT_DIR = ROOT / "reports" / "phase78_logs"
FIXED = OUT_DIR / "stage_b_fixed.json"
PERIOD = OUT_DIR / "stage_b_period.json"
FIT_YEARS = ("2021", "2022", "2023", "2024")
LAST_END = "2027-03-31"
SETTLE_DAYS = 21
A1_KIND = "a1:general"
CODE_FILES = ("phase78_stage_b.py", "phase78_jockey_trial.py", "m003_group_compare.py", "h036_jockey_market_excess.py",
              "jockey_lore.py", "db_window.py", "hist_recheck.py", "h010_jockey_condition.py")


class StopError(RuntimeError):
    pass


# ---- 固定(テストあり) ----------------------------------------------------------------------
def code_hashes() -> dict:
    return {n: hashlib.sha256((ROOT / "scripts" / n).read_bytes().replace(b"\r\n", b"\n")).hexdigest() for n in CODE_FILES}


def params_hash(p: dict) -> str:
    b = json.dumps(_round(p), sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(b).hexdigest()


def _round(x):
    if isinstance(x, dict):
        return {k: _round(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_round(v) for v in x]
    if isinstance(x, float):
        return round(x, 12)
    return x


def fit_fixed(train: list[dict], design_fn=None) -> dict:
    """mg.fit_version と同じ手順(最後の年で τ・λ、全部の年で学び直す)で、学習したモデルの中身を返す。"""
    spec = mg.versions()["mkt_full"]
    years = sorted({r["year"] for r in train})
    hold = [r for r in train if r["year"] == years[-1]]
    inner = [r for r in train if r["year"] != years[-1]]
    k_in = mg.knots_of(inner)
    m_in = mg.fit(inner, spec, k_in, design_fn)
    raw_h = [(r, mg.raw_win(m_in, r, spec, k_in, design_fn)) for r in hold]
    tau = mg.fit_temperature([(p, mg._winner(r)) for r, p in raw_h])
    lam2, lam3 = mg.fit_place_lambdas([(mg.apply_temperature(p, tau), mg._top3(r)) for r, p in raw_h])
    k_all = mg.knots_of(train)
    model = mg.fit(train, spec, k_all, design_fn)
    return {"model": dataclasses.asdict(model), "knots": [float(x) for x in k_all], "tau": float(tau),
            "lam2": float(lam2), "lam3": float(lam3), "train_years": years}


def predict_fixed(fx: dict, race: dict, extra: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """固定したモデルで 1 レースの勝率・3着内率。extra は足す列(A)。"""
    model = m2.ConditionalLogit(**fx["model"])
    X = mg.design(race, mg.versions()["mkt_full"], np.array(fx["knots"]))
    if extra is not None:
        X = np.hstack([X, extra[:, None]])
    raw = dict(zip(race["row"].keys, model.win_probabilities(X).tolist()))
    fp = mg.compute_finish_probabilities(mg.apply_temperature(raw, fx["tau"]), fx["lam2"], fx["lam3"])
    keys = race["row"].keys
    return np.array([fp.win[k] for k in keys]), np.array([fp.top3[k] for k in keys])


def design_A(race, spec, knots):
    return np.hstack([mg.design(race, spec, knots), race["jcA"][tr.A_VARIANT][:, None]])


def snapshot() -> dict:
    """結果の前に固定する候補・腕・合成の定数。--evaluate で今のコードと一致しなければ止まる。"""
    return {"candidates": tr.CANDIDATES, "arms": sorted(arms_stage_b()), "t3_clip": list(tr.T3_CLIP), "w_min": tr.W_MIN,
            "share_clip": list(tr.SHARE_CLIP), "scales": list(tr.SCALES), "a_variant": tr.A_VARIANT}


def arms_stage_b() -> dict[str, dict]:
    """段 A の腕に、段 B だけの C20 を足す(計画書 3.1)。"""
    a = tr.arms_stage_a()
    core = tr.CORE_PLUS + tr.CORE_MINUS
    ext = list(tr.EXT)
    a["M±ext"] = {"cands": core + ext, "scale": 1.0, "use_A": False}
    for s in tr.SCALES:
        a[f"M±ext_x{s}"] = {"cands": core + ext, "scale": s, "use_A": False}
    a["only_C20"] = {"cands": ["C20"], "scale": 1.0, "use_A": False}
    return a


def run_fix() -> dict:
    import h036_jockey_market_excess as h36
    if FIXED.exists():
        raise StopError("stage_b_fixed.json がある(固定は 1 回だけ)")
    if mg.git_dirty():
        raise StopError("src・config・scripts に未コミットの変更がある")
    bad = mg.freeze_mismatches()
    if bad:
        raise StopError(f"凍結のハッシュが合わない: {bad}")
    races, info = h36.screen_races()
    train = [r for r in races if r["year"] in FIT_YEARS]
    fixed = {"M0": fit_fixed(train), "MA": fit_fixed(train, design_A)}
    # 確かめ: 固定した中身で 2024 の行を予測し、同じ学習の fit_version の予測と一致するか
    ev24 = [r for r in races if r["year"] == "2024"]
    spec = mg.versions()["mkt_full"]
    chk = {}
    for name, dfn in (("M0", None), ("MA", design_A)):
        ref = mg.fit_version(train, ev24, spec, dfn)
        diffs = []
        for i, r in enumerate(ev24):
            w, t = predict_fixed(fixed[name], r, r["jcA"][tr.A_VARIANT] if dfn else None)
            diffs.append(max(float(np.max(np.abs(w - ref["pw"][i]))), float(np.max(np.abs(t - ref["p3"][i])))))
        chk[name] = {"races": len(ev24), "max_abs_diff": max(diffs)}
    out = {"at": mg.now_iso(), "commit": mg.git_head(), "fit_years": FIT_YEARS, "load": info,
           "fixed": fixed, "params_sha256": {k: params_hash(v) for k, v in fixed.items()},
           "snapshot": snapshot(), "snapshot_sha256": params_hash(snapshot()), "code_sha256": code_hashes(),
           "check_2024": chk, "freeze_mismatch_after": mg.freeze_mismatches(),
           "note": "段 B の土台。A の列は h036.build の状態(2024-12-31 で止まる)"}
    if any(v["max_abs_diff"] > 1e-12 for v in chk.values()):
        out["warning"] = "固定の予測が fit_version と一致しない"
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    FIXED.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


def load_fixed(path: Path = FIXED) -> dict:
    fx = json.loads(path.read_text(encoding="utf-8"))
    for k, v in fx["fixed"].items():
        if params_hash(v) != fx["params_sha256"][k]:
            raise StopError(f"固定のモデル {k} のハッシュが違う")
    if params_hash(snapshot()) != fx["snapshot_sha256"]:
        raise StopError("候補・腕・合成の定数が固定の時点と違う")
    return fx


# ---- 期間 -------------------------------------------------------------------------------------
def set_period(start: str, end: str, fixed_at: str, path: Path = PERIOD) -> dict:
    if path.exists():
        raise StopError("stage_b_period.json がある(期間は 1 回だけ)")
    s, e = date.fromisoformat(start), date.fromisoformat(end)
    if not (date.fromisoformat(fixed_at[:10]) < s <= e) or end > LAST_END:
        raise StopError("期間は 固定の日 < 開始日 ≤ 終了日 ≤ 2027-03-31")
    body = {"start": start, "end": end, "settle": (e + timedelta(days=SETTLE_DAYS)).isoformat()}
    text = json.dumps(body, ensure_ascii=False, indent=1)
    path.write_text(text, encoding="utf-8")
    return {**body, "sha256": hashlib.sha256(text.encode()).hexdigest()}


def check_ready(today: date, period_path: Path = PERIOD, out_dir: Path = OUT_DIR) -> dict:
    if not period_path.exists():
        raise StopError("期間のファイルが無い(--set-period が先)")
    p = json.loads(period_path.read_text(encoding="utf-8"))
    if today < date.fromisoformat(p["settle"]):
        raise StopError(f"確定の待ちの前({p['settle']} 以降)")
    if (out_dir / "stage_b_started.json").exists() or (out_dir / "stage_b.json").exists():
        raise StopError("段 B の評価は 1 回だけ")
    return p


# ---- 評価の組み立て(テストあり。DB を使わない) -------------------------------------------------
def assemble(races: list[dict], preds: dict, meta: dict, fx: dict, market: str) -> tuple[dict, dict, Counter]:
    """races: [{race_id, date, row(keys・X・finish), dirt, n, names{key: 馬名}, numbers{key: 馬番}, final_odds{key: odds},
    lore{key: jockey_lore.Row(DB の値)}, jcA[配列]}]。preds: race_id → {odds{馬名: odds}, probs{key: {win, top3}}, after{…}|None}。
    meta: race_id → {馬番: jockey_id}。market: "pre"(発走前、主)/ "final"(確定、副)。
    戻り値: (主の ev、A1 の ev、数え)。着順は y にだけ使う。"""
    conds = tr.conditions()
    cands = list(tr.CANDIDATES)
    cols = {k: [] for k in ("t0", "w0", "tA", "wA", "y3", "yw", "year", "date", "race", "debut")}
    hits = {c: [] for c in cands}
    a1 = {k: [] for k in cols}
    a1_hits = {c: [] for c in cands}
    cnt = Counter()
    for r in races:
        rid, keys = r["race_id"], r["row"].keys
        p = preds.get(rid)
        if p is None:
            cnt["excluded_no_auto_prediction"] += 1
            continue
        names = [r["names"].get(k) for k in keys]
        if any(n is None for n in names) or len(set(names)) != len(names):
            cnt["excluded_name_unmatched"] += 1
            continue
        pre = [p["odds"].get(n) for n in names]
        if any(o is None or o <= 0 for o in pre):
            cnt["excluded_pre_odds_missing"] += 1
            continue
        mj = meta.get(rid)
        jids = [None if mj is None else mj.get(r["numbers"].get(k)) for k in keys]
        if any(j is None for j in jids):
            cnt["excluded_no_meta_jockey"] += 1
            continue
        fin_odds = [r["final_odds"].get(k) for k in keys]
        if market == "final" and any(o is None or o <= 0 for o in fin_odds):
            cnt["excluded_final_odds_missing"] += 1
            continue
        odds = np.array(pre if market == "pre" else fin_odds, dtype=float)
        inv = 1.0 / odds
        race = {"row": r["row"], "logq": np.log(inv / inv.sum()), "n": len(keys), "dirt": r["dirt"]}
        rank = {k: i + 1 for i, k in enumerate(sorted(keys, key=lambda k: odds[keys.index(k)]))}
        pops = np.array([rank[k] for k in keys])
        jcA = np.asarray(r["jcA"], dtype=float) * (pops >= 2)
        w0, t0 = predict_fixed(fx["fixed"]["M0"], race)
        wA, tA = predict_fixed(fx["fixed"]["MA"], race, jcA)
        rows_h = []
        for i, k in enumerate(keys):
            lr = r["lore"].get(k)
            if lr is None:
                cnt["horses_no_lore_row"] += 1
                rows_h.append(None)
                continue
            if lr.jockey != jids[i]:
                cnt["horses_jockey_changed_after_prediction"] += 1
            rows_h.append(dataclasses.replace(lr, pop=int(rank[k]), odds=float(odds[i]), jockey=jids[i]))
        y3 = np.array([1.0 if (r["row"].finish[k] or 99) <= 3 else 0.0 for k in keys])
        yw = np.array([1.0 if r["row"].finish[k] == 1 else 0.0 for k in keys])
        month = r["date"][:7]
        h = [tr.hits_for(x, conds, cands) for x in rows_h]
        debut = np.array([bool(x is not None and x.debut) for x in rows_h])
        for name, arr in (("t0", t0), ("w0", w0), ("tA", tA), ("wA", wA), ("y3", y3), ("yw", yw)):
            cols[name].extend(arr.tolist())
        cols["year"].extend([month] * len(keys))
        cols["date"].extend([r["date"]] * len(keys))
        cols["race"].extend([rid] * len(keys))
        cols["debut"].extend(debut.tolist())
        for c in cands:
            hits[c].extend([hh[c] for hh in h])
        cnt["races"] += 1
        # 副: A1(probs_json = 補正前、after = 今の表示)
        probs, after = p.get("probs") or {}, p.get("after") or {}
        if not all(k in probs for k in keys):
            cnt["a1_excluded_keys_unmatched"] += 1
            continue
        at = np.array([probs[k]["top3"] for k in keys])
        aw = np.array([probs[k]["win"] for k in keys])
        ct = np.array([(after.get(k) or probs[k])["top3"] for k in keys])
        cw = np.array([(after.get(k) or probs[k])["win"] for k in keys])
        for name, arr in (("t0", at), ("w0", aw), ("tA", ct), ("wA", cw), ("y3", y3), ("yw", yw)):
            a1[name].extend(arr.tolist())
        a1["year"].extend([month] * len(keys))
        a1["date"].extend([r["date"]] * len(keys))
        a1["race"].extend([rid] * len(keys))
        a1["debut"].extend(debut.tolist())
        for c in cands:
            a1_hits[c].extend([hh[c] for hh in h])
        cnt["a1_races"] += 1
    ev = {k: np.array(v) for k, v in cols.items()}
    ev["hits"] = {c: np.array(v, dtype=bool) for c, v in hits.items()}
    ev1 = {k: np.array(v) for k, v in a1.items()}
    ev1["hits"] = {c: np.array(v, dtype=bool) for c, v in a1_hits.items()}
    return ev, ev1, cnt


def evaluate_all(ev: dict, ev1: dict, n_boot: int = mg.N_BOOT) -> dict:
    months = tuple(sorted(set(ev["year"].tolist()))) or ("-",)
    saved = tr.EVAL_YEARS
    tr.EVAL_YEARS = months  # 段 B は月ごとに出す(段 A の年の代わり)
    try:
        out = {"candidates": tr.describe_candidates(ev), "arms": tr.evaluate(ev, arms_stage_b(), n_boot) if len(ev["y3"]) else {},
               "r2_debut_only": tr.r2_debut_table(ev, n_boot) if len(ev["y3"]) else {}}
        a1_arms = {"A1-0": {"cands": [], "scale": 1.0, "use_A": False},
                   "A1-cur": {"cands": [], "scale": 1.0, "use_A": True},   # tA・wA = jockey_adj の after(今の表示)
                   "A1-±": {"cands": tr.CORE_PLUS + tr.CORE_MINUS, "scale": 1.0, "use_A": False}}
        out["a1"] = tr.evaluate(ev1, a1_arms, n_boot) if len(ev1["y3"]) else {}
    finally:
        tr.EVAL_YEARS = saved
    return out


# ---- 評価(DB を読む) -------------------------------------------------------------------------
def load_forward(start: str, end: str) -> tuple[list[dict], dict, dict]:
    import db_window as dw
    import h036_jockey_market_excess as h36
    import jockey_lore as jl
    from keiba_ai.model import HorseRaceAdvisor
    from keiba_ai.tracking import select_predictions
    conn = dw.load_window("2020-01-01", end)
    rows = [r for r in m2.build_dataset(conn, HorseRaceAdvisor().score) if start <= r.date <= end]
    ids = {r.race_id for r in rows}
    ent = {}
    for rid, hid, num, name, odds in conn.execute("SELECT race_id, horse_id, horse_number, horse_name, win_odds FROM entries"):
        if rid in ids:
            ent.setdefault(rid, {})[hid or str(num)] = (num, name, odds)
    surf = {rid: s for rid, s in conn.execute("SELECT race_id, surface FROM races")}
    jl.WARMUP_END = (date.fromisoformat(start) - timedelta(days=1)).isoformat()
    jl.END = end
    lore_rows, _ = jl.load(conn)
    lore = {}
    for x in lore_rows:
        lore.setdefault(x.race_id, {})[x.horse_id] = x
    b = h36.build(conn, "h036", collect_a=True)  # 騎乗の状態は 2024-12-31 で止まる(docstring)
    conn.close()
    races = []
    for r in rows:
        e = ent.get(r.race_id, {})
        races.append({"race_id": r.race_id, "date": r.date, "row": r, "dirt": int(surf.get(r.race_id) == "ダート"),
                      "names": {k: e.get(k, (None, None, None))[1] for k in r.keys},
                      "numbers": {k: e.get(k, (None, None, None))[0] for k in r.keys},
                      "final_odds": {k: e.get(k, (None, None, None))[2] for k in r.keys},
                      "lore": lore.get(r.race_id, {}),
                      "jcA": [b["jc_a"][tr.A_VARIANT].get((r.race_id, k), 0.0) for k in r.keys]})
    main = sqlite3.connect(f"file:{(ROOT / 'keiba.db').as_posix()}?mode=ro", uri=True)
    preds = {}
    for p in select_predictions(main, A1_KIND, start, "auto"):
        if p["race_date"] and p["race_date"] <= end:
            adj = json.loads(p["jockey_adj_json"]) if p["jockey_adj_json"] else None
            preds[p["race_id"]] = {"odds": json.loads(p["odds_json"]) if p["odds_json"] else {},
                                   "probs": json.loads(p["probs_json"]) if p["probs_json"] else {},
                                   "after": (adj or {}).get("after") or None}
    main.close()
    meta = {}
    for f in (ROOT / "logs" / "jra_live" / "meta").glob("*.json"):
        d = json.loads(f.read_text(encoding="utf-8"))
        meta[d["race_id"]] = {h.get("num"): h.get("jockey_id") for h in d.get("horses", []) if h.get("jockey_id")}
    return races, preds, meta


def run_evaluate(today: date | None = None) -> dict:
    p = check_ready(today or date.today())
    fx = load_fixed()
    (OUT_DIR / "stage_b_started.json").write_text(json.dumps({"started_at": mg.now_iso(), "commit": mg.git_head()}), encoding="utf-8")
    races, preds, meta = load_forward(p["start"], p["end"])
    out = {"period": p, "commit": mg.git_head(), "code_sha256": code_hashes(), "fixed_params_sha256": fx["params_sha256"],
           "note": "主の市場は最後の auto の予想の発走前のオッズ(発走の約 65 分前)。α は使わない探索の記録"}
    for market in ("pre", "final"):
        ev, ev1, cnt = assemble(races, preds, meta, fx, market)
        out[market] = {"counts": dict(cnt), **evaluate_all(ev, ev1)}
    (OUT_DIR / "stage_b.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--fix", action="store_true")
    g.add_argument("--set-period", nargs=2, metavar=("START", "END"))
    g.add_argument("--evaluate", action="store_true")
    a = ap.parse_args(argv)
    if a.fix:
        out = run_fix()
        print(json.dumps({k: out[k] for k in ("params_sha256", "check_2024")} | ({"warning": out["warning"]} if "warning" in out else {}),
                         ensure_ascii=False, indent=1))
    elif a.set_period:
        fx = json.loads(FIXED.read_text(encoding="utf-8"))
        print(json.dumps(set_period(a.set_period[0], a.set_period[1], fx["at"]), ensure_ascii=False))
    else:
        out = run_evaluate()
        print(json.dumps({m: out[m]["counts"] for m in ("pre", "final")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
