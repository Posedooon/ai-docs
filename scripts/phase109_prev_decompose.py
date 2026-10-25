"""phase109 市場が反応しすぎるのは前走の何か(reports/phase109_prev_decompose_design.md)。読み取りのみ・ネットワークなし。

- 探索(α なし、H003・H069・H070 の結果を見た後の分解)。前走・市場・期間は phase97 と同じ。
- H078(中央)・H079(地方): 前走の 位置(前/中/後)× 着順(1/2〜3/4以下)× 上がり(3 位以内/4 位以下)で、
  C1 位置・C2 着順・C3 上がり・C4 逆向き の 4 本(各地域、多重性 8)。全人気が主、1〜3 番人気は副。
- 使い方: python scripts/phase109_prev_decompose.py --counts / --run(1 回だけ、reports/phase109_logs/explore.json)
"""
from __future__ import annotations

import json
import sys
import time
from collections import Counter, defaultdict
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
import phase88_position_battle as p88  # noqa: E402
import phase97_front_prev as p97  # noqa: E402
import track_bias_check as tb  # noqa: E402
from keiba_ai import nar_formation as nf  # noqa: E402
from keiba_ai import pace  # noqa: E402

OUT = ROOT / "reports" / "phase109_logs" / "explore.json"
P97_OUT = ROOT / "reports" / "phase97_logs" / "explore.json"
FRONT, BACK = pace.FRONT_THRESHOLD, 0.75
UP_TOP = 3
MAX_POP = 3
MAIN = ("C1", "C2", "C3", "C4")  # 各地域 4 本(多重性 8)
Z_BONF = 2.4977  # 両側 0.05/4 の正規の分位点(地域の中の Bonferroni、95% 区間から正規近似で作る)
POS, FIN, UP = ("前", "中", "後"), ("1", "2-3", "4+"), ("上", "下")
BASE_CELL = ("中", "4+", "下")


# ---- 判定(テストあり。結果の列は使わない) --------------------------------------------------
def pos_band(pos4: float) -> str:
    return "前" if pos4 <= FRONT else ("後" if pos4 >= BACK else "中")


def fin_band(fin) -> str | None:
    try:
        f = int(fin)
    except (TypeError, ValueError):
        return None
    if f < 1:
        return None
    return "1" if f == 1 else ("2-3" if f <= 3 else "4+")


def l3f_ranks(ents: list[dict]) -> dict[str, int]:
    """horse_id → 上がりの順位(完走 = 着順のある馬のうち final_3f のある馬の中。同タイムは小さい方の順位)。"""
    vals = [(x["horse_id"], float(x["final_3f"])) for x in ents
            if x.get("horse_id") and x.get("final_3f") is not None and fin_band(x.get("finish_position")) is not None]
    return {h: 1 + sum(1 for _h, w in vals if w < v) for h, v in vals}


def prev_results(days: dict) -> dict[tuple[str, str], tuple]:
    """(horse_id, 日付) → (着順, 上がりの順位 or None)。前走の着順・上がりを引くため。"""
    out = {}
    for d, races in days.items():
        for _race, ents, _pos in races:
            rk = l3f_ranks(ents)
            for x in ents:
                if x.get("horse_id"):
                    out[(x["horse_id"], d)] = (x.get("finish_position"), rk.get(x["horse_id"]))
    return out


def enrich(prev: dict | None, res: dict) -> dict | None:
    """phase97 の前走(pos4)に着順と上がりを足す。前走が無い → None。通過順・着順・上がりのどれかが無い → missing。
    中央の走(転入馬)は着順・上がりを持たないので missing(設計 1 章の規則)。"""
    if prev is None:
        return None
    if prev.get("missing"):
        return {"missing": True}
    fin, up = res.get((prev["hid"], prev["date"]), (None, None)) if prev.get("nar", True) else (None, None)
    fb = fin_band(fin)
    if fb is None or up is None:
        return {"missing": True}
    return {"date": prev["date"], "pos": pos_band(prev["pos4"]), "fin": fb, "up": "上" if up <= UP_TOP else "下",
            "lead": prev["pos4"] == 0.0}


