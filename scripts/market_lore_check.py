"""経験則4つの検証(reports/phase37_market_lore_design.md v2、5章を優先)。読み取りのみ・ネットワークなし。

- H1 減量騎手×短距離 / H6 3着内の連番 / H8 前走逃げ勝ち / H9a 休み明けの大幅減 / H9b 休み明けの大幅増。
- 物差し: 確定オッズ → Harville(λ)→ ロジスティック補正(主は開発期間 2021〜2024 で推定し直したもの。phase31 の固定の値は感度分析)。
- 開発 2021-01-01〜2024-12-31(--dev、1回だけ)→ 確認 2025-01-01〜2025-12-31(--confirm、1回だけ・ユーザーの確認の後)。2026 は読まない。

使い方:
  python scripts/market_lore_check.py --counts    件数・減量の kg の確認・見分けられる最小の差(結果は見ない。何度でも可)
  python scripts/market_lore_check.py --dev       開発期間の検定(reports/phase37_logs/dev.json があれば止まる)
  python scripts/market_lore_check.py --confirm   確認期間の検定(confirm.json があれば止まる。dev.json が必要)
  python scripts/market_lore_check.py --h004      phase79: H9a を開発期間 2020〜2024・α 0.01 で(phase79_logs/dev.json があれば止まる)
  python scripts/market_lore_check.py --h004-confirm  phase79: 2025 で1回だけ(開発期間で通ったときだけ DB を読む)
"""
from __future__ import annotations

import json
import math
import sqlite3
import subprocess
import sys
from collections import defaultdict
from dataclasses import replace
from datetime import date as _date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import horse_aptitude as ha  # noqa: E402
from fade_check import materialize  # noqa: E402
from undervalued_factors import bootstrap, holm  # noqa: E402

DEV = ("2021-01-01", "2024-12-31")
CONF = ("2025-01-01", "2025-12-31")
APPRENTICE = "▲△☆★"
FEMALE = "◇"
REST_DAYS = 70  # 中9週以上
PREV_WINDOW = 365
BIG = 20
SMALL = 19
SHORT = 1200
MIN_N = 300
N_BOOT = 10_000
N_BOOT_SENS = 1_000
PRIMARY = ("H1", "H6", "H8", "H9a", "H9b")
METRIC = {"H1": "excess_top3", "H8": "excess_top3", "H9a": "excess_top3", "H9b": "excess_win", "H6": "S_excess"}
Z_MDE = 2.807 + 0.842  # 両側 0.05/5(Holm の最も厳しい段)、検出力 80%
OUT_DIR = ROOT / "reports" / "phase37_logs"
NAR_DB = ROOT / "keiba_nar.db"


# ---- 小さな部品(テストあり) ------------------------------------------------------
def mark_of(jockey_name: str | None) -> str:
    s = (jockey_name or "")[:1]
    return s if s in APPRENTICE + FEMALE else ""


def is_app(m: str) -> bool:
    """見習いの記号か(空文字は含まない。"" in "▲△☆★" は True になるため)。"""
    return len(m) == 1 and m in APPRENTICE


def first_pos(passing: str | None) -> tuple[int, int] | None:
    """通過順位の最初の値と値の数。値が1つ(直線のコースなど)・欠けは None(逃げを判定しない)。"""
    if not passing:
        return None
    parts = [p for p in str(passing).replace(" ", "").split("-") if p.isdigit()]
    if len(parts) < 2:
        return None
    return int(parts[0]), len(parts)


def days_between(a: str, b: str) -> int:
    return _date.fromisoformat(b).toordinal() - _date.fromisoformat(a).toordinal()


def sex_age_key(sex_age: str | None) -> str:
    return (sex_age or "")[:2]


# ---- 読み込み ---------------------------------------------------------------------
def load_entries(conn) -> dict:
    """(race_id, horse_id) → 騎手名・斤量・性齢・馬体重・増減・枠。"""
    out = {}
    for rid, hid, jn, w, sa, bw, bd, pp in conn.execute(
            "SELECT race_id, horse_id, jockey_name, weight_carried, sex_age, body_weight, body_weight_diff, post_position FROM entries"):
        out[(rid, hid)] = {"jockey": jn, "w": w, "sa": sa, "bw": bw, "bd": bd, "pp": pp}
    return out


