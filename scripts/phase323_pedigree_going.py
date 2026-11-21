"""phase323 血統 × 馬場の表(中央)。設計 reports/phase323_pedigree_going_table_design.md(v0.4)。

測るだけ。cli.py・model*.py・model_v2.json・phase294/275/275b の道具・凍結・画面は変えない(import して呼ぶだけ)。
外部アクセスなし。2024-03-30 以降(予想2 の学び・2025・取り置きの 2026-01〜09)は開かない(phase294 の check_hi が止める)。

- 部 A: 2012-01-01〜2024-03-29 の中央の平地(phase294 の load_ai_inputs。ユーザー 11/21「よい」= 古い年を使う)。
  市場 = phase294 の物差し(確定単勝 → 3着内、2016〜2019 で当てた物)。fit.json の p3_sha256 と一致しなければ止まる。
- 部 B: 2022-01-01〜2024-03-29 の phase275 の評価の行(phase294.base_eval)。市場2 = 10 分前の単勝 + 複勝、予想2 = 凍結の係数。記述だけ。
- 量(走ごと): 成績そのもの = y − そのレースの 3着内の頭数 ÷ 出走頭数、オッズとの差 = y − 市場の見込み、予想2 との差 = y − 予想2。
- 馬の中の差: その芝ダで良と重・不良の両方を走った馬だけ、d_h = 重・不良の平均 − 良の平均。父の d = d_h の重みつき平均
  (重み 1/(1/n_重不良 + 1/n_良))、その芝ダの全部の馬の同じ平均を引いて中心化。父の d の幅は重みつきの残差から。
- 判定の量 = 父の散らばり τ² の 0 で切る前の値(DerSimonian–Laird)。主の帰無 = 父の名札を、同じ生まれ年 × 主な距離帯の馬どうしの中で
  付け替えた 2,000 回の 97.5% 点。全馬で付け替えた帰無も並べる。

  uv run python scripts/phase323_pedigree_going.py --counts   件数・見つけられる差(作り物の結果だけ。本物の成績は出さない。1 回だけ)
  uv run python scripts/phase323_pedigree_going.py --run      表と読み(1 回だけ。台帳 6 章の開始の行が要る)
  --off-hours を付けると土日・21:30〜07:30 でも動かす(ユーザーの指示のときだけ。夜はパドックの夜の処理を STOP で止めておく)。
"""
from __future__ import annotations

import argparse
import json
import math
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

import phase294_going_ai as g294  # noqa: E402  (phase294。呼ぶだけ)

THIS = Path(__file__).resolve()
OUT_DIR = ROOT / "reports" / "phase323_logs"
COUNTS_JSON, RUN_JSON = OUT_DIR / "counts.json", OUT_DIR / "run.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
LEDGER_CH6 = "## 6. 表示が登録"
LEDGER_MARK = "phase323 run の開始の行"
FIT294 = ROOT / "reports" / "phase294_logs" / "fit.json"
DEPS = tuple(dict.fromkeys(("scripts/phase323_pedigree_going.py",) + g294.DEPS))

# ---- 窓と数(設計 1〜3 章。run の前に固定) ----------------------------------------------------------------
A_WINDOW = (g294.OLD_LOAD[0], g294.LOAD_HI)   # 2012-01-01〜2024-03-29
B_WINDOW = g294.EVAL                          # 2022-01-01〜2024-03-29
SURFACES = ("芝", "ダート")
GOING4 = ("良", "稍重", "重", "不良")
GOOD = ("良",)
WET_MAIN = ("重", "不良")                     # 主の道悪(10/09 ユーザーの固定。稍重は入れない)
ARMS = {"重不良": WET_MAIN, "稍重": ("稍重",), "重": ("重",), "不良": ("不良",)}
KINDS = ("sire", "dam")                       # 父・母父
MIN_TABLE = {"A": 30, "B": 15}                # 父ごとの表・散らばりに使う父(馬の中の差を作れる馬の数)
MIN_HALF = 15                                 # 再現に使う父(両方の半分でこの頭数以上)
N_PERM, N_BOOT = 2000, 2000
PLANTS_PT = (0.0, 1.0, 2.0, 3.0)              # 見つけられる差(作り物の結果に植える父ごとの差の大きさ)
N_WORLDS, N_PERM_SIM = 40, 200
READ_TAU_PT = 2.0                             # 越える割合が 50% に届く差がこれを越えたら「読めない」
LINE_PT = 1.0                                 # 札の線と同じ 1 ポイント
SEED = 323


