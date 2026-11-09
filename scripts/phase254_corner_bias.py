"""phase254 当日の前残り・差し(コーナー通過順位の表の間隔つき・人気の重み)(reports/phase254_corner_bias_design.md)。
読み取りのみ・ネットワークなし。phase87 の延長(4角の順位・λ0 の版が phase87 の r と同じ)。

- 1 レースの前後の偏り r = Σ w·e·c / Σ w·c²。e = 3着内 − 市場の見込み p、w = 1/(p(1−p))^λ(p は 0.05〜0.95)、
  c = 位置(4角の順位・3角の順位・4角の先頭からの馬身)。r < 0 = 前が来た。参考に人気を見ない版(e = 3着内 − 3/頭数)。
- 当日の偏り b = Σ(前のレースの r − 普段の差)/(数 + 2)。普段の差は同じ場×芝ダ×距離の、その日を除いた r の平均。
- 一番よい λ は「選ぶ期間」で、後のレースの 4角の順位の偏り(e は λ0)への持ち越し γ の z が一番大きい物(4角の順位で選ぶ)。
  「確かめる期間」で、選んだ λ の 3 通りの位置と人気を見ない版を並べる。
- 使い方: python scripts/phase254_corner_bias.py --counts(件数だけ) / --run(1 回だけ、reports/phase254_logs/explore.json)
"""
from __future__ import annotations

import gzip
import json
import re
import sqlite3
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import corner_gaps as cg  # noqa: E402
import horse_aptitude as ha  # noqa: E402
import market_lore_check as ml  # noqa: E402
import nar_bias_check as nbc  # noqa: E402
import phase83_lore_explore as le  # noqa: E402
import phase86_formation_market as p86  # noqa: E402
import phase87_front_bias as p87  # noqa: E402
import track_bias_check as tb  # noqa: E402
from keiba_ai import nar  # noqa: E402
from keiba_ai import nar_formation as nf  # noqa: E402

OUT = ROOT / "reports" / "phase254_logs" / "explore.json"
CACHE = ROOT / "data" / "cache" / "phase254_corner_gaps.json.gz"
JRA_PERIOD, JRA_CHOOSE, JRA_CHECK = ("2021-01-01", "2024-12-31"), ("2021-01-01", "2022-12-31"), ("2023-01-01", "2024-12-31")
NAR_PERIOD, NAR_CHOOSE, NAR_CHECK = p86.PERIOD, ("2024-01-01", "2025-03-31"), ("2025-04-01", "2026-06-30")
LAMBDAS = (0.0, 0.25, 0.5, 0.75, 1.0)
P_CLIP = (0.05, 0.95)
L_CAP = 12.0
POS = ("c4", "c3", "cL")
VARIANTS = [f"{pos}_{lam}" for pos in POS for lam in LAMBDAS] + ["raw"]
TARGET = "c4_0.0"  # 後のレースの物差し(phase87 の r と同じ)
N_SEL_BOOT, N_BOOT, N_YEAR = 2_000, 10_000, 200


# ---- 部品(テストあり) -----------------------------------------------------------------------
def weights(p: np.ndarray, lam: float) -> np.ndarray:
    pc = np.clip(np.asarray(p, float), *P_CLIP)
    return 1.0 / (pc * (1.0 - pc)) ** lam


def wslope(e: np.ndarray, c: np.ndarray, w: np.ndarray) -> float:
    d = float((w * c * c).sum())
    return float((w * e * c).sum() / d) if d > 0 else 0.0


def third_corner(passing: str | None) -> int | None:
    """通過順の後ろから 2 つ目(3角)。コーナーが 1 つしか無ければ None。"""
    parts = [p for p in str(passing or "").replace(" ", "").split("-") if p.isdigit()]
    return int(parts[-2]) if len(parts) >= 2 else None


def lengths_c(ls: list[float | None]) -> np.ndarray | None:
    """先頭からの馬身(12 で頭打ち)を 0〜1 にして、レースの中で平均 0 に。欠けが 1 頭でもあれば None。"""
    if not ls or any(v is None for v in ls):
        return None
    a = np.minimum(np.array(ls, float), L_CAP) / L_CAP
    return a - a.mean()


def race_rs(e: np.ndarray, e_raw: np.ndarray, p: np.ndarray, cs: dict, top3_ok: bool) -> dict:
    """1 レースの r を版ごとに。3着内がちょうど 3 頭でない・位置が欠けるときは None。"""
    out = {}
    for lam in LAMBDAS:
        w = weights(p, lam)
        for pos in POS:
            c = cs.get(pos)
            out[f"{pos}_{lam}"] = wslope(e, c, w) if (top3_ok and c is not None) else None
    c4 = cs.get("c4")
    out["raw"] = tb.race_slope(e_raw, c4) if (top3_ok and c4 is not None) else None
    return out


