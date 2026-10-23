"""phase95 重賞の候補の評価(2027-03-31 以降に 1 回だけ。計画書 1.3 の規則どおり)。

- 固定(reports/phase95_logs/fixed.json)のハッシュが一致しないと止まる。評価の印(evaluated.json)があれば止まる。
- 母集団: 期間 start〜end の中央の平地重賞で、A1 の発走前・自動の予想があるレース。人気は予想の発走前のオッズ。
- 出力: reports/phase95_logs/evaluated.json
使い方: python scripts/phase95_evaluate.py [--dry-run]   (--dry-run は件数だけ数え、結果は見ない)
"""
from __future__ import annotations

import json
import math
import random
import sqlite3
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import graded_candidates as gc  # noqa: E402
import graded_trends as gt  # noqa: E402
from keiba_ai.tracking import select_predictions  # noqa: E402

MARK = gc.LOGS / "evaluated.json"
META = ROOT / "logs" / "jra_live" / "meta"
B, SEED = 2000, 0


def pick(conn, rid_set) -> dict:
    """レースごとの発走前・自動の予想(predicted_at が最新)。"""
    out = {}
    for src in ("pre_race", "auto"):
        for r in select_predictions(conn, "a1:general", None, src):
            if r["race_id"] in rid_set and (r["race_id"] not in out or r["predicted_at"] > out[r["race_id"]]["predicted_at"]):
                out[r["race_id"]] = r
    return out


def meta_jockeys(rid: str) -> dict:
    f = META / f"{rid}.json"
    if not f.exists():
        return {}
    try:
        return {h.get("name"): h.get("jockey_id") for h in json.loads(f.read_text(encoding="utf-8")).get("horses") or []}
    except (OSError, ValueError):
        return {}


def collect(idx: gt.Index, fixed: dict, conn) -> tuple[list, dict]:
    races = [r for r in idx.races.values() if r.date and fixed["start"] <= r.date <= fixed["end"] and r.surface in ("芝", "ダート")
             and idx.grade_for(r.name, r.date)]
    preds = pick(conn, {r.rid for r in races})
    counts = {"races": len(races), "no_prediction": 0, "final_odds": 0, "db_jockey": 0, "no_trainer": 0, "no_body_weight": 0}
    rows = []
    for r in sorted(races, key=lambda x: x.rid):
        p = preds.get(r.rid)
        if p is None:
            counts["no_prediction"] += 1
            continue
        names = dict(conn.execute("select horse_id, horse_name from entries where race_id=?", (r.rid,)).fetchall())
        odds = json.loads(p["odds_json"]) if p["odds_json"] else {}
        mj = meta_jockeys(r.rid)
        ents = [e for e in idx.entries.get(r.rid, []) if e[3] is not None or e[4]]  # 取消・除外を除く(中止は残す)
        pre_pop = {n: 1 + sum(1 for o in odds.values() if o < v) for n, v in odds.items()}
        horses = []
        for hid, pp, jid, fin, pop, num in ents:
            name = names.get(hid)
            pp_pop = pre_pop.get(name)
            if pp_pop is None:
                counts["final_odds"] += 1
            jid2 = mj.get(name) or jid
            counts["db_jockey"] += not mj.get(name)
            tk = gc.trainer_key(idx, r.rid, num, fixed["trainer_map"])
            counts["no_trainer"] += tk is None
            horses.append(((hid, pp, jid2, num, pp_pop or pop, tk), fin))
        info = idx.info(r.name, r.date, r.tcode, r.surface, r.distance)
        hits = gc.race_hits(idx, fixed, info, r.rid, r.date, r.surface, r.distance, [h for h, _ in horses])
        for h, fin in horses:
            band = gt.pop_band(h[4])
            if not band:
                continue
            d = idx.detail.get((r.rid, h[3]))
            counts["no_body_weight"] += not (d and d[4])
            rows.append({"rid": r.rid, "band": band, "top3": bool(fin and fin <= 3), "hits": hits.get(h[0], []),
                         "has_bw": bool(d and d[4])})
    return rows, counts


def evaluate(rows: list, fixed: dict) -> dict:
    rate, adj = fixed["band_rate"], fixed["adj"]
    out = {}
    for cid, (sign, *_rest) in fixed["candidates"].items():
        sel = [x for x in rows if cid in x["hits"] and (cid != "Gbw-" or x["has_bw"])]
        if not sel:
            out[cid] = {"n": 0}
            continue
        by_race: dict[str, list] = {}
        for x in sel:
            by_race.setdefault(x["rid"], []).append(x["top3"] - rate[x["band"]])
        diff = sum(v for vs in by_race.values() for v in vs) / len(sel)
        rnd = random.Random(SEED)
        keys = list(by_race)
        boots = []
        for _ in range(B):
            vs = [v for k in (rnd.choice(keys) for _ in keys) for v in by_race[k]]
            boots.append(sum(vs) / len(vs))
        boots.sort()
        p_two = min(1.0, 2 * min(sum(b <= 0 for b in boots), sum(b >= 0 for b in boots)) / B)
        s = 1 if sign == "+" else -1

        def ll(p, y):
            return -(math.log(p) if y else math.log(1 - p))
        dll = sum(ll(rate[x["band"]], x["top3"]) - ll(min(0.99, max(0.01, rate[x["band"]] + s * adj)), x["top3"]) for x in sel) / len(sel)
        out[cid] = {"n": len(sel), "races": len(keys), "diff_pt": round(diff * 100, 2),
                    "ci95_pt": [round(boots[int(0.025 * B)] * 100, 2), round(boots[int(0.975 * B) - 1] * 100, 2)],
                    "same_direction_as_prior": (diff > 0) == (sign == "+"), "p_boot_two_sided": round(p_two, 4),
                    "logloss_gain_x1000": round(dll * 1000, 3)}
    ps = sorted((v["p_boot_two_sided"], k) for k, v in out.items() if v.get("n"))
    m = len(ps)
    for i, (p, k) in enumerate(ps, 1):  # BH の参考の値(判定には使わない)
        out[k]["bh_ref"] = round(min(1.0, p * m / i), 4)
    return out


def main() -> int:
    dry = "--dry-run" in sys.argv
    fixed = gc.load_fixed(check=True)
    if not dry:
        if date.today().isoformat() < fixed["eval_from"]:
            print(f"評価は {fixed['eval_from']} 以降です")
            return 1
        if MARK.exists():
            print(f"評価は 1 回だけです(既に {MARK})")
            return 1
    idx = gc.load_index()
    conn = gc.ro("keiba.db")
    conn.row_factory = sqlite3.Row
    rows, counts = collect(idx, fixed, conn)
    if dry:
        print(json.dumps({"counts": counts, "horses": len(rows)}, ensure_ascii=False))  # 当たり・着順は出さない
        return 0
    digest = gc.build_fixed(idx)["data_sha256"]  # 固定の時点のデータの要約と一致するか(違えば記録して理由を調べる)
    res = {"evaluated_on": date.today().isoformat(), "data_digest_match": digest == fixed["data_sha256"], "counts": counts,
           "horses": len(rows), "candidates": evaluate(rows, fixed)}
    MARK.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
