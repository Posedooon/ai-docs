"""phase268 手順 5: 当日の経路の材料の再現(設計 reports/phase268_central_yosou3_design.md 2 章 5)。

同じ日の出馬表の全馬について、学ぶときの元と関数(keiba_jv.db だけの過去走・TARGET の調教 h014.load_training・keiba_jv.db だけの
前走の相手のその後)で作った材料と、当日の元と関数(site_yosou3: keiba_jv.db + keiba.db の過去走・毎日の取得の調教・keiba_jv.db + keiba.db
の前走の相手のその後)で作った材料を比べる。その日の着順・払戻は読まない(過去走は D より前だけ)。

  uv run python scripts/yosou3_check.py [--dates 2026-10-03 2026-10-04 2026-10-10]   → reports/phase268_logs/check_day.json

線(設計 手順 5、先に固定): 欠けの印の一致 99% 以上(馬 × 列)、全部の列の値が一致する馬 98% 以上
(数は完全、調教の z は差 0.05 以内、ほかは 1e-6)。届かなければ「つながない」。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from datetime import date as _date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import yosou3_features as yf  # noqa: E402
import site_yosou3 as sy  # noqa: E402

OUT = ROOT / "reports" / "phase268_logs" / "check_day.json"
DATES = ("2026-10-03", "2026-10-04", "2026-10-10")
Z_COLS = ("T1", "T2", "T3", "T4", "T5", "T8")
LINE_MISSING, LINE_HORSES, Z_TOL, TOL = 0.99, 0.98, 0.05, 1e-6


def learning_card_and_rows(D: str) -> tuple[dict, list, list]:
    """keiba_jv.db だけ: D の出馬表(着順は読まない)、[D−730, D) の過去走、[D−365, D) の前走の相手のその後の行。"""
    lo = (_date.fromisoformat(D) - timedelta(days=yf.HIST_DAYS)).isoformat()
    c = sy.ro(sy.JV_DB)
    try:
        card: dict = {}
        for rid, cond, dist, surf, num, hid, sa, w in c.execute(
                "SELECT r.race_id, r.conditions, r.distance_m, r.surface, e.horse_number, e.horse_id, e.sex_age, e.weight_carried "
                "FROM races r JOIN entries e ON e.race_id = r.race_id WHERE r.date = ? AND r.surface IN ('芝', 'ダート')", (D,)):
            if num is None or not hid:
                continue
            r = card.setdefault(rid, {"conditions": cond or "", "dist": dist, "dirt": int(surf == "ダート"), "horses": {}})
            r["horses"][int(num)] = {"hid": str(hid), "sex_age": sa, "w": w}
        rows, lv = [], []
        for rid, d, cond, dist, hid, num, fin, ab, tm, passing, w in c.execute(
                "SELECT r.race_id, r.date, r.conditions, r.distance_m, e.horse_id, e.horse_number, e.finish_position, j.abnormal, "
                "e.time, e.passing_order, e.weight_carried FROM races r JOIN entries e ON e.race_id = r.race_id "
                "JOIN entries_jv j ON j.race_id = e.race_id AND j.horse_number = e.horse_number "
                "WHERE r.date >= ? AND r.date < ? AND r.surface IN ('芝', 'ダート')", (lo, D)):
            rows.append((rid, d, cond or "", dist, hid or None, int(num or 0), fin, ab not in yf.NOT_STARTED, ab in yf.VALID_FINISH, tm, passing, w))
            lv.append((rid, d, hid, num, fin, ab))
        origins = {str(h): o for h, o in c.execute("SELECT horse_id, origin FROM horses_jv")}
    finally:
        c.close()
    return card, rows, sorted(lv, key=lambda t: t[1]), origins


def compare(a: dict, b: dict) -> tuple[int, int, list]:
    """(欠けの印が一致した列の数, 列の数, 値が違った列 [(列, a, b)])。"""
    same_missing, n, diffs = 0, 0, []
    for k in sorted(set(a) | set(b)):
        x, y = a.get(k), b.get(k)
        xm = x is None or (isinstance(x, float) and math.isnan(x))
        ym = y is None or (isinstance(y, float) and math.isnan(y))
        n += 1
        same_missing += int(xm == ym)
        if xm and ym:
            continue
        if xm != ym:
            diffs.append((k, x, y))
            continue
        tol = Z_TOL if k in Z_COLS else TOL
        if abs(float(x) - float(y)) > tol:
            diffs.append((k, x, y))
    return same_missing, n, diffs


def main() -> None:
    import h014_training_explore as h14
    import site_race_level as srl
    import site_unwon as su

    ap = argparse.ArgumentParser()
    ap.add_argument("--dates", nargs="+", default=list(DATES))
    args = ap.parse_args()
    yf.check_lock()
    last = max((_date.fromisoformat(d) - timedelta(days=1)).isoformat() for d in args.dates)
    print("TARGET の調教を読む(学ぶときの元)", flush=True)
    train_l = h14.load_training(sy.TRAIN_DB, last=last)
    sales, _meta = su.sales_by_horse()
    lv_cfg = srl.load_config()
    out = {"made_at": datetime.now().astimezone().isoformat(timespec="seconds"), "lines": {"missing": LINE_MISSING, "horses": LINE_HORSES,
           "z_tol": Z_TOL, "tol": TOL}, "dates": {}}
    tot_miss, tot_cells, tot_ok, tot_h = 0, 0, 0, 0
    for D in args.dates:
        print(f"{D}: 学ぶときの元", flush=True)
        card_l, rows_l, lv_rows, origins_l = learning_card_and_rows(D)
        lo365 = (_date.fromisoformat(D) - timedelta(days=int(lv_cfg["max_days"]))).isoformat()
        cards = {x["hid"] for r in card_l.values() for x in r["horses"].values()}
        lv_l = srl.compute(D, {"jv": [t for t in lv_rows if t[1] >= lo365], "nk": []}, lv_cfg, cards=cards)
        feat_l = sy.build_day(D, card_l, rows_l, train_l, sales, origins_l, lv_l, None)
        print(f"{D}: 当日の元", flush=True)
        dd = _date.fromisoformat(D)
        card_d = sy.card_rows(D)
        rows_d = sy.history_rows(D, (dd - timedelta(days=yf.HIST_DAYS)).isoformat())
        train_d = sy.load_training_day((dd - timedelta(days=sy.TRAIN_BACK)).isoformat(), (dd - timedelta(days=1)).isoformat())
        conns = su.open_conns()
        try:
            origins_d = su.horse_origins({x["hid"] for r in card_d.values() for x in r["horses"].values()}, conns)
        finally:
            su.close_conns(conns)
        lv_d = srl.compute(D, srl.fetch_rows(D, lo365), lv_cfg)
        feat_d = sy.build_day(D, card_d, rows_d, train_d, sales, origins_d, lv_d, None)
        hl, hd = feat_l["horses"], feat_d["horses"]
        common = sorted(set(hl) & set(hd))
        miss = cells = ok = 0
        per_col: Counter = Counter()
        examples = []
        for h in common:
            sm, n, diffs = compare(hl[h], hd[h])
            miss, cells = miss + sm, cells + n
            ok += int(not diffs)
            for k, x, y in diffs:
                per_col[k] += 1
                if len(examples) < 15:
                    examples.append({"hid": h, "col": k, "learning": x, "day": y})
        res = {"guard_learning": feat_l.get("guard"), "guard_day": feat_d.get("guard"),
               "horses_learning": len(hl), "horses_day": len(hd), "common": len(common),
               "only_learning": len(set(hl) - set(hd)), "only_day": len(set(hd) - set(hl)),
               "missing_agree": round(miss / cells, 5) if cells else None, "horses_all_agree": round(ok / len(common), 5) if common else None,
               "diff_by_col": dict(per_col.most_common()), "examples": examples}
        out["dates"][D] = res
        tot_miss, tot_cells, tot_ok, tot_h = tot_miss + miss, tot_cells + cells, tot_ok + ok, tot_h + len(common)
        print(f"{D}: 共通 {len(common)} 頭・欠けの一致 {res['missing_agree']}・全部一致 {res['horses_all_agree']}・列 {dict(per_col.most_common(6))}",
              flush=True)
    out["total"] = {"horses": tot_h, "missing_agree": round(tot_miss / tot_cells, 5) if tot_cells else None,
                    "horses_all_agree": round(tot_ok / tot_h, 5) if tot_h else None}
    t = out["total"]
    out["verdict"] = "つなぐ" if (t["missing_agree"] or 0) >= LINE_MISSING and (t["horses_all_agree"] or 0) >= LINE_HORSES else "つながない"
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"合計: {t} → {out['verdict']}", flush=True)


if __name__ == "__main__":
    main()
