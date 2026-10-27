"""phase141 監査の埋もれた材料 3 本(Stage 1 探索、α なし)。reports/phase141_buried_three_design.md。

使い方:
  python scripts/phase141_buried_three.py --counts   件数だけ(結果の列は集計しない)
  python scripts/phase141_buried_three.py --run      1 回だけ。reports/phase141_logs/explore.json(あれば止まる)

X1: phase109 C3 の超過が、今のモデル(中央 A1・地方 nar_v1)の3着内の見込みに対しても残るか(見込みと十分位をモデルの値に替える)
X2: 休み明け 2 走目(g1 = 今回 − 前走 < 90 かつ g2 = 前走 − 前々走 ≥ 90)vs どちらも 90 日未満
X3: 1〜2 番人気で、モデルの勝率がレース最大の馬 vs そうでない馬
読み取りのみ。表示・予想・凍結・Forward は変えない。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import date as _date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import horse_aptitude as ha  # noqa: E402
import market_lore_check as ml  # noqa: E402
import nar_bias_check as nbc  # noqa: E402
import phase83_lore_explore as le  # noqa: E402
import phase86_formation_market as p86  # noqa: E402
import phase87_front_bias as p87  # noqa: E402
import phase97_front_prev as p97  # noqa: E402
import phase109_prev_decompose as p109  # noqa: E402
import phase116_payout_explore as p116  # noqa: E402
import track_bias_check as tb  # noqa: E402
from keiba_ai import nar_formation as nf  # noqa: E402

OUT = ROOT / "reports" / "phase141_logs" / "explore.json"
P109_OUT = ROOT / "reports" / "phase109_logs" / "explore.json"
REST = 90
MAX_POP = 2
MAIN = ("X1", "X2", "X3")
Z_BONF = 2.3940  # 両側 0.05/3
LIMITS = {"jra": p87.JRA_PERIOD[1], "nar": p86.PERIOD[1]}


# ---- 判定(テストあり。結果の列は使わない) --------------------------------------------------
def days_between(a: str, b: str) -> int:
    return (_date.fromisoformat(b) - _date.fromisoformat(a)).days


def j_rest2(run_dates: list[str], race_date: str, min_date: str, rest: int = REST) -> bool | None:
    """X2: run_dates(昇順・重複なし)のうち race_date より前だけを使う。True = 休み明け 2 走目、False = 対照、None = 外す。
    前々走が min_date(走歴を全部読めている最初の日)より前なら外す(間の走が見えず g2 を長く誤るため。レビュー重大1)。"""
    prior = [d for d in run_dates if d < race_date]
    if len(prior) < 2 or prior[-2] < min_date:
        return None
    g1 = days_between(prior[-1], race_date)
    g2 = days_between(prior[-2], prior[-1])
    if g1 >= rest:
        return None
    return g2 >= rest


def model_top_horse(pw: dict, race_id: str, horse_ids: list[str]) -> str | None:
    """モデルの勝率がレースで最大の馬。値の無い馬が 1 頭でもいれば None。同じ最大が 2 頭以上も None。"""
    vals = [pw.get((race_id, h)) for h in horse_ids]
    if not vals or any(v is None for v in vals):
        return None
    mx = max(vals)
    tops = [h for h, v in zip(horse_ids, vals) if v == mx]
    return tops[0] if len(tops) == 1 else None


def j_x3(pop: int, top: str | None, hid: str, max_pop: int = MAX_POP) -> bool | None:
    if pop > max_pop or top is None:
        return None
    return hid == top


def to_model_rows(rows: list[ha.Row], pw: dict, pt3: dict, hyp_src: str, hyp: str) -> list[ha.Row]:
    """見込みをモデルの値に替えた行(モデルの値が無い馬は除く)。フラグは hyp_src の値を hyp の名前で持つ。"""
    out = []
    for rw in rows:
        key = (rw.race_id, rw.horse_id)
        if key not in pt3 or key not in pw:
            continue
        f = {k: rw.flags[k] for k in ("year", "pop", "surface", "track")}
        f[hyp] = rw.flags.get(hyp_src)
        out.append(replace(rw, exp3=float(pt3[key]), expw=float(pw[key]), flags=f))
    return out


def check_dates(loaded: dict, limits: dict) -> None:
    bad = {k: v for k, v in loaded.items() if v and v > limits[k]}
    if bad:
        raise SystemExit(f"期間の外を読んだ: {bad}")


# ---- 読む ---------------------------------------------------------------------------------
def run_dates_from_days(days: dict) -> dict[str, list[str]]:
    out = defaultdict(set)
    for d, races in days.items():
        for _r, ents, _p in races:
            for x in ents:
                if x.get("horse_id"):
                    out[x["horse_id"]].add(d)
    return {h: sorted(v) for h, v in out.items()}


def _rows(conn, races, days, period, use_jra, jra_runs, run_dates, pw, min_date) -> list[ha.Row]:
    pred, prev = p97.formation_prev(days, period, use_jra, jra_runs)
    res = p109.prev_results(days)
    enr = {k: p109.enrich(v, res) for k, v in p109.tag_prev(prev, days).items()}
    races_p = [r for r in races if period[0] <= r.date <= period[1]]
    tops = {r.race_id: model_top_horse(pw, r.race_id, [x.horse_id for x in r.runners]) for r in races_p} if pw else {}
    key = lambda r, x: (r.race_id, x.horse_id)  # noqa: E731
    fns = {
        "C3": lambda r, x, e, s, p: p109.j_main(enr.get(key(r, x)), p, "C3"),
        "C3_p3": lambda r, x, e, s, p: p109.j_main(enr.get(key(r, x)), p, "C3", p109.MAX_POP),
        "X2": lambda r, x, e, s, p: j_rest2(run_dates.get(x.horse_id, []), r.date, min_date),
        "X3": lambda r, x, e, s, p: j_x3(p, tops.get(r.race_id), x.horse_id) if pw else None,
    }
    return le.make_rows(races_p, period, ml.load_entries(conn), None, fns)


def load_jra(with_model: bool) -> dict:
    conn, races, _mk = ml.prepare(p87.JRA_PERIOD[1], fixed_market=tb._market(tb.P37_MARKET, "market"))
    days = nf.load_days(conn, p87.JRA_FROM, p87.JRA_UNTIL, jra=True)
    pw, pt3, minfo = {}, {}, {}
    if with_model:
        cal = json.loads((ROOT / "config" / "calibration.json").read_text(encoding="utf-8"))
        pw, pt3, minfo = p116.jra_model_probs(conn, float(cal["a1:general"]["beta"]))
    rows = _rows(conn, races, days, p87.JRA_PERIOD, True, None, run_dates_from_days(days), pw, p87.JRA_FROM)
    conn.close()
    loaded = {"jra": max(days) if days else None}
    return {"rows": rows, "pw": pw, "pt3": pt3, "model": minfo, "loaded": loaded,
            "rows_max": max(rw.date for rw in rows)}


def load_nar(with_model: bool) -> dict:
    conn, races, _dirs, _conds = nbc.load(p86.PERIOD[1])
    ha.market(races, fit_period=le.NAR_FIT)
    days = nf.load_nar(conn, until=p86.UNTIL)
    ids = {x["horse_id"] for v in days.values() for _r, es, _p in v for x in es if x["horse_id"]}
    jra_runs = {h: [r for r in rs if r.date < p86.UNTIL] for h, rs in nf.load_jra(ids).items()}
    rd = defaultdict(set)
    for h, ds in run_dates_from_days(days).items():
        rd[h].update(ds)
    for h, rs in jra_runs.items():
        rd[h].update(r.date for r in rs)
    run_dates = {h: sorted(v) for h, v in rd.items()}
    pw, pt3, minfo = {}, {}, {}
    if with_model:
        art, sha = p116._check_nar_artifact()
        pw, pt3, minfo = p116.nar_model_probs(art)
        minfo = {**minfo, "nar_model_sha256": sha}
    rows = _rows(conn, races, days, p86.PERIOD, "fallback", jra_runs, run_dates, pw, nf.FROM)
    conn.close()
    jmax = max((r.date for rs in jra_runs.values() for r in rs), default=None)
    loaded = {"nar": max(days) if days else None, "nar_jra_runs": jmax}
    return {"rows": rows, "pw": pw, "pt3": pt3, "model": minfo, "loaded": loaded, "rows_max": max(rw.date for rw in rows)}


# ---- 集計 ---------------------------------------------------------------------------------
def counts(rows: list[ha.Row], names) -> dict:
    out = {}
    for h in names:
        c = Counter(rw.flags.get(h) for rw in rows)
        out[h] = {"true": c[True], "false": c[False], "horses_true": len({rw.horse_id for rw in rows if rw.flags.get(h)})}
    return out


def bonf(md: dict) -> dict:
    e = (md or {}).get("excess_top3") or {}
    if not e:
        return {}
    lo, hi = e["ci95"]
    se = (hi - lo) / (2 * 1.96)
    return {"ci_bonf_normal": [e["diff"] - Z_BONF * se, e["diff"] + Z_BONF * se], "p_bonf": min(1.0, 3 * e["p_two_sided"])}


def model_gap(rows: list[ha.Row], pt3: dict, hyp: str) -> dict:
    """記述: 当てはまる・対照の (モデルの3着内率 − 市場の見込み) の平均。"""
    acc = {True: [], False: []}
    for rw in rows:
        f = rw.flags.get(hyp)
        k = (rw.race_id, rw.horse_id)
        if f is not None and k in pt3:
            acc[bool(f)].append(pt3[k] - rw.exp3)
    return {("flag" if k else "control"): {"n": len(v), "mean": float(np.mean(v)) if v else None} for k, v in acc.items()}


def region(reg: dict, nar: bool) -> dict:
    rows = reg["rows"]
    dec_m = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
    out = {}
    # C3 の市場の版(phase109 の再現)
    out["C3_market"] = le.summarize(rows, "C3", dec_m, by_pop=True)
    # X1: モデルの版
    mrows = to_model_rows(rows, reg["pw"], reg["pt3"], "C3", "X1")
    dec_x = np.quantile([rw.exp3 for rw in mrows], np.linspace(0.1, 0.9, 9))
    out["X1"] = le.summarize(mrows, "X1", dec_x, by_pop=True)
    out["X1"]["model_minus_market(記述)"] = model_gap(rows, reg["pt3"], "C3")
    # レビュー重大3: モデルの版と同じ行で市場の版を出し直す(比較と前提条件はこちら)
    keys = {(rw.race_id, rw.horse_id) for rw in mrows}
    same = [rw for rw in rows if (rw.race_id, rw.horse_id) in keys]
    out["X1_market_same_rows"] = ha.matched_diff(same, "C3", dec_m, np.random.default_rng(0), le.N_BOOT).get("excess_top3")
    mrows3 = to_model_rows(rows, reg["pw"], reg["pt3"], "C3_p3", "X1_p3")
    out["X1_p3(副)"] = {"matched": ha.matched_diff(mrows3, "X1_p3", dec_x, np.random.default_rng(0), le.N_BOOT).get("excess_top3")}
    for h in ("X2", "X3"):
        out[h] = le.summarize(rows, h, dec_m, by_pop=True)
    for h in MAIN:
        out[h]["bonferroni"] = bonf(out[h]["matched"])
    out["X2"]["model_minus_market(記述)"] = model_gap(rows, reg["pt3"], "X2")
    out["X3"]["model_minus_market(記述)"] = model_gap(rows, reg["pt3"], "X3")
    rng = lambda: np.random.default_rng(0)  # noqa: E731
    if nar:
        rs = [rw for rw in rows if rw.date > le.NAR_FIT[1]]
        ms = [rw for rw in mrows if rw.date > le.NAR_FIT[1]]
        out["after_fit(記述)"] = {"X1": ha.matched_diff(ms, "X1", dec_x, rng(), le.N_SENS).get("excess_top3"),
                                 "X2": ha.matched_diff(rs, "X2", dec_m, rng(), le.N_SENS).get("excess_top3"),
                                 "X3": ha.matched_diff(rs, "X3", dec_m, rng(), le.N_SENS).get("excess_top3")}
    else:
        out["surface(記述)"] = {s: {h: ha.matched_diff([rw for rw in (mrows if h == "X1" else rows) if rw.flags["surface"] == s], h,
                                                       dec_x if h == "X1" else dec_m, rng(), le.N_SENS).get("excess_top3") for h in MAIN}
                               for s in ("芝", "ダート")}
    return out


def check_repro(res: dict, name: str) -> dict:
    ref = json.loads(P109_OUT.read_text(encoding="utf-8"))["results"][name]["C3"]["matched"]
    got = res["C3_market"]["matched"]
    ok = got["n"] == ref["n"] and abs(got["excess_top3"]["diff"] - ref["excess_top3"]["diff"]) < 1e-9
    if not ok:
        raise SystemExit(f"phase109 の C3 を再現できない({name}: n {got['n']} / {ref['n']}、diff {got['excess_top3']['diff']} / {ref['excess_top3']['diff']})")
    return {"n": ref["n"], "diff": ref["excess_top3"]["diff"]}


def code_hash() -> str:
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def run(counts_only: bool) -> dict:
    if not counts_only and OUT.exists():
        raise SystemExit("explore.json がある(1 回だけ)")
    t0 = time.time()
    jra, nar = load_jra(True), load_nar(True)
    loaded = {**jra["loaded"], **nar["loaded"], "jra_rows": jra["rows_max"], "nar_rows": nar["rows_max"]}
    check_dates(loaded, {"jra": p87.JRA_PERIOD[1], "jra_rows": p87.JRA_PERIOD[1], "nar": p86.PERIOD[1],
                         "nar_rows": p86.PERIOD[1], "nar_jra_runs": p86.PERIOD[1]})
    names = ("C3", "C3_p3", "X2", "X3")
    cnt = {"jra": counts(jra["rows"], names), "nar": counts(nar["rows"], names),
           "model_coverage": {"jra": sum(1 for rw in jra["rows"] if (rw.race_id, rw.horse_id) in jra["pt3"]) / len(jra["rows"]),
                              "nar": sum(1 for rw in nar["rows"] if (rw.race_id, rw.horse_id) in nar["pt3"]) / len(nar["rows"])}}
    base = {"loaded": loaded, "counts": cnt, "model": {"jra": jra["model"], "nar": nar["model"]}, "code_sha256": code_hash(), "commit": ml.git_head()}
    if counts_only:
        return base
    res = {"jra": region(jra, False), "nar": region(nar, True)}
    repro = {k: check_repro(res[k], k) for k in ("jra", "nar")}
    out = {**base, "jra_period": p87.JRA_PERIOD, "nar_period": p86.PERIOD, "phase109_C3_reproduced": repro, "results": res,
           "note": "Stage 1 探索(結果を見た後の材料、α なし)。結論は P- の案まで。中央の市場は同じ期間で推定、地方の nar_v1 は同じ期間で学習(標本の中)",
           "elapsed_sec": round(time.time() - t0, 1)}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return out


def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--counts", action="store_true")
    g.add_argument("--run", action="store_true")
    a = ap.parse_args(argv)
    out = run(a.counts)
    if a.counts:
        print(json.dumps({k: out[k] for k in ("loaded", "counts", "model")}, ensure_ascii=False, indent=1, default=str))
    else:
        print(json.dumps({"written": str(OUT), "elapsed_sec": out["elapsed_sec"]}, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1:])
