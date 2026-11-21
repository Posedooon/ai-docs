"""phase323c 血統 × 馬場の表の続き(2) — 強さを回帰で引いて比べる(中央・ダート)。設計 reports/phase323c_strength_adjust_design.md。

測るだけ。phase323・323b の道具・counts・run は変えない(import して呼ぶだけ)。外部アクセスなし。材料は phase323 の部 A のダート。

  uv run python scripts/phase323c_strength_adjust.py --diag   作り物の世界で 4 つの作りの誤りと力(本物の結果は読み込んだ直後に捨てる。1 回だけ)
  uv run python scripts/phase323c_strength_adjust.py --run    候補の作りで本物を 1 回(diag の決めが「進む」で、台帳 6 章の開始の行があるときだけ)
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
import phase323b_strength_strata as b  # noqa: E402  (phase323b。呼ぶだけ)

THIS = Path(__file__).resolve()
OUT_DIR = ROOT / "reports" / "phase323c_logs"
DIAG_JSON, RUN_JSON = OUT_DIR / "diag.json", OUT_DIR / "run.json"
LEDGER_MARK = "phase323c run の開始の行"
DEPS = tuple(dict.fromkeys(("scripts/phase323c_strength_adjust.py",) + b.DEPS))

SURFACE, KIND, ARM = "ダート", "sire", "重不良"
N_W0, N_WK, N_W2 = 400, 400, 100
KAPPA = 0.2
PLANT_PT = 2.0
N_PERM_DIAG, N_PERM_RUN = 200, 2000
FP_MAX, POWER_MIN = 0.05, 0.5
SEED = 3233
ROWS = ("1 phase323 のまま", "2 phase323b のまま", "3 323b で量を 結果−見込み", "4 候補(強さを回帰で引く)")


def log(msg: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


# ---- 本物の結果を捨てる(テスト 2) ---------------------------------------------------------------------------
def strip_outcomes(cols: dict) -> dict:
    """diag は本物の 3着内と量の列を使わない: 読み込んだ直後に捨てる。"""
    out = {k: v for k, v in cols.items() if k not in ("y", "vals")}
    if "y" in out or "vals" in out:
        raise SystemExit("本物の結果の列が残っている")
    return out


# ---- 候補の回帰(テスト 1) ------------------------------------------------------------------------------
def residualize(d: np.ndarray, w: np.ndarray, X: np.ndarray, strata: np.ndarray) -> np.ndarray:
    """層で引いた d を、層で引いた共変量 X に重みつきで当てた残り(Frisch–Waugh)。"""
    dc = b.center_within(d, w, strata)
    Xc = np.column_stack([b.center_within(X[:, j], w, strata) for j in range(X.shape[1])])
    sw = np.sqrt(w)
    beta, *_ = np.linalg.lstsq(Xc * sw[:, None], dc * sw, rcond=None)
    return dc - Xc @ beta


# ---- 材料の形 ----------------------------------------------------------------------------------------------
def structure(cols: dict, births: dict) -> dict:
    """ダートの走の列と、馬の中の差を作れる馬の固定の形(世界によらない)。"""
    m = cols["surface"] == SURFACE
    S = {k: cols[k][m] for k in ("hid", KIND, "g4", "band", "e", "race")}
    S["race"] = np.unique(S["race"], return_inverse=True)[1]
    wet, good = t.arm_masks(S["g4"], ARM)
    S["wet"], S["good"] = wet, good
    use = (wet | good) & (S[KIND] != "") & (S["hid"] != "")
    uh, hinv_u = np.unique(S["hid"][use], return_inverse=True)
    nw = np.bincount(hinv_u, weights=wet[use].astype(float), minlength=len(uh))
    ng = np.bincount(hinv_u, weights=good[use].astype(float), minlength=len(uh))
    both = (nw > 0) & (ng > 0)
    keep_h = np.flatnonzero(both)
    remap = np.full(len(uh), -1)
    remap[keep_h] = np.arange(len(keep_h))
    rows = np.flatnonzero(use)
    hrow = remap[hinv_u]
    ok = hrow >= 0
    S["rows"], S["hrow"] = rows[ok], hrow[ok]
    H = len(keep_h)
    S["H"], S["nw"], S["ng"] = H, nw[both], ng[both]
    S["w"] = 1.0 / (1.0 / S["nw"] + 1.0 / S["ng"])
    S["hid_h"] = uh[keep_h]
    first = np.full(H, -1)
    first[S["hrow"][::-1]] = S["rows"][::-1]
    S["par_h"] = S[KIND][first]
    S["up"], S["pi"] = np.unique(S["par_h"], return_inverse=True)
    S["sel"] = np.bincount(S["pi"], minlength=len(S["up"])) >= t.MIN_TABLE["A"]
    # 主な距離帯・生まれ年・強さ
    rw = S["rows"]
    ub, bi = np.unique(S["band"][rw], return_inverse=True)
    cnt = np.bincount(S["hrow"] * len(ub) + bi, minlength=H * len(ub)).reshape(H, len(ub))
    band_h = ub[np.argmax(cnt, axis=1)]
    birth = np.array([births.get(h, "?") for h in S["hid_h"]])
    S["strata1"] = b.make_strata(birth, band_h, None)
    gw = S["good"][rw]
    e = S["e"][rw]
    S["s_good"] = np.bincount(S["hrow"], weights=np.where(gw, e, 0.0), minlength=H) / S["ng"]
    ew = np.bincount(S["hrow"], weights=np.where(~gw, e, 0.0), minlength=H) / S["nw"]
    S["egap"] = ew - S["s_good"]
    # 全部の走(稍重を含むその芝ダの走)の見込みの平均
    allm = (S["hid"] != "")
    ua, ai = np.unique(S["hid"][allm], return_inverse=True)
    s_all_u = np.bincount(ai, weights=S["e"][allm]) / np.bincount(ai)
    S["s_all"] = s_all_u[np.searchsorted(ua, S["hid_h"])]
    S["sband"] = b.strength_band(S["s_good"])
    S["strata2"] = b.make_strata(birth, band_h, S["sband"])
    S["X4"] = np.column_stack([S["s_all"], S["s_all"] ** 2, S["egap"]])
    # 作り物の「本当の強さ」の信頼度(e だけ。走を日付の順に交互に 2 つ)
    order = np.lexsort((S["race"][allm], ai))
    half = np.zeros(len(order), dtype=int)
    prev, r = -1, 0
    for j in order:
        r = r + 1 if ai[j] == prev else 0
        prev = ai[j]
        half[j] = r % 2
    m0 = np.bincount(ai[half == 0], weights=S["e"][allm][half == 0], minlength=len(ua)) / np.maximum(np.bincount(ai[half == 0], minlength=len(ua)), 1)
    n1 = np.bincount(ai[half == 1], minlength=len(ua))
    m1 = np.bincount(ai[half == 1], weights=S["e"][allm][half == 1], minlength=len(ua)) / np.maximum(n1, 1)
    two = n1 > 0
    rh = float(np.corrcoef(m0[two], m1[two])[0, 1])
    S["reliability"] = 2 * rh / (1 + rh)
    # 全部の馬(その芝ダ)の本当の強さ T の材料(父の平均へ寄せる。世界ごとに作る)
    par_a = np.full(len(ua), "", dtype=object)
    par_a[ai] = S[KIND][allm]
    _up_a, pa = np.unique(par_a.astype(str), return_inverse=True)
    msire = np.bincount(pa, weights=s_all_u) / np.bincount(pa)
    S.update({"allm": allm, "ai": ai, "ua_n": len(ua), "pa": pa, "m_u": msire[pa], "dev_u": s_all_u - msire[pa],
              "u_sd": 0.5 * float(np.std(msire)), "hid_h_pos": np.searchsorted(ua, S["hid_h"])})
    S["sire_row"] = np.unique(S[KIND], return_inverse=True)[1]
    return S


def covariates(S: dict, e_world: np.ndarray) -> np.ndarray:
    """候補の共変量(全部の走の見込みの平均・その 2 乗・道悪 − 良の見込みの差)を、その世界の見込みで作る。"""
    allm, ai = S["allm"], S["ai"]
    s_all = (np.bincount(ai, weights=e_world[allm], minlength=S["ua_n"]) / np.bincount(ai, minlength=S["ua_n"]))[S["hid_h_pos"]]
    rw = S["rows"]
    gw = S["good"][rw]
    e = e_world[rw]
    sg = np.bincount(S["hrow"], weights=np.where(gw, e, 0.0), minlength=S["H"]) / S["ng"]
    sw = np.bincount(S["hrow"], weights=np.where(~gw, e, 0.0), minlength=S["H"]) / S["nw"]
    return np.column_stack([s_all, s_all ** 2, sw - sg])


def strength_row(S: dict, variant: str, rng) -> np.ndarray:
    """作り物の本当の強さ T(走ごと、平均を引いた値)。r・0.5r・r + 父の単位のずれ u。"""
    r = S["reliability"] * (0.5 if variant == "half" else 1.0)
    T_u = S["m_u"] + r * S["dev_u"]
    if variant == "u":
        T_u = T_u + rng.normal(0.0, S["u_sd"], S["pa"].max() + 1)[S["pa"]]
    out = np.zeros(len(S["hid"]))
    out[S["allm"]] = T_u[S["ai"]] - T_u.mean()
    return out


def horse_d(S: dict, v: np.ndarray) -> np.ndarray:
    rw = S["rows"]
    wet = S["wet"][rw]
    sw = np.bincount(S["hrow"], weights=np.where(wet, v[rw], 0.0), minlength=S["H"])
    sg = np.bincount(S["hrow"], weights=np.where(~wet, v[rw], 0.0), minlength=S["H"])
    return sw / S["nw"] - sg / S["ng"]


def d_of(S: dict, row: int, d_raw: np.ndarray, d_ye: np.ndarray, X4: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """作り row の (比べる量, 付け替えの層)。X4 はその世界の候補の共変量(無ければ本物の見込みの物)。"""
    w = S["w"]
    if row == 0:
        return t.center(d_raw, w), S["strata1"]
    if row == 1:
        return b.remove_slope(d_raw, w, S["s_good"], S["strata2"], S["sband"]), S["strata2"]
    if row == 2:
        return b.remove_slope(d_ye, w, S["s_good"], S["strata2"], S["sband"]), S["strata2"]
    return residualize(d_raw, w, S["X4"] if X4 is None else X4, S["strata1"]), S["strata1"]


def fast_perm(pi: np.ndarray, strata: np.ndarray, base: np.ndarray, rng) -> np.ndarray:
    """phase323 の permute_labels と同じ付け替え(同じ層の中で一様)を速く: 層の番号 + 乱数で並べる。"""
    order = np.argsort(strata + rng.random(len(pi)))
    out = np.empty_like(pi)
    out[base] = pi[order]
    return out


def over_null(S: dict, d: np.ndarray, perms: list[np.ndarray]) -> tuple[bool, float]:
    nm = len(S["up"])
    st = t.stat_of(S["pi"], d, S["w"], nm, S["sel"])
    null = np.array([t.stat_of(q, d, S["w"], nm, S["sel"]) for q in perms])
    return bool(st > float(np.nanpercentile(null, 97.5))), t.tau_pt(st)


WORLDS = (("W0", N_W0), ("Wk+r", N_WK), ("Wk-r", N_WK), ("Wk+half", N_WK), ("Wk-half", N_WK), ("Wk+u", N_WK), ("Wk-u", N_WK),
          ("W2", N_W2), ("W2h", N_W2))


def world_p(S: dict, kind: str, rng) -> tuple[np.ndarray, np.ndarray]:
    """(結果の確率, その世界の市場の見込み)。"""
    e = S["e"]
    if kind == "W0":
        return e, e
    if kind.startswith("Wk"):
        sign = 1.0 if kind[2] == "+" else -1.0
        return e + np.where(S["wet"], sign * KAPPA * strength_row(S, kind[3:], rng), 0.0), e
    delta = rng.normal(0.0, PLANT_PT / 100.0, S["sire_row"].max() + 1)[S["sire_row"]]
    p = e + np.where(S["wet"], delta, 0.0)
    if kind == "W2h":
        return p, np.clip(e + np.where(S["wet"], 0.5 * delta, 0.0), 0.001, 0.999)
    return p, e


def run_diag(off_hours: bool) -> None:
    t.once_guard(DIAG_JSON)
    res = guards(off_hours)
    t0 = time.time()
    A, births, info = b.load()
    cols = strip_outcomes(A["cols"])
    del A
    S = structure(cols, births)
    log(f"形: 馬 {S['H']}・父(30 頭以上){int(S['sel'].sum())}・層 {S['strata1'].max() + 1}/{S['strata2'].max() + 1}・信頼度 {S['reliability']:.3f}")
    rng = np.random.default_rng(SEED)
    base = {k: np.argsort(S[k], kind="stable") for k in ("strata1", "strata2")}
    plan = list(WORLDS)
    tally = {w: {r: [] for r in range(4)} for w, _n in plan}
    for wname, n in plan:
        for i in range(n):
            p, e_world = world_p(S, wname, rng)
            ys = (rng.random(len(p)) < np.clip(p, 0.001, 0.999)).astype(float)
            d_raw = horse_d(S, ys - t.race_mean(S["race"], ys))
            d_ye = horse_d(S, ys - e_world)
            X4 = covariates(S, e_world) if wname == "W2h" else None
            perms = {k: [fast_perm(S["pi"], S[k], base[k], rng) for _ in range(N_PERM_DIAG)] for k in ("strata1", "strata2")}
            for r in range(4):
                d, sk = d_of(S, r, d_raw, d_ye, X4)
                key = "strata1" if sk is S["strata1"] else "strata2"
                tally[wname][r].append(over_null(S, d, perms[key]))
            if (i + 1) % 50 == 0:
                log(f"{wname} {i + 1}/{n}: " + " / ".join(f"{r + 1}:{np.mean([x[0] for x in tally[wname][r]]):.3f}" for r in range(4)))
    table = {wname: {ROWS[r]: {"share_over_null": round(float(np.mean([x[0] for x in v])), 4), "n": len(v),
                               "tau_median_pt": round(float(np.nanmedian([x[1] for x in v])), 3)} for r, v in rows.items()}
             for wname, rows in tally.items()}
    r1_w0 = table["W0"][ROWS[0]]["share_over_null"]
    c = {w: table[w][ROWS[3]]["share_over_null"] for w, _n in WORLDS}
    fp_worlds = [w for w, _n in WORLDS if not w.startswith("W2")]
    if r1_w0 > FP_MAX:
        decision = "止める(phase323 の作りも差の無い世界で 5% を越える。phase323 のダートの読み直しが要る)"
    elif all(c[w] <= FP_MAX for w in fp_worlds) and c["W2"] >= POWER_MIN and c["W2h"] >= POWER_MIN:
        decision = "進む"
    else:
        decision = "止める(候補が線を通らない)"
    out = {"made_at": datetime.now().isoformat(timespec="seconds"), "deps_sha256": deps_sha(), "resources": res,
           "inputs": {k: info[k] for k in ("runs_sha256", "p3_sha256", "runs_kept")},
           "shape": {"horses": int(S["H"]), "parents_sel": int(S["sel"].sum()), "strata1": int(S["strata1"].max() + 1),
                     "strata2": int(S["strata2"].max() + 1), "reliability": round(S["reliability"], 4)},
           "table": table, "decision": decision,
           "note": "本物の 3着内・量の列は読み込んだ直後に捨てた。結果は作り物の世界だけ。", "runtime_sec": round(time.time() - t0, 1)}
    log(f"diag.json sha256 {write_json(DIAG_JSON, out)}・決め: {decision}")


def run_main(off_hours: bool) -> None:
    t.once_guard(RUN_JSON)
    if not DIAG_JSON.exists():
        raise SystemExit("diag.json が無い(先に --diag)")
    dg = json.loads(DIAG_JSON.read_text(encoding="utf-8"))
    if dg["decision"] != "進む":
        raise SystemExit(f"diag の決めが「進む」でない: {dg['decision']}")
    ledger_guard(t.LEDGER.read_text(encoding="utf-8"))
    if dg["deps_sha256"] != deps_sha():
        raise SystemExit("道具か使うコードが diag の時と違う")
    res = guards(off_hours)
    t0 = time.time()
    A, births, info = b.load()
    if any(info[k] != dg["inputs"][k] for k in dg["inputs"]):
        raise SystemExit("部 A の材料が diag の時と違う")
    names, _b = t.load_horse_master()
    cols = A["cols"]
    S = structure(strip_outcomes(cols), births)
    m = cols["surface"] == SURFACE
    v = cols["vals"][m][:, 0]                                   # 成績そのもの(本物)
    d = residualize(horse_d(S, v), S["w"], S["X4"], S["strata1"])
    rng = np.random.default_rng(SEED + 1)
    nm = len(S["up"])
    st = t.stat_of(S["pi"], d, S["w"], nm, S["sel"])
    null = t.null_stats(S["pi"], d, S["w"], nm, S["sel"], N_PERM_RUN, rng, S["strata1"])
    q = float(np.nanpercentile(null, 97.5))
    main = {"tau_pt": round(t.tau_pt(st), 3), "tau2_raw": st, "null_q975_pt": round(t.tau_pt(q), 3),
            "p_null": round(float(np.mean(null >= st)), 4), "over_null": bool(st > q),
            "replication": t.replication(S["hid_h"], S["pi"], d, S["w"], nm, rng)}
    reading = ("産駒の強さ(と道悪の走の相手の強さ)を回帰で引いても、父によって道悪の差が変わる向き" if main["over_null"]
               else "父による違いは、産駒の強さの違いと分けられない")
    rows = []
    if main["over_null"]:
        dp, vp, mm = t.parent_sums(S["pi"], d, S["w"], nm)
        for j in np.flatnonzero(S["sel"]):
            se = math.sqrt(vp[j]) if np.isfinite(vp[j]) else float("nan")
            rows.append({"name": names.get(str(S["up"][j]), "?"), "horses_both": int(mm[j]),
                         "d": [round(dp[j] * 100, 2), round((dp[j] - 1.96 * se) * 100, 2), round((dp[j] + 1.96 * se) * 100, 2)]})
        rows.sort(key=lambda x: -x["d"][0])
    out = {"made_at": datetime.now().isoformat(timespec="seconds"), "deps_sha256": deps_sha(), "resources": res,
           "diag_sha256": t.g294.sha_file(DIAG_JSON), "main": main, "reading": reading, "table": rows,
           "note": "表の並びは後から並べた物(越えたときだけ)。", "runtime_sec": round(time.time() - t0, 1)}
    log(f"run.json sha256 {write_json(RUN_JSON, out)}・{reading}・{main}")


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


def main() -> None:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--diag", action="store_true")
    g.add_argument("--run", action="store_true")
    ap.add_argument("--off-hours", action="store_true")
    a = ap.parse_args()
    if a.diag:
        run_diag(a.off_hours)
    else:
        run_main(a.off_hours)


if __name__ == "__main__":
    main()