def _ok(pv: dict | None, pop: int, max_pop: int | None) -> bool:
    return bool(pv) and not pv.get("missing") and (max_pop is None or pop <= max_pop)


def j_main(pv: dict | None, pop: int, kind: str, max_pop: int | None = None) -> bool | None:
    """主の 4 本。True = 当てはまる / False = 対照 / None = 外す。"""
    if not _ok(pv, pop, max_pop):
        return None
    pos, fin, up = pv["pos"], pv["fin"], pv["up"]
    top3 = fin in ("1", "2-3")
    if kind == "C1":
        return (True if pos == "前" else False if pos == "後" else None) if top3 else None
    if kind == "C2":
        return (True if fin == "1" else False if fin == "4+" else None) if pos == "前" else None
    if kind == "C3":
        return (up == "上") if top3 else None
    if kind == "C4":
        return pos == "後" and top3 and up == "上"
    raise ValueError(kind)


def j_sub(pv: dict | None, pop: int, kind: str) -> bool | None:
    """感度(全人気): C1 を 1着だけ / C3 を前走で前だけ・後だけ。"""
    if not _ok(pv, pop, None):
        return None
    if kind == "C1_win":
        return j_main(pv, pop, "C1") if pv["fin"] == "1" else None
    if kind in ("C3_front", "C3_back"):
        return j_main(pv, pop, "C3") if pv["pos"] == ("前" if kind == "C3_front" else "後") else None
    raise ValueError(kind)


def j_cell(pv: dict | None, pop: int, cell: tuple[str, str, str]) -> bool | None:
    """18 セルの 1 つ vs 基準のセル(中 × 4着以下 × 上がり下位)。"""
    if not _ok(pv, pop, None):
        return None
    c = (pv["pos"], pv["fin"], pv["up"])
    return True if c == cell else (False if c == BASE_CELL else None)


def check_dates(loaded: dict[str, str | None], limits: dict[str, str]) -> None:
    """読んだ最大の日付が期間の外なら止める(レビュー 2)。"""
    bad = {k: v for k, v in loaded.items() if v and v > limits[k]}
    if bad:
        raise SystemExit(f"期間の外を読んだ: {bad}")


# ---- 作る ---------------------------------------------------------------------------------
def tag_prev(prev: dict, days: dict) -> dict:
    """phase97 の前走に horse_id と、地方 DB の走か(中央の走 = 転入馬の着順なし)を付ける。"""
    nar_dates = defaultdict(set)
    for d, races in days.items():
        for _r, ents, _p in races:
            for x in ents:
                if x.get("horse_id"):
                    nar_dates[x["horse_id"]].add(d)
    out = {}
    for (rid, hid), pv in prev.items():
        out[(rid, hid)] = pv if pv.get("missing") else {**pv, "hid": hid, "nar": pv["date"] in nar_dates[hid]}
    return out


def fn_table() -> dict:
    """名前 → f(pv, pop)。"""
    fns = {}
    for k in MAIN:
        fns[k] = (lambda pv, p, k=k: j_main(pv, p, k))
        fns[f"{k}_p3"] = (lambda pv, p, k=k: j_main(pv, p, k, MAX_POP))
    for k in ("C1_win", "C3_front", "C3_back"):
        fns[f"sub_{k}"] = (lambda pv, p, k=k: j_sub(pv, p, k))
    for c in [(a, b, u) for a in POS for b in FIN for u in UP]:
        if c != BASE_CELL:
            fns["cell_" + "_".join(c)] = (lambda pv, p, c=c: j_cell(pv, p, c))
    return fns