def add_base_b(rs: list[dict], variants=VARIANTS) -> None:
    """版ごとに普段の差(同じ場×芝ダ×距離、その日を除く)と当日の偏り b(同じ日・場・芝ダの前のレースだけ)を足す。"""
    for v in variants:
        tot, day = defaultdict(lambda: [0.0, 0]), defaultdict(lambda: [0.0, 0])
        for x in rs:
            r = x["r"][v]
            if r is None:
                continue
            k = (x["track"], x["surface"], x["distance"])
            tot[k][0] += r
            tot[k][1] += 1
            day[(k, x["date"])][0] += r
            day[(k, x["date"])][1] += 1
        for x in rs:
            k = (x["track"], x["surface"], x["distance"])
            s, n = tot[k]
            ds, dn = day[(k, x["date"])]
            x.setdefault("base", {})[v] = (s - ds) / (n - dn) if n - dn > 0 else 0.0
            x.setdefault("resid", {})[v] = (x["r"][v] - x["base"][v]) if x["r"][v] is not None else None
    by_day = defaultdict(list)
    for x in rs:
        by_day[(x["date"], x["track"], x["surface"])].append(x)
    for v in variants:
        for grp in by_day.values():
            for x in grp:
                x.setdefault("b", {})[v] = p87.b_from_prior([y["resid"][v] for y in grp if y["R"] < x["R"] and y["resid"][v] is not None])


def carry_rows(rs: list[dict], v: str, period: tuple[str, str], c_key: str = "c4", keep=None) -> list[dict]:
    """tb.carry に渡す形。後のレースの物差しは c_key の位置・e(λ0)・普段の差は TARGET の版で固定。"""
    out = []
    for x in rs:
        if not (period[0] <= x["date"] <= period[1]) or (keep is not None and x["race_id"] not in keep):
            continue
        b, c = x["b"].get(v), x.get(c_key)
        if b is None or c is None:
            continue
        out.append({"race_id": x["race_id"], "date": x["date"], "track": x["track"], "surface": x["surface"], "R": x["R"],
                    "c": c, "e": x["e"], "base": x["base"][TARGET], "b": b})
    return out


def common_ids(rs: list[dict], variants: list[str], period: tuple[str, str]) -> set:
    return {x["race_id"] for x in rs if period[0] <= x["date"] <= period[1] and x.get("c4") is not None
            and all(x["b"].get(v) is not None for v in variants)}


def z_of(res: dict) -> float | None:
    se = res.get("se_boot")
    return (res["gamma"] / se) if se else None


def choose_lambda(sel: dict[float, dict]) -> float:
    """z が一番大きい λ(同じなら小さい λ)。"""
    return max(LAMBDAS, key=lambda lam: ((sel[lam].get("z") if sel[lam].get("z") is not None else -1e9), -lam))


# ---- 読み込み -----------------------------------------------------------------------------
_RID = re.compile(r"race_id=(\d{12})")


def read_pages(db: Path, like: list[str], want: set) -> tuple[dict, dict]:
    """page_cache の結果ページから {race_id: {3: 表記, 4: 表記}}(want のレースだけ)。"""
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=30)
    out, st = {}, defaultdict(int)
    for pat in like:
        for key, html in conn.execute("SELECT cache_key, content FROM page_cache WHERE cache_key LIKE ?", (pat,)):
            m = _RID.search(key)
            if m is None or m.group(1) not in want or m.group(1) in out:
                continue
            st["pages"] += 1
            strs = cg.corner_strings(cg.table_rows(html or ""))
            if 4 not in strs:
                st["no_4c"] += 1
                continue
            out[m.group(1)] = {k: strs[k] for k in (3, 4) if k in strs}
    conn.close()
    st["with_4c"] = len(out)
    return out, dict(st)


def pages_cached(tag: str, db: Path, like: list[str], want: set) -> tuple[dict, dict]:
    cache = json.loads(gzip.decompress(CACHE.read_bytes()).decode("utf-8")) if CACHE.exists() else {}
    if tag not in cache:
        pg, st = read_pages(db, like, want)
        cache[tag] = {"pages": {r: {str(k): s for k, s in v.items()} for r, v in pg.items()}, "stats": st}
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_bytes(gzip.compress(json.dumps(cache, ensure_ascii=False).encode("utf-8")))
    c = cache[tag]
    return {r: {int(k): s for k, s in v.items()} for r, v in c["pages"].items() if r in want}, c["stats"]


