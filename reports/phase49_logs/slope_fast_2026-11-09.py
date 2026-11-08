"""坂路の直前の週の時計と成績(記述。2026-11-09 のユーザーの問い「坂路のラスト3Fが12秒未満の馬の成績」「全体タイムが60秒未満の馬の成績」)。読むだけ。

- 窓: 中央 2020-01-01〜2024-12-31 の芝・ダート(keiba_jv.db。research_policy 15.3 A6 の使用済みの開発の窓。2025 以降は読まない)。
- 調教: keiba_training.db の training_slope(美浦 center 0・栗東 center 1 の坂路)。レースの日 D の直前の週 D−7〜D−1 の行。
- 群(結果を見る前に固定):
  S  = 直前の週に坂路の時計が 1 本以上ある馬
  L1 = S のうち、ラスト1F(lap1)の最速が 12.0 秒未満(11.9 以下)。「ラスト3F 12 秒」は 3F では起きないのでラスト1F と読む
  F4 = S のうち、4F の全体の時計(f4)の最速が 60.0 秒未満(59.9 以下)
  参考 L3 = S のうち、ラスト3F(f3)の最速が 36.0 秒未満(1F の平均 12 秒未満。字のままの読み)
- 量: 頭数・勝率・複勝率(3着内)・単勝と複勝の回収率(確定の払戻、1 点 100 円)、人気(確定)の順位ごとの全馬の率から見た見込みとの差。
  取消・除外(entries_jv.abnormal が 取消・競走除外)は外し、競走中止・失格は外れに数える。
- 内訳: 人気帯(1〜3・4〜6・7〜9・10 以下)、年、トレセン(最速の時計を出した場)。区間は開催日のまとまりのブートストラップ 2,000 回の 95%。

  .venv\\Scripts\\python.exe reports\\phase49_logs\\slope_fast_2026-11-09.py
"""
from __future__ import annotations

import json
import sqlite3
from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
JV = ROOT / "keiba_jv.db"
TR = ROOT / "keiba_training.db"
OUT = Path(__file__).with_suffix(".json")
FROM, TO = "2020-01-01", "2024-12-31"
L1_MAX, F4_MAX, L3_MAX = 12.0, 60.0, 36.0
N_BOOT, SEED = 2000, 20261109
BANDS = (("1〜3番人気", 1, 3), ("4〜6番人気", 4, 6), ("7〜9番人気", 7, 9), ("10番人気以下", 10, 99))
OUT_LABELS = {"取消", "出走取消", "競走除外", "発走除外"}  # entries_jv.abnormal は言葉(2020〜24 は 中止・競走除外・取消・降着・失格)
LOSS_LABELS = {"中止", "失格"}


def ro(p: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)


def load_runners() -> tuple[list[dict], dict]:
    c = ro(JV)
    pay = {}
    for rid, bt, comb, yen in c.execute(
            """select p.race_id, p.bet_type, p.combination, p.payout_yen from payouts p join races r using(race_id)
               where r.date between ? and ? and r.surface in ('芝','ダート') and p.bet_type in ('単勝','複勝')""", (FROM, TO)):
        pay[(rid, bt, int(comb))] = pay.get((rid, bt, int(comb)), 0) + int(yen or 0)
    rows, skip = [], defaultdict(int)
    for rid, d, num, hid, fin, pop, ab in c.execute(
            """select e.race_id, r.date, e.horse_number, e.horse_id, e.finish_position, e.popularity, j.abnormal
               from entries e join races r using(race_id)
               left join entries_jv j on j.race_id = e.race_id and j.horse_number = e.horse_number
               where r.date between ? and ? and r.surface in ('芝','ダート')""", (FROM, TO)):
        ab = (ab or "").strip()
        if ab in OUT_LABELS:
            skip["取消・除外"] += 1
            continue
        if fin is None and ab not in LOSS_LABELS:
            skip["着順なし(異常の区分も無い)"] += 1
            continue
        f = int(fin) if fin is not None else 99
        rows.append({"race_id": rid, "date": d, "num": int(num), "horse_id": hid, "fin": f,
                     "pop": int(pop) if pop is not None else None,
                     "win_pay": pay.get((rid, "単勝", int(num)), 0) if f == 1 else 0,
                     "place_pay": pay.get((rid, "複勝", int(num)), 0)})
    c.close()
    return rows, dict(skip)


