"""H016(前走の日の内外の偏りで補正した前走の内容)・H018(前半の位置からの後退)の Stage 1(探索)。

設計: reports/phase67_h016_stage1_and_t6_plan.md(A 章、D 章が優先)。元: phase53 13.2〜13.4、phase58 9章。
- r_y = Σ e·c / Σ c²(e = 3着内 − exp3、c = 馬番の順位 u − 0.5、外ほど正。track_bias_check と同じ式)。r > 0 = 外が来た。
- base(場 × 芝ダ × 距離)= 2021〜2022 の r の平均。b(P) = Σ_{y ≠ P}(r_y − base_y)/(数 + 2)、y は前走の日・場・芝ダの全レース。
- m = 前走の着差(馬身、1着からの累積)のレースの中の z 値の符号を反転。κ = 2021〜2022 で m を b·c_P に回帰した傾き。
  A = m − κ·b·c_P。有利 = b·c_P > 0。
- D18 = 前走で前半(通過が 4 つなら 2 番目、3 つなら 1 番目)が前 1/3 以内、4 角までに頭数の 2 割以上下げ、1 着でなく、
  m が前走のレースの中央値以上。通過が 2 つ以下は作らない。
- 比べる相手 = 市場の項 + v2 の 41(M003 の部品)。主: Δ16 = LL(比べる相手) − LL(+ A)、Δ18 = LL(比べる相手) − LL(+ D18)。
  評価 2023・2024(年を1つ残す)、感度 2021〜22 → 2023。読み込みは db_window(2020〜2024)。

使い方:
  python scripts/h016_prev_bias.py --counts   件数・欠け・κ・base・F の閾値・M・所要時間(今回のレースの着順は使わない)
  python scripts/h016_prev_bias.py --dev      開発の期間の探索(1回だけ。counts.json が必要)
"""
from __future__ import annotations

import json
import math
import sys
import time
from collections import defaultdict
from datetime import date as _date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import db_window as dw  # noqa: E402
import horse_aptitude as ha  # noqa: E402
import m003_group_compare as mg  # noqa: E402
from keiba_ai.replay import margin_to_lengths  # noqa: E402
from track_bias_check import positions, race_slope  # noqa: E402

LOAD = ("2020-01-01", "2024-12-31")
BASE_P = ("2021-01-01", "2022-12-31")
EVAL_YEARS = ("2023", "2024")
K = 2.0
F_Q = 0.75
D18_FRONT = 1 / 3
D18_DROP = 0.2
H006_FWD_START = _date(2027, 6, 28)      # 文字どおりの読みで H016 の Forward を始められる最初の日(phase67 D 章 重大2)
P37 = ROOT / "reports" / "phase37_logs" / "dev.json"
OUT_DIR = ROOT / "reports" / "h016_logs"  # phase67_logs は別の作業(地方)が使っているので分ける
CODE_FILES = (Path(__file__).resolve(), ROOT / "scripts" / "m003_group_compare.py", ROOT / "scripts" / "db_window.py",
              ROOT / "scripts" / "hist_recheck.py")

EXTRA = ("A", "A_miss", "D18", "D18_miss", "B", "B_miss", "F", "A2", "A2_miss")
VERSIONS = {
    "base": (True, tuple(mg.FEATS), ()),
    "h016": (True, tuple(mg.FEATS), ("A", "A_miss")),
    "h018": (True, tuple(mg.FEATS), ("D18", "D18_miss")),
    "sub_B": (True, tuple(mg.FEATS), ("B", "B_miss")),
    "sub_F": (True, tuple(mg.FEATS), ("F", "A_miss")),
    "sub_A2": (True, tuple(mg.FEATS), ("A2", "A2_miss")),
}
FOLDS = (("eval_2023", ["2021", "2022", "2024"], "2023"), ("eval_2024", ["2021", "2022", "2023"], "2024"),
         ("sens_2021_22_to_2023", ["2021", "2022"], "2023"))


