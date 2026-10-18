"""phase78 騎手補正の仮組み込み実験の段 A(reports/phase78_jockey_trial_plan.md 2・3 章、b7b6fa8)。

- 開発 2021〜2024 での挙動の確認(候補を見つけたデータと重なるので、性能の証拠にしない。計画書 3.4)。
- 土台 M0 = M003 の市場 + v2 の 41(mkt_full)を年の折で当てはめ(m003_group_compare.fit_version をそのまま使う。
  2026-10-18 に記録と完全一致を確認)。騎手全体 A は H036 の jc_all(main)を特徴として足して当てはめ直す。
- 補正の条件は scripts/jockey_lore.py の claims()(R3 は日付の条件を外す、C20 は段 B だけ)。人気・抜けて強い馬は確定オッズ。
- 補正の合成(計画書 3.2): 3着内の加算 → 勝ちの割合 → 勝率の加算。範囲の調整は最後に 1 回(3着内率 [0.001, 0.999]、
  勝率 [0.001, 3着内率]、勝ちの割合を補正した馬は勝率を 3着内率の [0.01, 0.99] 倍に)。レースの中の合計は合わせない。
- 母集団は全腕で共通(M003 の評価の行)。指標は 3着内と勝ちの 2 値の対数損失(×1000/頭)を分けて出す。
- 読み取りだけ・ネットワークなし。1 回だけ(出力があれば止まる)。src・config・scripts に未コミットの変更があれば止まる。

使い方: python scripts/phase78_jockey_trial.py --stage-a(済み) / --stage-a-fix(修正版、1 回だけ)
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import db_window as dw  # noqa: E402
import jockey_lore as jl  # noqa: E402
import m003_group_compare as mg  # noqa: E402

OUT_DIR = ROOT / "reports" / "phase78_logs"
EVAL_YEARS = ("2021", "2022", "2023", "2024")
T3_CLIP = (0.001, 0.999)
W_MIN = 0.001
SHARE_CLIP = (0.01, 0.99)
SCALES = (0.5, 2.0)
A_VARIANT = "main"

# 候補(計画書 2.1・2.2・2.3)。size は pt / 100。kind: top3 / win / winshare。stage_a: 段 A で使うか。
CANDIDATES = {
    # 中心(プラス)
    "R1": {"claim": "C18", "size": 0.033, "kind": "top3", "group": "core+", "stage_a": True},
    "R2": {"claim": "C23a", "size": 0.041, "kind": "win", "group": "core+", "stage_a": True},
    "R3": {"claim": "C04", "size": 0.032, "kind": "top3", "group": "core+", "stage_a": True, "drop_date": True},
    "C06": {"claim": "C06", "size": 0.021, "kind": "top3", "group": "core+", "stage_a": True},
    "C41": {"claim": "C41", "size": 0.010, "kind": "top3", "group": "core+", "stage_a": True},
    # 中心(マイナス)
    "C17": {"claim": "C17", "size": -0.029, "kind": "winshare", "group": "core-", "stage_a": True},
    "C44": {"claim": "C44", "size": -0.022, "kind": "top3", "group": "core-", "stage_a": True},
    "C45": {"claim": "C45", "size": -0.011, "kind": "top3", "group": "core-", "stage_a": True},
    # 拡張
    "C27": {"claim": "C27", "size": 0.023, "kind": "top3", "group": "ext", "stage_a": True},
    "C24": {"claim": "C24", "size": 0.009, "kind": "top3", "group": "ext", "stage_a": True},
    "C08": {"claim": "C08", "size": 0.017, "kind": "top3", "group": "ext", "stage_a": True},
    "C07": {"claim": "C07", "size": 0.010, "kind": "top3", "group": "ext", "stage_a": True},
    "C19": {"claim": "C19", "size": -0.006, "kind": "win", "group": "ext", "stage_a": True},
    "C22": {"claim": "C22", "size": -0.007, "kind": "winshare", "group": "ext", "stage_a": True},
    "C43": {"claim": "C43", "size": -0.013, "kind": "winshare", "group": "ext", "stage_a": True},
    "C20": {"claim": "C20", "size": -0.033, "kind": "winshare", "group": "ext", "stage_a": False},
    # 外から与えた仮説(K2a。+3pt は試験値)
    "H-a": {"claim": None, "size": 0.030, "kind": "top3", "group": "v1", "stage_a": True},
    "H-b": {"claim": None, "size": 0.030, "kind": "top3", "group": "v1", "stage_a": True},
    "H-c": {"claim": None, "size": 0.030, "kind": "top3", "group": "v1", "stage_a": True},
}
CORE_PLUS = [k for k, v in CANDIDATES.items() if v["group"] == "core+"]
CORE_MINUS = [k for k, v in CANDIDATES.items() if v["group"] == "core-"]
EXT = [k for k, v in CANDIDATES.items() if v["group"] == "ext"]
V1 = [k for k, v in CANDIDATES.items() if v["group"] == "v1"]
V1_JOCKEY = {"H-a": "05339", "H-b": "01122", "H-c": "01088"}


class StopError(RuntimeError):
    pass


# ---- 条件(テストあり) --------------------------------------------------------------------
def v1_cond(cid: str):
    """K2a: 障害・新馬は対象外。ルメール = 芝 2000m 以上、三浦 = ダート、川田 = 芝ダを問わず 1600m 以上。"""
    def f(r) -> bool:
        if r.surface not in ("芝", "ダート") or r.debut:
            return False
        if cid == "H-a":
            return r.surface == "芝" and (r.distance or 0) >= 2000
        if cid == "H-b":
            return r.surface == "ダート"
        return (r.distance or 0) >= 1600
    return f


def conditions() -> dict[str, tuple[set, object]]:
    """候補 → (騎手の jockey_id の集合, 条件(jockey_lore.Row → bool))。"""
    claims = {c["id"]: c for c in jl.claims()}
    out = {}
    for cid, spec in CANDIDATES.items():
        if spec["claim"] is None:
            out[cid] = ({V1_JOCKEY[cid]}, v1_cond(cid))
            continue
        c = claims[spec["claim"]]
        if spec.get("drop_date"):  # R3 は jockey_adj と同じく日付を外す(計画書 2.1)
            T = jl.TRACK
            out[cid] = (c["jockeys"], lambda r, T=T: r.ninki and r.track in (T["阪神"], T["京都"], T["中京"]))
        else:
            out[cid] = (c["jockeys"], c["cond"])
    return out


def hits_for(lore_row, conds: dict, cands: list[str]) -> dict[str, bool]:
    if lore_row is None:
        return {c: False for c in cands}
    return {c: (lore_row.jockey in conds[c][0]) and bool(conds[c][1](lore_row)) for c in cands}


# ---- 補正の合成(テストあり) ---------------------------------------------------------------
def compose(t: np.ndarray, w: np.ndarray, d3: np.ndarray, ds: np.ndarray, dw: np.ndarray) -> dict:
    """計画書 3.2。t・w は土台の 3着内率・勝率(馬ごと)。d3・ds・dw は 3着内・勝ちの割合・勝率の補正の和。"""
    s = np.divide(w, t, out=np.zeros_like(w), where=t > 0)
    t_raw = t + d3
    share_adj = ds != 0
    w_raw = np.where(share_adj, t_raw * (s + ds), w) + dw  # 3着内だけの候補は勝率を変えない(上限だけ合わせる)
    # 最後に 1 回だけ範囲を合わせる。補正が当たった馬だけ(補正の無い馬は土台のまま。2026-10-18 の修正版)
    adj = (d3 != 0) | (ds != 0) | (dw != 0)
    t_new = np.where(adj, np.clip(t_raw, *T3_CLIP), t)
    lo = np.where(share_adj, np.maximum(W_MIN, SHARE_CLIP[0] * t_new), W_MIN)
    hi = np.where(share_adj, SHARE_CLIP[1] * t_new, t_new)
    w_new = np.where(adj, np.clip(w_raw, lo, hi), w)
    return {"t": t_new, "w": w_new, "clip_t": int((adj & (t_raw != t_new)).sum()), "clip_w": int((adj & (w_raw != w_new)).sum())}


def deltas(hit_mat: dict[str, np.ndarray], cands: list[str], scale: float, n: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    d3, ds, dw = np.zeros(n), np.zeros(n), np.zeros(n)
    for c in cands:
        spec = CANDIDATES[c]
        v = spec["size"] * scale * hit_mat[c]
        if spec["kind"] == "top3":
            d3 += v
        elif spec["kind"] == "winshare":
            ds += v
        else:
            dw += v
    return d3, ds, dw


# ---- 腕(計画書 3.1。段 A の分) ------------------------------------------------------------
def arms_stage_a() -> dict[str, dict]:
    """腕 → {cands, scale, use_A}。"""
    core = CORE_PLUS + CORE_MINUS
    ext_a = [c for c in EXT if CANDIDATES[c]["stage_a"]]
    a = {"M0": {"cands": [], "scale": 1.0, "use_A": False},
         "M+": {"cands": CORE_PLUS, "scale": 1.0, "use_A": False},
         "M-": {"cands": CORE_MINUS, "scale": 1.0, "use_A": False},
         "M±": {"cands": core, "scale": 1.0, "use_A": False},
         "MA": {"cands": [], "scale": 1.0, "use_A": True},
         "M±A": {"cands": core, "scale": 1.0, "use_A": True},
         "M±ext": {"cands": core + ext_a, "scale": 1.0, "use_A": False},
         "MV1": {"cands": V1, "scale": 1.0, "use_A": False}}
    for c in core + ext_a:
        a[f"only_{c}"] = {"cands": [c], "scale": 1.0, "use_A": False}
    for c in core:
        a[f"drop_{c}"] = {"cands": [x for x in core if x != c], "scale": 1.0, "use_A": False}
    for s in SCALES:
        a[f"M±_x{s}"] = {"cands": core, "scale": s, "use_A": False}
        a[f"M±ext_x{s}"] = {"cands": core + ext_a, "scale": s, "use_A": False}
    return a


# ---- 評価(テストあり。DB を使わない) --------------------------------------------------------
def binary_ll(p, y):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def evaluate(ev: dict, arms: dict, n_boot: int = mg.N_BOOT) -> dict:
    """ev: 馬ごとの配列 {t0, w0, tA, wA, y3, yw, year, date, race, debut, hits{候補: bool 配列}}。"""
    n = len(ev["y3"])
    blocks, nb = mg.day_blocks(list(ev["date"]))
    base_ll3 = binary_ll(ev["t0"], ev["y3"])
    base_llw = binary_ll(ev["w0"], ev["yw"])
    out = {}
    for name, arm in arms.items():
        t, w = (ev["tA"], ev["wA"]) if arm["use_A"] else (ev["t0"], ev["w0"])
        d3, ds, dw = deltas(ev["hits"], arm["cands"], arm["scale"], n)
        r = compose(t, w, d3, ds, dw)
        aff = np.zeros(n, dtype=bool)
        for c in arm["cands"]:
            aff |= ev["hits"][c]
        if arm["use_A"]:
            aff_all = np.ones(n, dtype=bool)
        else:
            aff_all = aff
        d_ll3 = (base_ll3 - binary_ll(r["t"], ev["y3"])) * 1000
        d_llw = (base_llw - binary_ll(r["w"], ev["yw"])) * 1000
        res = {"n_affected": int(aff_all.sum()), "clip_t": r["clip_t"], "clip_w": r["clip_w"]}
        for key, d in (("top3", d_ll3), ("win", d_llw)):
            res[key] = {"all": _boot(d, np.ones(n), blocks, nb, n_boot),
                        "affected": _boot(d * aff_all, aff_all.astype(float), blocks, nb, n_boot) if aff_all.any() else None,
                        "by_year": {y: float(d[ev["year"] == y].mean()) for y in EVAL_YEARS if (ev["year"] == y).any()}}
        res["honmei_changed_races"] = _honmei_changed(ev["race"], ev["t0"], r["t"])
        out[name] = res
    return out


def _boot(num, den, blocks, nb, n_boot):
    if n_boot <= 0:
        return {"est": float(num.sum() / den.sum())}
    b = mg.boot_ratio(num, den, blocks, nb, n_boot=n_boot)
    return {"est": b["est"], "ci95": b["ci95"]}


def _honmei_changed(race: np.ndarray, t0: np.ndarray, t1: np.ndarray) -> int:
    """本命(3着内率の最大)が変わったレースの数。ev の配列はレースごとに続けて並んでいる前提。"""
    if len(race) == 0:
        return 0
    starts = np.flatnonzero(np.r_[True, race[1:] != race[:-1]])
    ends = np.r_[starts[1:], len(race)]
    return int(sum(int(np.argmax(t0[a:b])) != int(np.argmax(t1[a:b])) for a, b in zip(starts, ends)))


def describe_candidates(ev: dict) -> dict:
    """候補ごとの当たり数(年ごと)・向き(実際 − 土台)・重なり。性能ではなく挙動の記述。"""
    out, pairs = {}, Counter()
    cands = [c for c in CANDIDATES if c in ev["hits"]]
    for c in cands:
        h = ev["hits"][c]
        kind = CANDIDATES[c]["kind"]
        p, y = (ev["t0"], ev["y3"]) if kind == "top3" else (ev["w0"], ev["yw"])
        out[c] = {"kind": kind, "size": CANDIDATES[c]["size"], "n": int(h.sum()),
                  "n_by_year": {yy: int(h[ev["year"] == yy].sum()) for yy in EVAL_YEARS},
                  "actual_minus_base": float((y[h] - p[h]).mean()) if h.any() else None,
                  "same_direction": (bool(np.sign((y[h] - p[h]).mean()) == np.sign(CANDIDATES[c]["size"])) if h.any() else None),
                  "debut_races": int((h & ev["debut"]).sum())}
    for i, a in enumerate(cands):
        for b in cands[i + 1:]:
            k = int((ev["hits"][a] & ev["hits"][b]).sum())
            if k:
                pairs[f"{a}&{b}"] = k
    return {"candidates": out, "overlaps": dict(pairs)}


def r2_debut_table(ev: dict, n_boot: int = mg.N_BOOT) -> dict:
    """R2 の新馬だけの別の表(計画書 3.3)。共通の母集団の腕と並べない。"""
    m = ev["debut"]
    if not m.any():
        return {"n_horses": 0}
    sub = {k: (v[m] if isinstance(v, np.ndarray) else v) for k, v in ev.items() if k != "hits"}
    sub["hits"] = {c: h[m] for c, h in ev["hits"].items()}
    res = evaluate(sub, {"only_R2": {"cands": ["R2"], "scale": 1.0, "use_A": False}}, n_boot)["only_R2"]
    return {"n_horses": int(m.sum()), "n_races": int(len(np.unique(sub["race"]))), "only_R2": res}


# ---- 実行(DB を読む) ------------------------------------------------------------------------
def build_eval() -> tuple[dict, dict]:
    import h036_jockey_market_excess as h36
    races, info = h36.screen_races()  # mg.load_races の行 + 人気 + A の jc_all
    by_year = {y: [r for r in races if r["year"] == y] for y in EVAL_YEARS}
    preds0, predsA, calib = {}, {}, {}

    def design_A(race, spec, knots):
        return np.hstack([mg.design(race, spec, knots), race["jcA"][A_VARIANT][:, None]])

    spec = mg.versions()["mkt_full"]
    for name, tr_years, ev_year in mg.folds()[:4]:
        train = [r for r in races if r["year"] in tr_years]
        preds0[ev_year] = mg.fit_version(train, by_year[ev_year], spec)
        predsA[ev_year] = mg.fit_version(train, by_year[ev_year], spec, design_A)
        calib[ev_year] = {"M0": preds0[ev_year]["calib"], "MA": predsA[ev_year]["calib"]}
    conn = dw.load_window("2020-01-01", "2024-12-31")
    meta = {rid: (conds, name) for rid, conds, name in conn.execute("SELECT race_id, conditions, race_name FROM races")}
    jl.WARMUP_END = "2019-12-31"  # この実験では窓の最初から行を作る(jockey_lore のファイルは変えない)
    lore_rows, _ = jl.load(conn)
    conn.close()
    lore = {(r.race_id, r.horse_id): r for r in lore_rows}
    conds = conditions()
    cands = list(CANDIDATES)
    cols = {k: [] for k in ("t0", "w0", "tA", "wA", "y3", "yw", "year", "date", "race", "debut")}
    hits = {c: [] for c in cands}
    missing = Counter()
    for y in EVAL_YEARS:
        for i, r in enumerate(by_year[y]):
            row = r["row"]
            conds_txt, name = meta.get(row.race_id, ("", ""))
            debut = "新馬" in (conds_txt or "") or "新馬" in (name or "")
            for j, k in enumerate(row.keys):
                lr = lore.get((row.race_id, k))
                if lr is None:
                    missing["no_lore_row"] += 1
                h = hits_for(lr, conds, cands)
                for c in cands:
                    hits[c].append(h[c] and CANDIDATES[c]["stage_a"])
                cols["t0"].append(preds0[y]["p3"][i][j])
                cols["w0"].append(preds0[y]["pw"][i][j])
                cols["tA"].append(predsA[y]["p3"][i][j])
                cols["wA"].append(predsA[y]["pw"][i][j])
                cols["y3"].append(r["y"][j])
                cols["yw"].append(r["y_win"][j])
                cols["year"].append(y)
                cols["date"].append(r["date"])
                cols["race"].append(row.race_id)
                cols["debut"].append(debut)
    ev = {k: np.array(v) for k, v in cols.items()}
    ev["hits"] = {c: np.array(v, dtype=bool) for c, v in hits.items()}
    return ev, {"load": info, "calib": calib, "missing": dict(missing)}


def run_stage_a(fix: bool = False) -> dict:
    """fix=True は修正版(勝率の切り詰めを補正した馬だけに。ユーザーの承認 2026-10-18、1 回だけ)。"""
    tag = "trial_a_fix" if fix else "trial_a"
    started, result = OUT_DIR / f"{tag}_started.json", OUT_DIR / f"{tag}.json"
    if started.exists() or result.exists():
        raise StopError(f"{tag} は 1 回だけ({started.name} か {result.name} がある)")
    if fix and not (OUT_DIR / "trial_a.json").exists():
        raise StopError("修正版は最初の段 A(trial_a.json)の後だけ")
    if mg.git_dirty():
        raise StopError("src・config・scripts に未コミットの変更がある")
    bad = mg.freeze_mismatches()
    if bad:
        raise StopError(f"凍結のハッシュが合わない: {bad}")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    started.write_text(json.dumps({"started_at": mg.now_iso(), "commit": mg.git_head()}, ensure_ascii=False), encoding="utf-8")
    t0 = time.monotonic()
    ev, info = build_eval()
    arms = arms_stage_a()
    out = {"started_at": json.loads(started.read_text(encoding="utf-8"))["started_at"], "commit": mg.git_head(),
           "plan": "reports/phase78_jockey_trial_plan.md(b7b6fa8)",
           "note": "段 A は開発期間の挙動の確認。候補を見つけたデータと重なるので性能の証拠にしない(計画書 3.4)"
                   + ("。修正版: 範囲の切り詰めを補正が当たった馬だけに掛ける(最初の版は全馬の勝率を 0.001 で切っていた)" if fix else ""),
           "n_horses": int(len(ev["y3"])), "n_races": int(len(np.unique(ev["race"]))), **info,
           "candidates": describe_candidates(ev), "arms": evaluate(ev, arms), "r2_debut_only": r2_debut_table(ev),
           "elapsed_sec": round(time.monotonic() - t0, 1), "freeze_mismatch_after": mg.freeze_mismatches(),
           "finished_at": mg.now_iso()}
    result.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage-a", action="store_true")
    ap.add_argument("--stage-a-fix", action="store_true", help="修正版を 1 回だけ(trial_a_fix.json)")
    a = ap.parse_args(argv)
    if not (a.stage_a or a.stage_a_fix):
        ap.print_help()
        return 2
    out = run_stage_a(fix=a.stage_a_fix)
    print(json.dumps({k: out[k] for k in ("n_races", "n_horses", "elapsed_sec")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