def passing(conn, period: tuple[str, str]) -> dict:
    return {(rid, int(n)): p for rid, n, p in conn.execute(
        "SELECT e.race_id, e.horse_number, e.passing_order FROM entries e JOIN races r ON r.race_id = e.race_id "
        "WHERE r.date BETWEEN ? AND ? AND e.horse_number IS NOT NULL", period)}


def build(races, period, dirs: dict, pas: dict, pages: dict, pred: dict | None = None) -> tuple[list[dict], dict]:
    rs, chk = [], defaultdict(int)
    for r in races:
        if not (period[0] <= r.date <= period[1]) or dirs.get(r.race_id) == "直":
            continue
        n = len(r.runners)
        p = np.array([x.exp3 for x in r.runners])
        y = np.array([float(x.top3) for x in r.runners])
        cs = {"c4": p87.centered_rank([x.corner for x in r.runners]),
              "c3": p87.centered_rank([third_corner(pas.get((r.race_id, x.number))) for x in r.runners]), "cL": None}
        pg = pages.get(r.race_id)
        if pg and 4 in pg:
            L4, _ = cg.parse_gaps(pg[4])
            cs["cL"] = lengths_c([L4.get(x.number) for x in r.runners])
            rk = nar.corner_ranks(pg[4])  # 表の 4角の順位と DB の通過順の最後の一致(読み違いの確かめ)
            db4 = [ha.last_corner(pas.get((r.race_id, x.number))) for x in r.runners]
            if all(v is not None for v in db4):
                chk["races_compared"] += 1
                chk["races_all_match"] += all(rk.get(x.number) == v for x, v in zip(r.runners, db4))
            chk["races_cL"] += cs["cL"] is not None
        rec = {"race_id": r.race_id, "date": r.date, "track": r.track, "surface": r.surface, "distance": r.distance,
               "R": tb.rnum(r.race_id), "e": y - p, **cs,
               "r": race_rs(y - p, y - 3.0 / n, p, cs, int(y.sum()) == 3)}
        if pred is not None:
            rec["c_pred"] = p87.pred_c([pred.get((r.race_id, x.horse_id)) for x in r.runners])
        rs.append(rec)
    add_base_b(rs)
    return rs, dict(chk)


def load_jra(with_pred: bool):
    conn, races, _mk = ml.prepare(JRA_PERIOD[1], fixed_market=tb._market(tb.P37_MARKET, "market"))
    dirs, _conds = tb.load_meta(conn)
    want = {r.race_id for r in races if JRA_PERIOD[0] <= r.date <= JRA_PERIOD[1]}
    pages, pst = pages_cached("jra", ROOT / "keiba.db", ["https://race.netkeiba.com/race/result.html?race_id=2023%",
                                                          "https://race.netkeiba.com/race/result.html?race_id=2024%"], want)
    pred, fmax = None, None
    if with_pred:
        days = nf.load_days(conn, p87.JRA_FROM, p87.JRA_UNTIL, jra=True)
        pred, fmax = p87.formation_pred(days, *JRA_CHECK), (max(days) if days else None)
    rs, chk = build(races, JRA_PERIOD, dirs, passing(conn, JRA_PERIOD), pages, pred)
    return rs, {"pages": pst, "check": chk, "max_race_date": max(x["date"] for x in rs), "formation_max_date": fmax}


def load_nar(with_pred: bool):
    conn, races, dirs, _conds = nbc.load(NAR_PERIOD[1])
    ha.market(races, fit_period=le.NAR_FIT)
    want = {r.race_id for r in races if NAR_PERIOD[0] <= r.date <= NAR_PERIOD[1]}
    pages, pst = pages_cached("nar", ROOT / "keiba_nar.db", [f"https://nar.netkeiba.com/race/result.html?race_id={y}%"
                                                              for y in ("2024", "2025", "2026")], want)
    pred, fmax = None, None
    if with_pred:
        days = nf.load_nar(conn, until=p87.NAR_UNTIL)
        ids = {x["horse_id"] for v in days.values() for _r, ents, _p in v for x in ents if x["horse_id"]}
        pred, fmax = p87.formation_pred_nar(days, ids), (max(days) if days else None)
    rs, chk = build(races, NAR_PERIOD, dirs, passing(conn, NAR_PERIOD), pages, pred)
    return rs, {"pages": pst, "check": chk, "max_race_date": max(x["date"] for x in rs), "formation_max_date": fmax}