def design(race: dict, spec, knots) -> np.ndarray:
    use_mkt, feats, extras = spec
    X = mg.design(race, (use_mkt, feats), knots)
    if extras:
        X = np.hstack([X, np.column_stack([race["ext"][e] for e in extras])])
    return X


# ---- 前走の事実(結果の DB の前走のレースだけ)-------------------------------------------------------
def first_and_last(passing: str | None) -> tuple[int, int] | None:
    """通過順位 → (前半の位置, 4 角の位置)。4 つなら 2 番目、3 つなら 1 番目。2 つ以下は None。"""
    if not passing:
        return None
    try:
        vals = [int(v) for v in str(passing).split("-") if v.strip()]
    except ValueError:
        return None
    if len(vals) >= 4:
        return vals[1], vals[-1]
    if len(vals) == 3:
        return vals[0], vals[-1]
    return None


def last_corner(passing: str | None) -> int | None:
    """通過順位の最後の値(4 角)。無ければ None。"""
    try:
        vals = [int(v) for v in str(passing or "").split("-") if v.strip()]
    except ValueError:
        return None
    return vals[-1] if vals else None


def margin_z(finishes: list[int | None], margins: list[str | None]) -> list[float | None] | None:
    """着差(前の馬との差)を 1 着からの累積の馬身にして z 値の符号を反転(差が小さいほど大きい)。
    中止(着順なし)は None。換算できない着差が1つでもあればレース全体を None。"""
    order = sorted((i for i, f in enumerate(finishes) if f is not None), key=lambda i: finishes[i])
    if len(order) < 3:
        return None
    cum, acc = {}, 0.0
    for j, i in enumerate(order):
        if j > 0:
            v = margin_to_lengths(margins[i])
            if v is None:
                return None
            acc += v
        cum[i] = acc
    vals = np.array(list(cum.values()))
    sd = vals.std()
    if sd <= 0:
        return None
    return [None if i not in cum else float(-(cum[i] - vals.mean()) / sd) for i in range(len(finishes))]