def make_rows(races, period, ents, pred, prev, enr) -> tuple[list, dict]:
    info = p88.info_map(races, pred)
    key = lambda r, x: (r.race_id, x.horse_id)  # noqa: E731
    fns = {k: (lambda r, x, e, s, p, fn=fn: fn(enr.get(key(r, x)), p)) for k, fn in fn_table().items()}
    # 前走の欠け(件数だけ): True = 欠け / False = 使える / None = 前走なし
    fns["prev_missing"] = lambda r, x, e, s, p: (lambda pv: None if pv is None else bool(pv.get("missing")))(enr.get(key(r, x)))
    # 重なりの記述: H003 の近い形(前走の4角が先頭で 1着)・H069 の主(phase97)
    fns["lead_win"] = lambda r, x, e, s, p: (lambda pv: None if not _ok(pv, p, None) else (pv["lead"] and pv["fin"] == "1"))(enr.get(key(r, x)))
    fns["h069_main"] = lambda r, x, e, s, p: p97.j_split(info.get(key(r, x), (None, 0))[0], prev.get(key(r, x)), p)
    return le.make_rows(races, period, ents, None, fns), fns


def _load_common(conn, days, period, use_jra, jra_runs, races):
    pred, prev = p97.formation_prev(days, period, use_jra, jra_runs)
    res = prev_results(days)
    enr = {k: enrich(v, res) for k, v in tag_prev(prev, days).items()}
    races_p = [r for r in races if period[0] <= r.date <= period[1]]
    return make_rows(races_p, period, ml.load_entries(conn), pred, prev, enr)


def load_jra():
    conn, races, _mk = ml.prepare(p87.JRA_PERIOD[1], fixed_market=tb._market(tb.P37_MARKET, "market"))
    days = nf.load_days(conn, p87.JRA_FROM, p87.JRA_UNTIL, jra=True)
    rows, fns = _load_common(conn, days, p87.JRA_PERIOD, True, None, races)
    return {"rows": rows, "fns": fns, "max_date": max(days) if days else None}


def load_nar():
    conn, races, _dirs, _conds = nbc.load(p86.PERIOD[1])
    ha.market(races, fit_period=le.NAR_FIT)
    days = nf.load_nar(conn, until=p86.UNTIL)
    ids = {x["horse_id"] for v in days.values() for _r, es, _p in v for x in es if x["horse_id"]}
    jra_runs = {h: [r for r in rs if r.date < p86.UNTIL] for h, rs in nf.load_jra(ids).items()}  # レビュー 2: 読み込みで絞る
    rows, fns = _load_common(conn, days, p86.PERIOD, "fallback", jra_runs, races)
    jmax = max((r.date for rs in jra_runs.values() for r in rs), default=None)
    return {"rows": rows, "fns": fns, "max_date": max(days) if days else None, "jra_runs_max_date": jmax}


def counts(reg: dict) -> dict:
    out = {}
    for h in reg["fns"]:
        cc = Counter(rw.flags.get(h) for rw in reg["rows"])
        out[h] = {"true": cc[True], "false": cc[False], "horses_true": len({rw.horse_id for rw in reg["rows"] if rw.flags.get(h)})}
    miss = {}
    for k in ("year", "track"):
        c = Counter((rw.flags[k], rw.flags["prev_missing"]) for rw in reg["rows"] if rw.flags.get("prev_missing") is not None)
        miss[k] = {v: round(c[(v, True)] / (c[(v, True)] + c[(v, False)]), 4) for v in sorted({v for v, _ in c})}
    out["prev_missing_rate"] = miss
    rows = reg["rows"]
    out["overlap(記述)"] = {
        "C2_true_lead_win": sum(1 for rw in rows if rw.flags.get("C2") and rw.flags.get("lead_win")),
        "C1_true_h069_main": sum(1 for rw in rows if rw.flags.get("C1") and rw.flags.get("h069_main"))}
    return out


