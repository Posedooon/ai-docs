"""phase97 前に行く人気馬の買いかぶりは前走の位置のせいか(reports/phase97_front_prev_design.md)。読み取りのみ・ネットワークなし。

- 探索(α なし、H045・H056 の結果を見た後の分解)。隊列の予想・市場・期間は phase88 と同じ。
- H069(中央)・H070(地方): 予想で前の 1〜3 番人気のうち、前走で前(前走の4角の位置 ≤ pace.FRONT_THRESHOLD)の馬 vs そうでない馬。
  前走 = 隊列の予想に使う走(nf.Engine.history)の最後の 1 走。
- 使い方: python scripts/phase97_front_prev.py --counts / --run(1 回だけ、reports/phase97_logs/explore.json)
"""
from __future__ import annotations

import bisect
import json
import sys
import time
from collections import Counter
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
import track_bias_check as tb  # noqa: E402
from keiba_ai import nar_formation as nf  # noqa: E402
from keiba_ai import pace  # noqa: E402

OUT = ROOT / "reports" / "phase97_logs" / "explore.json"
THR = pace.FRONT_THRESHOLD
MAX_POP = 3
MAIN = ("H069", "H070")  # 多重性 2


# ---- 判定(テストあり。結果の列は使わない) --------------------------------------------------
def is_p(prev: dict | None, lead_only: bool = False) -> bool | None:
    """前走で前か。lead_only = 前走の4角が先頭(位置 0)。前走が無い・前走に通過順が無い(missing)なら None。"""
    if not prev or prev.get("missing"):
        return None
    return prev["pos4"] == 0.0 if lead_only else prev["pos4"] <= THR


def _pop_ok(pop: int, max_pop: int | None) -> bool:
    return max_pop is None or pop <= max_pop


def j_split(f: dict | None, prev: dict | None, pop: int, max_pop: int | None = MAX_POP) -> bool | None:
    """主: 予想で前の馬のうち、前走で前か(対照は前走で前でない)。"""
    if not f or f["grp"] != "前" or not _pop_ok(pop, max_pop):
        return None
    return is_p(prev)


def j_cell(f: dict | None, prev: dict | None, pop: int, front: bool, p: bool, max_pop: int | None = MAX_POP) -> bool | None:
    """2×2 のセル(予想で前か × 前走で前か)vs 基準(予想で中・後 かつ 前走で前でない)。"""
    if not f or f["grp"] is None or not _pop_ok(pop, max_pop):
        return None
    pp = is_p(prev)
    if pp is None:
        return None
    is_front = f["grp"] == "前"
    if is_front == front and pp == p:
        return True
    return False if (not is_front and not pp) else None


def j_front_nonp(f: dict | None, prev: dict | None, pop: int, max_pop: int | None = MAX_POP) -> bool | None:
    """予想で前 かつ 前走で前でない vs 予想で中・後(H056 の対照と同じ)。"""
    if not f or f["grp"] is None or not _pop_ok(pop, max_pop):
        return None
    if f["grp"] != "前":
        return False
    return True if is_p(prev) is False else None


def j_split_sub(f: dict | None, prev: dict | None, pop: int, kind: str, adj: float | None = None) -> bool | None:
    """感度: 当てはまる側を狭める(対照は前走で前でない、のまま)。
    lead = 前走の4角が先頭 / p_top3・p_out = 前走で前 かつ 前走 3着内・3着外 / adj_le・adj_gt = 予想の位置で分けた中の主。"""
    base = j_split(f, prev, pop)
    if base is None:
        return None
    if kind in ("adj_le", "adj_gt"):
        if adj is None or (adj <= THR) != (kind == "adj_le"):
            return None
        return base
    if base is False:
        return False
    if kind == "lead":
        return True if is_p(prev, lead_only=True) else None
    t3 = prev.get("top3")
    if t3 is None:
        return None
    return True if t3 == (kind == "p_top3") else None


def _top3(fin) -> bool | None:
    try:
        return 1 <= int(fin) <= 3
    except (TypeError, ValueError):
        return None