def log(msg: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


# ---- 馬場の区分(テスト 1) -------------------------------------------------------------------------------
def going4(cond: str | None) -> str | None:
    """DB の馬場を 良・稍重・重・不良 に。「稍」は稍重。それ以外は欠け。"""
    if cond is None:
        return None
    c = str(cond).strip()
    if c in ("稍", "稍重"):
        return "稍重"
    return c if c in GOING4 else None


def arm_masks(g4: np.ndarray, arm: str) -> tuple[np.ndarray, np.ndarray]:
    """(道悪の側, 良の側) の行の印。主の道悪 = 重・不良。"""
    return np.isin(g4, ARMS[arm]), np.isin(g4, GOOD)


# ---- 馬の中の差(テスト 2) -------------------------------------------------------------------------------
def horse_cells(hid: np.ndarray, par: np.ndarray, wet: np.ndarray, good: np.ndarray, vals: np.ndarray,
                band: np.ndarray | None = None) -> dict:
    """走の列 → 馬ごとの d_h(道悪の平均 − 良の平均)と重み。両方を走った馬で、父の分かる馬だけ。
    vals は (走, 量)。par は走ごとの父(同じ馬で違えば止まる)。band があれば馬ごとの一番多い距離帯も返す。"""
    keep = (wet | good) & (par != "") & (hid != "")
    hid, par, wet, vals = hid[keep], par[keep], wet[keep], vals[keep]
    uh, inv = np.unique(hid, return_inverse=True)
    first = np.full(len(uh), -1)
    first[inv[::-1]] = np.arange(len(inv))[::-1]
    hp = par[first]
    if np.any(hp[inv] != par):
        raise SystemExit("同じ馬に父が 2 つある")
    nw = np.bincount(inv, weights=wet.astype(float), minlength=len(uh))
    ng = np.bincount(inv, weights=(~wet).astype(float), minlength=len(uh))
    both = (nw > 0) & (ng > 0)
    K = vals.shape[1]
    d = np.zeros((len(uh), K))
    for k in range(K):
        sw = np.bincount(inv, weights=np.where(wet, vals[:, k], 0.0), minlength=len(uh))
        sg = np.bincount(inv, weights=np.where(~wet, vals[:, k], 0.0), minlength=len(uh))
        with np.errstate(invalid="ignore", divide="ignore"):
            d[:, k] = sw / nw - sg / ng
    w = np.zeros(len(uh))
    w[both] = 1.0 / (1.0 / nw[both] + 1.0 / ng[both])
    out = {"hid": uh[both], "par": hp[both], "d": d[both], "w": w[both], "nw": nw[both], "ng": ng[both]}
    if band is not None:
        ub, bi = np.unique(band[keep], return_inverse=True)
        cnt = np.bincount(inv * len(ub) + bi, minlength=len(uh) * len(ub)).reshape(len(uh), len(ub))
        out["band"] = ub[np.argmax(cnt, axis=1)][both]
    return out


def center(d: np.ndarray, w: np.ndarray) -> np.ndarray:
    return d - float(np.sum(w * d) / np.sum(w))


def parent_sums(pi: np.ndarray, d: np.ndarray, w: np.ndarray, n_par: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """父ごとの d(重みつき平均)・その分散(重みつきの残差から。馬 1 頭を 1 つとして数える)・馬の数。"""
    m = np.bincount(pi, minlength=n_par).astype(float)
    sw = np.bincount(pi, weights=w, minlength=n_par)
    swd = np.bincount(pi, weights=w * d, minlength=n_par)
    sw2 = np.bincount(pi, weights=w * w, minlength=n_par)
    sw2d = np.bincount(pi, weights=w * w * d, minlength=n_par)
    sw2d2 = np.bincount(pi, weights=w * w * d * d, minlength=n_par)
    with np.errstate(invalid="ignore", divide="ignore"):
        dp = swd / sw
        ss = sw2d2 - 2 * dp * sw2d + dp * dp * sw2
        vp = np.where(m > 1, m / (m - 1) * ss / (sw * sw), np.nan)
    return dp, vp, m


def tau2_raw(dp: np.ndarray, vp: np.ndarray) -> float:
    """父ごとの d の、偶然の振れを越える散らばり τ²(DerSimonian–Laird、0 で切る前の値)。判定はこの値で比べる。"""
    ok = np.isfinite(dp) & np.isfinite(vp)
    dp, vp = dp[ok], np.maximum(vp[ok], 1e-12)
    if len(dp) < 3:
        return float("nan")
    wi = 1.0 / vp
    mu = np.sum(wi * dp) / np.sum(wi)
    Q = float(np.sum(wi * (dp - mu) ** 2))
    c = float(np.sum(wi) - np.sum(wi * wi) / np.sum(wi))
    return (Q - (len(dp) - 1)) / c


def tau_pt(t2: float) -> float:
    return math.sqrt(max(0.0, t2)) * 100 if np.isfinite(t2) else float("nan")


def stat_of(pi: np.ndarray, d: np.ndarray, w: np.ndarray, n_par: int, sel: np.ndarray) -> float:
    dp, vp, _m = parent_sums(pi, d, w, n_par)
    return tau2_raw(dp[sel], vp[sel])


# ---- 帰無の付け替え(テスト 4) ------------------------------------------------------------------------------
def permute_labels(pi: np.ndarray, rng: np.random.Generator, strata: np.ndarray | None = None) -> np.ndarray:
    """父の名札を馬ごとに付け替える(馬の d_h・重みは動かさない。父ごとの馬の数は保つ)。
    strata があれば、同じ層(生まれ年 × 主な距離帯)の馬どうしの中だけで付け替える。"""
    if strata is None:
        return rng.permutation(pi)
    base = np.argsort(strata, kind="stable")
    order = np.lexsort((rng.random(len(pi)), strata))
    out = np.empty_like(pi)
    out[base] = pi[order]
    return out


def null_stats(pi, d, w, n_par, sel, n, rng, strata=None) -> np.ndarray:
    return np.array([stat_of(permute_labels(pi, rng, strata), d, w, n_par, sel) for _ in range(n)])


def boot_tau(pi: np.ndarray, d: np.ndarray, w: np.ndarray, n_par: int, sel: np.ndarray, n: int, rng) -> list[float]:
    """父を引き直す 95% の幅(参考、τ のポイント)。"""
    dp, vp, _m = parent_sums(pi, d, w, n_par)
    dp, vp = dp[sel], vp[sel]
    idx = np.arange(len(dp))
    out = np.array([tau_pt(tau2_raw(dp[j], vp[j])) for j in (rng.choice(idx, len(idx)) for _ in range(n))])
    return [round(float(np.nanpercentile(out, 2.5)), 3), round(float(np.nanpercentile(out, 97.5)), 3)]


# ---- 再現(テスト 3) ------------------------------------------------------------------------------------
def halves(hid: np.ndarray, pi: np.ndarray) -> np.ndarray:
    """馬の単位で 2 つに分ける: 父ごとに馬 ID の順で交互に 0・1(1 頭の全走は片側だけ)。hid・pi は馬ごとの列。"""
    order = np.lexsort((hid, pi))
    rank = np.zeros(len(hid), dtype=int)
    prev, r = None, 0
    for j in order:
        r = r + 1 if pi[j] == prev else 0
        prev = pi[j]
        rank[j] = r
    return rank % 2


def replication(hid, pi, d, w, n_par, rng) -> dict:
    half = halves(hid, pi)
    res = []
    for h in (0, 1):
        m = half == h
        res.append(parent_sums(pi[m], center(d[m], w[m]), w[m], n_par))
    sel = (res[0][2] >= MIN_HALF) & (res[1][2] >= MIN_HALF)
    a, b = res[0][0][sel], res[1][0][sel]
    if len(a) < 5:
        return {"parents": int(len(a)), "r": None, "ci95": None}
    r = float(np.corrcoef(a, b)[0, 1])
    idx = np.arange(len(a))
    bs = [np.corrcoef(a[j], b[j])[0, 1] for j in (rng.choice(idx, len(idx)) for _ in range(N_BOOT))]
    return {"parents": int(len(a)), "r": round(r, 4), "ci95": [round(float(np.nanpercentile(bs, 2.5)), 4),
                                                             round(float(np.nanpercentile(bs, 97.5)), 4)]}


# ---- 守り(テスト 5) ------------------------------------------------------------------------------------
def ledger_guard(text: str) -> None:
    at6 = text.find(LEDGER_CH6)
    n_all, n6 = text.count(LEDGER_MARK), (text[at6:].count(LEDGER_MARK) if at6 >= 0 else 0)
    if not (n_all == 1 and n6 == 1):
        raise SystemExit(f"台帳 6 章に「{LEDGER_MARK}」がちょうど 1 つでない(6 章 {n6}・全体 {n_all})")


def once_guard(path: Path) -> None:
    if Path(path).exists():
        raise SystemExit(f"{Path(path).name} がある。この段は 1 回だけ")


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
    bad = g294.mg.freeze_mismatches()
    if bad:
        raise SystemExit(f"凍結のハッシュが違う: {bad}")
    if g294.JV_LOCK.exists():
        raise SystemExit(f"JV-Link の lock がある({g294.JV_LOCK.name})。取得中なので DB を開かない")
    return g286.resource_guard(off_hours)


def deps_sha() -> dict:
    return {d: g294.sha_file(ROOT / d) for d in DEPS}


def write_json(path: Path, obj) -> str:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tmp = Path(path).with_suffix(".json.tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=g294.p._json_default), encoding="utf-8")
    tmp.replace(path)
    return g294.sha_file(path)


# ---- 読み込み ----------------------------------------------------------------------------------------------
def load_conditions(lo: str, hi: str) -> dict:
    """race_id → (芝ダ, 良・稍重・重・不良, 距離帯)。2019 年までは古い DB、2020 年からは keiba_jv.db。"""
    g294.check_hi(hi)
    out = {}
    for path, a, b in ((g294.OLD_DB, lo, min(hi, g294.OLD_LOAD[1])), (g294.JV_DB, max(lo, g294.NEW_LOAD[0]), hi)):
        if a > b:
            continue
        conn = g294.ro(path)
        try:
            for rid, surf, cond, dist in conn.execute("SELECT race_id, surface, track_condition, distance_m FROM races "
                                                      "WHERE date BETWEEN ? AND ? AND surface IN ('芝', 'ダート')", (a, b)):
                out[rid] = (surf, going4(cond), str(g294.p.dist_band(dist)))
        finally:
            conn.close()
    return out


def load_horse_master() -> tuple[dict, dict]:
    """(父・母父の id → 名前, 馬 → 生まれ年)。keiba_jv.db の horses_jv。"""
    conn = g294.ro(g294.JV_DB)
    try:
        names, births = {}, {}
        for h, bd, s, sn, ds, dn in conn.execute("SELECT horse_id, birth_date, sire_id, sire, damsire_id, damsire FROM horses_jv"):
            births[str(h)] = str(bd)[:4] if bd else "?"
            for i, n in ((s, sn), (ds, dn)):
                k = g294.p.pid(i)
                if k and n and k not in names:
                    names[k] = str(n).strip()
        return names, births
    finally:
        conn.close()


def race_mean(race: np.ndarray, y: np.ndarray) -> np.ndarray:
    n = np.bincount(race).astype(float)
    s = np.bincount(race, weights=y)
    return (s / n)[race]


def part_a() -> dict:
    """部 A の走の列(市場の見込みのあるレースだけ。どの量も同じ行)。"""
    R, runs, info = g294.load_ai_inputs()
    mraces = g294.market_races(R, runs)
    p3, minfo = g294.fit_market(mraces, len(runs["y"]))
    fit = json.loads(FIT294.read_text(encoding="utf-8"))
    p3_sha = g294.sha_arr(p3)
    if fit["p3_sha256"] != p3_sha or fit["inputs"]["runs_sha256"] != info["runs_sha256"]:
        raise SystemExit("部 A の材料か市場の見込みが phase294 の fit.json の時と違う")
    cond = load_conditions(*A_WINDOW)
    race = runs["race"]
    rid = np.array([R["rids"][g] for g in race])
    y = runs["y"]
    sc = [cond.get(r, (None, None, None)) for r in rid]
    g3_check = Counter()
    for (s, g4, _b), g3 in zip(sc, (R["g3"][g] for g in race)):
        same = (g4 is None and g3 is None) or (g4 in WET_MAIN and g3 == "重不良") or g4 == g3
        g3_check["same" if same else "diff"] += 1
    if g3_check["diff"]:
        raise SystemExit(f"馬場の区分が phase294 の 3 区分と食い違う行がある: {g3_check['diff']}")
    raw = y - race_mean(race, y)
    cols = {"rid": rid, "hid": np.array([h or "" for h in runs["hid"]]), "sire": np.array([s or "" for s in runs["sire"]]),
            "dam": np.array([s or "" for s in runs["dam"]]), "surface": np.array([s or "" for s, _g, _b in sc]),
            "g4": np.array([g or "" for _s, g, _b in sc]), "band": np.array([b or "" for _s, _g, b in sc]), "y": y, "e": p3,
            "vals": np.column_stack([raw, y - p3]), "race": race}
    keep = np.isfinite(p3) & np.isin(cols["surface"], SURFACES)
    cols = {k: v[keep] for k, v in cols.items()}
    return {"cols": cols, "measures": ("raw", "mkt"), "info": {**info, "market": minfo, "p3_sha256": p3_sha,
                                                                "runs_kept": int(keep.sum()), "going_check": dict(g3_check)}}


def part_b(parents: dict) -> dict:
    """部 B の走の列(phase275 の評価の行)。記述だけ(部 A の確かめには使わない)。"""
    B = g294.base_eval(payouts=False)
    D = B["D"]
    E, P = D["E"], D["P"]
    y = np.asarray(B["y"], dtype=float)
    e_v2 = np.asarray(E["a"], dtype=float)
    e_mkt = 1.0 / (1.0 + np.exp(-np.asarray(B["S"]["mkt"]["outer"], dtype=float)))
    gid = np.asarray(E["gid"])
    rid = np.array([E["rids"][g] for g in gid])
    bad = [d for d in E["race_dates"] if not (B_WINDOW[0] <= d <= B_WINDOW[1])]
    if bad:
        raise SystemExit(f"部 B の行に窓の外がある: {min(bad)}〜{max(bad)}")
    cond = load_conditions(*B_WINDOW)
    hid = np.array([str(P["hid"][i]) if P["hid"][i] else "" for i in E["pidx"]])
    sd = [parents.get(h) or (None, None) for h in hid]
    sc = [cond.get(r, (None, None, None)) for r in rid]
    raw = y - race_mean(gid, y)
    cols = {"rid": rid, "hid": hid, "sire": np.array([s or "" for s, _ in sd]), "dam": np.array([d or "" for _, d in sd]),
            "surface": np.array([s or "" for s, _g, _b in sc]), "g4": np.array([g or "" for _s, g, _b in sc]),
            "band": np.array([b or "" for _s, _g, b in sc]), "y": y, "e": e_v2,
            "vals": np.column_stack([raw, y - e_mkt, y - e_v2]), "race": gid}
    keep = np.isin(cols["surface"], SURFACES)
    cols = {k: v[keep] for k, v in cols.items()}
    keys = g294.p.sha_lines(f"{r}:{n}" for r, n in zip(rid, np.asarray(E["num"])))
    return {"cols": cols, "measures": ("raw", "mkt2", "v2"),
            "info": {"eval_races": len(E["rids"]), "eval_horses": int(len(y)), "eval_keys_sha256": keys,
                     "a_prob_sha256": g294.sha_arr(e_v2), "mkt_sha256": g294.sha_arr(e_mkt), "runs_kept": int(keep.sum())}}


# ---- 1 つのマス(部・父母父・芝ダ・道悪の側) ------------------------------------------------------------------
def cell_inputs(cols: dict, kind: str, surface: str, arm: str, births: dict) -> dict | None:
    m = cols["surface"] == surface
    wet, good = arm_masks(cols["g4"][m], arm)
    hc = horse_cells(cols["hid"][m], cols[kind][m], wet, good, cols["vals"][m], cols["band"][m])
    if not len(hc["hid"]):
        return None
    up, pi = np.unique(hc["par"], return_inverse=True)
    birth = np.array([births.get(h, "?") for h in hc["hid"]])
    strata = np.unique(np.char.add(np.char.add(birth, "|"), hc["band"].astype(str)), return_inverse=True)[1]
    return {**hc, "up": up, "pi": pi, "strata": strata, "birth_unknown": int((birth == "?").sum())}


def count_cell(cols: dict, kind: str, surface: str, arm: str, min_table: int, births: dict) -> dict:
    c = cell_inputs(cols, kind, surface, arm, births)
    if c is None:
        return {"horses": 0}
    m = np.bincount(c["pi"], minlength=len(c["up"]))
    half = halves(c["hid"], c["pi"])
    m0, m1 = (np.bincount(c["pi"][half == h], minlength=len(c["up"])) for h in (0, 1))
    return {"horses": int(len(c["hid"])), "parents": int(len(c["up"])), "parents_table": int((m >= min_table).sum()),
            "parents_half": int(((m0 >= MIN_HALF) & (m1 >= MIN_HALF)).sum()), "strata": int(c["strata"].max() + 1),
            "birth_unknown": c["birth_unknown"], "runs_wet": int(c["nw"].sum()), "runs_good": int(c["ng"].sum())}


def detectability(cols: dict, surface: str, measure: str, min_table: int, births: dict, rng) -> dict:
    """作り物の結果(y* を見込み e から引く。本物の結果は使わない)に、父ごとの差を道悪の走へ植えて、層の中で付け替えた
    帰無の 97.5% 点を越える割合。"""
    m = cols["surface"] == surface
    hid, par, g4, e, race, band = (cols[k][m] for k in ("hid", "sire", "g4", "e", "race", "band"))
    race = np.unique(race, return_inverse=True)[1]
    wet, good = arm_masks(g4, "重不良")
    up, ppi = np.unique(par, return_inverse=True)
    out = {}
    for tp in PLANTS_PT:
        hits, taus = 0, []
        for _ in range(N_WORLDS):
            delta = rng.normal(0.0, tp / 100.0, len(up))
            pstar = np.clip(e + np.where(wet, delta[ppi], 0.0), 0.001, 0.999)
            ys = (rng.random(len(e)) < pstar).astype(float)
            v = ys - race_mean(race, ys) if measure == "raw" else ys - e
            hc = horse_cells(hid, par, wet, good, v[:, None], band)
            u2, pi = np.unique(hc["par"], return_inverse=True)
            birth = np.array([births.get(h, "?") for h in hc["hid"]])
            strata = np.unique(np.char.add(np.char.add(birth, "|"), hc["band"].astype(str)), return_inverse=True)[1]
            d = center(hc["d"][:, 0], hc["w"])
            sel = np.bincount(pi, minlength=len(u2)) >= min_table
            t = stat_of(pi, d, hc["w"], len(u2), sel)
            q = float(np.nanpercentile(null_stats(pi, d, hc["w"], len(u2), sel, N_PERM_SIM, rng, strata), 97.5))
            hits += int(t > q)
            taus.append(tau_pt(t))
        out[f"{tp:g}pt"] = {"share_over_null": round(hits / N_WORLDS, 3), "tau_median_pt": round(float(np.nanmedian(taus)), 3)}
    first = next((float(k[:-2]) for k, v in out.items() if float(k[:-2]) > 0 and v["share_over_null"] >= 0.5), None)
    return {"plants": out, "tau_50pct_pt": first, "readable": bool(first is not None and first <= READ_TAU_PT)}


# ---- 段 ---------------------------------------------------------------------------------------------------
def load_parts() -> dict:
    parents = g294.load_parents()
    A = part_a()
    log(f"部 A: 走 {A['info']['runs_kept']}")
    Bp = part_b(parents)
    log(f"部 B: 走 {Bp['info']['runs_kept']}")
    return {"A": A, "B": Bp}


def run_counts(off_hours: bool) -> None:
    once_guard(COUNTS_JSON)
    res = guards(off_hours)
    t0 = time.time()
    parts = load_parts()
    _names, births = load_horse_master()
    rng = np.random.default_rng(SEED)
    counts, det = {}, {}
    for name, part in parts.items():
        cols = part["cols"]
        by_going = Counter(f"{s}・{g or '欠け'}" for s, g in zip(cols["surface"], cols["g4"]))
        counts[name] = {"runs_by_going": dict(sorted(by_going.items())),
                        "cells": {f"{k}・{s}・{a}": count_cell(cols, k, s, a, MIN_TABLE[name], births)
                                  for k in KINDS for s in SURFACES for a in ARMS}}
    for s in SURFACES:
        det[f"A・成績そのもの・{s}"] = detectability(parts["A"]["cols"], s, "raw", MIN_TABLE["A"], births, rng)
        det[f"B・予想2 との差・{s}"] = detectability(parts["B"]["cols"], s, "v2", MIN_TABLE["B"], births, rng)
        log(f"見つけられる差 {s}: A {det[f'A・成績そのもの・{s}']['tau_50pct_pt']}・B {det[f'B・予想2 との差・{s}']['tau_50pct_pt']}")
    out = {"made_at": datetime.now().isoformat(timespec="seconds"), "deps_sha256": deps_sha(), "resources": res,
           "windows": {"A": A_WINDOW, "B": B_WINDOW}, "inputs": {k: v["info"] for k, v in parts.items()},
           "counts": counts, "detectability": det,
           "note": "成績は出さない。見つけられる差は見込みから引いた作り物の結果だけで作った(層の中の付け替えの帰無)。",
           "runtime_sec": round(time.time() - t0, 1)}
    sha = write_json(COUNTS_JSON, out)
    log(f"counts.json sha256 {sha}")


def judge(t: float, null: np.ndarray) -> dict:
    q = float(np.nanpercentile(null, 97.5))
    return {"null_q975_pt": round(tau_pt(q), 3), "p_null": round(float(np.mean(null >= t)), 4), "over_null": bool(t > q)}


def cell_result(part: str, cols: dict, measures: tuple, names: dict, births: dict, kind: str, surface: str, arm: str, rng) -> dict:
    c = cell_inputs(cols, kind, surface, arm, births)
    if c is None:
        return {"horses": 0}
    nm = len(c["up"])
    mcount = np.bincount(c["pi"], minlength=nm)
    sel = mcount >= MIN_TABLE[part]
    ms = (cols["surface"] == surface) & (cols[kind] != "") & (cols["hid"] != "")
    all_h = Counter(par for par, _h in set(zip(cols[kind][ms].tolist(), cols["hid"][ms].tolist())))   # その芝ダを走った馬の数
    res = {"horses": int(len(c["hid"])), "parents": int(sel.sum()), "measures": {}}
    dps = {}
    for k, mname in enumerate(measures):
        d = center(c["d"][:, k], c["w"])
        t = stat_of(c["pi"], d, c["w"], nm, sel)
        res["measures"][mname] = {"tau_pt": round(tau_pt(t), 3), "tau2_raw": t,
                                  "strata_null": judge(t, null_stats(c["pi"], d, c["w"], nm, sel, N_PERM, rng, c["strata"])),
                                  "plain_null": judge(t, null_stats(c["pi"], d, c["w"], nm, sel, N_PERM, rng)),
                                  "boot95_pt": boot_tau(c["pi"], d, c["w"], nm, sel, N_BOOT, rng),
                                  "over_line": bool(tau_pt(t) > LINE_PT),
                                  "replication": replication(c["hid"], c["pi"], d, c["w"], nm, rng)}
        dps[mname] = parent_sums(c["pi"], d, c["w"], nm)
    rows = []
    for j in np.flatnonzero(sel):
        pid = str(c["up"][j])
        row = {"id": pid, "name": names.get(pid, "?"), "horses_both": int(mcount[j]), "horses_all": int(all_h.get(pid, 0))}
        for mname in measures:
            dp, vp, _m = dps[mname]
            se = math.sqrt(vp[j]) if np.isfinite(vp[j]) else float("nan")
            row[mname] = [round(dp[j] * 100, 2), round((dp[j] - 1.96 * se) * 100, 2), round((dp[j] + 1.96 * se) * 100, 2)]
        rows.append(row)
    rows.sort(key=lambda r: -r[measures[0]][0])
    res["table"] = rows
    return res


def going_rates(cols: dict, kind: str, surface: str, ids: list[str]) -> dict:
    """表に載る父の、芝ダ × 馬場ごとの走の数と 3着内率(その父の全部の走。記述)。"""
    m = (cols["surface"] == surface) & np.isin(cols[kind], ids)
    out = {}
    for pid in ids:
        mm = m & (cols[kind] == pid)
        out[pid] = {}
        for g in GOING4:
            sel = mm & (cols["g4"] == g)
            out[pid][g] = [int(sel.sum()), round(float(cols["y"][sel].mean()) * 100, 1) if sel.any() else None]
    return out


def run_main(off_hours: bool) -> None:
    once_guard(RUN_JSON)
    if not COUNTS_JSON.exists():
        raise SystemExit("counts.json が無い(先に --counts)")
    ledger_guard(LEDGER.read_text(encoding="utf-8"))
    cnt = json.loads(COUNTS_JSON.read_text(encoding="utf-8"))
    if cnt["deps_sha256"] != deps_sha():
        raise SystemExit("道具か使うコードが counts の時と違う")
    res = guards(off_hours)
    t0 = time.time()
    parts = load_parts()
    for name in ("A", "B"):
        a, b = parts[name]["info"], cnt["inputs"][name]
        keys = ("runs_sha256", "p3_sha256", "runs_kept") if name == "A" else ("eval_keys_sha256", "a_prob_sha256", "mkt_sha256", "runs_kept")
        if any(a[k] != b[k] for k in keys):
            raise SystemExit(f"部 {name} の材料が counts の時と違う")
    names, births = load_horse_master()
    rng = np.random.default_rng(SEED + 1)
    cells = {}
    for name, part in parts.items():
        for kind in KINDS:
            for s in SURFACES:
                for arm in ARMS:
                    key = f"{name}・{kind}・{s}・{arm}"
                    cells[key] = cell_result(name, part["cols"], part["measures"], names, births, kind, s, arm, rng)
                    if arm == "重不良" and cells[key].get("table"):
                        rates = going_rates(part["cols"], kind, s, [r["id"] for r in cells[key]["table"]])
                        for r in cells[key]["table"]:
                            r["going"] = rates[r["id"]]
                    log(f"{key}: " + ", ".join(f"{m} τ {v['tau_pt']}(層 {v['strata_null']['null_q975_pt']}・全 {v['plain_null']['null_q975_pt']})"
                                                for m, v in cells[key].get("measures", {}).items()))
    main = {s: cells[f"A・sire・{s}・重不良"]["measures"]["raw"] for s in SURFACES}
    reading = {}
    for s, v in main.items():
        if v["strata_null"]["over_null"]:
            reading[s] = "父によって道悪の差が変わる向き"
        elif v["plain_null"]["over_null"]:
            reading[s] = "父と、それに伴う生まれ年・距離で変わる向き"
        else:
            reading[s] = "今回のデータからは差を確認できない"
    b_read = {s: cnt["detectability"][f"B・予想2 との差・{s}"]["readable"] for s in SURFACES}
    out = {"made_at": datetime.now().isoformat(timespec="seconds"), "deps_sha256": deps_sha(), "resources": res,
           "counts_sha256": g294.sha_file(COUNTS_JSON), "main": main, "reading_main": reading, "b_v2_readable": b_read,
           "cells": cells, "note": "表の並びは後から並べた物。表は良と重・不良の両方を走った馬の中の話。部 A のオッズとの差は同じ材料の 3 回目で新しい証拠にならない。",
           "runtime_sec": round(time.time() - t0, 1)}
    sha = write_json(RUN_JSON, out)
    log(f"run.json sha256 {sha}・主 {reading}")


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
