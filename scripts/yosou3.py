"""phase268 予想3(人気との差のモデル)の件数・1 回だけの run(設計 reports/phase268_central_yosou3_design.md 1.3〜1.6・2 章)。

  uv run python scripts/yosou3.py counts   件数と材料の欠けだけ(答え = 3着内と払戻を作らない。何度でも)→ reports/phase268_logs/counts.json
  uv run python scripts/yosou3.py run      1 回だけ。run.json があれば止まる・台帳 6 章に開始の行が無ければ止まる・コードが counts の時と
                                           違えば止まる・件数と指紋が counts と違えば止まる → run.json(門を全部通れば model_candidate.json も)

- 期間(案 a、ユーザーの決定 11/11、研究方針 15.6): 学ぶ 2022〜2024(木の本数は 2024-07〜12 で決める)、選ぶ 2025。
  2025 年は発走 60 分前以前のオッズ・結果の表(3着内の答えと、後のレースの過去走の材料)・確定の複勝払戻だけを読む。
- 試す本数 8(格子 6 + 市場の見込みだけ + 新しい材料なしの木)。選ぶ規則 = 選ぶ年の 3着内の対数損失(2 値)が最小。
- 門(run の前に固定): 0 = 最小が比べる相手なら出さない / 1 = 対数損失の差(予想3 − 市場の見込み)の区間の上端 < 0 /
  2 = 予想3 の見込みの 8 等分の群の 実際 ÷ 見込み が全部 0.85〜1.15 / 3 = 来そう・来にくいの群で 実際 ÷ 予想3 が 0.85〜1.15 かつ
  実際 − 市場の見込み の向きが言葉と同じ / 4 = 90・120 分前のオッズでも 2・3 を満たす。
- どの DB にも書かない。書くのは reports/phase268_logs/ だけ。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import yosou3_features as yf  # noqa: E402
import yosou3_model as ym  # noqa: E402

THIS = Path(__file__).resolve()
LOGS = ROOT / "reports" / "phase268_logs"
COUNTS, OUT, CANDIDATE = LOGS / "counts.json", LOGS / "run.json", LOGS / "model_candidate.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
LEDGER_MARK = "phase268 run の開始の行"
DEPS = ("scripts/yosou3.py", "scripts/yosou3_features.py", "scripts/yosou3_model.py", "scripts/h014_training_explore.py",
        "scripts/phase214_sale_price.py", "scripts/site_race_level.py", "config/race_level.json", "src/keiba_ai/market_d.py",
        "src/keiba_ai/model_v2.py", "scripts/jvodds/db.py", "scripts/phase206_nar_tree_display.py", "scripts/site_nar_value.py",
        "scripts/nar_market_base.py", "scripts/train_nar.py")
PARTS = {"fit": yf.FIT, "val": yf.VAL, "select": yf.SELECT}
GATE_BAND = (0.85, 1.15)
POP_BANDS = (("1", 1, 1), ("2-3", 2, 3), ("4-7", 4, 7), ("8+", 8, 99))


def sha_file(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def deps_sha() -> dict:
    return {d: sha_file(ROOT / d) for d in DEPS}


def part_of(d: str) -> str | None:
    for k, p in PARTS.items():
        if yf.in_period(d, p):
            return k
    return None


def fingerprint(rids: list[str]) -> str:
    return hashlib.sha256("\n".join(sorted(rids)).encode("utf-8")).hexdigest()


def log(msg: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


# ---- 件数(答えを作らない) ------------------------------------------------------------------------------
def summarize_inputs(data: dict) -> dict:
    """レースの数・オッズの欠け・材料の欠けの割合(期間ごと)。y・払戻は見ない。"""
    out: dict = {"why_load": data["why"], "parts": {}}
    for part in PARTS:
        races = [x for x in data["races"] if part_of(x.date) == part]
        reasons = {str(t): dict(Counter(x.snaps[t][2] for x in races)) for t in (yf.T_MAIN, *yf.T_ALT)}
        arrs = {t: [a for a in (yf.race_arrays(x, t) for x in races) if a is not None] for t in (yf.T_MAIN, *yf.T_ALT)}
        main = arrs[yf.T_MAIN]
        X = np.vstack([a["X"] for a in main]) if main else np.zeros((0, len(yf.FEATURES)))
        miss = {f: round(float(np.isnan(X[:, i]).mean()), 4) if len(X) else None for i, f in enumerate(yf.FEATURES)}
        out["parts"][part] = {"period": list(PARTS[part]), "races_loaded": len(races),
                              "races_with_arrays": {str(t): len(v) for t, v in arrs.items()},
                              "horses_main": int(len(X)), "odds_reasons": reasons, "missing_share_main": miss,
                              "fingerprint_main": fingerprint([a["rid"] for a in main])}
    return out


def cmd_counts() -> None:
    t0 = time.time()
    data = yf.load_learning(results=False, log=log)
    res = {"made_at": datetime.now().astimezone().isoformat(timespec="seconds"), "deps_sha256": deps_sha(), "db": data["db"],
           "n_rows": data["n_rows"], "level_config_sha": data["level_config_sha"], "sale_meta": data["sale_meta"],
           "features": list(yf.FEATURES), "new_features": list(yf.NEW), **summarize_inputs(data),
           "runtime_sec": round(time.time() - t0, 1),
           "note": "答え(3着内)と払戻は作っていない。過去走の材料として着順・タイム・通過順を読む(研究方針 15.6)。"}
    LOGS.mkdir(parents=True, exist_ok=True)
    COUNTS.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    for part, v in res["parts"].items():
        log(f"{part}: レース {v['races_loaded']}・60 分前で使える {v['races_with_arrays'][str(yf.T_MAIN)]}・馬 {v['horses_main']}"
            f"・オッズ {v['odds_reasons'][str(yf.T_MAIN)]}")
    log(f"counts.json(sha256 {sha_file(COUNTS)[:12]})")


# ---- run(1 回だけ) ---------------------------------------------------------------------------------------
def guard_run() -> dict:
    if OUT.exists():
        raise SystemExit(f"run.json がある({OUT})。run は 1 回だけ")
    if not COUNTS.exists():
        raise SystemExit("counts.json が無い。先に counts")
    dirty = subprocess.run(["git", "status", "--porcelain", "--", *DEPS], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    if dirty:
        raise SystemExit(f"コミットしていない変更がある:\n{dirty}")
    counts = json.loads(COUNTS.read_text(encoding="utf-8"))
    if counts["deps_sha256"] != deps_sha():
        raise SystemExit("コードが counts の時と違う(counts を作り直してから)")
    if LEDGER_MARK not in (LEDGER.read_text(encoding="utf-8") if LEDGER.exists() else ""):
        raise SystemExit(f"台帳 6 章に「{LEDGER_MARK}」が無い")
    return counts


def gain_share(trees: list, names: tuple) -> dict:
    g = np.zeros(len(names))
    for t in trees:
        nd = t._predictors[0][0].nodes
        for gain, fi, leaf in zip(nd["gain"], nd["feature_idx"], nd["is_leaf"]):
            if not leaf:
                g[int(fi)] += float(gain)
    tot = g.sum()
    return {n: round(float(v / tot), 4) for n, v in sorted(zip(names, g), key=lambda kv: -kv[1]) if tot > 0 and v / tot >= 0.005}


def boot(st: dict):
    import nar_market_base as nmb  # 呼ぶだけ(開催日のまとまりのブートストラップ 2,000 回・種 0)

    return nmb.DayBoot(st["dates"])


def per_race(st: dict, v: np.ndarray) -> np.ndarray:
    return np.bincount(st["gid"], weights=v, minlength=len(st["dates"]))


def calib(p: np.ndarray, y: np.ndarray) -> dict:
    import train_nar  # 呼ぶだけ(8 等分の群、見込み 100 以上の群が対象、0.85〜1.15)

    return train_nar.calibration_groups(p, y, groups=8)


def label_table(st: dict, p: np.ndarray, pm: np.ndarray, B) -> dict:
    lab = ym.labels(p, pm)
    out = {}
    eight = (st["n"] >= 8)[st["gid"]]
    for name, k in (("来そう", 1), ("どおり", 0), ("来にくい", -1)):
        m = lab == k
        if not m.any():
            out[name] = {"horses": 0}
            continue
        ones = m.astype(float)
        e = {"horses": int(m.sum()), "actual": round(float(st["y"][m].mean()), 4), "model": round(float(p[m].mean()), 4),
             "market": round(float(pm[m].mean()), 4),
             "actual_over_model": round(float(st["y"][m].sum() / p[m].sum()), 4),
             "actual_over_model_ci": B.ratio_ci(per_race(st, st["y"] * ones), per_race(st, p * ones)),
             "actual_minus_market_pt": round(float((st["y"][m] - pm[m]).mean() * 100), 3)}
        diff = (st["y"] - pm) * ones
        lo, hi = B.ratio_ci(per_race(st, diff), per_race(st, ones))
        e["actual_minus_market_ci_pt"] = [round(lo * 100, 3), round(hi * 100, 3)]
        m8 = m & eight
        if m8.any():
            e["place_roi_8plus"] = round(float(st["place"][m8].sum() / (100.0 * m8.sum())), 4)
            e["place_roi_8plus_ci"] = B.ratio_ci(per_race(st, st["place"] * m8), per_race(st, 100.0 * m8))
            e["horses_8plus"] = int(m8.sum())
        out[name] = e
    return out


def pop_table(st: dict, p: np.ndarray, pm: np.ndarray, pops: np.ndarray) -> dict:
    out = {}
    for name, a, b in POP_BANDS:
        m = (pops >= a) & (pops <= b)
        out[name] = {"horses": int(m.sum()), "actual_over_model": round(float(st["y"][m].sum() / p[m].sum()), 4),
                     "actual_over_market": round(float(st["y"][m].sum() / pm[m].sum()), 4)}
    return out


def gates_23(st: dict, p: np.ndarray, pm: np.ndarray, B) -> dict:
    g2 = calib(p, st["y"])
    lt = label_table(st, p, pm, B)
    ok3 = True
    for name, sign in (("来そう", 1), ("来にくい", -1)):
        e = lt[name]
        if not e.get("horses"):
            ok3 = False
            continue
        ok3 &= GATE_BAND[0] <= e["actual_over_model"] <= GATE_BAND[1] and np.sign(e["actual_minus_market_pt"]) == sign
    return {"gate2": bool(g2["pass"]), "calibration_8": g2, "gate3": bool(ok3), "labels": lt}


def cmd_run() -> None:
    t0 = time.time()
    counts = guard_run()
    data = yf.load_learning(results=True, log=log)
    got = summarize_inputs(data)
    for part in PARTS:
        a, b = counts["parts"][part], got["parts"][part]
        for k in ("races_loaded", "races_with_arrays", "horses_main", "fingerprint_main"):
            if a[k] != b[k]:
                raise SystemExit(f"counts と違う: {part} {k} {a[k]} → {b[k]}")
    arr = {t: {part: [a for a in (yf.race_arrays(x, t) for x in data["races"] if part_of(x.date) == part) if a is not None]
               for part in PARTS} for t in (yf.T_MAIN, *yf.T_ALT)}
    del data
    m60 = arr[yf.T_MAIN]
    st = {k: ym.stack(v) for k, v in m60.items()}
    learn = ym.stack(m60["fit"] + m60["val"])
    ctx_idx = [yf.FEATURES.index(f) for f in yf.CONTEXT]
    log(f"行: fit {len(st['fit']['y'])}・val {len(st['val']['y'])}・select {len(st['select']['y'])}")

    # A) 木の本数を学ぶ期間の中で決める(当てはめ fit、検証 val。市場の見込みも fit だけ)
    knots_a = md_knots(st["fit"]["logq"])
    mk_a = ym.fit_market(ym.market_design(st["fit"], knots_a), st["fit"]["y"])
    s0f, s0v = ym.base_logit(st["fit"], knots_a, mk_a), ym.base_logit(st["val"], knots_a, mk_a)
    val = {"X": st["val"]["X"], "y": st["val"]["y"], "s0": s0v, "gid": st["val"]["gid"], "totals": st["val"]["totals"]}
    val_ctx = {**val, "X": st["val"]["X"][:, ctx_idx]}
    cands = []
    for i, params in enumerate(ym.GRID):
        _trees, info = ym.fit_trees(st["fit"]["X"], st["fit"]["y"], s0f, params, ym.ROUNDS, val=val)
        cands.append({"name": f"grid{i + 1}", "params": params, "cols": "all", **info})
        log(f"A grid{i + 1} {params}: 本数 {info['best_rounds']}・検証 {info['val_ll']}(市場 {info['val_ll_market']})")
    _t, info = ym.fit_trees(st["fit"]["X"][:, ctx_idx], st["fit"]["y"], s0f, ym.CONTEXT_PARAMS, ym.ROUNDS, val=val_ctx)
    cands.append({"name": "context", "params": ym.CONTEXT_PARAMS, "cols": "context", **info})
    log(f"A context: 本数 {info['best_rounds']}・検証 {info['val_ll']}")

    # B) 学ぶ期間の全部で当てはめ直す(市場の見込み・木 n 本)。これが選ぶ年で比べる物
    knots = md_knots(learn["logq"])
    mk = ym.fit_market(ym.market_design(learn, knots), learn["y"])
    s0l = ym.base_logit(learn, knots, mk)
    sel = st["select"]
    s0s = ym.base_logit(sel, knots, mk)
    pm = ym.sigmoid(s0s)
    B = boot(sel)
    ll_m = ym.binary_ll(pm, sel["y"])
    results = [{"name": "market", "ll": round(float(ll_m.mean()), 7)}]
    fitted = {}
    for c in cands:
        cols = slice(None) if c["cols"] == "all" else ctx_idx
        trees, _ = ym.fit_trees(learn["X"][:, cols], learn["y"], s0l, c["params"], c["best_rounds"])
        p = ym.predict({**sel, "X": sel["X"][:, cols]}, s0s, trees)
        ll = ym.binary_ll(p, sel["y"])
        d = ll - ll_m
        results.append({"name": c["name"], "ll": round(float(ll.mean()), 7), "diff_vs_market": round(float(d.mean()), 7),
                        "diff_ci": B.ratio_ci(per_race(sel, d), per_race(sel, np.ones(len(d))))})
        fitted[c["name"]] = (trees, cols, p)
        log(f"B {c['name']}: 選ぶ年 {results[-1]['ll']}(差 {results[-1]['diff_vs_market']} {results[-1]['diff_ci']})")
    best = min(results, key=lambda r: (r["ll"], r["name"]))
    out = {"made_at": datetime.now().astimezone().isoformat(timespec="seconds"), "deps_sha256": deps_sha(),
           "counts_sha256": sha_file(COUNTS), "periods": {"fit": yf.FIT, "val": yf.VAL, "learn": yf.LEARN, "select": yf.SELECT},
           "n_tried": len(results), "candidates_A": cands, "results_select": results, "best": best["name"],
           "rows": {k: int(len(v["y"])) for k, v in st.items()}, "market_model": {"knots": [float(k) for k in knots], **mk}}
    gates = {"gate0": best["name"] not in ("market", "context")}
    if gates["gate0"]:
        trees, cols, p = fitted[best["name"]]
        gates["gate1"] = best["diff_ci"][1] < 0
        g23 = gates_23(sel, p, pm, B)
        gates.update({"gate2": g23["gate2"], "gate3": g23["gate3"]})
        out["select_tables"] = {"calibration_8_model": g23["calibration_8"], "calibration_8_market": calib(pm, sel["y"]),
                                "labels": g23["labels"], "pop_bands": pop_table(sel, p, pm, pops_of(m60["select"])),
                                "gain_share": gain_share(trees, yf.FEATURES), "context_ll": next(r for r in results if r["name"] == "context")}
        g4 = {}
        for t in yf.T_ALT:
            sa = ym.stack(arr[t]["select"])
            s0a = ym.base_logit(sa, knots, mk)
            pa = ym.predict(sa, s0a, trees)
            ga = gates_23(sa, pa, ym.sigmoid(s0a), boot(sa))
            g4[str(t)] = {"gate2": ga["gate2"], "gate3": ga["gate3"], "calibration_8": ga["calibration_8"], "labels": ga["labels"],
                          "horses": int(len(sa["y"]))}
        gates["gate4"] = all(v["gate2"] and v["gate3"] for v in g4.values())
        out["gate4_tables"] = g4
    out["gates"] = gates
    out["display_ok"] = bool(gates.get("gate0") and all(gates.get(k) for k in ("gate1", "gate2", "gate3", "gate4")))
    out["runtime_sec"] = round(time.time() - t0, 1)
    LOGS.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"門 {gates} → 出せる: {out['display_ok']}(run.json sha256 {sha_file(OUT)[:12]})")
    if out["display_ok"]:
        trees, _cols, _p = fitted[best["name"]]
        write_candidate(trees, knots, mk, best, sel)


def md_knots(logq: np.ndarray) -> np.ndarray:
    from keiba_ai import market_d as md

    return md.knots_of([logq])


def pops_of(races: list[dict]) -> np.ndarray:
    out = []
    for r in races:
        order = np.argsort(-r["logq"], kind="stable")
        rank = np.empty(len(order), dtype=int)
        rank[order] = np.arange(1, len(order) + 1)
        out.append(rank)
    return np.concatenate(out)


def write_candidate(trees: list, knots: np.ndarray, mk: dict, best: dict, sel: dict) -> None:
    """門を全部通ったときだけ。サイトに出す前の書き出しの候補(config には書かない)。sklearn の和と JSON の和の差を確かめる。"""
    import sklearn

    art = {"name": "予想3(人気との差のモデル、phase268)", "status": "候補(表示はユーザーの了承の後に config/yosou3_model.json へ)",
           "features": list(yf.FEATURES), "nu": ym.NU, "label_pt": ym.LABEL_PT, "t_main": yf.T_MAIN, "max_age": yf.MAX_AGE,
           "market": {"knots": [float(k) for k in knots], **mk}, "best": best, "learn": list(yf.LEARN), "sklearn": sklearn.__version__,
           "deps_sha256": deps_sha(), "trees": ym.export_trees(trees)}
    d = float(np.abs(ym.json_tree_sum(art, sel["X"]) - ym.tree_sum(trees, sel["X"])).max())
    if d > 1e-9:
        raise RuntimeError(f"書き出した木の和が sklearn と合わない: {d}")
    art["check_max_abs_diff_select"] = d
    CANDIDATE.write_text(json.dumps(art, ensure_ascii=False), encoding="utf-8")
    log(f"model_candidate.json(sha256 {sha_file(CANDIDATE)[:12]}、木 {len(trees)} 本、差 {d})")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("counts", "run"))
    a = ap.parse_args()
    cmd_counts() if a.cmd == "counts" else cmd_run()


if __name__ == "__main__":
    main()
