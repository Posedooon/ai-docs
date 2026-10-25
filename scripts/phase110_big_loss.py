"""phase110 前走の大敗は割り引かれすぎるか(reports/phase110_big_loss_design.md)。読み取りのみ・ネットワークなし。

- 探索(α なし、phase109 の C2 を見た後の逆向き)。前走・市場・期間は phase109 と同じ。
- H080(中央)・H081(地方): D1 大敗(4着以下 かつ 着差 ≥ 2.0 秒)vs 小差の負け(< 1.0 秒)、どちらも 1600m あたりで割り戻す、
  D2 大敗 × 前走の日の前後の偏りが本人に不利 vs 有利(phase87 の resid、本人のレースを除く、符号だけ)。各地域 2 本(多重性 4)。
  D2 は報告を保留(件数だけ、結果は計算しない)。
- 使い方: python scripts/phase110_big_loss.py --counts / --run(1 回だけ、reports/phase110_logs/explore.json)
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
import phase109_prev_decompose as p109  # noqa: E402
import track_bias_check as tb  # noqa: E402
from keiba_ai import nar_formation as nf  # noqa: E402

OUT = ROOT / "reports" / "phase110_logs" / "explore.json"
P109_OUT = ROOT / "reports" / "phase109_logs" / "explore.json"
BIG, SMALL = 2.0, 1.0  # 大敗 ≥ 2.0 秒・小差 < 1.0 秒(1600m あたり。前走の距離で割り戻す。間は外す。2026-10-25 のユーザーの決定)
BASE_DIST = 1600
SENS = (1.5, 3.0)  # 大敗の閾値の感度(対照は同じ)
DIST_BANDS = ((None, 1400, "<=1400"), (1401, 2000, "1401-2000"), (2001, None, ">=2001"))
MARGIN_BANDS = ((None, 0.5, "<0.5"), (0.5, 1.0, "0.5-1.0"), (1.0, 2.0, "1.0-2.0"), (2.0, None, ">=2.0"))
MAX_POP = 3
MAIN = ("D1", "D2")  # 各地域 2 本(多重性 4)
REPORT = ("D1",)  # 今回 結果を計算する主(D2 は件数だけ)
Z_BONF = 2.2414  # 両側 0.05/2 の正規の分位点(地域の中の Bonferroni、95% 区間から正規近似で作る)


# ---- 判定(テストあり。結果の列は使わない) --------------------------------------------------
def margins(ents: list[dict]) -> dict[str, float]:
    """horse_id → 1着の馬とのタイム差(秒)。1着のタイムが無いレースは空。本人のタイムが無い馬は入れない。"""
    wins = [float(x["time"]) for x in ents if p109.fin_band(x.get("finish_position")) == "1" and x.get("time") is not None]
    if not wins:
        return {}
    w = min(wins)
    return {x["horse_id"]: float(x["time"]) - w for x in ents
            if x.get("horse_id") and x.get("time") is not None and p109.fin_band(x.get("finish_position")) is not None}


def prev_results(days: dict) -> dict[tuple[str, str], tuple]:
    """(horse_id, 日付) → (race_id, 着順, 着差 or None, 距離)。"""
    out = {}
    for d, races in days.items():
        for race, ents, _pos in races:
            mg = margins(ents)
            for x in ents:
                if x.get("horse_id"):
                    out[(x["horse_id"], d)] = (race["race_id"], x.get("finish_position"), mg.get(x["horse_id"]), race.get("distance_m"))
    return out


def day_bias(fb: list[dict]) -> dict[str, float | None]:
    """race_id → その日・場・芝ダの、本人のレースを除いた resid の和 /(件数 + tb.K)。他に resid が無ければ None。"""
    grp = defaultdict(list)
    for x in fb:
        if x.get("resid") is not None:
            grp[(x["date"], x["track"], x["surface"])].append((x["race_id"], x["resid"]))
    out = {}
    for x in fb:
        others = [v for rid, v in grp.get((x["date"], x["track"], x["surface"]), []) if rid != x["race_id"]]
        out[x["race_id"]] = sum(others) / (len(others) + tb.K) if others else None
    return out


def side(pos: str, b: float | None) -> str | None:
    """前走の位置と日の偏り b(> 0 = 後ろが来た)→ 不利 / 有利 / None(中・欠け・b = 0)。"""
    if b is None or b == 0 or pos == "中":
        return None
    return "不利" if (pos == "前") == (b > 0) else "有利"


def enrich(prev: dict | None, res: dict, bias: dict) -> dict | None:
    """phase109 の tag 済みの前走に着順・着差・日の偏りの側を足す。前走なし → None。着順か着差が無い → missing。"""
    if prev is None:
        return None
    if prev.get("missing"):
        return {"missing": True}
    none = (None, None, None, None)
    rid, fin, mg, dist = res.get((prev["hid"], prev["date"]), none) if prev.get("nar", True) else none
    fb = p109.fin_band(fin)
    if fb is None or mg is None or mg < 0 or not dist:
        return {"missing": True}
    pos = p109.pos_band(prev["pos4"])
    return {"date": prev["date"], "pos": pos, "fin": fb, "margin": mg, "dist": int(dist), "side": side(pos, bias.get(rid))}


def _ok(pv: dict | None, pop: int, max_pop: int | None) -> bool:
    return bool(pv) and not pv.get("missing") and (max_pop is None or pop <= max_pop)


def loss_kind(pv: dict, big: float = BIG, scaled: bool = True) -> str | None:
    """"big" = 大敗 / "small" = 小差の負け / None = 間(外す)。"""
    f = pv["dist"] / BASE_DIST if scaled else 1.0
    return "big" if pv["margin"] >= big * f else ("small" if pv["margin"] < SMALL * f else None)


def dist_band(dist: int) -> str:
    for lo, hi, nm in DIST_BANDS:
        if (lo is None or dist >= lo) and (hi is None or dist <= hi):
            return nm
    raise ValueError(dist)


def j_main(pv: dict | None, pop: int, kind: str, max_pop: int | None = None, big: float = BIG,
           scaled: bool = True) -> bool | None:
    """主の 2 本。True = 当てはまる / False = 対照 / None = 外す。"""
    if not _ok(pv, pop, max_pop) or pv["fin"] != "4+":
        return None
    lk = loss_kind(pv, big, scaled)
    if kind == "D1":
        return None if lk is None else lk == "big"
    if kind == "D2":
        return None if lk != "big" or pv["side"] is None else pv["side"] == "不利"
    raise ValueError(kind)


def margin_band(m: float) -> str:
    for lo, hi, nm in MARGIN_BANDS:
        if (lo is None or m >= lo) and (hi is None or m < hi):
            return nm
    raise ValueError(m)


def j_band(pv: dict | None, pop: int, band: str) -> bool | None:
    """着差の帯(1〜3着 は "top3")vs 基準(4着以下 かつ <0.5 秒)。"""
    if not _ok(pv, pop, None):
        return None
    b = "top3" if pv["fin"] != "4+" else margin_band(pv["margin"])
    return True if b == band else (False if b == "<0.5" else None)


def j_pos(pv: dict | None, pop: int, pos: str) -> bool | None:
    """記述: 位置 pos の D1。"""
    return j_main(pv, pop, "D1") if _ok(pv, pop, None) and pv["pos"] == pos else None


def j_dist(pv: dict | None, pop: int, band: str) -> bool | None:
    """記述: 前走の距離帯 band の D1。"""
    return j_main(pv, pop, "D1") if _ok(pv, pop, None) and dist_band(pv["dist"]) == band else None


# ---- 作る ---------------------------------------------------------------------------------
def fn_table() -> dict:
    fns = {}
    for k in MAIN:
        fns[k] = (lambda pv, p, k=k: j_main(pv, p, k))
        fns[f"{k}_p3"] = (lambda pv, p, k=k: j_main(pv, p, k, MAX_POP))
    for s in SENS:
        fns[f"sens_D1_{s}"] = (lambda pv, p, s=s: j_main(pv, p, "D1", big=s))
    fns["sens_D1_unscaled"] = lambda pv, p: j_main(pv, p, "D1", scaled=False)
    for b in ("top3", "0.5-1.0", "1.0-2.0", ">=2.0"):
        fns[f"band_{b}"] = (lambda pv, p, b=b: j_band(pv, p, b))
    for pos in ("前", "中", "後"):
        fns[f"pos_{pos}"] = (lambda pv, p, pos=pos: j_pos(pv, p, pos))
    for _lo, _hi, nm in DIST_BANDS:
        fns[f"dist_{nm}"] = (lambda pv, p, nm=nm: j_dist(pv, p, nm))
    return fns


def make_rows(races, period, ents, enr109, enr) -> tuple[list, dict]:
    key = lambda r, x: (r.race_id, x.horse_id)  # noqa: E731
    fns = {k: (lambda r, x, e, s, p, fn=fn: fn(enr.get(key(r, x)), p)) for k, fn in fn_table().items()}
    # 件数だけ: 前走の欠け・D2 の側の欠け・phase109 の C2 の再現
    fns["prev_missing"] = lambda r, x, e, s, p: (lambda pv: None if pv is None else bool(pv.get("missing")))(enr.get(key(r, x)))
    fns["big_side_missing"] = lambda r, x, e, s, p: (lambda pv: None if j_main(pv, p, "D1") is not True else pv["side"] is None)(enr.get(key(r, x)))
    fns["p109_C2"] = lambda r, x, e, s, p: p109.j_main(enr109.get(key(r, x)), p, "C2")
    return le.make_rows(races, period, ents, None, fns), fns


def _load_common(conn, days, period, use_jra, jra_runs, races, dirs):
    _pred, prev = p97.formation_prev(days, period, use_jra, jra_runs)
    tagged = p109.tag_prev(prev, days)
    res109 = p109.prev_results(days)
    enr109 = {k: p109.enrich(v, res109) for k, v in tagged.items()}
    fb = p87.build_fb(races, (min(r.date for r in races), period[1]), dirs, {})
    bias = day_bias(fb)
    res = prev_results(days)
    enr = {k: enrich(v, res, bias) for k, v in tagged.items()}
    races_p = [r for r in races if period[0] <= r.date <= period[1]]
    rows, fns = make_rows(races_p, period, ml.load_entries(conn), enr109, enr)
    fin_ok = [v for v in res.values() if p109.fin_band(v[1]) is not None]
    stats = {"finishers": len(fin_ok), "margin_missing": sum(1 for v in fin_ok if v[2] is None),
             "margin_negative": sum(1 for v in fin_ok if v[2] is not None and v[2] < 0),
             "winner_margin_nonzero": sum(1 for v in fin_ok if p109.fin_band(v[1]) == "1" and v[2] not in (None, 0.0))}
    return rows, fns, stats


def official_check(conn, days: dict) -> dict:
    """中央の公式の着差の列との抜き取り(レビュー 3): 2着で ハナ・アタマ・クビ → 着差 ≤ 0.1 秒、大差 → ≥ 1.5 秒 の割合。"""
    res = prev_results(days)
    off = {(h, d): m for h, d, m in conn.execute(
        "SELECT e.horse_id, r.date, e.margin FROM entries e JOIN races r USING(race_id) WHERE r.date BETWEEN ? AND ?",
        p87.JRA_PERIOD)}
    near, far = [], []
    for k, (_rid, fin, mg, _d) in res.items():
        m = off.get(k)
        if mg is None or not m or not (p87.JRA_PERIOD[0] <= k[1] <= p87.JRA_PERIOD[1]):
            continue
        if str(fin) == "2" and m in ("ハナ", "アタマ", "クビ"):
            near.append(mg <= 0.1 + 1e-9)
        elif m == "大差":
            far.append(mg >= 1.5)
    return {"2nd_close_n": len(near), "2nd_close_le_0.1": round(float(np.mean(near)), 4) if near else None,
            "taisa_n": len(far), "taisa_ge_1.5": round(float(np.mean(far)), 4) if far else None}


def load_jra():
    conn, races, _mk = ml.prepare(p87.JRA_PERIOD[1], fixed_market=tb._market(tb.P37_MARKET, "market"))
    dirs, _conds = tb.load_meta(conn)
    days = nf.load_days(conn, p87.JRA_FROM, p87.JRA_UNTIL, jra=True)
    rows, fns, stats = _load_common(conn, days, p87.JRA_PERIOD, True, None, races, dirs)
    stats["official_check"] = official_check(conn, days)
    return {"rows": rows, "fns": fns, "stats": stats, "max_date": max(days) if days else None,
            "races_max_date": max(r.date for r in races)}


def load_nar():
    conn, races, dirs, _conds = nbc.load(p86.PERIOD[1])
    ha.market(races, fit_period=le.NAR_FIT)
    days = nf.load_nar(conn, until=p86.UNTIL)
    ids = {x["horse_id"] for v in days.values() for _r, es, _p in v for x in es if x["horse_id"]}
    jra_runs = {h: [r for r in rs if r.date < p86.UNTIL] for h, rs in nf.load_jra(ids).items()}
    rows, fns, stats = _load_common(conn, days, p86.PERIOD, "fallback", jra_runs, races, dirs)
    jmax = max((r.date for rs in jra_runs.values() for r in rs), default=None)
    return {"rows": rows, "fns": fns, "stats": stats, "max_date": max(days) if days else None, "jra_runs_max_date": jmax,
            "races_max_date": max(r.date for r in races)}


def counts(reg: dict) -> dict:
    out = {}
    for h in reg["fns"]:
        cc = Counter(rw.flags.get(h) for rw in reg["rows"])
        out[h] = {"true": cc[True], "false": cc[False], "horses_true": len({rw.horse_id for rw in reg["rows"] if rw.flags.get(h)})}
    out["margin_stats"] = reg["stats"]
    return out


def check_repro(c_jra: dict, c_nar: dict) -> dict:
    """phase109 の C2 の件数を再現できるか(前走の取り出しが同じか)。一致しなければ止まる。"""
    ref = json.loads(P109_OUT.read_text(encoding="utf-8"))["counts"]
    got = {k: {"true": c["p109_C2"]["true"], "false": c["p109_C2"]["false"]} for k, c in (("jra", c_jra), ("nar", c_nar))}
    want = {k: {"true": ref[k]["C2"]["true"], "false": ref[k]["C2"]["false"]} for k in ("jra", "nar")}
    if got != want:
        raise SystemExit(f"phase109 の C2 の件数と一致しない: {got} != {want}")
    return want


def _bonf(md: dict) -> dict:
    e = md.get("excess_top3") or {}
    if not e:
        return {}
    lo, hi = e["ci95"]
    se = (hi - lo) / (2 * 1.96)
    return {"ci_bonf_normal": [e["diff"] - Z_BONF * se, e["diff"] + Z_BONF * se], "p_bonf": min(1.0, 2 * e["p_two_sided"])}


def market_part(reg: dict, jra: bool) -> dict:
    rows = reg["rows"]
    deciles = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
    # D2 は報告を保留(H016 の決まりの範囲、2026-10-25 のユーザーの決定)。結果を計算しない(件数だけ)
    skip = {"prev_missing", "big_side_missing", "p109_C2", "D2", "D2_p3"}
    out = {h: le.summarize(rows, h, deciles, by_pop=h in REPORT) for h in reg["fns"] if h not in skip and any(rw.flags.get(h) for rw in rows)}
    for h in REPORT:
        for v in (out.get(h), out.get(f"{h}_p3")):
            if v:
                v["bonferroni"] = _bonf(v["matched"])
    rng = lambda: np.random.default_rng(0)  # noqa: E731
    sub = {}
    if jra:
        for s in ("芝", "ダート"):
            rs = [rw for rw in rows if rw.flags["surface"] == s]
            sub[s] = {h: (ha.matched_diff(rs, h, deciles, rng(), le.N_SENS).get("excess_top3") or {}) for h in REPORT}
    else:
        rs = [rw for rw in rows if rw.date > le.NAR_FIT[1]]  # 市場の推定期間の外(2025-07〜)
        sub["after_fit"] = {h: (ha.matched_diff(rs, h, deciles, rng(), le.N_SENS).get("excess_top3") or {}) for h in REPORT}
    out["subsets(記述)"] = sub
    return out


def run(counts_only: bool = False) -> dict:
    if not counts_only and OUT.exists():
        raise SystemExit("explore.json がある(1 回だけ)")
    t0 = time.time()
    jra, nar = load_jra(), load_nar()
    loaded = {"jra_days": jra["max_date"], "jra_rows": max(rw.date for rw in jra["rows"]), "jra_races": jra["races_max_date"],
              "nar_days": nar["max_date"], "nar_rows": max(rw.date for rw in nar["rows"]), "nar_races": nar["races_max_date"],
              "nar_jra_runs": nar["jra_runs_max_date"]}
    lim_j, lim_n = p87.JRA_PERIOD[1], p86.PERIOD[1]
    p109.check_dates(loaded, {"jra_days": lim_j, "jra_rows": lim_j, "jra_races": lim_j,
                              "nar_days": lim_n, "nar_rows": lim_n, "nar_races": lim_n, "nar_jra_runs": lim_n})
    cj, cn = counts(jra), counts(nar)
    repro = check_repro(cj, cn)
    if counts_only:
        return {"loaded": loaded, "jra": cj, "nar": cn, "phase109_C2_reproduced": repro}
    out = {"commit": ml.git_head(), "jra_period": p87.JRA_PERIOD, "nar_period": p86.PERIOD, "loaded": loaded,
           "counts": {"jra": cj, "nar": cn}, "phase109_C2_reproduced": repro,
           "results": {"jra": market_part(jra, True), "nar": market_part(nar, False)},
           "map": {"H080": "jra.D1・D2", "H081": "nar.D1・D2"},
           "market_fit": {"jra": "phase37 の固定値(2021〜2024 で推定)", "nar": le.NAR_FIT},
           "d2_report": "D2 はユーザーの確認(H016 の決まりの範囲)の前は報告しない(設計 2 章)",
           "note": "探索(α なし、結果を見た後の逆向き)。単位は割合(0.01 = 1pt)。Bonferroni の区間は 95% 区間からの正規近似"}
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
