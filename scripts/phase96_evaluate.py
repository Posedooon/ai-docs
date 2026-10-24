"""phase96 重賞特化予想(試験)の評価(2027-05-07 以降、H003・H009b の Forward の後に 1 回だけ。計画書 3 章、2026-10-25 に遅らせた)。

- 固定(reports/phase96_logs/fixed.json)と phase95 の固定のハッシュが一致しないと止まる。評価の印があれば止まる。
- 母集団: 期間 start〜end の中央の平地重賞で、A1 の発走前・自動の予想があるレース(phase95 と同じ)。
- 量: 3着内の対数損失(特化 − A1、全馬、×1000/頭)とレースのブートストラップの区間、◎ の 3着内率(特化・A1)、
  材料を 1 つ抜いた版(M1〜M5)。採用は決めない。
使い方: python scripts/phase96_evaluate.py [--dry-run]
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

import build_site as bs  # noqa: E402
import graded_candidates as gc  # noqa: E402
import graded_special as gs  # noqa: E402
import phase95_evaluate as p95  # noqa: E402

MARK = gs.LOGS / "evaluated.json"
B, SEED = 2000, 0
AFTER_H003 = "2027-05-07"
NEEDS = [ROOT / "reports" / "h003_logs" / "forward.json", ROOT / "reports" / "h009b_logs" / "forward.json"]


def load_fixed() -> dict:
    d = json.loads(gs.FIXED.read_text(encoding="utf-8"))
    bad = [p for p, h in d["hashes"].items() if gs.sha256_file(ROOT / p) != h]
    if bad:
        raise SystemExit(f"固定の後に変わったファイルがあります: {bad}")
    return d


def collect(idx, f95: dict, fixed: dict, conn) -> list[dict]:
    races = [r for r in idx.races.values() if r.date and fixed["start"] <= r.date <= fixed["end"] and r.surface in ("芝", "ダート")
             and idx.grade_for(r.name, r.date)]
    preds = p95.pick(conn, {r.rid for r in races})
    signs = {c: v[0] for c, v in gc.CANDIDATES.items()}
    out = []
    for r in sorted(races, key=lambda x: x.rid):
        p = preds.get(r.rid)
        if p is None:
            continue
        probs = json.loads(p["probs_json"]) if p["probs_json"] else {}
        odds = json.loads(p["odds_json"]) if p["odds_json"] else {}
        pre_pop = {n: 1 + sum(1 for o in odds.values() if o < v) for n, v in odds.items()}
        mj = p95.meta_jockeys(r.rid)
        names = dict(conn.execute("select horse_id, horse_name from entries where race_id=?", (r.rid,)).fetchall())
        ents = [e for e in idx.entries.get(r.rid, []) if e[3] is not None or e[4]]
        horses = [(hid, pp, mj.get(names.get(hid)) or jid, num, pre_pop.get(names.get(hid)) or pop, idx.trainer.get((r.rid, num)))
                  for hid, pp, jid, fin, pop, num in ents]
        info = idx.info(r.name, r.date, r.tcode, r.surface, r.distance)
        cands = gc.race_hits(idx, f95, info, r.rid, r.date, r.surface, r.distance, horses, site=True)
        meta = bs.race_meta(conn, r.rid, ROOT / "viz")
        pos = gs.front_set(bs.replay_horses(meta))
        bias = gs.bias_deltas(bs.load_bias_live(r.rid))
        fin = {hid: f for hid, _pp, _j, f, _p, _n in ents}
        hs = [{"key": hid, "name": names.get(hid) or hid, "num": num, "top3": probs.get(hid, {}).get("top3"), "cands": cands.get(hid, []),
               "front_win": gs.prev_front_win(idx, hid, r.date), "bias": bias.get(num), "pos": pos.get(num)}
              for hid, _pp, _j, num, _pop, _t in horses]
        out.append({"rid": r.rid, "fin": fin, "versions": {v: gs.special(hs, signs, drop=None if v == "full" else v)
                                                            for v in ("full", *gs.MATERIALS)},
                    "has_bias": bool(bias), "has_pos": bool(pos)})
    return out


def ll(p: float, y: bool) -> float:
    return -(math.log(p) if y else math.log(1 - p))


def evaluate(races: list[dict]) -> dict:
    res = {}
    for v in ("full", *gs.MATERIALS):
        per_race = []
        top_sp = top_a1 = 0
        for r in races:
            rows = [x for x in r["versions"][v] if x["key"] in r["fin"]]
            y = {x["key"]: bool(r["fin"][x["key"]] and r["fin"][x["key"]] <= 3) for x in rows}
            d = sum(ll(min(0.99, max(0.01, x["top3"])), y[x["key"]]) - ll(x["sp"], y[x["key"]]) for x in rows)  # + = 特化が良い
            per_race.append((d, len(rows)))
            if rows:
                top_sp += y[rows[0]["key"]]
                a1 = max(rows, key=lambda x: x["top3"])
                top_a1 += y[a1["key"]]
        n = sum(k for _d, k in per_race)
        est = sum(d for d, _k in per_race) / n if n else None
        rnd = random.Random(SEED)
        boots = []
        for _ in range(B):
            s = [per_race[rnd.randrange(len(per_race))] for _ in per_race]
            m = sum(k for _d, k in s)
            if m:
                boots.append(sum(d for d, _k in s) / m)
        boots.sort()
        res[v] = {"races": len(races), "horses": n, "logloss_gain_x1000": round(est * 1000, 3) if est is not None else None,
                  "ci95_x1000": [round(boots[int(0.025 * len(boots))] * 1000, 3), round(boots[int(0.975 * len(boots)) - 1] * 1000, 3)]
                  if boots else None, "top_top3_rate_special": round(top_sp / len(races), 4) if races else None,
                  "top_top3_rate_a1": round(top_a1 / len(races), 4) if races else None}
    return res


def main() -> int:
    dry = "--dry-run" in sys.argv
    fixed = load_fixed()
    f95 = gc.load_fixed(check=True)
    if not dry:
        if date.today().isoformat() < fixed["eval_from"]:
            print(f"評価は {fixed['eval_from']} 以降です")
            return 1
        if MARK.exists():
            print(f"評価は 1 回だけです(既に {MARK})")
            return 1
        # 2026-10-25 のユーザーの決定(phase107 設計 6 章 重大4 の b): M2 は H003 の量なので、H003・H009b の Forward の後に評価する
        if date.today().isoformat() < AFTER_H003 or not all(p.exists() for p in NEEDS):
            print(f"評価は {AFTER_H003} 以降、H003・H009b の forward.json ができた後です")
            return 1
    idx = gc.load_index()
    conn = gc.ro("keiba.db")
    conn.row_factory = sqlite3.Row
    races = collect(idx, f95, fixed, conn)
    if dry:
        print(json.dumps({"races": len(races), "with_bias": sum(r["has_bias"] for r in races),
                          "with_pos": sum(r["has_pos"] for r in races)}, ensure_ascii=False))  # 着順は見ない
        return 0
    res = {"evaluated_on": date.today().isoformat(), "versions": evaluate(races),
           "with_bias": sum(r["has_bias"] for r in races), "with_pos": sum(r["has_pos"] for r in races)}
    MARK.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
