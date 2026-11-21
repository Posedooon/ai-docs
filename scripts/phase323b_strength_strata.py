"""phase323b 血統 × 馬場の表の続き — 産駒の強さの帯をそろえて比べる(中央)。設計 reports/phase323b_strength_strata_design.md。

測るだけ。phase323 の道具(scripts/phase323_pedigree_going.py)・counts・run は変えない(import して呼ぶだけ)。外部アクセスなし。
材料は phase323 の部 A(2012-01-01〜2024-03-29、phase294 の読み込みと物差し)。部 B は使わない。

- 馬の強さ = その芝ダの良の走の、市場の 3着内の見込みの平均(道悪の走の見込み・着順は使わない)。
- 層 = 生まれ年 × 主な距離帯 × 強さの十分位。馬の d_h を層ごとの重みつき平均で引いてから父の散らばり(0 で切る前の τ²)を作り、
  同じ層の中で父の名札を付け替えた 2,000 回の 97.5% 点と比べる。
- 主 = ダート・父・成績そのもの・重・不良。

  uv run python scripts/phase323b_strength_strata.py --counts   件数・見つけられる差(作り物の結果だけ。1 回だけ)
  uv run python scripts/phase323b_strength_strata.py --run      読み(1 回だけ。台帳 6 章の開始の行が要る)
  --off-hours を付けると土日・21:30〜07:30 でも動かす(ユーザーの指示のときだけ)。
"""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase323_pedigree_going as t  # noqa: E402  (phase323。呼ぶだけ)

THIS = Path(__file__).resolve()
OUT_DIR = ROOT / "reports" / "phase323b_logs"
COUNTS_JSON, RUN_JSON = OUT_DIR / "counts.json", OUT_DIR / "run.json"
P323_COUNTS = ROOT / "reports" / "phase323_logs" / "counts.json"
LEDGER_MARK = "phase323b run の開始の行"
DEPS = tuple(dict.fromkeys(("scripts/phase323b_strength_strata.py",) + t.DEPS))

N_BANDS = 10                       # 強さの十分位
MAIN = ("sire", "ダート", "重不良", 0)          # (父母父, 芝ダ, 道悪の側, 量の列 0 = 成績そのもの)
REFS = {"ダート・父・オッズとの差": ("sire", "ダート", "重不良", 1),
        "芝・父・成績そのもの": ("sire", "芝", "重不良", 0),
        "ダート・母父・成績そのもの": ("dam", "ダート", "重不良", 0)}
MIN_PAR = t.MIN_TABLE["A"]         # 30 頭
SEED = 3232