def all_runs(conn) -> dict[str, list[tuple]]:
    """全ての走(新馬・障害・頭数を問わず、単勝オッズのある = 出走した走)。horse → [(日付, race_id, 着順, 通過順位, 馬体重, 距離, 芝ダ)] 日付順。"""
    runs = defaultdict(list)
    for hid, d, rid, fin, po, bw, dist, surf in conn.execute(
            "SELECT e.horse_id, r.date, e.race_id, e.finish_position, e.passing_order, e.body_weight, r.distance_m, r.surface "
            "FROM entries e JOIN races r ON r.race_id = e.race_id WHERE e.win_odds IS NOT NULL AND e.horse_id IS NOT NULL"):
        runs[hid].append((d, rid, fin, po, bw, dist, surf))
    for v in runs.values():
        v.sort()
    return runs


def prev_run(runs: list[tuple], date: str) -> tuple | None:
    prev = None
    for r in runs:
        if r[0] < date:
            prev = r
        else:
            break
    return prev


def nar_horses(path: Path = NAR_DB) -> dict[str, str]:
    """馬 → 地方の DB での最初の出走日(5章 v3: 今回より前に地方の走がある馬だけを外す。後で地方へ移った馬は外さない)。"""
    if not path.exists():
        return {}
    c = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    return {h: d for h, d in c.execute("SELECT e.horse_id, min(r.date) FROM entries e JOIN races r ON r.race_id = e.race_id "
                                       "WHERE e.horse_id IS NOT NULL AND r.date IS NOT NULL GROUP BY e.horse_id")}


def nar_before(nar: dict[str, str], hid: str, date: str) -> bool:
    d = nar.get(hid)
    return d is not None and d < date


# ---- 仮説の判定(今回より前の情報だけ) --------------------------------------------
def judge_h1(r: ha.RaceRec, marks: dict[str, str], hid: str) -> bool | None:
    if not r.distance or r.distance > SHORT or not any(is_app(m) for m in marks.values()):
        return None
    m = marks[hid]
    if m == FEMALE:
        return None
    return is_app(m)


def judge_h8(date: str, prev: tuple | None) -> dict:
    """主: 前走1着どうしで逃げ勝ちかどうか。副: 前走がある全ての馬の中で逃げ勝ちかどうか。"""
    if prev is None or days_between(prev[0], date) > PREV_WINDOW:
        return {"H8": None, "H8_all": None, "H8_corner_n": None}
    fp = first_pos(prev[3])
    if fp is None:
        return {"H8": None, "H8_all": None, "H8_corner_n": None}
    esc_win = fp[0] == 1 and prev[2] == 1
    return {"H8": esc_win if prev[2] == 1 else None, "H8_all": esc_win, "H8_corner_n": fp[1]}


def judge_h9(date: str, prev: tuple | None, e: dict) -> dict:
    none = {"H9a": None, "H9b": None, "H9a_all": None, "H9b_all": None, "H9_mismatch": False}
    if prev is None or e.get("bd") is None or e.get("bw") is None or prev[4] is None:
        return none
    if e["bw"] - prev[4] != e["bd"]:
        return {**none, "H9_mismatch": True}  # 比べている前走が DB の前走と違う(地方・海外など)
    rest = days_between(prev[0], date) >= REST_DAYS
    d = e["bd"]
    out = dict(none)
    out["H9a_all"] = rest and d <= -BIG
    out["H9b_all"] = rest and d >= BIG
    if rest:
        out["H9a"] = True if d <= -BIG else (False if abs(d) <= SMALL else None)
        out["H9b"] = True if d >= BIG else (False if abs(d) <= SMALL else None)
    return out


# ---- H6: 3着内の馬番の並び(正確な期待) -----------------------------------------
def s_of(nums) -> int:
    a, b, c = nums
    return int(abs(a - b) <= 2) + int(abs(a - c) <= 2) + int(abs(b - c) <= 2)