# ---- 作る ---------------------------------------------------------------------------------
def prev_of(hs: list, prior_any: list[str], date: str, fin: dict, hid: str) -> dict | None:
    """前走の {date, pos4, top3} か {missing: True}。
    レビュー 3: 直近の走(days の中の走、通過順の有無を問わない)に通過順が無ければ、2 走前に戻らず missing にする。
    地方の転入馬で地方の走が無いときは、中央の走(通過順のある走だけ)の最後を前走とする。"""
    last = hs[-1] if hs else None
    if last is not None and not last.date < date:  # レビュー 2: 当日・未来の走は入れない
        raise ValueError(f"前走の日付が対象の日以降: {hid} {last.date} >= {date}")
    if last is not None and last.nar and prior_any and prior_any[-1] != last.date:
        return {"missing": True}
    if last is None:
        return {"missing": True} if prior_any else None
    if last.pos4 is None:
        return {"missing": True}
    return {"date": last.date, "pos4": last.pos4, "top3": _top3(fin.get((hid, last.date))) if last.nar else None}


def formation_prev(days: dict, period: tuple[str, str], use_jra, jra_runs=None) -> tuple[dict, dict]:
    """(race_id, horse_id) → 予想の3角の位置(phase87 と同じ作り)と、前走(prev_of)。前日までの走だけ。"""
    eng = nf.Engine(days, jra_runs)
    fin = {(x["horse_id"], d): x["finish_position"] for d, v in days.items() for _r, es, _p in v for x in es if x["horse_id"]}
    any_dates: dict[str, list[str]] = {}
    for d in sorted(days):
        for _r, es, _p in days[d]:
            for x in es:
                if x["horse_id"] and x["finish_position"] is not None:
                    any_dates.setdefault(x["horse_id"], []).append(d)
    pred, prev = {}, {}
    for d in sorted(days):
        if period[0] <= d <= period[1]:
            for race, ents, _pos in days[d]:
                st = [x for x in ents if x.get("win_odds") and x["horse_id"] and x["horse_number"]]
                if len(st) < 2:
                    continue
                exp = eng.expect(race, st, d, use_jra=use_jra)
                for x, a, h in zip(st, exp.adj_pos3, exp.has_history):
                    key = (race["race_id"], x["horse_id"])
                    pred[key] = a if h else None
                    ad = any_dates.get(x["horse_id"], [])
                    pv = prev_of(eng.history(x["horse_id"], d, use_jra), ad[:bisect.bisect_left(ad, d)], d, fin, x["horse_id"])
                    if pv is not None:
                        prev[key] = pv
        eng.update_day(d)
    return pred, prev


def fn_table() -> dict:
    """名前 → f(form, prev, pop, adj)。"""
    fns = {"main": lambda f, pv, p, a: j_split(f, pv, p),
           "split_all_pop": lambda f, pv, p, a: j_split(f, pv, p, None),
           "front_nonp_vs_back": lambda f, pv, p, a: j_front_nonp(f, pv, p),
           "front_nonp_vs_back_all_pop": lambda f, pv, p, a: j_front_nonp(f, pv, p, None)}
    for front in (True, False):
        for pp in (True, False):
            if not front and not pp:
                continue
            nm = ("F" if front else "B") + ("P" if pp else "N")
            fns[f"cell_{nm}"] = (lambda f, pv, p, a, front=front, pp=pp: j_cell(f, pv, p, front, pp))
            fns[f"cell_{nm}_all_pop"] = (lambda f, pv, p, a, front=front, pp=pp: j_cell(f, pv, p, front, pp, None))
    for kind in ("lead", "p_top3", "p_out", "adj_le", "adj_gt"):
        fns[f"sub_{kind}"] = (lambda f, pv, p, a, kind=kind: j_split_sub(f, pv, p, kind, a))
    return fns


def make_rows(races, period, ents, pred, prev) -> tuple[list, dict]:
    info = p88.info_map(races, pred)
    args = lambda r, x, p: (info.get((r.race_id, x.horse_id), (None, 0))[0], prev.get((r.race_id, x.horse_id)), p,  # noqa: E731
                            pred.get((r.race_id, x.horse_id)))
    fns = {k: (lambda r, x, e, s, p, fn=fn: fn(*args(r, x, p))) for k, fn in fn_table().items()}
    # レビュー 1(記述): 市場の推定期間の外だけの主(地方 2025-07〜。中央は phase37 の固定値で期間全体が推定に使われている)
    fns["main_after_fit"] = lambda r, x, e, s, p: j_split(*args(r, x, p)[:3]) if r.date > le.NAR_FIT[1] else None
    # レビュー 3: 予想で前の 1〜3 番人気で、前走の通過順が欠けているか(件数だけ)
    fns["prev_missing"] = (lambda r, x, e, s, p: (lambda f, pv: None if not f or f["grp"] != "前" or p > MAX_POP or pv is None
                                                  else bool(pv.get("missing")))(*args(r, x, p)[:2]))
    return le.make_rows(races, period, ents, None, fns), fns