def load_slope() -> dict:
    c = ro(TR)
    by = defaultdict(list)
    d0 = (date.fromisoformat(FROM) - timedelta(days=8)).isoformat()
    for ce, d, hid, l1, f4, f3 in c.execute(
            "select center, date, horse_id, lap1, f4, f3 from training_slope where date between ? and ?", (d0, TO)):
        if l1 is None and f4 is None and f3 is None:
            continue
        by[hid].append((date.fromisoformat(d).toordinal(), l1, f4, f3, ce))
    c.close()
    out = {}
    for h, recs in by.items():
        recs.sort(key=lambda x: x[0])  # 日付だけで並べる(時計の NULL を比べない)
        out[h] = ([x[0] for x in recs], recs)
    return out


def best(ws: list, k: int) -> tuple | None:
    xs = [w for w in ws if w[k] is not None]
    return min(xs, key=lambda w: (w[k], w[0])) if xs else None


def attach(rows: list[dict], slope: dict) -> None:
    for r in rows:
        D = date.fromisoformat(r["date"]).toordinal()
        keys, recs = slope.get(r["horse_id"], ([], []))
        ws = recs[bisect_left(keys, D - 7):bisect_right(keys, D - 1)]
        r["S"] = bool(ws)
        b1, b4, b3 = best(ws, 1), best(ws, 2), best(ws, 3)
        r["l1"], r["f4"], r["f3"] = (b1[1] if b1 else None), (b4[2] if b4 else None), (b3[3] if b3 else None)
        r["L1"] = b1 is not None and b1[1] < L1_MAX
        r["F4"] = b4 is not None and b4[2] < F4_MAX
        r["L3"] = b3 is not None and b3[3] < L3_MAX
        r["c_l1"], r["c_f4"], r["c_f3"] = (b1[4] if b1 else None), (b4[4] if b4 else None), (b3[4] if b3 else None)