# ---- 集計 ---------------------------------------------------------------------------------
def counts(rs: list[dict], choose, check) -> dict:
    out = {}
    for name, per in (("choose", choose), ("check", check)):
        sub = [x for x in rs if per[0] <= x["date"] <= per[1]]
        out[name] = {"races": len(sub), "days": len({x["date"] for x in sub}),
                     **{f"b_{v}": sum(1 for x in sub if x["b"][v] is not None) for v in ("c4_0.0", "c3_0.0", "cL_0.0", "raw")},
                     "missing_c4": sum(1 for x in sub if x["c4"] is None), "missing_c3": sum(1 for x in sub if x["c3"] is None),
                     "missing_cL": sum(1 for x in sub if x["cL"] is None)}
    return out


def full(rows: list[dict]) -> dict:
    rng = np.random.default_rng(0)
    res = tb.carry(rows, "b", rng, N_BOOT, alphas=(0.025,))
    if not res.get("n_races"):
        return res
    res["z"] = z_of(res)
    res["placebo_other_day"] = tb.placebo(rows, "b", res["gamma"])
    res["by_year"] = {y: tb.carry([x for x in rows if x["date"][:4] == y], "b", np.random.default_rng(0), N_YEAR).get("gamma")
                      for y in sorted({x["date"][:4] for x in rows})}
    es = tb.effect_size(rows, "b")
    res["strong_days_pt"] = {k: (round(v * 100, 2) if isinstance(v, float) else v) for k, v in es.items()}
    ab = [abs(x["b"]) for x in rows]
    res["abs_b_quantiles"] = {q: float(np.quantile(ab, q)) for q in (0.5, 0.75, 0.9)}
    for k in ("lower_boot", "upper_boot"):
        res.pop(k, None)
    return res


def summarize(rs: list[dict], choose, check, has_pred: bool) -> dict:
    c4v = [f"c4_{lam}" for lam in LAMBDAS]
    keep = common_ids(rs, c4v, choose)
    sel = {}
    for lam in LAMBDAS:
        res = tb.carry(carry_rows(rs, f"c4_{lam}", choose, keep=keep), "b", np.random.default_rng(0), N_SEL_BOOT, alphas=(0.025,))
        sel[lam] = {k: res.get(k) for k in ("n_races", "n_days", "gamma", "ci95", "se_boot")} | {"z": z_of(res) if res.get("n_races") else None}
    lam = choose_lambda(sel)
    out = {"select": {str(k): v for k, v in sel.items()}, "chosen_lambda": lam}
    base_vs = [f"c4_{lam}", f"c3_{lam}", "raw"]
    k1 = common_ids(rs, base_vs, check)
    out["check_all"] = {v: full(carry_rows(rs, v, check, keep=k1)) for v in base_vs}
    k2 = common_ids(rs, base_vs + [f"cL_{lam}"], check)
    out["check_with_lengths"] = {v: full(carry_rows(rs, v, check, keep=k2)) for v in base_vs + [f"cL_{lam}"]} if k2 else {}
    out["check_lambdas_c4(参考)"] = {str(lm): {k: v for k, v in full(carry_rows(rs, f"c4_{lm}", check, keep=k1)).items()
                                              if k in ("n_races", "gamma", "ci95", "z")} for lm in LAMBDAS}
    cand = out["check_with_lengths"] if k2 else out["check_all"]
    pos = [v for v in cand if v != "raw"]
    best = max(pos, key=lambda v: cand[v].get("z") if cand[v].get("z") is not None else -1e9)
    out["display_variant"] = best
    if has_pred:
        out["pred_position"] = full(carry_rows(rs, best, check, c_key="c_pred"))
    return out