def check_repro(c_jra: dict, c_nar: dict) -> dict:
    """phase97 の主(H069・H070)の件数を再現できるか(前走の取り出しが phase97 と同じか)。一致しなければ止まる。"""
    ref = json.loads(P97_OUT.read_text(encoding="utf-8"))["counts"]
    got = {"jra": c_jra["h069_main"], "nar": c_nar["h069_main"]}
    want = {k: ref[k]["main"] for k in ("jra", "nar")}
    if got != want:
        raise SystemExit(f"phase97 の主の件数と一致しない: {got} != {want}")
    return want


def _bonf(md: dict) -> dict:
    e = md.get("excess_top3") or {}
    if not e:
        return {}
    lo, hi = e["ci95"]
    se = (hi - lo) / (2 * 1.96)
    return {"ci_bonf_normal": [e["diff"] - Z_BONF * se, e["diff"] + Z_BONF * se], "p_bonf": min(1.0, 4 * e["p_two_sided"])}


def market_part(reg: dict, jra: bool) -> dict:
    rows = reg["rows"]
    deciles = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
    skip = {"prev_missing", "lead_win", "h069_main"}
    out = {h: le.summarize(rows, h, deciles, by_pop=h in MAIN) for h in reg["fns"] if h not in skip and any(rw.flags.get(h) for rw in rows)}
    for h in MAIN:
        for v in (out.get(h), out.get(f"{h}_p3")):
            if v:
                v["bonferroni"] = _bonf(v["matched"])
    rng = lambda: np.random.default_rng(0)  # noqa: E731
    sub = {}
    if jra:
        for s in ("芝", "ダート"):
            rs = [rw for rw in rows if rw.flags["surface"] == s]
            sub[s] = {h: (ha.matched_diff(rs, h, deciles, rng(), le.N_SENS).get("excess_top3") or {}) for h in MAIN}
    else:
        rs = [rw for rw in rows if rw.date > le.NAR_FIT[1]]  # 市場の推定期間の外(2025-07〜)
        sub["after_fit"] = {h: (ha.matched_diff(rs, h, deciles, rng(), le.N_SENS).get("excess_top3") or {}) for h in MAIN}
    out["subsets(記述)"] = sub
    return out


def run(counts_only: bool = False) -> dict:
    if not counts_only and OUT.exists():
        raise SystemExit("explore.json がある(1 回だけ)")
    t0 = time.time()
    jra, nar = load_jra(), load_nar()
    loaded = {"jra_days": jra["max_date"], "jra_rows": max(rw.date for rw in jra["rows"]),
              "nar_days": nar["max_date"], "nar_rows": max(rw.date for rw in nar["rows"]), "nar_jra_runs": nar["jra_runs_max_date"]}
    check_dates(loaded, {"jra_days": p87.JRA_PERIOD[1], "jra_rows": p87.JRA_PERIOD[1], "nar_days": p86.PERIOD[1],
                         "nar_rows": p86.PERIOD[1], "nar_jra_runs": p86.PERIOD[1]})
    cj, cn = counts(jra), counts(nar)
    repro = check_repro(cj, cn)
    if counts_only:
        return {"loaded": loaded, "jra": cj, "nar": cn, "phase97_main_reproduced": repro}
    out = {"commit": ml.git_head(), "jra_period": p87.JRA_PERIOD, "nar_period": p86.PERIOD, "loaded": loaded,
           "counts": {"jra": cj, "nar": cn}, "phase97_main_reproduced": repro,
           "results": {"jra": market_part(jra, True), "nar": market_part(nar, False)},
           "map": {"H078": "jra.C1〜C4", "H079": "nar.C1〜C4"},
           "note": "探索(α なし、結果を見た後の分解)。単位は割合(0.01 = 1pt)。Bonferroni の区間は 95% 区間からの正規近似"}
    out["elapsed_sec"] = round(time.time() - t0, 1)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    if "--counts" in sys.argv:
        print(json.dumps(run(counts_only=True), ensure_ascii=False))
    elif "--run" in sys.argv:
        run()
        print("ok", OUT)
    else:
        print(__doc__)