def summarize(rs: list[dict], base: dict) -> dict:
    n = len(rs)
    if n == 0:
        return {"n": 0}
    wins = sum(r["fin"] == 1 for r in rs)
    top3 = sum(r["fin"] <= 3 for r in rs)
    known = [r for r in rs if r["pop"] in base]
    ew = sum(base[r["pop"]][0] for r in known) / len(known) if known else None
    e3 = sum(base[r["pop"]][1] for r in known) / len(known) if known else None
    pops = sorted(r["pop"] for r in known)
    return {"n": n, "win": round(100 * wins / n, 2), "top3": round(100 * top3 / n, 2),
            "win_roi": round(sum(r["win_pay"] for r in rs) / n, 1), "place_roi": round(sum(r["place_pay"] for r in rs) / n, 1),
            "exp_win": round(100 * ew, 2) if ew is not None else None, "exp_top3": round(100 * e3, 2) if e3 is not None else None,
            "pop_median": pops[len(pops) // 2] if pops else None}


def boot(rs: list[dict], base: dict, days: list[str], rng: np.random.Generator) -> dict:
    """開催日のまとまりで回収率(単・複)と、複勝率の見込みとの差(pt)の 95% 区間。"""
    idx = {d: i for i, d in enumerate(days)}
    k = len(days)
    n = np.zeros(k)
    n3 = np.zeros(k)
    wp = np.zeros(k)
    pp = np.zeros(k)
    d3 = np.zeros(k)
    for r in rs:
        i = idx[r["date"]]
        n[i] += 1
        wp[i] += r["win_pay"]
        pp[i] += r["place_pay"]
        if r["pop"] in base:  # 人気が無い行は見込みとの差だけから外す
            n3[i] += 1
            d3[i] += (r["fin"] <= 3) - base[r["pop"]][1]
    C = rng.multinomial(k, np.full(k, 1.0 / k), size=N_BOOT).astype(float)
    nn = C @ n
    q = lambda v: [round(float(x), 1) for x in np.percentile(v, [2.5, 97.5])]  # noqa: E731
    return {"win_roi": q((C @ wp) / nn), "place_roi": q((C @ pp) / nn), "top3_vs_exp_pt": q(100 * (C @ d3) / (C @ n3))}


def main() -> None:
    rows, skip = load_runners()
    slope = load_slope()
    attach(rows, slope)
    by_pop = defaultdict(lambda: [0, 0, 0])
    for r in rows:
        if r["pop"] is not None:
            by_pop[r["pop"]][0] += 1
            by_pop[r["pop"]][1] += r["fin"] == 1
            by_pop[r["pop"]][2] += r["fin"] <= 3
    base = {p: (w / n, t / n) for p, (n, w, t) in by_pop.items() if n}
    days = sorted({r["date"] for r in rows})
    rng = np.random.default_rng(SEED)
    S = [r for r in rows if r["S"]]
    groups = {
        "全馬": rows,
        "直前の週に坂路を走った馬(S)": S,
        "ラスト1F 12.0秒未満(L1)": [r for r in S if r["L1"]],
        "ラスト1F 12.0秒以上(S の残り)": [r for r in S if not r["L1"]],
        "4F 60.0秒未満(F4)": [r for r in S if r["F4"]],
        "4F 60.0秒以上(S の残り)": [r for r in S if not r["F4"]],
        "参考 ラスト3F 36.0秒未満(L3)": [r for r in S if r["L3"]],
        "参考 L1 かつ F4": [r for r in S if r["L1"] and r["F4"]],
    }
    out = {"window": [FROM, TO], "races": len({r["race_id"] for r in rows}), "runners": len(rows), "race_days": len(days),
           "skipped": skip, "S_share": round(100 * len(S) / len(rows), 1),
           "S_center": {str(ce): sum(1 for r in S if (r["c_f4"] if r["c_f4"] is not None else r["c_l1"]) == ce) for ce in (0, 1)},
           "groups": {}, "by_band": {}, "by_year": {}, "by_center": {}}
    for name, rs in groups.items():
        out["groups"][name] = {**summarize(rs, base), "ci": boot(rs, base, days, rng) if rs else None}
    for key, flag in (("L1", "L1"), ("F4", "F4"), ("L3", "L3")):
        out["by_band"][key] = {}
        for bname, lo, hi in BANDS:
            g = [r for r in S if r["pop"] is not None and lo <= r["pop"] <= hi]
            out["by_band"][key][bname] = {"該当": summarize([r for r in g if r[flag]], base),
                                          "S の残り": summarize([r for r in g if not r[flag]], base)}
        out["by_year"][key] = {y: summarize([r for r in S if r[flag] and r["date"][:4] == y], base)
                               for y in ("2020", "2021", "2022", "2023", "2024")}
        cc = {"L1": "c_l1", "F4": "c_f4", "L3": "c_f3"}[key]
        out["by_center"][key] = {nm: {"該当": summarize([r for r in S if r[flag] and r[cc] == ce], base),
                                      "S の残り": summarize([r for r in S if not r[flag] and r[cc] == ce], base)}
                                 for nm, ce in (("美浦", 0), ("栗東", 1))}
    l1s = sorted(r["l1"] for r in S if r["l1"] is not None)
    f4s = sorted(r["f4"] for r in S if r["f4"] is not None)
    pct = lambda xs, p: xs[min(len(xs) - 1, int(p * len(xs)))]  # noqa: E731
    out["dist"] = {"l1_best": {f"p{int(p*100)}": pct(l1s, p) for p in (0.05, 0.25, 0.5, 0.75, 0.95)},
                   "f4_best": {f"p{int(p*100)}": pct(f4s, p) for p in (0.05, 0.25, 0.5, 0.75, 0.95)}}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"ok races={out['races']} runners={out['runners']} days={out['race_days']} -> {OUT.name}")  # 中身は json を UTF-8 で読む


if __name__ == "__main__":
    main()