def h6_expect(q: np.ndarray, nums: np.ndarray, lam2: float, lam3: float, actual_spread: int) -> tuple[float, float | None, float]:
    """全ての順序つき3頭組を数え上げた S の期待、広がり(最大 − 最小)が actual_spread の組だけの条件つき期待、隣(差1)の数の期待。"""
    q = np.asarray(q, dtype=float)
    nums = np.asarray(nums)
    i, j, k = _triples(len(q))
    p2 = np.power(q, lam2)
    p3 = np.power(q, lam3)
    p = q[i] * p2[j] / (p2.sum() - p2[i]) * p3[k] / (p3.sum() - p3[i] - p3[j])
    a, b, c = nums[i], nums[j], nums[k]
    s = (np.abs(a - b) <= 2).astype(int) + (np.abs(a - c) <= 2) + (np.abs(b - c) <= 2)
    adj = (np.abs(a - b) == 1).astype(int) + (np.abs(a - c) == 1) + (np.abs(b - c) == 1)
    spread = np.maximum(np.maximum(a, b), c) - np.minimum(np.minimum(a, b), c)
    tot = p.sum()
    m = spread == actual_spread
    cp = p[m].sum()
    return float((p * s).sum() / tot), (float((p[m] * s[m]).sum() / cp) if cp > 0 else None), float((p * adj).sum() / tot)


_TRIPLES: dict[int, tuple] = {}