def prev_race_facts(conn) -> tuple[dict, dict]:
    """全ての平地のレース(芝・ダート)の、馬ごとの事実と、馬ごとの走の一覧(日付順)。"""
    meta = {rid: (d, tc, s, di) for rid, d, tc, s, di in conn.execute(
        "SELECT race_id, date, track_code, surface, direction FROM races WHERE surface IN ('芝','ダート') AND date IS NOT NULL")}
    ents = defaultdict(list)
    for rid, hid, num, fin, mar, pas, odds in conn.execute(
            "SELECT race_id, horse_id, horse_number, finish_position, margin, passing_order, win_odds FROM entries"):
        if rid in meta and hid and num and odds and odds > 0:
            ents[rid].append((hid, int(num), fin, mar, pas))
    facts, runs = {}, defaultdict(list)
    for rid, es in ents.items():
        if len(es) < 3:
            continue
        d, tc, s, di = meta[rid]
        c = positions([e[1] for e in es])
        mz = margin_z([e[2] for e in es], [e[3] for e in es])
        ms = sorted(v for v in (mz or []) if v is not None)
        med = ms[len(ms) // 2] if ms else None
        n = len(es)
        for i, (hid, num, fin, mar, pas) in enumerate(es):
            fl = first_and_last(pas)
            facts[(rid, hid)] = {"c": float(c[i]), "m": None if mz is None else mz[i], "m_med": med, "fin": fin, "n": n,
                                 "pos": fl, "last": last_corner(pas), "date": d, "track": tc, "surface": s, "straight": di == "直"}
            runs[hid].append((d, rid))
    for h in runs:
        runs[h].sort()
    return facts, runs


def prev_of(runs: list[tuple[str, str]], D: str) -> str | None:
    """D より前の日の直近の走の race_id。"""
    best = None
    for d, rid in runs:
        if d < D:
            best = rid
        else:
            break
    return best


# ---- 偏り r・base・b ---------------------------------------------------------------------------
def race_rs(conn) -> dict:
    """ha.load_races(phase38 と同じ対象)の各レースの r。直線・3着内が 3 頭でないレースは None。"""
    races = ha.load_races(conn, end=LOAD[1])
    ha.market(races, fit_period=("2021-01-01", "2024-12-31"), fixed=json.loads(P37.read_text(encoding="utf-8"))["market"])
    dirs = {rid: di for rid, di in conn.execute("SELECT race_id, direction FROM races")}
    out = {}
    for r in races:
        top3_ok = sum(1 for x in r.runners if x.finish is not None and x.finish <= 3) == 3
        rv = None
        if top3_ok and dirs.get(r.race_id) != "直":
            c = positions([x.number for x in r.runners])
            e = np.array([float(x.finish is not None and x.finish <= 3) - x.exp3 for x in r.runners])
            rv = race_slope(e, c)
        out[r.race_id] = {"date": r.date, "track": r.track, "surface": r.surface, "distance": r.distance, "r": rv,
                          "R": int(r.race_id[10:12])}
    return out


def base_table(rs: dict) -> dict:
    acc = defaultdict(list)
    for x in rs.values():
        if x["r"] is not None and BASE_P[0] <= x["date"] <= BASE_P[1]:
            acc[(x["track"], x["surface"], x["distance"])].append(x["r"])
    return {k: float(np.mean(v)) for k, v in acc.items()}


def b_of(rs: dict, by_day: dict, base: dict, prev_rid: str, day: str, track, surface, only_before: bool = False) -> float | None:
    """前走 P 以外の、同じ日・場・芝ダのレースから b。only_before = phase38 の定義(P より前のレースだけ)。"""
    pr = int(prev_rid[10:12])
    ys = [y for y in by_day.get((day, track, surface), []) if y[0] != prev_rid and y[1]["r"] is not None
          and (not only_before or y[1]["R"] < pr)]
    if not ys:
        return None
    s = sum(y[1]["r"] - base.get((y[1]["track"], y[1]["surface"], y[1]["distance"]), 0.0) for y in ys)
    return s / (len(ys) + K)


def attach_features(races: list[dict], facts: dict, runs: dict, rs: dict, base: dict) -> dict:
    """各馬の前走 → b・m・x を付ける(κ・F の閾値は後で)。前走の間隔(日)も記録する。"""
    by_day = defaultdict(list)
    for rid, x in rs.items():
        by_day[(x["date"], x["track"], x["surface"])].append((rid, x))
    stats = defaultdict(int)
    for r in races:
        n = r["n"]
        cols = {k: np.zeros(n) for k in ("b", "b2", "m", "x", "x2", "c", "B", "D18raw", "gap", "m_ge_med")}
        miss = {k: np.ones(n) for k in ("A", "A2", "B", "D18")}
        for j, h in enumerate(r["row"].keys):
            prid = prev_of(runs.get(h, []), r["date"])
            if prid is None:
                stats["no_prev"] += 1
                continue
            f = facts[(prid, h)]
            cols["gap"][j] = (_date.fromisoformat(r["date"]) - _date.fromisoformat(f["date"])).days
            if f["fin"] is not None and f["n"] > 1 and f["last"] is not None:
                p4 = (f["last"] - 1) / (f["n"] - 1)       # B は 4 角(最後の通過)だけで作る
                cols["B"][j] = p4 - (int(f["fin"]) - 1) / (f["n"] - 1)
                miss["B"][j] = 0
            if f["fin"] is not None and f["n"] > 1 and f["pos"] is not None:
                p4 = (f["pos"][1] - 1) / (f["n"] - 1)
                p1 = (f["pos"][0] - 1) / (f["n"] - 1)
                if f["m"] is not None and f["m_med"] is not None:
                    cols["D18raw"][j] = float(p1 <= D18_FRONT and p4 - p1 >= D18_DROP and int(f["fin"]) != 1 and f["m"] >= f["m_med"])
                    miss["D18"][j] = 0
            if f["m"] is None or f["straight"]:
                stats["no_m_or_straight"] += 1
                continue
            b = b_of(rs, by_day, base, prid, f["date"], f["track"], f["surface"])
            b2 = b_of(rs, by_day, base, prid, f["date"], f["track"], f["surface"], only_before=True)
            cols["m_ge_med"][j] = float(f["m_med"] is not None and f["m"] >= f["m_med"])
            if b is not None:
                cols["b"][j], cols["m"][j], cols["c"][j], cols["x"][j] = b, f["m"], f["c"], b * f["c"]
                miss["A"][j] = 0
            else:
                stats["no_b"] += 1
            if b2 is not None:
                cols["b2"][j], cols["x2"][j] = b2, b2 * f["c"]
                cols["m"][j] = f["m"]
                miss["A2"][j] = 0
        r["_raw"] = cols
        r["_miss"] = miss
    return dict(stats)


def fit_kappa(races: list[dict]) -> dict:
    """2021〜2022 の評価の行で m を x = b·c_P に回帰(切片あり)。今回のレースの着順は使わない。"""
    xs, ms = [], []
    for r in races:
        if BASE_P[0] <= r["date"] <= BASE_P[1]:
            ok = r["_miss"]["A"] == 0
            xs.append(r["_raw"]["x"][ok])
            ms.append(r["_raw"]["m"][ok])
    x, m = np.concatenate(xs), np.concatenate(ms)
    X = np.column_stack([np.ones_like(x), x])
    coef, *_ = np.linalg.lstsq(X, m, rcond=None)
    return {"kappa": float(coef[1]), "intercept": float(coef[0]), "n": int(x.size)}


def f_threshold(races: list[dict]) -> float:
    vals = [np.abs(r["_raw"]["b"][r["_miss"]["A"] == 0]) for r in races if BASE_P[0] <= r["date"] <= BASE_P[1]]
    return float(np.quantile(np.concatenate(vals), F_Q))


def finalize(races: list[dict], kappa: float, fth: float) -> None:
    for r in races:
        raw, miss = r["_raw"], r["_miss"]
        A = np.where(miss["A"] == 0, raw["m"] - kappa * raw["x"], 0.0)
        A2 = np.where(miss["A2"] == 0, raw["m"] - kappa * raw["x2"], 0.0)
        F = ((miss["A"] == 0) & (np.abs(raw["b"]) >= fth) & (raw["x"] < 0) & (raw["m_ge_med"] > 0)).astype(float)
        r["ext"] = {"A": A, "A_miss": miss["A"], "A2": A2, "A2_miss": miss["A2"], "B": np.where(miss["B"] == 0, raw["B"], 0.0),
                    "B_miss": miss["B"], "D18": np.where(miss["D18"] == 0, raw["D18raw"], 0.0), "D18_miss": miss["D18"], "F": F}


# ---- 準備(--counts と --dev で同じ)---------------------------------------------------------------------
def prepare() -> tuple[list[dict], dict]:
    races, info = mg.load_races()
    conn = dw.load_window(*LOAD)
    try:
        facts, runs = prev_race_facts(conn)
        rs = race_rs(conn)
    finally:
        conn.close()
    base = base_table(rs)
    stats = attach_features(races, facts, runs, rs, base)
    kap = fit_kappa(races)
    fth = f_threshold(races)
    finalize(races, kap["kappa"], fth)
    return races, {"load": info, "feature_stats": stats, "kappa": kap, "f_threshold_abs_b": fth, "base_groups": len(base),
                   "r_races": sum(1 for x in rs.values() if x["r"] is not None)}


def forward_missing_share(races: list[dict]) -> dict:
    """文字どおりの読みで、Forward の最初の 1 年(2027-06-28〜)に前走が H006 の期間にある割合の見込み:
    s = E[min(前走の間隔, 365)] / 365(開発の評価の行で前走がある馬。成績は使わない)。"""
    g = np.concatenate([r["_raw"]["gap"][r["_raw"]["gap"] > 0] for r in races if r["year"] in EVAL_YEARS])
    return {"s": float(np.minimum(g, 365).mean() / 365), "gap_median_days": float(np.median(g)), "n": int(g.size)}


def missing_rates(races: list[dict]) -> dict:
    out = {}
    for y in mg.YEARS:
        rr = [r for r in races if r["year"] == y]
        n = sum(r["n"] for r in rr)
        out[y] = {"horses": n, **{k: float(sum(r["ext"][k].sum() for r in rr) / n) for k in ("A_miss", "A2_miss", "B_miss", "D18_miss")},
                  "D18_on": float(sum(r["ext"]["D18"].sum() for r in rr) / n), "F_on": float(sum(r["ext"]["F"].sum() for r in rr) / n)}
    return out


def code_hashes() -> dict:
    return {p.name: mg._sha(p) for p in CODE_FILES}


def git_dirty() -> bool:
    import subprocess
    try:
        paths = ["src", "config"] + [str(p.relative_to(ROOT)) for p in CODE_FILES]
        out = subprocess.run(["git", "status", "--porcelain", "--", *paths], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        return bool(out.strip())
    except (OSError, subprocess.CalledProcessError):
        return True


def run_counts() -> dict:
    if (OUT_DIR / "counts.json").exists():
        raise RuntimeError("counts.json が既にあります(固定した κ・M を変えないため1回だけ)")
    if git_dirty():
        raise RuntimeError("使うコードに未コミットの変更があります")
    bad = mg.freeze_mismatches()
    if bad:
        raise RuntimeError(f"凍結のハッシュが違う: {bad}")
    t0 = time.monotonic()
    races, info = prepare()
    out = {"started_at": mg.now_iso(), "commit": mg.git_head(), "code_sha256": code_hashes(), **info,
           "prepare_sec": round(time.monotonic() - t0, 1), "missing": missing_rates(races),
           "eval_races": {y: sum(1 for r in races if r["year"] == y) for y in mg.YEARS},
           "forward_missing": forward_missing_share(races)}
    by_year = {y: [r for r in races if r["year"] == y] for y in mg.YEARS}
    ps = []
    for name, tr_years, ev in FOLDS[:2]:
        res = mg.fit_version([r for r in races if r["year"] in tr_years], by_year[ev], (True, ()))  # 市場だけの版
        ps.append(np.concatenate(res["p3"]))
    out["M"] = mg.m_threshold(np.concatenate(ps))
    out["M"]["M_x1000"] = out["M"]["M"] * 1000
    out["eval_days"] = len({r["date"] for r in races if r["year"] in EVAL_YEARS})
    out["freeze_mismatch_after"] = mg.freeze_mismatches()
    out["finished_at"] = mg.now_iso()
    mg.OUT_DIR = OUT_DIR
    mg._write("counts.json", out)
    return out


# ---- --dev ------------------------------------------------------------------------------------
def power(delta_dev: float, se_dev: float, miss_dev: float, s: float, eval_days: int) -> dict:
    """phase67 D 章 重大3 の式。片側 0.025。"""
    miss_fwd = miss_dev + (1 - miss_dev) * s
    eff = (delta_dev / 2) * (1 - miss_fwd) / (1 - miss_dev)
    days_per_year = eval_days / len(EVAL_YEARS)
    se = se_dev * math.sqrt(eval_days / days_per_year)
    from statistics import NormalDist
    return {"effect_fwd": eff, "se_fwd": se, "power": NormalDist().cdf(eff / se - 1.96) if se > 0 else None,
            "miss_fwd": miss_fwd}


def priority(years: dict, est: float, ci: list[float], M: float, pw: float | None) -> str:
    """phase67 D 章 重大4 の順(最初に当たった物)。"""
    signs = [years[y] for y in EVAL_YEARS]
    if (signs[0] > 0) != (signs[1] > 0):
        return "P-不安定"
    if est < M / 2:
        return "P-低"
    if all(v > 0 for v in signs) and pw is not None and pw >= 0.5:
        return "P-有望"
    if ci[0] <= M <= ci[1] or ci[1] > M:
        return "P-待機"
    return "P-終了"


def analyse(races_ev: list[dict], preds: dict, M: float, counts: dict, per_year: dict) -> dict:
    y = np.concatenate([r["y"] for r in races_ev])
    bh, nbh = mg.day_blocks([r["date"] for r in races_ev for _ in range(r["n"])])
    one = np.ones(len(y))
    ll = {v: mg.binary_ll(np.concatenate(preds[v]["p3"]), y) for v in preds}
    br, nbr = mg.day_blocks([r["date"] for r in races_ev])
    wl = {v: np.array([-math.log(max(float(p[np.argmax(r["y_win"])]), 1e-12)) for p, r in zip(preds[v]["pw"], races_ev)])
          for v in preds}
    out = {"n_races": len(races_ev), "n_horses": int(len(y)), "ll_x1000": {v: float(ll[v].mean() * 1000) for v in ll}}
    res = {}
    for v in VERSIONS:
        if v == "base":
            continue
        d = mg.boot_ratio(ll["base"] - ll[v], one, bh, nbh, bonf_m=1)
        d["win_ll"] = mg.boot_ratio(wl["base"] - wl[v], np.ones(len(races_ev)), br, nbr, bonf_m=1)["est"]
        d["movement"] = mg.movement(np.concatenate(preds[v]["p3"]), np.concatenate(preds["base"]["p3"]), y)
        d.update(mg.axes(d["ci95"], M))
        res[v] = d
    hp = mg.holm({v: res[v]["p_two"] for v in ("sub_B", "sub_F", "sub_A2")})
    for v in hp:
        res[v]["holm_p_ref_sub_group"] = hp[v]
    miss_dev = float(np.concatenate([r["ext"]["A_miss"] for r in races_ev]).mean())
    s = counts["forward_missing"]["s"]
    se16 = (res["h016"]["ci95"][1] - res["h016"]["ci95"][0]) / (2 * 1.96)
    se18 = (res["h018"]["ci95"][1] - res["h018"]["ci95"][0]) / (2 * 1.96)
    miss18 = float(np.concatenate([r["ext"]["D18_miss"] for r in races_ev]).mean())
    pw16 = power(res["h016"]["est"], se16, miss_dev, s, counts["eval_days"])
    pw18 = power(res["h018"]["est"], se18, miss18, s, counts["eval_days"])
    res["h016"]["forward_power"] = pw16
    res["h018"]["forward_power"] = pw18
    res["h016"]["priority_rule"] = priority(per_year["h016"], res["h016"]["est"], res["h016"]["ci95"], M, pw16["power"])
    res["h018"]["priority_rule"] = priority(per_year["h018"], res["h018"]["est"], res["h018"]["ci95"], M, pw18["power"])
    out["deltas"] = res
    odds = np.concatenate([r["odds"] for r in races_ev])
    A = np.concatenate([r["ext"]["A"] for r in races_ev])
    Am = np.concatenate([r["ext"]["A_miss"] for r in races_ev]) == 0
    logq = np.concatenate([r["logq"] for r in races_ev])
    out["A_vs_odds"] = {"corr_A_logq": float(np.corrcoef(A[Am], logq[Am])[0, 1]),
                        **{f"mean_A_odds_{lo:g}-{hi:g}": float(A[Am & (odds >= lo) & (odds < hi)].mean()) for lo, hi in mg.ODDS_BANDS}}
    out["calib_bands"] = mg.calib_bands(races_ev, preds, names=("base", "h016"))
    return out


def run_dev() -> dict:
    cpath, started, result = OUT_DIR / "counts.json", OUT_DIR / "dev_started.json", OUT_DIR / "dev.json"
    if not cpath.exists():
        raise RuntimeError("counts.json がありません(先に --counts)")
    if started.exists() or result.exists():
        raise RuntimeError("dev_started.json か dev.json が既にあります(1回だけ)")
    if git_dirty():
        raise RuntimeError("使うコードに未コミットの変更があります")
    bad = mg.freeze_mismatches()
    if bad:
        raise RuntimeError(f"凍結のハッシュが違う: {bad}")
    counts = json.loads(cpath.read_text(encoding="utf-8"))
    if counts.get("code_sha256") != code_hashes():
        raise RuntimeError("コードが counts.json の時点と違う")
    mg.OUT_DIR = OUT_DIR
    mg._write("dev_started.json", {"started_at": mg.now_iso(), "commit": mg.git_head()})
    t0 = time.monotonic()
    races, info = prepare()
    if info["load"]["window"]["race_id_sha256"] != counts["load"]["window"]["race_id_sha256"]:
        raise RuntimeError("race_id の集合が counts.json と違う")
    if abs(info["kappa"]["kappa"] - counts["kappa"]["kappa"]) > 1e-9:
        raise RuntimeError("κ が counts.json と違う")
    M = float(counts["M"]["M"])
    by_year = {y: [r for r in races if r["year"] == y] for y in mg.YEARS}
    fold_preds = {}
    for name, tr_years, ev in FOLDS:
        train = [r for r in races if r["year"] in tr_years]
        fold_preds[name] = {v: mg.fit_version(train, by_year[ev], spec, design_fn=design) for v, spec in VERSIONS.items()}
        print(f"{name} 済み({round(time.monotonic() - t0)} 秒)", flush=True)

    def per_fold(f):
        ev = by_year[{"eval_2023": "2023", "eval_2024": "2024", "sens_2021_22_to_2023": "2023"}[f]]
        yy = np.concatenate([r["y"] for r in ev])
        base = mg.binary_ll(np.concatenate(fold_preds[f]["base"]["p3"]), yy)
        return {v: float((base - mg.binary_ll(np.concatenate(fold_preds[f][v]["p3"]), yy)).mean()) for v in VERSIONS if v != "base"}
    pf = {f: per_fold(f) for f in fold_preds}
    per_year = {v: {"2023": pf["eval_2023"][v], "2024": pf["eval_2024"][v]} for v in ("h016", "h018")}
    races_ev = by_year["2023"] + by_year["2024"]
    pooled = {v: {"p3": fold_preds["eval_2023"][v]["p3"] + fold_preds["eval_2024"][v]["p3"],
                  "pw": fold_preds["eval_2023"][v]["pw"] + fold_preds["eval_2024"][v]["pw"]} for v in VERSIONS}
    out = {"started_at": json.loads(started.read_text(encoding="utf-8"))["started_at"], "commit": mg.git_head(), "M": M,
           "M_x1000": M * 1000, "kappa": info["kappa"], "pooled_2023_2024": analyse(races_ev, pooled, M, counts, per_year),
           "per_fold_x1": pf, "calib_by_fold": {f: {v: fold_preds[f][v]["calib"] for v in VERSIONS} for f in fold_preds},
           "elapsed_sec": round(time.monotonic() - t0, 1), "freeze_mismatch_after": mg.freeze_mismatches(), "finished_at": mg.now_iso()}
    mg._write("dev.json", out)
    return out


def main(argv: list[str]) -> int:
    if argv[1:] == ["--counts"]:
        out = run_counts()
        print(json.dumps({k: out[k] for k in ("kappa", "missing", "M", "forward_missing", "prepare_sec")}, ensure_ascii=False, indent=1))
        return 0
    if argv[1:] == ["--dev"]:
        out = run_dev()
        print(f"dev.json を書いた({out['elapsed_sec']} 秒)")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