def effect_adj(rows: list[dict], n_boot: int = 1_000) -> dict:
    """|b| 上位 25% の日の、後のレースの前 1/3・後ろ 1/3 の超過 3着内(pt)を、いつもの位置の差(base·c)を引いて。
    run の後に足した記述(run の strong_days_pt は tb.effect_size のままで、前後の偏りでは普段の位置の差が混ざり読めない)。
    前残り(b < 0)の日と差し(b > 0)の日を分ける。開催日ブロックのブートストラップの 95%。"""
    sel = [x for x in rows if x.get("b") is not None]
    if not sel:
        return {}
    cut = float(np.quantile([abs(x["b"]) for x in sel], 0.75))
    acc = defaultdict(lambda: defaultdict(lambda: [0.0, 0]))  # kind → date → [和, 頭数]
    for x in sel:
        if abs(x["b"]) < cut or x["b"] == 0:
            continue
        y = x["e"] - x["base"] * x["c"]
        front, back = x["c"] <= -1 / 6 + 1e-9, x["c"] >= 1 / 6 - 1e-9
        side = "front_day" if x["b"] < 0 else "back_day"
        for kind, m in ((f"{side}_front", front), (f"{side}_back", back)):
            acc[kind][x["date"]][0] += float(y[m].sum())
            acc[kind][x["date"]][1] += int(m.sum())
    rng = np.random.default_rng(0)
    out = {"abs_b_cut": cut}
    for kind, by in acc.items():
        days = sorted(by)
        a = np.array([by[d] for d in days])
        idx = rng.integers(0, len(days), (n_boot, len(days)))
        bs = a[idx, 0].sum(1) / np.maximum(a[idx, 1].sum(1), 1)
        out[kind] = {"pt": round(100 * a[:, 0].sum() / a[:, 1].sum(), 2), "horses": int(a[:, 1].sum()), "days": len(days),
                     "ci95": [round(100 * float(np.quantile(bs, q)), 2) for q in (0.025, 0.975)]}
    return out


EFFECT_OUT = ROOT / "reports" / "phase254_logs" / "effect_adj.json"
EFFECT_VARIANTS = {"jra": ("c4_0.75", "c3_0.75", "c4_0.0"), "nar": ("c4_0.0", "cL_0.0", "c3_0.0")}


def run_effect_adj() -> dict:
    """run の後に 1 回だけ(effect_adj.json があれば止まる)。確かめる期間・run と同じレース(check_all の共通の集合)。"""
    if EFFECT_OUT.exists():
        raise SystemExit("effect_adj.json がある(1 回だけ)")
    out = {"commit": ml.git_head(), "note": effect_adj.__doc__}
    for reg, loader, check in (("jra", load_jra, JRA_CHECK), ("nar", load_nar, NAR_CHECK)):
        rs, _meta = loader(with_pred=False)
        vs = EFFECT_VARIANTS[reg]
        keep = common_ids(rs, list(vs) + ["raw"], check)
        out[reg] = {v: effect_adj(carry_rows(rs, v, check, keep=keep)) for v in vs}
    EFFECT_OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def run(counts_only: bool = False) -> dict:
    if not counts_only and OUT.exists():
        raise SystemExit("explore.json がある(1 回だけ)")
    t0 = time.time()
    jra, jmeta = load_jra(with_pred=not counts_only)
    nar_rs, nmeta = load_nar(with_pred=not counts_only)
    if jmeta["max_race_date"] > JRA_PERIOD[1] or nmeta["max_race_date"] > NAR_PERIOD[1] \
            or (jmeta["formation_max_date"] or "") > JRA_PERIOD[1] or (nmeta["formation_max_date"] or "") > NAR_PERIOD[1]:
        raise SystemExit(f"期間の外を読んだ: {jmeta} {nmeta}")
    meta = {"jra": jmeta, "nar": nmeta}
    cnt = {"jra": counts(jra, JRA_CHOOSE, JRA_CHECK), "nar": counts(nar_rs, NAR_CHOOSE, NAR_CHECK)}
    if counts_only:
        return {"meta": meta, "counts": cnt, "elapsed_sec": round(time.time() - t0, 1)}
    out = {"commit": ml.git_head(), "periods": {"jra": [JRA_CHOOSE, JRA_CHECK], "nar": [NAR_CHOOSE, NAR_CHECK]},
           "meta": meta, "counts": cnt,
           "results": {"jra": summarize(jra, JRA_CHOOSE, JRA_CHECK, True), "nar": summarize(nar_rs, NAR_CHOOSE, NAR_CHECK, True)},
           "note": "探索(α なし)。γ > 0 = 前のレースの偏りの向きに後のレースも偏る。z = γ ÷ ブートストラップの標準偏差。"
                   "strong_days_pt = |b| 上位 25% のレースで有利な側(前か後ろの 1/3)と不利な側の超過 3着内(pt)"}
    out["elapsed_sec"] = round(time.time() - t0, 1)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    if "--counts" in sys.argv:
        print(json.dumps(run(counts_only=True), ensure_ascii=False, default=float))
    elif "--run" in sys.argv:
        run()
        print("ok", OUT)
    elif "--effect-adj" in sys.argv:
        print(json.dumps(run_effect_adj(), ensure_ascii=False, default=float))
    else:
        print(__doc__)
