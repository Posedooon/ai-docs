"""phase120 消し条件(0-0-0-N の掛け合わせ)の前向き順の検証(記述、1 回)。

- 各年 Y(2010〜2024)の中央の平地重賞について、Y より前の同じ回(phase81 の主の回)だけで graded_fade.select の規則を作り、
  その年の出走馬に当てる(サイトの表示と同じ規則・同じ閾値)。
- 量: 消し候補の 3着内率と 1着の数、同じ人気の帯(確定人気)の率との差(帯の率はその年より前の重賞で計算)、単勝回収率、
  「消し候補が全部 3着外だったレース」の割合。年ごとと全体、1〜3 番人気の消し候補だけの表。区間はレース単位のブートストラップ。
- 2024-12-31 より後は読まない(graded_elim.graded_races の上限)。出力 reports/phase120_logs/backtest.json(あれば止まる)。
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import graded_elim as ge  # noqa: E402
import graded_fade as gf  # noqa: E402
import graded_trends as gt  # noqa: E402

OUT = ROOT / "reports" / "phase120_logs" / "backtest.json"
YEARS = range(2010, 2025)
MIN_RUNS = 8  # 規則を作るのに要る過去の回数
B, SEED = 2000, 0
VARIANTS = {"main": (gf.MIN_N, gf.TOP), "n40": (40, gf.TOP), "top5": (gf.MIN_N, 5)}

_cond_cache: dict = {}


def conds_of(idx, wc_of, r, rows, hid, pp, jid, num) -> set:
    key = (r.rid, num)
    if key not in _cond_cache:
        details = {n2: idx.detail.get((r.rid, n2)) for *_x, n2 in rows}
        ages = [d[1] for d in details.values() if d and d[1]]
        sexes = [d[0] for d in details.values() if d and d[0]]
        mixed_age, mixed_sex = any(a >= 4 for a in ages), any(s in ("牡", "セ") for s in sexes)
        d = details.get(num) or (None,) * 6
        _cond_cache[key] = gf.horse_conds(idx, wc_of, hid, r.date, idx.grades.get(r.rid), r.tcode, r.surface, r.distance, pp, jid,
                                          sex=d[0], age=d[1], wc=d[2], aff=d[3], mixed_age=mixed_age, mixed_sex=mixed_sex)
    return _cond_cache[key]


def past_rows(idx, wc_of, runs) -> list:
    return [(conds_of(idx, wc_of, r, rows, hid, pp, jid, num), fin <= 3) for r, rows in runs for hid, pp, jid, fin, _p, num in rows]


def boot_diff(per_race: dict) -> list:
    """per_race: rid -> [n, 差の和]。レース単位のブートストラップの 95% 区間(pt)。"""
    if not per_race:
        return [None, None]
    arr = np.array(list(per_race.values()), dtype=float)
    rng = np.random.default_rng(SEED)
    R = len(arr)
    bm = []
    for _ in range(B):
        w = np.bincount(rng.integers(0, R, R), minlength=R)
        n = w @ arr[:, 0]
        bm.append((w @ arr[:, 1]) / n if n else np.nan)
    return [round(float(np.nanpercentile(bm, 2.5)) * 100, 2), round(float(np.nanpercentile(bm, 97.5)) * 100, 2)]


def summarize(rows: list) -> dict:
    """rows: {flag, top3, fin, band, rate, odds, rid, pop}"""
    out = {}
    for name, sel in (("flagged", lambda x: x["flag"]), ("not_flagged", lambda x: not x["flag"]),
                      ("flagged_pop1_3", lambda x: x["flag"] and x["pop"] and x["pop"] <= 3),
                      ("flagged_pop4_9", lambda x: x["flag"] and x["pop"] and 4 <= x["pop"] <= 9),
                      ("flagged_multi", lambda x: x["flag"] >= 2)):
        xs = [x for x in rows if sel(x)]
        if not xs:
            out[name] = {"n": 0}
            continue
        n = len(xs)
        with_band = [x for x in xs if x["band"] and x["rate"] is not None]
        per_race = defaultdict(lambda: [0, 0.0])
        for x in with_band:
            per_race[x["rid"]][0] += 1
            per_race[x["rid"]][1] += x["top3"] - x["rate"]
        with_odds = [x for x in xs if x["odds"]]
        out[name] = {"n": n, "top3": sum(x["top3"] for x in xs), "win": sum(x["fin"] == 1 for x in xs),
                     "rate": round(sum(x["top3"] for x in xs) / n * 100, 2),
                     "expected_from_band": round(sum(x["rate"] for x in with_band) / len(with_band) * 100, 2) if with_band else None,
                     "diff_pt": round(sum(x["top3"] - x["rate"] for x in with_band) / len(with_band) * 100, 2) if with_band else None,
                     "diff_ci": boot_diff(per_race),
                     "win_return": round(sum(x["odds"] for x in with_odds if x["fin"] == 1) / len(with_odds) * 100, 1) if with_odds else None,
                     "n_races": len({x["rid"] for x in xs})}
    return out


def main() -> int:
    if OUT.exists():
        print(f"既に実行済みです: {OUT}")
        return 1
    idx, wc_of, odds = ge.load()
    all_races = ge.graded_races(idx, ("2000-01-01", "2024-12-31"))
    by_year = defaultdict(list)
    for r in all_races:
        by_year[int(r.date[:4])].append(r)
    # 帯の率: その年より前の重賞(確定人気)
    band_cum = defaultdict(lambda: [0, 0])
    rate_by_year = {}
    for y in range(2000, 2025):
        rate_by_year[y] = {b: v[1] / v[0] for b, v in band_cum.items() if v[0]}
        for r in by_year[y]:
            for hid, pp, jid, fin, pop, num in idx.entries.get(r.rid, []):
                b = gt.pop_band(pop)
                if fin and b:
                    band_cum[b][0] += 1
                    band_cum[b][1] += fin <= 3
    rows = {v: [] for v in VARIANTS}
    counts = {"races": 0, "skipped_few_runs": 0, "races_with_rules": {v: 0 for v in VARIANTS}, "all_out_races": {v: 0 for v in VARIANTS},
              "races_with_flag": {v: 0 for v in VARIANTS}}
    rules_n = {v: [] for v in VARIANTS}
    for y in YEARS:
        for r in by_year[y]:
            runs = gf.main_runs(idx, r.name, r.date, r.tcode, r.surface, r.distance)
            if len(runs) < MIN_RUNS:
                counts["skipped_few_runs"] += 1
                continue
            counts["races"] += 1
            ents = [x for x in idx.entries.get(r.rid, []) if x[3]]
            prow = past_rows(idx, wc_of, runs)
            cur = [(conds_of(idx, wc_of, r, ents, hid, pp, jid, num), hid, fin, pop, num) for hid, pp, jid, fin, pop, num in ents]
            for v, (min_n, top) in VARIANTS.items():
                rules = gf.select(prow, min_n=min_n, top=top)
                rules_n[v].append(len(rules))
                if rules:
                    counts["races_with_rules"][v] += 1
                flagged_any, flagged_top3 = False, False
                for c, hid, fin, pop, num in cur:
                    k = sum(1 for ru in rules if set(ru["key"].split("|")) <= c)
                    b = gt.pop_band(pop)
                    rows[v].append({"year": y, "rid": r.rid, "flag": k, "top3": fin <= 3, "fin": fin, "pop": pop, "band": b,
                                    "rate": rate_by_year[y].get(b) if b else None, "odds": odds.get((r.rid, num))})
                    if k:
                        flagged_any = True
                        flagged_top3 = flagged_top3 or fin <= 3
                if flagged_any:
                    counts["races_with_flag"][v] += 1
                    counts["all_out_races"][v] += not flagged_top3
    out = {"meta": {"head": ge.head(), "years": [YEARS.start, YEARS.stop - 1], "min_runs": MIN_RUNS, "variants": VARIANTS,
                    "max_date_read": max(r.date for r in all_races)},
           "counts": counts, "rules_per_race": {v: {"mean": round(float(np.mean(x)), 2), "zero": int(sum(1 for a in x if a == 0))} for v, x in rules_n.items()},
           "overall": {v: summarize(rows[v]) for v in VARIANTS},
           "by_year": {v: {str(y): summarize([x for x in rows[v] if x["year"] == y]) for y in YEARS} for v in ("main",)}}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"meta": out["meta"], "counts": counts, "rules_per_race": out["rules_per_race"]}, ensure_ascii=False, indent=1))
    for v in VARIANTS:
        print("==", v)
        for k, s in out["overall"][v].items():
            print(f"  {k:16s}", json.dumps(s, ensure_ascii=False))
    print("== main by year (flagged: n / 3着内率 / 差pt / 勝ち馬を消した数)")
    for y, s in out["by_year"]["main"].items():
        f = s["flagged"]
        print(f"  {y}: n={f.get('n')} rate={f.get('rate')} diff={f.get('diff_pt')} win={f.get('win')} | not: rate={s['not_flagged'].get('rate')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