def load_jra(check: bool = False):
    conn, races, _mk = ml.prepare(p87.JRA_PERIOD[1], fixed_market=tb._market(tb.P37_MARKET, "market"))
    ents = ml.load_entries(conn)
    days = nf.load_days(conn, p87.JRA_FROM, p87.JRA_UNTIL, jra=True)
    pred, prev = formation_prev(days, p87.JRA_PERIOD, True)
    if check and pred != p87.formation_pred(days, *p87.JRA_PERIOD):
        raise SystemExit("中央の隊列の予想が phase87 と一致しない")
    races_p = [r for r in races if p87.JRA_PERIOD[0] <= r.date <= p87.JRA_PERIOD[1]]
    rows, fns = make_rows(races_p, p87.JRA_PERIOD, ents, pred, prev)
    return {"rows": rows, "fns": fns, "max_date": max(days) if days else None}


def load_nar(check: bool = False):
    conn, races, _dirs, _conds = nbc.load(p86.PERIOD[1])
    ha.market(races, fit_period=le.NAR_FIT)
    ents = ml.load_entries(conn)
    days = nf.load_nar(conn, until=p86.UNTIL)
    ids = {x["horse_id"] for v in days.values() for _r, es, _p in v for x in es if x["horse_id"]}
    pred, prev = formation_prev(days, p86.PERIOD, "fallback", nf.load_jra(ids))
    if check and pred != p87.formation_pred_nar(days, ids):
        raise SystemExit("地方の隊列の予想が phase87 と一致しない")
    races_p = [r for r in races if p86.PERIOD[0] <= r.date <= p86.PERIOD[1]]
    rows, fns = make_rows(races_p, p86.PERIOD, ents, pred, prev)
    return {"rows": rows, "fns": fns, "max_date": max(days) if days else None}


def counts(reg: dict) -> dict:
    out = {}
    for h in reg["fns"]:
        cc = Counter(rw.flags.get(h) for rw in reg["rows"])
        out[h] = {"true": cc[True], "false": cc[False], "horses_true": len({rw.horse_id for rw in reg["rows"] if rw.flags.get(h)})}
    miss = {}
    for key in ("year", "track"):
        c = Counter((rw.flags[key], rw.flags["prev_missing"]) for rw in reg["rows"] if rw.flags.get("prev_missing") is not None)
        miss[key] = {k: round(c[(k, True)] / (c[(k, True)] + c[(k, False)]), 4) for k in sorted({k for k, _ in c})}
    out["prev_missing_rate"] = miss
    return out


def market_part(reg: dict) -> dict:
    rows = reg["rows"]
    deciles = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
    return {h: le.summarize(rows, h, deciles, by_pop=h.endswith("_all_pop")) for h in reg["fns"]
            if h != "prev_missing" and any(rw.flags.get(h) for rw in rows)}


def run(counts_only: bool = False) -> dict:
    if not counts_only and OUT.exists():
        raise SystemExit("explore.json がある(1 回だけ)")
    t0 = time.time()
    jra, nar = load_jra(check=counts_only), load_nar(check=counts_only)
    loaded = {"jra_formation_max_date": jra["max_date"], "nar_formation_max_date": nar["max_date"],
              "jra_rows_max_date": max(rw.date for rw in jra["rows"]), "nar_rows_max_date": max(rw.date for rw in nar["rows"])}
    if max(loaded["jra_formation_max_date"] or "", loaded["jra_rows_max_date"]) > p87.JRA_PERIOD[1] or \
            max(loaded["nar_formation_max_date"] or "", loaded["nar_rows_max_date"]) > p86.PERIOD[1]:
        raise SystemExit(f"期間の外を読んだ: {loaded}")
    if counts_only:
        return {"loaded": loaded, "jra": counts(jra), "nar": counts(nar), "formation_matches_phase87": True}
    out = {"commit": ml.git_head(), "jra_period": p87.JRA_PERIOD, "nar_period": p86.PERIOD, "loaded": loaded,
           "counts": {"jra": counts(jra), "nar": counts(nar)},
           "results": {"jra": market_part(jra), "nar": market_part(nar)},
           "map": {"H069": "jra.main", "H070": "nar.main"},
           "note": "探索(α なし、結果を見た後の分解)。単位は割合(0.01 = 1pt)"}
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