def log(msg: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


# ---- 強さと層(テスト 1・2) -----------------------------------------------------------------------------
def horse_strength(hid: np.ndarray, g4: np.ndarray, e: np.ndarray, horses: np.ndarray) -> np.ndarray:
    """馬ごとの強さ = 良の走の市場の見込みの平均(道悪の走は使わない)。horses の並びで返す(良の走が無ければ nan)。"""
    good = np.isin(g4, t.GOOD) & np.isfinite(e) & (hid != "")
    uh, inv = np.unique(hid[good], return_inverse=True)
    mean = np.bincount(inv, weights=e[good], minlength=len(uh)) / np.bincount(inv, minlength=len(uh))
    j = np.searchsorted(uh, horses)
    ok = (j < len(uh)) & (uh[np.minimum(j, len(uh) - 1)] == horses)
    return np.where(ok, mean[np.minimum(j, len(uh) - 1)], np.nan)


def strength_band(s: np.ndarray, n: int = N_BANDS) -> np.ndarray:
    """強さの n 等分(馬の数で)。"""
    edges = np.nanquantile(s, np.linspace(0, 1, n + 1)[1:-1])
    return np.searchsorted(edges, s, side="right")


def make_strata(birth: np.ndarray, band: np.ndarray, sband: np.ndarray | None) -> np.ndarray:
    key = np.char.add(np.char.add(birth.astype(str), "|"), band.astype(str))
    if sband is not None:
        key = np.char.add(np.char.add(key, "|"), sband.astype(str))
    return np.unique(key, return_inverse=True)[1]


def center_within(d: np.ndarray, w: np.ndarray, strata: np.ndarray) -> np.ndarray:
    """層ごとの重みつき平均を引く(層の中の差だけにする)。"""
    n = strata.max() + 1
    mu = np.bincount(strata, weights=w * d, minlength=n) / np.bincount(strata, weights=w, minlength=n)
    return d - mu[strata]


def remove_slope(d: np.ndarray, w: np.ndarray, s: np.ndarray, strata: np.ndarray, sband: np.ndarray) -> np.ndarray:
    """層の中に残る強さの傾きを引く: 層で引いた d を、層で引いた強さに、強さの帯ごとの傾き(重みつき)で当てて残りを返す。"""
    dc, sc = center_within(d, w, strata), center_within(s, w, strata)
    nb = sband.max() + 1
    num = np.bincount(sband, weights=w * sc * dc, minlength=nb)
    den = np.bincount(sband, weights=w * sc * sc, minlength=nb)
    beta = np.where(den > 0, num / np.where(den > 0, den, 1.0), 0.0)
    return dc - beta[sband] * sc


def cell(cols: dict, births: dict, kind: str, surface: str, arm: str, k: int, with_strength: bool = True,
         vals: np.ndarray | None = None) -> dict:
    """1 つのマスの馬の列。with_strength = 強さの帯を層に入れ、帯の中の傾きも引く(設計 1 章)。外すと phase323 の層のまま。
    vals を渡すと cols["vals"] の代わりに使う(釣り合いの表で見込み・日付を量にするとき)。"""
    m = cols["surface"] == surface
    wet, good = t.arm_masks(cols["g4"][m], arm)
    v = (cols["vals"] if vals is None else vals)[m]
    hc = t.horse_cells(cols["hid"][m], cols[kind][m], wet, good, v, cols["band"][m])
    s = horse_strength(cols["hid"][m], cols["g4"][m], cols["e"][m], hc["hid"])
    if np.any(~np.isfinite(s)):
        raise SystemExit(f"強さが作れない馬がいる({int((~np.isfinite(s)).sum())} 頭)")
    sb = strength_band(s)
    birth = np.array([births.get(h, "?") for h in hc["hid"]])
    strata = make_strata(birth, hc["band"], sb if with_strength else None)
    up, pi = np.unique(hc["par"], return_inverse=True)
    d = remove_slope(hc["d"][:, k], hc["w"], s, strata, sb) if with_strength else center_within(hc["d"][:, k], hc["w"], strata)
    sel = np.bincount(pi, minlength=len(up)) >= MIN_PAR
    return {"hid": hc["hid"], "up": up, "pi": pi, "d": d, "w": hc["w"], "strata": strata, "sel": sel, "strength": s,
            "nw": hc["nw"], "ng": hc["ng"]}


def effective(c: dict) -> dict:
    """2 頭以上の父がいる層の馬の数(1 つの父だけの層は、層で引くと情報が 0 になる)。"""
    ns = c["strata"].max() + 1
    pairs = np.unique(c["strata"] * (len(c["up"]) + 1) + c["pi"])
    n_par = np.bincount(pairs // (len(c["up"]) + 1), minlength=ns)
    eff = n_par[c["strata"]] >= 2
    size = np.bincount(c["strata"], minlength=ns)
    sel_par = c["sel"][c["pi"]]
    return {"strata": int(ns), "strata_horses_median": float(np.median(size)), "horses_effective": int(eff.sum()),
            "horses_effective_sel": int((eff & sel_par).sum()), "horses_sel": int(sel_par.sum()), "parents_sel": int(c["sel"].sum())}


def judge(c: dict, n_perm: int, rng) -> dict:
    nm = len(c["up"])
    st = t.stat_of(c["pi"], c["d"], c["w"], nm, c["sel"])
    null = t.null_stats(c["pi"], c["d"], c["w"], nm, c["sel"], n_perm, rng, c["strata"])
    q = float(np.nanpercentile(null, 97.5))
    return {"tau_pt": round(t.tau_pt(st), 3), "tau2_raw": st, "null_q975_pt": round(t.tau_pt(q), 3),
            "p_null": round(float(np.mean(null >= st)), 4), "over_null": bool(st > q)}


# ---- 守り(テスト 3) ------------------------------------------------------------------------------------
def ledger_guard(text: str) -> None:
    at6 = text.find(t.LEDGER_CH6)
    n_all, n6 = text.count(LEDGER_MARK), (text[at6:].count(LEDGER_MARK) if at6 >= 0 else 0)
    if not (n_all == 1 and n6 == 1):
        raise SystemExit(f"台帳 6 章に「{LEDGER_MARK}」がちょうど 1 つでない(6 章 {n6}・全体 {n_all})")


def git_clean() -> None:
    rel = THIS.relative_to(ROOT).as_posix()
    tracked = subprocess.run(["git", "ls-files", "--error-unmatch", "--", rel], cwd=ROOT, capture_output=True, text=True).returncode == 0
    dirty = subprocess.run(["git", "status", "--porcelain", "--", *DEPS, "src", "config"], cwd=ROOT, capture_output=True,
                           text=True).stdout.strip()
    if not tracked or dirty:
        raise SystemExit(f"道具か使うコードにコミットしていない変更がある:\n{dirty or rel + ' が git に無い'}")


def guards(off_hours: bool) -> dict:
    import phase286_going as g286

    git_clean()
    bad = t.g294.mg.freeze_mismatches()
    if bad:
        raise SystemExit(f"凍結のハッシュが違う: {bad}")
    if t.g294.JV_LOCK.exists():
        raise SystemExit("JV-Link の lock がある。取得中なので DB を開かない")
    return g286.resource_guard(off_hours)


def deps_sha() -> dict:
    return {d: t.g294.sha_file(ROOT / d) for d in DEPS}


def write_json(path: Path, obj) -> str:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tmp = Path(path).with_suffix(".json.tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=t.g294.p._json_default), encoding="utf-8")
    tmp.replace(path)
    return t.g294.sha_file(path)


# ---- 作り物の世界(本物の結果は使わない。設計 2 章) ---------------------------------------------------------------
KAPPAS = (0.1, 0.2)                # 強さ × 馬場だけの世界: 道悪の走で 見込み + κ ×(その馬の全部の走の見込みの平均 − 全体の平均)
FP_MAX = 0.05                      # 父ごとの差 0 の世界で「越えた」と出る割合の線(run の前に固定)


def _sim_inputs(cols: dict) -> dict:
    kind, surface, arm, _k = MAIN
    m = cols["surface"] == surface
    hid, par, g4, e, race, band = (cols[x][m] for x in ("hid", kind, "g4", "e", "race", "band"))
    wet, _good = t.arm_masks(g4, arm)
    uh, hinv = np.unique(hid, return_inverse=True)
    s_all = (np.bincount(hinv, weights=e) / np.bincount(hinv))[hinv]          # 道悪の走も含めた見込みの平均(作り物の「本当の強さ」)
    return {"kind": kind, "surface": surface, "arm": arm, "hid": hid, "par": par, "g4": g4, "e": e, "band": band, "wet": wet,
            "race": np.unique(race, return_inverse=True)[1], "s_all": s_all - s_all.mean()}


def _world_over(S: dict, births: dict, p: np.ndarray, rng, with_strength: bool = True) -> tuple[bool, float]:
    ys = (rng.random(len(p)) < np.clip(p, 0.001, 0.999)).astype(float)
    sim = {"surface": np.full(len(p), S["surface"]), "g4": S["g4"], "hid": S["hid"], S["kind"]: S["par"], "band": S["band"],
           "e": S["e"], "vals": (ys - t.race_mean(S["race"], ys))[:, None]}
    c = cell(sim, births, S["kind"], S["surface"], S["arm"], 0, with_strength)
    st = t.stat_of(c["pi"], c["d"], c["w"], len(c["up"]), c["sel"])
    q = float(np.nanpercentile(t.null_stats(c["pi"], c["d"], c["w"], len(c["up"]), c["sel"], t.N_PERM_SIM, rng, c["strata"]), 97.5))
    return bool(st > q), t.tau_pt(st)


def detectability(cols: dict, births: dict, rng) -> dict:
    """父ごとの差を道悪の走へ植えた世界で、この作り(強さの帯を入れた層・帯の中の傾き)が帰無を越える割合。"""
    S = _sim_inputs(cols)
    up, ppi = np.unique(S["par"], return_inverse=True)
    out = {}
    for tp in t.PLANTS_PT:
        res = [_world_over(S, births, S["e"] + np.where(S["wet"], rng.normal(0.0, tp / 100.0, len(up))[ppi], 0.0), rng)
               for _ in range(t.N_WORLDS)]
        out[f"{tp:g}pt"] = {"share_over_null": round(float(np.mean([r[0] for r in res])), 3),
                            "tau_median_pt": round(float(np.nanmedian([r[1] for r in res])), 3)}
    first = next((float(k[:-2]) for k, v in out.items() if float(k[:-2]) > 0 and v["share_over_null"] >= 0.5), None)
    return {"plants": out, "tau_50pct_pt": first, "power_ok": bool(first is not None and first <= t.READ_TAU_PT)}


def false_positive(cols: dict, births: dict, rng) -> dict:
    """父ごとの差は無いが強い馬ほど道悪で上がる(下がる)世界で、「越えた」と出る割合。強さの帯を外した作りも並べる。"""
    S = _sim_inputs(cols)
    out = {}
    for kap in KAPPAS:
        for sign in (1, -1):
            p = S["e"] + np.where(S["wet"], sign * kap * S["s_all"], 0.0)
            new = [_world_over(S, births, p, rng, True)[0] for _ in range(t.N_WORLDS)]
            old = [_world_over(S, births, p, rng, False)[0] for _ in range(t.N_WORLDS // 4)]
            out[f"κ{sign * kap:+g}"] = {"share_over_new": round(float(np.mean(new)), 3), "share_over_old": round(float(np.mean(old)), 3)}
    return {"worlds": out, "fp_ok": bool(all(v["share_over_new"] <= FP_MAX for v in out.values()))}


def balance(cols: dict, births: dict, dates: np.ndarray, rng) -> dict:
    """結果を使わない釣り合い: 父ごとに、馬の中の「道悪の走 − 良の走」の(市場の見込み・走った時期)が偶然より大きく違うか。"""
    kind, surface, arm, _k = MAIN
    vals = np.column_stack([cols["e"], dates])
    out = {}
    for k, name in ((0, "見込みの差(pt)"), (1, "時期の差(年)")):
        c = cell(cols, births, kind, surface, arm, k, True, vals)
        r = judge(c, t.N_PERM, rng)
        scale = 100.0 if k == 0 else 1.0
        r["tau"] = round(t.tau_pt(r["tau2_raw"]) / 100.0 * scale, 4)
        out[name] = r
    return {"cells": out, "differs": bool(any(v["p_null"] < 0.025 for v in out.values()))}


# ---- 段 ---------------------------------------------------------------------------------------------------
def load_dates(rids: np.ndarray) -> np.ndarray:
    """走ごとの日付を年の小数に(2019 年までは古い DB、2020 年からは keiba_jv.db)。"""
    t.g294.check_hi(t.A_WINDOW[1])
    dmap = {}
    for path in (t.g294.OLD_DB, t.g294.JV_DB):
        conn = t.g294.ro(path)
        try:
            for rid, d in conn.execute("SELECT race_id, date FROM races WHERE date BETWEEN ? AND ?", t.A_WINDOW):
                dmap[rid] = d
        finally:
            conn.close()
    ds = [dmap.get(r) for r in rids]
    if any(d is None for d in ds):
        raise SystemExit("日付の無い走がある")
    return np.array([int(d[:4]) + (int(d[5:7]) - 1) / 12 + (int(d[8:10]) - 1) / 365 for d in ds])


def load() -> tuple[dict, dict, dict]:
    A = t.part_a()
    ref = json.loads(P323_COUNTS.read_text(encoding="utf-8"))["inputs"]["A"]
    if any(A["info"][k] != ref[k] for k in ("runs_sha256", "p3_sha256", "runs_kept")):
        raise SystemExit("部 A の材料が phase323 の counts の時と違う")
    _names, births = t.load_horse_master()
    return A, births, A["info"]


def run_counts(off_hours: bool) -> None:
    t.once_guard(COUNTS_JSON)
    res = guards(off_hours)
    t0 = time.time()
    A, births, info = load()
    cols = A["cols"]
    cells = {}
    for name, spec in {"主": MAIN, **REFS}.items():
        c = cell(cols, births, *spec)
        cells[name] = {"horses": int(len(c["hid"])), **effective(c),
                       "strength_range": [round(float(np.min(c["strength"])), 4), round(float(np.max(c["strength"])), 4)],
                       "good_runs_median": float(np.median(c["ng"]))}
    log(f"層: {cells['主']}")
    rng = np.random.default_rng(SEED)
    det = detectability(cols, births, rng)
    log(f"見つけられる差(主): {det}")
    fp = false_positive(cols, births, rng)
    log(f"差 0 で強さ × 馬場だけの世界: {fp}")
    bal = balance(cols, births, load_dates(cols["rid"]), rng)
    log(f"釣り合い: {bal}")
    out = {"made_at": datetime.now().isoformat(timespec="seconds"), "deps_sha256": deps_sha(), "resources": res,
           "inputs": {k: info[k] for k in ("runs_sha256", "p3_sha256", "runs_kept")}, "cells": cells,
           "detectability": det, "false_positive": fp, "balance": bal,
           "note": "成績は出さない。見つけられる差・差 0 の世界は見込みから引いた作り物の結果だけで作った。釣り合いは見込みと日付だけ。",
           "runtime_sec": round(time.time() - t0, 1)}
    log(f"counts.json sha256 {write_json(COUNTS_JSON, out)}")


def run_main(off_hours: bool) -> None:
    t.once_guard(RUN_JSON)
    if not COUNTS_JSON.exists():
        raise SystemExit("counts.json が無い(先に --counts)")
    ledger_guard(t.LEDGER.read_text(encoding="utf-8"))
    cnt = json.loads(COUNTS_JSON.read_text(encoding="utf-8"))
    if cnt["deps_sha256"] != deps_sha():
        raise SystemExit("道具か使うコードが counts の時と違う")
    res = guards(off_hours)
    t0 = time.time()
    A, births, info = load()
    if any(info[k] != cnt["inputs"][k] for k in cnt["inputs"]):
        raise SystemExit("部 A の材料が counts の時と違う")
    names, _b = t.load_horse_master()
    cols = A["cols"]
    rng = np.random.default_rng(SEED + 1)
    out_cells = {}
    for name, spec in {"主": MAIN, **REFS}.items():
        c = cell(cols, births, *spec)
        r = judge(c, t.N_PERM, rng)
        r["replication"] = t.replication(c["hid"], c["pi"], c["d"], c["w"], len(c["up"]), rng)
        r["parents"] = int(c["sel"].sum())
        r["horses"] = int(len(c["hid"]))
        if name == "主":
            dp, vp, mm = t.parent_sums(c["pi"], c["d"], c["w"], len(c["up"]))
            rows = []
            for j in np.flatnonzero(c["sel"]):
                se = math.sqrt(vp[j]) if np.isfinite(vp[j]) else float("nan")
                rows.append({"id": str(c["up"][j]), "name": names.get(str(c["up"][j]), "?"), "horses_both": int(mm[j]),
                             "d": [round(dp[j] * 100, 2), round((dp[j] - 1.96 * se) * 100, 2), round((dp[j] + 1.96 * se) * 100, 2)]})
            rows.sort(key=lambda x: -x["d"][0])
            r["table"] = rows
        out_cells[name] = r
        log(f"{name}: τ {r['tau_pt']}(帰無 {r['null_q975_pt']}、p {r['p_null']})・再現 {r['replication']}")
    main = out_cells["主"]
    if not cnt["false_positive"]["fp_ok"]:
        reading = "この作りでは強さの帯の違いと分けきれない(読めない)"
    elif not cnt["detectability"]["power_ok"]:
        reading = "この数では読めない(見つけられる差が 2pt を越える)"
    elif main["over_null"]:
        reading = "産駒の強さの帯をそろえても、父によって道悪の差が変わる向き"
        if cnt["balance"]["differs"]:
            reading += "(ただし父ごとに道悪の走の時期か相手の強さが違い、それが混ざりうる)"
    else:
        reading = "父による違いは、産駒の強さの帯の違いと分けられない(強さをそろえると確認できない)"
    out = {"made_at": datetime.now().isoformat(timespec="seconds"), "deps_sha256": deps_sha(), "resources": res,
           "counts_sha256": t.g294.sha_file(COUNTS_JSON), "reading_main": reading, "cells": out_cells,
           "note": "表の並びは後から並べた物。名前は主が帰無を越えたときだけ出す。参考のマスは読みに使わない。",
           "runtime_sec": round(time.time() - t0, 1)}
    log(f"run.json sha256 {write_json(RUN_JSON, out)}・主: {reading}")


def main() -> None:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--counts", action="store_true")
    g.add_argument("--run", action="store_true")
    ap.add_argument("--off-hours", action="store_true")
    a = ap.parse_args()
    if a.counts:
        run_counts(a.off_hours)
    else:
        run_main(a.off_hours)


if __name__ == "__main__":
    main()
