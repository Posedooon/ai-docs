"""phase284 着順のばらつき(H019)・着差の改善の傾き(H022)の Stage 1(探索)。
設計 reports/phase284_h019_h022_stage1_design.md。比べ方・区間・優先度の決めは H016(phase67 A 章・D 章)と同じ。

- 比べる相手 (0) = 市場の項 + v2 の 41(M003 の部品)。主: Δ = LL(0) − LL(0 + 量)(3着内の二値の対数損失 ×1000/頭)。
  評価 2023・2024(年を 1 つ残す)、感度 2021〜22 → 2023。読み込みは db_window(2020〜2024)。2025 以降は読まない。
- 量(過去走 = 今回の日より前の、DB の中の中央の平地の走):
  sd5     直近 5 走(着順のある走)の正規化着順 (着順 − 1)/(頭数 − 1) の母標準偏差。3 走未満は欠け。
  slope3  直近 3 走の m(着差の累積馬身のレースの中の z の符号を反転、H016 と同じ)の最小二乗の傾き(古い順 0・1・2)。欠けがあれば欠け。
  pslope3 直近 3 走の(人気の割合 − 着順の割合)の傾き(副)。
- 守り: H016 と同じ + 土日・21:30〜07:30・確約の残り 6GB 未満は動かさない(phase283 の guard_resources)。

  uv run python scripts/phase284_h019_h022.py --counts   件数・欠け・M・5 分位の境・所要時間・メモリ(1 回だけ)
  uv run python scripts/phase284_h019_h022.py --dev      開発の期間の探索(1 回だけ。counts.json が要る)
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
import time
from bisect import bisect_left
from collections import defaultdict
from pathlib import Path
from statistics import NormalDist

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import db_window as dw  # noqa: E402
import m003_group_compare as mg  # noqa: E402
import phase283_web_ideas as g283  # noqa: E402
from keiba_ai.replay import margin_to_lengths  # noqa: E402

THIS = Path(__file__).resolve()
LOAD = ("2020-01-01", "2024-12-31")
BASE_P = ("2021-01-01", "2022-12-31")
EVAL_YEARS = ("2023", "2024")
OUT_DIR = ROOT / "reports" / "phase284_logs"
CODE_FILES = (THIS, ROOT / "scripts" / "m003_group_compare.py", ROOT / "scripts" / "db_window.py",
              ROOT / "scripts" / "hist_recheck.py", ROOT / "scripts" / "phase283_web_ideas.py")

N_SD, MIN_SD, N_SLOPE = 5, 3, 3
MAIN = {"h019": "sd5", "h022": "slope3"}
SUB = {"sub_h022b": "pslope3"}
QUANTS = {**MAIN, **SUB}
REFS = {"ref_h019_miss": "sd5", "ref_h022_miss": "slope3"}  # 参考: (0) + 印だけ(過去走が足りない = 出走数の代わり)
REF_OF = {"h019": "ref_h019_miss", "h022": "ref_h022_miss"}
EXPECT = {"h019": None, "h022": 1, "sub_h022b": 1}  # 期待する向き(量 × 残差の共分散の符号)。H019 は決めない
VERSIONS = {"base": (True, tuple(mg.FEATS), ()), **{v: (True, tuple(mg.FEATS), (q, f"{q}_miss")) for v, q in QUANTS.items()},
            **{v: (True, tuple(mg.FEATS), (f"{q}_miss",)) for v, q in REFS.items()}}
FOLDS = (("eval_2023", ["2021", "2022", "2024"], "2023"), ("eval_2024", ["2021", "2022", "2023"], "2024"),
         ("sens_2021_22_to_2023", ["2021", "2022"], "2023"), ("sens_2022_23_to_2024", ["2022", "2023"], "2024"))
EVAL_OF = {name: ev for name, _, ev in FOLDS}
N_Q = 5


def design(race: dict, spec, knots) -> np.ndarray:
    use_mkt, feats, extras = spec
    X = mg.design(race, (use_mkt, feats), knots)
    if extras:
        X = np.hstack([X, np.column_stack([race["ext"][e] for e in extras])])
    return X


# ---- 過去走の事実(今回のレースの着順・人気は使わない)----------------------------------------------------

def margin_z(finishes: list[int | None], margins: list[str | None]) -> list[float | None] | None:
    """着差(前の馬との差)を 1 着からの累積の馬身にして z 値の符号を反転(差が小さいほど大きい)。
    中止(着順なし)は None。換算できない着差が 1 つでもあればレース全体を None。H016 の道具(scripts/archive/h016_prev_bias.py)の写し。"""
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


def _share(rank: int | None, n: int) -> float | None:
    return None if rank is None or n <= 1 or not (1 <= int(rank) <= n) else (int(rank) - 1) / (n - 1)


def past_facts(conn) -> tuple[dict, dict]:
    """全ての平地のレース(芝・ダート)の (race_id, 馬) → {u 正規化着順, m, pu 人気の割合}、馬 → [(日, race_id)](日付順)。"""
    meta = {rid: d for rid, d in conn.execute("SELECT race_id, date FROM races WHERE surface IN ('芝','ダート') AND date IS NOT NULL")}
    ents = defaultdict(list)
    for rid, hid, num, fin, mar, pop, odds in conn.execute(
            "SELECT race_id, horse_id, horse_number, finish_position, margin, popularity, win_odds FROM entries"):
        if rid in meta and hid and num and odds and odds > 0:
            ents[rid].append((hid, fin, mar, pop))
    facts, runs = {}, defaultdict(list)
    for rid, es in ents.items():
        n = len(es)
        mz = margin_z([e[1] for e in es], [e[2] for e in es]) if n >= 3 else None
        for i, (hid, fin, _mar, pop) in enumerate(es):
            facts[(rid, hid)] = {"u": _share(fin, n), "m": None if mz is None else mz[i], "pu": _share(pop, n)}
            runs[hid].append((meta[rid], rid))
    for h in runs:
        runs[h].sort()
    return facts, dict(runs)


def prev_runs(runs: list[tuple[str, str]], D: str, k: int) -> list[str]:
    """D より前の日(D と同じ日は含めない)の直近 k 走の race_id(古い順)。"""
    i = bisect_left(runs, (D, ""))
    return [rid for _, rid in runs[max(0, i - k):i]]


def sd_of(us: list[float]) -> float | None:
    """着順のある走の正規化着順の母標準偏差。MIN_SD 走未満は欠け。"""
    return None if len(us) < MIN_SD else float(np.std(np.array(us, dtype=float)))


def slope_of(vals: list[float | None]) -> float | None:
    """古い順の N_SLOPE 走の傾き。等間隔の 3 点の最小二乗の傾き = (最新 − 最も古い)/2 で、真ん中の走に依らない(設計 1 章)。
    N_SLOPE 走そろわないか、最新か最も古い値が欠けなら None。"""
    if len(vals) != N_SLOPE or vals[0] is None or vals[-1] is None:
        return None
    return (float(vals[-1]) - float(vals[0])) / (N_SLOPE - 1)


def horse_quants(hid: str, D: str, facts: dict, runs: dict) -> dict[str, float | None]:
    rr = runs.get(hid, [])
    last5 = [facts[(rid, hid)]["u"] for rid in prev_runs(rr, D, 10**6) if facts[(rid, hid)]["u"] is not None][-N_SD:]
    last3 = [facts[(rid, hid)] for rid in prev_runs(rr, D, N_SLOPE)]
    p3 = [None if f["pu"] is None or f["u"] is None else f["pu"] - f["u"] for f in last3]
    return {"sd5": sd_of(last5), "slope3": slope_of([f["m"] for f in last3]), "pslope3": slope_of(p3), "sd5_n": len(last5)}


def attach(races: list[dict], facts: dict, runs: dict) -> None:
    for r in races:
        n = r["n"]
        ext = {k: np.zeros(n) for q in QUANTS.values() for k in (q, f"{q}_miss")}
        used = np.zeros(n, dtype=int)
        for j, h in enumerate(r["row"].keys):
            v = horse_quants(h, r["date"], facts, runs)
            used[j] = v["sd5_n"]
            for q in QUANTS.values():
                if v[q] is None:
                    ext[f"{q}_miss"][j] = 1.0
                else:
                    ext[q][j] = v[q]
        r["ext"], r["sd5_n"] = ext, used


def place_payouts(conn, races: list[dict]) -> None:
    """評価の行の各馬の複勝の払戻(円、1 点 100 円)を r["place"] に入れる(--dev の副の表だけで使う)。"""
    want = {r["row"].race_id for r in races if r["year"] in EVAL_YEARS}
    num = {(rid, hid): int(n) for rid, hid, n in conn.execute("SELECT race_id, horse_id, horse_number FROM entries") if rid in want and n}
    pay = defaultdict(float)
    for rid, comb, yen in conn.execute("SELECT race_id, combination, payout_yen FROM payouts WHERE bet_type = '複勝'"):
        if rid in want and str(comb).strip().isdigit():
            pay[(rid, int(comb))] += float(yen or 0)
    for r in races:
        if r["year"] in EVAL_YEARS:
            rid = r["row"].race_id
            r["place"] = np.array([pay.get((rid, num.get((rid, h))), 0.0) for h in r["row"].keys])


def prepare(with_payouts: bool) -> tuple[list[dict], dict]:
    races, info = mg.load_races()
    conn = dw.load_window(*LOAD)
    try:
        facts, runs = past_facts(conn)
        attach(races, facts, runs)
        if with_payouts:
            place_payouts(conn, races)
    finally:
        conn.close()
    return races, {"load": info, "past_races": len({rid for rid, _ in facts}), "past_horses": len(runs)}


def missing_rates(races: list[dict]) -> dict:
    """年ごとの欠けの率と、ばらつきに使った走の数(0〜5)の頭数。"""
    out = {}
    for y in mg.YEARS:
        rr = [r for r in races if r["year"] == y]
        n = sum(r["n"] for r in rr)
        used = np.concatenate([r["sd5_n"] for r in rr]) if rr else np.zeros(0, dtype=int)
        out[y] = {"horses": n, **{f"{q}_miss": float(sum(r["ext"][f"{q}_miss"].sum() for r in rr) / max(n, 1)) for q in QUANTS.values()},
                  "sd5_runs_used": {str(k): int((used == k).sum()) for k in range(N_SD + 1)}}
    return out


def r2_on_v2(races: list[dict]) -> dict:
    """各量を v2 の 41(+ 切片)に最小二乗で回帰した R²(2021〜22 の欠けでない馬。結果は使わない)。"""
    rr = [r for r in races if BASE_P[0] <= r["date"] <= BASE_P[1]]
    X = np.vstack([r["row"].X for r in rr])
    out = {}
    for q in QUANTS.values():
        v = np.concatenate([r["ext"][q] for r in rr])
        ok = np.concatenate([r["ext"][f"{q}_miss"] for r in rr]) == 0
        A = np.column_stack([np.ones(int(ok.sum())), X[ok]])
        coef, *_ = np.linalg.lstsq(A, v[ok], rcond=None)
        resid = v[ok] - A @ coef
        out[q] = {"r2": float(1 - resid.var() / v[ok].var()), "n": int(ok.sum())}
    return out


def quint_borders(races: list[dict]) -> dict[str, list[float]]:
    """量の 5 分位の境(2021〜22 の行の、欠けでない馬。今回のレースの結果は使わない)。"""
    out = {}
    for q in QUANTS.values():
        v = np.concatenate([r["ext"][q][r["ext"][f"{q}_miss"] == 0] for r in races if BASE_P[0] <= r["date"] <= BASE_P[1]])
        out[q] = [float(x) for x in np.quantile(v, [0.2, 0.4, 0.6, 0.8])]
    return out


def code_hashes() -> dict:
    return {p.name: mg._sha(p) for p in CODE_FILES}


def git_dirty() -> bool:
    try:
        paths = ["src", "config"] + [str(p.relative_to(ROOT)) for p in CODE_FILES]
        out = subprocess.run(["git", "status", "--porcelain", "--", *paths], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        return bool(out.strip())
    except (OSError, subprocess.CalledProcessError):
        return True


def _write(name: str, obj) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")


def _guards() -> dict:
    if git_dirty():
        raise RuntimeError("使うコード(src・config・この道具・M003・db_window・hist_recheck・phase283)に未コミットの変更があります")
    bad = mg.freeze_mismatches()
    if bad:
        raise RuntimeError(f"凍結のハッシュが違う: {bad}")
    return g283.guard_resources()


# ---- --counts -------------------------------------------------------------------------------

def run_counts() -> dict:
    if (OUT_DIR / "counts.json").exists():
        raise RuntimeError("counts.json が既にあります(固定した M・5 分位の境を変えないため 1 回だけ)")
    guard = _guards()
    t0 = time.monotonic()
    races, info = prepare(with_payouts=False)
    out = {"started_at": mg.now_iso(), "commit": mg.git_head(), "code_sha256": code_hashes(), "guard": guard, **info,
           "prepare_sec": round(time.monotonic() - t0, 1), "missing": missing_rates(races),
           "eval_races": {y: sum(1 for r in races if r["year"] == y) for y in mg.YEARS}, "quint_borders": quint_borders(races)}
    by_year = {y: [r for r in races if r["year"] == y] for y in mg.YEARS}
    ps = []
    for _name, tr_years, ev in FOLDS[:2]:
        res = mg.fit_version([r for r in races if r["year"] in tr_years], by_year[ev], (True, ()))  # 市場だけの版
        ps.append(np.concatenate(res["p3"]))
    out["M"] = mg.m_threshold(np.concatenate(ps))
    out["M"]["M_x1000"] = out["M"]["M"] * 1000
    out["eval_days"] = len({r["date"] for r in races if r["year"] in EVAL_YEARS})
    out["corr_with_v2"] = corr_with_v2(races)
    out["r2_on_v2"] = r2_on_v2(races)
    out["elapsed_sec"] = round(time.monotonic() - t0, 1)
    out["memory"] = g283.peak_mb()
    out["freeze_mismatch_after"] = mg.freeze_mismatches()
    out["finished_at"] = mg.now_iso()
    _write("counts.json", out)
    return out


def corr_with_v2(races: list[dict]) -> dict:
    """量と v2 の 41 の相関(2021〜22 の欠けでない馬。結果は使わない)。|r| の大きい 5 つ。"""
    out = {}
    rr = [r for r in races if BASE_P[0] <= r["date"] <= BASE_P[1]]
    X = np.vstack([r["row"].X for r in rr])
    for q in QUANTS.values():
        v = np.concatenate([r["ext"][q] for r in rr])
        ok = np.concatenate([r["ext"][f"{q}_miss"] for r in rr]) == 0
        cs = []
        for i, f in enumerate(mg.FEATS):
            x = X[ok, i]
            if x.std() > 0:
                cs.append((f, float(np.corrcoef(v[ok], x)[0, 1])))
        out[q] = sorted(cs, key=lambda t: -abs(t[1]))[:5]
    return out


# ---- --dev ------------------------------------------------------------------------------------

def power(delta_dev: float, se_dev: float, miss_dev: float, eval_days: int, s: float = 0.0) -> dict:
    """phase67 D 章 重大 3 の式(片側 0.025)。s は Forward で欠けが増える分(ここでは 0)。"""
    miss_fwd = miss_dev + (1 - miss_dev) * s
    eff = (delta_dev / 2) * (1 - miss_fwd) / (1 - miss_dev)
    days_per_year = eval_days / len(EVAL_YEARS)
    se = se_dev * math.sqrt(eval_days / days_per_year)
    return {"effect_fwd": eff, "se_fwd": se, "power": NormalDist().cdf(eff / se - 1.96) if se > 0 else None, "miss_fwd": miss_fwd}


def priority(years: dict, est: float, ci: list[float], M: float, pw: float | None, dirs: list[float], expect: int | None) -> str:
    """phase67 D 章 重大 4 の順(最初に当たった物)+ 設計 1 章の向きの足し。
    years = 年ごとの Δ、dirs = 年ごとの「量 × 残差」の共分散。expect = 期待する向き(None は決めない)。"""
    signs = [years[y] for y in EVAL_YEARS]
    if (signs[0] > 0) != (signs[1] > 0):
        return "P-不安定"
    if expect is None and (dirs[0] > 0) != (dirs[1] > 0):
        return "P-不安定"
    if est < M / 2:
        return "P-低"
    if all(v > 0 for v in signs) and pw is not None and pw >= 0.5:
        if expect is not None and any(d * expect <= 0 for d in dirs):
            return "P-待機(逆の向き)"
        return "P-有望"
    if ci[0] <= M <= ci[1] or ci[1] > M:
        return "P-待機"
    return "P-終了"


def direction(ev: list[dict], base_p3: list[np.ndarray], q: str) -> float:
    """評価の行の欠けでない馬で、量 × (実際 − (0) の予測) の共分散(正 = 量が大きい馬ほど (0) より来る)。"""
    y = np.concatenate([r["y"] for r in ev])
    p = np.concatenate(base_p3)
    v = np.concatenate([r["ext"][q] for r in ev])
    ok = np.concatenate([r["ext"][f"{q}_miss"] for r in ev]) == 0
    res = y[ok] - p[ok]
    return float(((v[ok] - v[ok].mean()) * (res - res.mean())).mean())


def quint_of(v: np.ndarray, borders: list[float]) -> np.ndarray:
    return np.searchsorted(np.array(borders), v, side="right") + 1  # 1〜5


def band_table(races_ev: list[dict], base_p3: np.ndarray, borders: dict) -> dict:
    """量の 5 分位 × 確定オッズの帯: 頭数・3着内の実際 − (0) の予測(pt)・複勝の回収率(%)。"""
    y = np.concatenate([r["y"] for r in races_ev])
    odds = np.concatenate([r["odds"] for r in races_ev])
    place = np.concatenate([r["place"] for r in races_ev])
    out = {}
    for q in QUANTS.values():
        v = np.concatenate([r["ext"][q] for r in races_ev])
        ok = np.concatenate([r["ext"][f"{q}_miss"] for r in races_ev]) == 0
        qi = quint_of(v, borders[q])
        tab = {}
        for k in range(1, N_Q + 1):
            for lo, hi in mg.ODDS_BANDS:
                m = ok & (qi == k) & (odds >= lo) & (odds < hi)
                n = int(m.sum())
                tab[f"Q{k} × {lo:g}-{hi:g}"] = {"n": n, "ex3_pt": float((y[m] - base_p3[m]).mean() * 100) if n else None,
                                                "place_roi": float(place[m].mean()) if n else None}
        m = ~ok
        tab["欠け"] = {"n": int(m.sum()), "ex3_pt": float((y[m] - base_p3[m]).mean() * 100) if m.any() else None,
                      "place_roi": float(place[m].mean()) if m.any() else None}
        out[q] = tab
    return out


def analyse(races_ev: list[dict], preds: dict, M: float, counts: dict, per_year: dict, dirs: dict) -> dict:
    y = np.concatenate([r["y"] for r in races_ev])
    bh, nbh = mg.day_blocks([r["date"] for r in races_ev for _ in range(r["n"])])
    one = np.ones(len(y))
    ll = {v: mg.binary_ll(np.concatenate(preds[v]["p3"]), y) for v in preds}
    br, nbr = mg.day_blocks([r["date"] for r in races_ev])
    wl = {v: np.array([-math.log(max(float(p[np.argmax(r["y_win"])]), 1e-12)) for p, r in zip(preds[v]["pw"], races_ev)]) for v in preds}
    out = {"n_races": len(races_ev), "n_horses": int(len(y)), "ll_x1000": {v: float(ll[v].mean() * 1000) for v in ll}}
    res = {}
    logq = np.concatenate([r["logq"] for r in races_ev])
    odds = np.concatenate([r["odds"] for r in races_ev])
    for v, q in QUANTS.items():
        d = mg.boot_ratio(ll["base"] - ll[v], one, bh, nbh, bonf_m=1)
        d["win_ll"] = mg.boot_ratio(wl["base"] - wl[v], np.ones(len(races_ev)), br, nbr, bonf_m=1)["est"]
        d["movement"] = mg.movement(np.concatenate(preds[v]["p3"]), np.concatenate(preds["base"]["p3"]), y)
        d.update(mg.axes(d["ci95"], M))
        miss = np.concatenate([r["ext"][f"{q}_miss"] for r in races_ev])
        qv = np.concatenate([r["ext"][q] for r in races_ev])
        ok = miss == 0
        d["miss_dev"] = float(miss.mean())
        d["corr_with_logq"] = float(np.corrcoef(qv[ok], logq[ok])[0, 1])
        d["mean_by_odds_band"] = {f"{lo:g}-{hi:g}": float(qv[ok & (odds >= lo) & (odds < hi)].mean()) for lo, hi in mg.ODDS_BANDS}
        d["direction_by_year"] = dirs[v]
        d["direction_expected"] = EXPECT[v]
        if v in MAIN:
            se = (d["ci95"][1] - d["ci95"][0]) / (2 * 1.96)
            d["forward_power"] = power(d["est"], se, d["miss_dev"], counts["eval_days"])
            d["priority_rule"] = priority(per_year[v], d["est"], d["ci95"], M, d["forward_power"]["power"],
                                          [dirs[v][y] for y in EVAL_YEARS], EXPECT[v])
            ref = REF_OF[v]
            d["ref_miss_only"] = mg.boot_ratio(ll["base"] - ll[ref], one, bh, nbh, bonf_m=1)
            d["quantity_only"] = mg.boot_ratio(ll[ref] - ll[v], one, bh, nbh, bonf_m=1)  # 量だけの分 = LL(0 + 印) − LL(0 + 量 + 印)
        res[v] = d
    out["deltas"] = res
    out["calib_bands"] = mg.calib_bands(races_ev, preds, names=("base", *QUANTS))
    out["band_table"] = band_table(races_ev, np.concatenate(preds["base"]["p3"]), counts["quint_borders"])
    return out


def run_dev() -> dict:
    cpath, started, result = OUT_DIR / "counts.json", OUT_DIR / "dev_started.json", OUT_DIR / "dev.json"
    if not cpath.exists():
        raise RuntimeError("counts.json がありません(先に --counts)")
    if started.exists() or result.exists():
        raise RuntimeError("dev_started.json か dev.json が既にあります(1 回だけ)")
    guard = _guards()
    counts = json.loads(cpath.read_text(encoding="utf-8"))
    if counts.get("code_sha256") != code_hashes():
        raise RuntimeError("コードが counts.json の時点と違う")
    _write("dev_started.json", {"started_at": mg.now_iso(), "commit": mg.git_head(), "guard": guard})
    t0 = time.monotonic()
    races, info = prepare(with_payouts=True)
    if info["load"]["window"]["race_id_sha256"] != counts["load"]["window"]["race_id_sha256"]:
        raise RuntimeError("race_id の集合が counts.json と違う")
    if missing_rates(races) != counts["missing"]:
        raise RuntimeError("量の欠けの率が counts.json と違う")
    M = float(counts["M"]["M"])
    by_year = {y: [r for r in races if r["year"] == y] for y in mg.YEARS}
    fold_preds = {}
    for name, tr_years, ev in FOLDS:
        train = [r for r in races if r["year"] in tr_years]
        fold_preds[name] = {v: mg.fit_version(train, by_year[ev], spec, design_fn=design) for v, spec in VERSIONS.items()}
        print(f"{name} 済み({round(time.monotonic() - t0)} 秒)", flush=True)

    def per_fold(f):
        ev = by_year[EVAL_OF[f]]
        yy = np.concatenate([r["y"] for r in ev])
        base = mg.binary_ll(np.concatenate(fold_preds[f]["base"]["p3"]), yy)
        return {v: float((base - mg.binary_ll(np.concatenate(fold_preds[f][v]["p3"]), yy)).mean()) for v in VERSIONS if v != "base"}
    pf = {f: per_fold(f) for f in fold_preds}
    dir_fold = {f: {v: direction(by_year[EVAL_OF[f]], fold_preds[f]["base"]["p3"], q) for v, q in QUANTS.items()} for f in fold_preds}
    per_year = {v: {"2023": pf["eval_2023"][v], "2024": pf["eval_2024"][v]} for v in QUANTS}
    dirs = {v: {"2023": dir_fold["eval_2023"][v], "2024": dir_fold["eval_2024"][v]} for v in QUANTS}
    races_ev = by_year["2023"] + by_year["2024"]
    pooled = {v: {"p3": fold_preds["eval_2023"][v]["p3"] + fold_preds["eval_2024"][v]["p3"],
                  "pw": fold_preds["eval_2023"][v]["pw"] + fold_preds["eval_2024"][v]["pw"]} for v in VERSIONS}
    out = {"started_at": json.loads(started.read_text(encoding="utf-8"))["started_at"], "commit": mg.git_head(), "M": M,
           "M_x1000": M * 1000, "pooled_2023_2024": analyse(races_ev, pooled, M, counts, per_year, dirs), "per_fold_x1": pf,
           "direction_by_fold": dir_fold,
           "calib_by_fold": {f: {v: fold_preds[f][v]["calib"] for v in VERSIONS} for f in fold_preds},
           "elapsed_sec": round(time.monotonic() - t0, 1), "memory": g283.peak_mb(),
           "freeze_mismatch_after": mg.freeze_mismatches(), "finished_at": mg.now_iso()}
    _write("dev.json", out)
    return out


def main(argv: list[str]) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    if argv[1:] == ["--counts"]:
        out = run_counts()
        print(json.dumps({k: out[k] for k in ("missing", "M", "quint_borders", "r2_on_v2", "corr_with_v2", "prepare_sec", "elapsed_sec", "memory")},
                         ensure_ascii=False, indent=1))
        return 0
    if argv[1:] == ["--dev"]:
        out = run_dev()
        d = out["pooled_2023_2024"]["deltas"]
        print(json.dumps({v: {k: d[v].get(k) for k in ("est", "ci95", "priority_rule", "axis1", "axis2")} for v in d}, ensure_ascii=False, indent=1))
        print(f"dev.json を書いた({out['elapsed_sec']} 秒)")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