def _triples(n: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    if n not in _TRIPLES:
        g = np.array([(i, j, k) for i in range(n) for j in range(n) for k in range(n) if len({i, j, k}) == 3])
        _TRIPLES[n] = (g[:, 0], g[:, 1], g[:, 2])
    return _TRIPLES[n]


def h6_rows(races: list[ha.RaceRec], period: tuple[str, str], lam: tuple[float, float]) -> list[dict]:
    out = []
    for r in races:
        if not (period[0] <= r.date <= period[1]):
            continue
        top = [x for x in r.runners if x.finish is not None and x.finish <= 3]
        if len(top) != 3:
            continue
        nums_top = [x.number for x in top]
        spread = max(nums_top) - min(nums_top)
        q = np.array([x.q for x in r.runners])
        nums = np.array([x.number for x in r.runners])
        e, ec, eadj = h6_expect(q, nums, lam[0], lam[1], spread)
        n_head = len(r.runners)
        adj_act = sum(int(abs(a - b) == 1) for a, b in ((nums_top[0], nums_top[1]), (nums_top[0], nums_top[2]), (nums_top[1], nums_top[2])))
        out.append({"date": r.date, "race_id": r.race_id, "S": s_of(nums_top), "E": e, "Ec": ec, "adj": adj_act, "Eadj": eadj,
                    "zone": "inner" if max(nums_top) <= 4 else ("outer" if min(nums_top) > n_head - 4 else "other"),
                    "condition": r.condition, "surface": r.surface})
    return out


def block_mean_ci(vals: np.ndarray, dates: list[str], rng, n_boot: int = N_BOOT) -> dict:
    ud = sorted(set(dates))
    pos = {d: i for i, d in enumerate(ud)}
    arr = np.zeros((len(ud), 2))
    for v, d in zip(vals, dates):
        arr[pos[d], 0] += v
        arr[pos[d], 1] += 1
    b = bootstrap(arr, rng, n_boot)
    m = b[:, 0] / b[:, 1]
    est = float(vals.mean())
    return {"n": int(len(vals)), "mean": est, "ci90": [float(np.quantile(m, 0.05)), float(np.quantile(m, 0.95))],
            "ci95": [float(np.quantile(m, 0.025)), float(np.quantile(m, 0.975))],
            "p_two_sided": float(min(1.0, 2 * min((m <= 0).mean(), (m >= 0).mean())))}


# ---- 行を作る --------------------------------------------------------------------
def build_rows(races, period, ents, runs, nar) -> list[ha.Row]:
    rows = []
    for r in races:
        if not (period[0] <= r.date <= period[1]):
            continue
        marks = {x.horse_id: mark_of(ents.get((r.race_id, x.horse_id), {}).get("jockey")) for x in r.runners}
        ranks = {x.horse_id: 1 + sum(1 for y in r.runners if y.odds < x.odds) for x in r.runners}
        for x in r.runners:
            e = ents.get((r.race_id, x.horse_id), {})
            prev = prev_run(runs.get(x.horse_id, []), r.date)
            row = ha.Row(r.race_id, r.date, x.horse_id, x.exp3, x.expw, x.top3, x.win,
                         (r.win_pay.get(x.number, 0) / 100.0) if r.has_win_pay else float("nan"),
                         (r.place_pay.get(x.number, 0) / 100.0) if r.has_place_pay else float("nan"))
            f = {"H1": judge_h1(r, marks, x.horse_id), "mark": marks[x.horse_id]}
            f["H1_female"] = (marks[x.horse_id] == FEMALE) if (r.distance and r.distance <= SHORT and marks[x.horse_id] in ("", FEMALE)) else None
            f["H1_long"] = is_app(marks[x.horse_id]) if (r.distance and r.distance >= 1400 and marks[x.horse_id] != FEMALE
                                                                 and any(is_app(m) for m in marks.values())) else None
            in_nar = nar_before(nar, x.horse_id, r.date)
            h8, h9 = judge_h8(r.date, prev), judge_h9(r.date, prev, e)
            for k, v in {**h8, **h9}.items():
                f[k] = None if (in_nar and k.startswith(("H8", "H9")) and k not in ("H8_corner_n", "H9_mismatch")) else v
            f.update({"nar": in_nar, "jockey": e.get("jockey"), "popularity": ranks[x.horse_id], "surface": r.surface,
                      "distance": r.distance, "track": r.track, "year": r.date[:4], "age": (e.get("sa") or "")[1:],
                      "sex": (e.get("sa") or "")[:1], "dist_change": (r.distance != prev[5]) if prev else None,
                      "surface_change": (r.surface != prev[6]) if prev else None})
            row.flags = f
            rows.append(row)
    return rows


def mde(rows, hyp, metric) -> float | None:
    sel = [rw for rw in rows if rw.flags.get(hyp)]
    if not sel:
        return None
    p = np.array([rw.exp3 if metric == "excess_top3" else rw.expw for rw in sel])
    sd = float(np.sqrt(np.mean(p * (1 - p))))  # 期待だけから(結果は見ない)
    return Z_MDE * sd / math.sqrt(len(sel)) * 1.15


def apprentice_kg_table(races, ents) -> dict:
    """記号ごと・年ごとに、同じレースの同じ性別・年齢の記号なしの騎手の馬の斤量の中央値との差(kg)。"""
    acc = defaultdict(list)
    for r in races:
        base = defaultdict(list)
        for x in r.runners:
            e = ents.get((r.race_id, x.horse_id), {})
            if mark_of(e.get("jockey")) == "" and e.get("w") is not None:
                base[sex_age_key(e.get("sa"))].append(e["w"])
        for x in r.runners:
            e = ents.get((r.race_id, x.horse_id), {})
            m = mark_of(e.get("jockey"))
            k = sex_age_key(e.get("sa"))
            if m and e.get("w") is not None and base.get(k):
                acc[(m, r.date[:4])].append(float(np.median(base[k]) - e["w"]))
    out = {}
    for (m, y), v in sorted(acc.items()):
        a = np.round(np.array(v))
        out[f"{m}{y}"] = {"n": len(v), "median_kg": float(np.median(v)),
                          "share_0kg": float((a <= 0).mean()), "share_by_kg": {str(int(k)): float((a == k).mean()) for k in (1, 2, 3, 4)}}
    return out


def git_head() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except Exception:
        return None


def prepare(end: str, fixed_market: dict | None = None):
    if end > CONF[1]:
        raise RuntimeError("2026 は読まない")
    conn = materialize(end=end)
    races = ha.load_races(conn, end=end)
    mk = ha.market(races, fit_period=DEV, fixed=fixed_market)
    return conn, races, mk


def _jockey_rows(rows, hyp):
    return [replace(rw, horse_id=str(rw.flags.get("jockey"))) for rw in rows if rw.flags.get(hyp) is not None]


def bh(pvals: dict[str, float]) -> dict[str, float]:
    ks = sorted(pvals, key=pvals.get)
    m = len(ks)
    adj, run = {}, 1.0
    for i in range(m - 1, -1, -1):
        run = min(run, pvals[ks[i]] * m / (i + 1))
        adj[ks[i]] = run
    return adj


# ---- 実行 ------------------------------------------------------------------------
def run_counts() -> dict:
    conn, races, mk = prepare(CONF[1])
    ents, runs, nar = load_entries(conn), all_runs(conn), nar_horses()
    out = {"commit": git_head(), "market_dev": mk, "periods": {"dev": DEV, "confirm": CONF}}
    for name, per in (("dev", DEV), ("confirm", CONF)):
        rows = build_rows(races, per, ents, runs, nar)
        c = {}
        for h in ("H1", "H8", "H9a", "H9b", "H1_female", "H1_long", "H8_all", "H9a_all", "H9b_all"):
            c[h] = {"flag": sum(1 for rw in rows if rw.flags.get(h)), "judged": sum(1 for rw in rows if rw.flags.get(h) is not None),
                    "mde": mde(rows, h, METRIC.get(h, "excess_top3"))}
        c["H6_races"] = sum(1 for r in races if per[0] <= r.date <= per[1]
                            and sum(1 for x in r.runners if x.finish is not None and x.finish <= 3) == 3)
        c["H9_mismatch"] = sum(1 for rw in rows if rw.flags.get("H9_mismatch"))
        c["nar_rows"] = sum(1 for rw in rows if rw.flags.get("nar"))
        out[name] = c
    out["apprentice_kg"] = apprentice_kg_table([r for r in races if r.date <= DEV[1]], ents)
    _write("counts.json", out)
    return out


def _sens_ok(main: dict, others: list[dict], ci_blocks: list[list[float]]) -> bool:
    d = main["diff"]
    same = all(o.get("diff", 0) * d > 0 for o in others)
    excl = all(lo > 0 or hi < 0 for lo, hi in ci_blocks)
    return same and excl


def run_dev() -> dict:
    if (OUT_DIR / "dev.json").exists():
        raise RuntimeError("dev.json が既にあります(開発期間の検定も1回だけ)")
    conn, races, mk = prepare(DEV[1])
    ents, runs, nar = load_entries(conn), all_runs(conn), nar_horses()
    rows = build_rows(races, DEV, ents, runs, nar)
    deciles = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
    rng = lambda: np.random.default_rng(0)  # noqa: E731
    res, pvals, sens = {}, {}, {}
    for h in ("H1", "H8", "H9a", "H9b"):
        n = sum(1 for rw in rows if rw.flags.get(h))
        if n < MIN_N:
            res[h] = {"n": n, "verdict": "C 件数不足"}
            continue
        r = ha.matched_diff(rows, h, deciles, rng(), N_BOOT)
        res[h] = r
        pvals[h] = r[METRIC[h]]["p_two_sided"]
    # H6(レース単位)
    h6 = h6_rows(races, DEV, (mk["lam2"], mk["lam3"]))
    dates = [x["date"] for x in h6]
    S = np.array([x["S"] - x["E"] for x in h6])
    res["H6"] = {"S_excess": block_mean_ci(S, dates, rng()), "S_actual_mean": float(np.mean([x["S"] for x in h6])),
                 "S_expected_mean": float(np.mean([x["E"] for x in h6]))}
    cond = [(x["S"] - x["Ec"], x["date"]) for x in h6 if x["Ec"] is not None]
    res["H6"]["S_excess_given_spread"] = block_mean_ci(np.array([c[0] for c in cond]), [c[1] for c in cond], rng())
    res["H6"]["adj_excess"] = block_mean_ci(np.array([x["adj"] - x["Eadj"] for x in h6]), dates, rng())
    for z in ("inner", "outer", "other"):
        sub = [x for x in h6 if x["zone"] == z]
        if sub:
            res["H6"][f"zone_{z}"] = block_mean_ci(np.array([x["S"] - x["E"] for x in sub]), [x["date"] for x in sub], rng(), N_BOOT_SENS)
    pvals["H6"] = res["H6"]["S_excess"]["p_two_sided"]
    passed_holm = holm(pvals)
    # 感度分析: phase31 の固定の物差し、1頭3回まで、馬ごと(H1 は騎手ごと)のブロック
    fixed = json.loads((ROOT / "reports" / "phase31_logs" / "run.json").read_text(encoding="utf-8"))["market"]
    _, races_f, _ = prepare(DEV[1], fixed_market=fixed)
    rows_f = build_rows(races_f, DEV, ents, runs, nar)
    for h in pvals:
        if h == "H6":
            h6f = h6_rows(races_f, DEV, (fixed["lam2"], fixed["lam3"]))
            sens[h] = {"fixed_market": block_mean_ci(np.array([x["S"] - x["E"] for x in h6f]), [x["date"] for x in h6f], rng(), N_BOOT_SENS)}
            ok = sens[h]["fixed_market"]["mean"] * res["H6"]["S_excess"]["mean"] > 0
            sens[h]["direction_ok"] = bool(ok)
            continue
        m = METRIC[h]
        fm = ha.matched_diff(rows_f, h, deciles, rng(), N_BOOT_SENS)[m]
        cap = ha.matched_diff(rows, h, deciles, rng(), N_BOOT_SENS, cap=3)[m]
        if h == "H1":
            blk = ha.matched_diff(_jockey_rows(rows, h), h, deciles, rng(), N_BOOT_SENS, cluster="horse")[m]
            top = defaultdict(int)
            for rw in rows:
                if rw.flags.get(h):
                    top[rw.flags["jockey"]] += 1
            drop = {j for j, _ in sorted(top.items(), key=lambda t: -t[1])[:3]}
            wo = ha.matched_diff([rw for rw in rows if not (rw.flags.get(h) and rw.flags["jockey"] in drop)], h, deciles, rng(), N_BOOT_SENS)[m]
            sens[h] = {"fixed_market": fm, "cap3": cap, "jockey_block": blk, "without_top3_jockeys": wo, "top3_jockeys": sorted(drop)}
        else:
            blk = ha.matched_diff(rows, h, deciles, rng(), N_BOOT_SENS, cluster="horse")[m]
            sens[h] = {"fixed_market": fm, "cap3": cap, "horse_block": blk}
        sens[h]["direction_ok"] = _sens_ok(res[h][m], [fm, cap], [blk["ci95"]])
    # 副の対照・層別(参考、BH)
    extra = {}
    for h in ("H8_all", "H9a_all", "H9b_all", "H1_female", "H1_long"):
        extra[h] = ha.matched_diff(rows, h, deciles, rng(), N_BOOT_SENS)
    strata = {}

    def strat(h, name, cond):
        sub = [rw for rw in rows if cond(rw)]
        r = ha.matched_diff(sub, h, deciles, rng(), N_BOOT_SENS)
        if r.get("n", 0) >= 50:
            strata.setdefault(h, {})[name] = {"n": r["n"], **r[METRIC[h]]}

    for h in ("H1", "H8", "H9a", "H9b"):
        for y in ("2021", "2022", "2023", "2024"):
            strat(h, f"年{y}", lambda rw, y=y: rw.flags["year"] == y)
        strat(h, "1〜5番人気", lambda rw: rw.flags["popularity"] <= 5)
        strat(h, "6番人気以下", lambda rw: rw.flags["popularity"] > 5)
        strat(h, "芝", lambda rw: rw.flags["surface"] == "芝")
        strat(h, "ダート", lambda rw: rw.flags["surface"] == "ダート")
    for mk_ in APPRENTICE:
        strat("H1", f"記号{mk_}", lambda rw, mk_=mk_: rw.flags["mark"] in ("", mk_))
    for lo, hi, nm in ((0, 1000, "1000m以下"), (1001, 1199, "1100〜1199m"), (1200, 1200, "1200m")):
        strat("H1", nm, lambda rw, lo=lo, hi=hi: rw.flags["distance"] is not None and lo <= rw.flags["distance"] <= hi)
    for cn, nm in ((4, "前走1角から"), (3, "前走2角から"), (2, "前走3角から")):
        strat("H8", nm, lambda rw, cn=cn: rw.flags.get("H8_corner_n") == cn)
    strat("H8", "距離の変更あり", lambda rw: rw.flags.get("dist_change") is True)
    strat("H8", "芝ダの変更あり", lambda rw: rw.flags.get("surface_change") is True)
    for h in ("H9a", "H9b"):
        strat(h, "牝", lambda rw: rw.flags["sex"] == "牝")
        strat(h, "3歳", lambda rw: rw.flags["age"] == "3")
        strat(h, "4歳以上", lambda rw: rw.flags["age"] not in ("2", "3"))
    for h, d in strata.items():
        adj = bh({k: v["p_two_sided"] for k, v in d.items()})
        for k in d:
            d[k]["p_bh"] = adj[k]
    # ROI: 当てはまる群の上位 1% の払戻を除く(参考)
    roi = {}
    for h in ("H1", "H8", "H9a", "H9b"):
        v = np.array([rw.win_ret for rw in rows if rw.flags.get(h) and not math.isnan(rw.win_ret)])
        if len(v):
            cut = np.quantile(v, 0.99)
            roi[h] = {"win_roi": float(v.mean()), "win_roi_without_top1pct": float(v[v <= cut].mean()) if (v <= cut).any() else None}
    verdict = {}
    for h in PRIMARY:
        if h not in pvals:
            verdict[h] = res[h].get("verdict", "C 件数不足")
        elif passed_holm.get(h) and sens[h]["direction_ok"]:
            verdict[h] = "開発期間で通過(確認へ)"
        elif passed_holm.get(h):
            verdict[h] = "B(Holm は通ったが感度分析で向き・区間がそろわない)"
        else:
            verdict[h] = "B 超過なし(開発期間)"
    out = {"commit": git_head(), "period": DEV, "market": mk, "deciles": deciles.tolist(), "results": res, "pvals": pvals,
           "holm": passed_holm, "sensitivity": sens, "secondary": extra, "strata(探索・参考)": strata, "roi": roi,
           "verdict": verdict, "note": "確認期間は、開発期間の両側 Holm を通った仮説だけ、開発期間の向きの片側 95% で判定する"}
    _write("dev.json", out)
    return out


def run_confirm() -> dict:
    if (OUT_DIR / "confirm.json").exists():
        raise RuntimeError("confirm.json が既にあります(確認は1回だけ)")
    dev = json.loads((OUT_DIR / "dev.json").read_text(encoding="utf-8"))
    go = [h for h, v in dev["verdict"].items() if v.startswith("開発期間で通過")]
    out = {"commit": git_head(), "period": CONF, "hypotheses": go, "results": {}, "verdict": {}}
    if go:
        conn, races, _ = prepare(CONF[1], fixed_market=dev["market"])
        ents, runs, nar = load_entries(conn), all_runs(conn), nar_horses()
        rows = build_rows(races, CONF, ents, runs, nar)
        deciles = np.array(dev["deciles"])
        for h in go:
            sign = 1 if (dev["results"][h][METRIC[h]]["mean"] if h == "H6" else dev["results"][h][METRIC[h]]["diff"]) > 0 else -1
            if h == "H6":
                h6 = h6_rows(races, CONF, (dev["market"]["lam2"], dev["market"]["lam3"]))
                r = block_mean_ci(np.array([x["S"] - x["E"] for x in h6]), [x["date"] for x in h6], np.random.default_rng(0))
                est, ci90 = r["mean"], r["ci90"]
                dev_est = dev["results"][h]["S_excess"]["mean"]
            else:
                full = ha.matched_diff(rows, h, deciles, np.random.default_rng(0), N_BOOT)
                r = full[METRIC[h]]
                est, ci90 = r["diff"], r["ci90"]
                dev_est = dev["results"][h][METRIC[h]]["diff"]
            bound = ci90[0] if sign > 0 else ci90[1]
            ok = bound > 0 if sign > 0 else bound < 0
            ci95 = r["ci95"]
            if ok:
                v = "A 確認できた(市場に対する再現性のある超過)"
            elif ci95[0] <= 0 <= ci95[1] and ci95[0] <= dev_est <= ci95[1]:
                v = "保留(区間が開発期間の推定値と 0 の両方を含む。前向きのデータで確かめる)"
            else:
                v = "D 開発期間では有効だが確認期間で再現せず"
            out["results"][h] = r
            out["verdict"][h] = v
    _write("confirm.json", out)
    return out


# ---- phase79: H004(H9a)の再検証 ---------------------------------------------------
H004_DEV = ("2020-01-01", "2024-12-31")
H004_ALPHA = 0.01  # phase37 の 5 仮説の群の中の H9a の分(0.05 / 5)
H004_DIR = ROOT / "reports" / "phase79_logs"


def h004_dev_verdict(n: int, p: float | None, direction_ok: bool) -> str:
    if n < MIN_N:
        return "C 件数不足"
    if p < H004_ALPHA and direction_ok:
        return "開発期間で通過(確認へ)"
    if p < H004_ALPHA:
        return "B(p は基準を満たすが感度分析で向き・区間がそろわない)"
    return "B 超過なし(開発期間)"


def h004_confirm_verdict(dev_est: float, ci90: list[float], ci95: list[float]) -> str:
    """向きは開発期間の推定値の符号に固定(phase79 2章 4)。"""
    ok = ci90[0] > 0 if dev_est > 0 else ci90[1] < 0
    if ok:
        return "A 確認できた(市場に対する再現性のある超過)"
    if ci95[0] <= 0 <= ci95[1] and ci95[0] <= dev_est <= ci95[1]:
        return "保留(区間が開発期間の推定値と 0 の両方を含む。2026-10〜2027-12 の前向きのデータで確かめる)"
    return "D 開発期間では有効だが確認期間で再現せず"


def run_h004() -> dict:
    """開発期間 2020〜2024 の H9a の検定(1回だけ)。物差しは phase37 と同じく 2021〜2024 で推定。"""
    if (H004_DIR / "dev.json").exists():
        raise RuntimeError("phase79_logs/dev.json が既にあります(開発期間の検定は1回だけ)")
    h, m = "H9a", METRIC["H9a"]
    conn, races, mk = prepare(H004_DEV[1])
    ents, runs, nar = load_entries(conn), all_runs(conn), nar_horses()
    rows = build_rows(races, H004_DEV, ents, runs, nar)
    n = sum(1 for rw in rows if rw.flags.get(h))
    out = {"commit": git_head(), "period": H004_DEV, "alpha": H004_ALPHA, "market": mk, "n": n}
    if n >= MIN_N:
        deciles = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
        rng = lambda: np.random.default_rng(0)  # noqa: E731
        res = ha.matched_diff(rows, h, deciles, rng(), N_BOOT)
        fixed = json.loads((ROOT / "reports" / "phase31_logs" / "run.json").read_text(encoding="utf-8"))["market"]
        _, races_f, _ = prepare(H004_DEV[1], fixed_market=fixed)
        fm = ha.matched_diff(build_rows(races_f, H004_DEV, ents, runs, nar), h, deciles, rng(), N_BOOT_SENS)[m]
        cap = ha.matched_diff(rows, h, deciles, rng(), N_BOOT_SENS, cap=3)[m]
        blk = ha.matched_diff(rows, h, deciles, rng(), N_BOOT_SENS, cluster="horse")[m]
        wo2020 = ha.matched_diff([rw for rw in rows if rw.flags.get("year") != "2020"], h, deciles, rng(), N_BOOT_SENS)
        ok = _sens_ok(res[m], [fm, cap], [blk["ci95"]])
        out.update({"deciles": deciles.tolist(), "result": res, "p_two_sided": res[m]["p_two_sided"],
                    "sensitivity": {"fixed_market": fm, "cap3": cap, "horse_block": blk, "direction_ok": ok},
                    "without_2020(参考、合否に使わない)": wo2020})
        out["verdict"] = h004_dev_verdict(n, res[m]["p_two_sided"], ok)
    else:
        out["verdict"] = h004_dev_verdict(n, None, False)
    _write("dev.json", out, H004_DIR)
    return out


def run_h004_confirm() -> dict:
    """2025 で1回だけ。開発期間で通ったときだけ DB を読む。"""
    if (H004_DIR / "confirm.json").exists():
        raise RuntimeError("phase79_logs/confirm.json が既にあります(確認は1回だけ)")
    dev = json.loads((H004_DIR / "dev.json").read_text(encoding="utf-8"))
    out = {"commit": git_head(), "period": CONF, "dev_verdict": dev["verdict"]}
    if not dev["verdict"].startswith("開発期間で通過"):
        out["verdict"] = "確認しない(開発期間で通らなかった)"
    else:
        h, m = "H9a", METRIC["H9a"]
        conn, races, _ = prepare(CONF[1], fixed_market=dev["market"])
        ents, runs, nar = load_entries(conn), all_runs(conn), nar_horses()
        rows = build_rows(races, CONF, ents, runs, nar)
        r = ha.matched_diff(rows, h, np.array(dev["deciles"]), np.random.default_rng(0), N_BOOT)[m]
        out["result"] = r
        out["verdict"] = h004_confirm_verdict(dev["result"][m]["diff"], r["ci90"], r["ci95"])
    _write("confirm.json", out, H004_DIR)
    return out


def _write(name: str, obj: dict, out_dir: Path | None = None) -> None:
    d = out_dir or OUT_DIR
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")


def main(argv: list[str]) -> None:
    if "--h004" in argv:
        res = run_h004()
    elif "--h004-confirm" in argv:
        res = run_h004_confirm()
    elif "--counts" in argv:
        res = run_counts()
    elif "--dev" in argv:
        res = run_dev()
    elif "--confirm" in argv:
        res = run_confirm()
    else:
        print(__doc__)
        return
    print(json.dumps({k: v for k, v in res.items() if k not in ("results", "strata(探索・参考)", "apprentice_kg", "secondary")},
                     ensure_ascii=False, indent=1, default=float)[:8000])


if __name__ == "__main__":
    main(sys.argv[1:])
