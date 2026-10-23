"""phase95 B1: 過去の仮説の、2000〜2019 の重賞のデータでの記述の追試(H067、計画書 2.1)。α なし・1 回だけ。

定義は元の設計書に合わせ、重賞のデータで変えた所を DIFFS に書く:
- H003(phase37 H8): 前走(中央・365 日以内)の通過順位の最初が 1 で 1着。主の対照 = 前走で逃げずに 1着。量 = 超過 3着内。
- H004(H9a): 馬体重の増減 ≤ −20kg で前走から 64 日以上。対照 = 前走から 70 日以上で増減 ±19kg 以内。量 = 超過 3着内。
- H005(H9b): 増減 ≥ +20kg で前走から 64 日以上。対照は H004 と同じ。量 = 超過勝率。
- H011 A_down(phase46): 前走の格が今回より上で前走 4着以下。対照 = 前走が今回と同じ格で 4着以下。量 = 超過 3着内。
- H038(phase83): 馬場が重・不良で馬体重 480kg 以下。対照 = 同じ馬場で 480kg 超。量 = 超過 3着内。
出力: reports/phase95_logs/b1.json
"""
from __future__ import annotations

import json
import random
import sqlite3
import sys
from bisect import bisect_right
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import graded_trends as gt  # noqa: E402

OUT = ROOT / "reports" / "phase95_logs" / "b1.json"
FROM, TO = "2000-01-01", "2019-12-31"
B, SEED, NBIN = 2000, 0, 20
CLASS_RANK = {"条件": 0, "L・OP": 1, "G3": 2, "G2": 3, "G1": 4}
DIFFS = {
    "共通": "母集団は平地の重賞だけ(元は全レース)。市場の見込みは単勝オッズの 20 区分ごとの率(元は phase31 の期待 3着内率と十分位の重み)。"
            "差は当てはまる馬の超過の平均 − 対照の超過の平均(元は層ごとの重みづけ)。区間は開催日のブートストラップ 2,000 回。",
    "H003": "前走は中央の出走だけ(地方・海外は数えない、元と同じ)。地方の DB での出走の除外は行えない",
    "H011": "格は G1/G2/G3/L・OP/条件(元はクラスの段)。今回は重賞なので A_down は G1→G2・G3 など",
    "H038": "馬体重・馬場は結果のページの値",
}


def ro(name: str):
    return sqlite3.connect(f"file:{(ROOT / name).as_posix()}?mode=ro", uri=True, timeout=120)


def main() -> int:
    if OUT.exists() and "--counts" not in sys.argv:
        print(f"1 回だけです(既に {OUT})")
        return 1
    g = ro("keiba_graded.db")
    idx = gt.Index([], None, {}, g)
    cond = dict(g.execute("select race_id, track_condition from graded_races_ext").fetchall())
    odds = {(r, n): o for r, n, o in g.execute("select race_id, horse_number, win_odds from graded_entries")}
    races = sorted((r.rid, r.date) for r in idx.races.values() if r.date and FROM <= r.date <= TO and r.surface in ("芝", "ダート")
                   and idx.grades.get(r.rid) in ("G1", "G2", "G3"))
    rows = []
    for rid, d in races:
        grade = idx.grades[rid]
        for hid, _pp, _j, fin, _pop, num in idx.entries.get(rid, []):
            o = odds.get((rid, num))
            if fin is None or not o:
                continue
            det = idx.detail.get((rid, num)) or (None,) * 6
            prior = idx.prior(hid, d)
            prev = prior[-1] if prior else None
            x = {"rid": rid, "date": d, "odds": o, "top3": fin <= 3, "win": fin == 1, "bw": det[4], "bwd": det[5],
                 "cond": cond.get(rid), "grade": grade}
            if prev:
                d0, rid0, fin0 = prev
                x["gap"] = gt._days(d, d0)
                x["prev_fin"] = fin0
                p = idx.prun.get((hid, rid0))
                first = next((int(v) for v in ((p[1] if p else "") or "").split("-") if v.isdigit()), None)
                x["prev_first"] = first
                r0 = idx.races.get(rid0)
                x["prev_cls"] = (idx.grades.get(rid0) if r0 else None) or (idx.ext.get(rid0, (None, None))[1])
            rows.append(x)
    # 市場の見込み: 単勝オッズの 20 区分ごとの 3着内率・勝率
    os_ = sorted(x["odds"] for x in rows)
    cuts = [os_[int(len(os_) * k / NBIN)] for k in range(1, NBIN)]
    agg = defaultdict(lambda: [0, 0, 0])
    for x in rows:
        x["bin"] = bisect_right(cuts, x["odds"])
        a = agg[x["bin"]]
        a[0] += 1
        a[1] += x["top3"]
        a[2] += x["win"]
    for x in rows:
        a = agg[x["bin"]]
        x["ex_top3"] = x["top3"] - a[1] / a[0]
        x["ex_win"] = x["win"] - a[2] / a[0]

    def rank(c):
        return CLASS_RANK.get(c)

    defs = {
        "H003": (lambda x: x.get("gap", 999) <= 365 and x.get("prev_fin") == 1 and x.get("prev_first") == 1,
                 lambda x: x.get("gap", 999) <= 365 and x.get("prev_fin") == 1 and x.get("prev_first") not in (None, 1), "ex_top3"),
        "H004": (lambda x: x.get("gap", 0) >= 64 and x["bwd"] is not None and x["bwd"] <= -20,
                 lambda x: x.get("gap", 0) >= 70 and x["bwd"] is not None and abs(x["bwd"]) <= 19, "ex_top3"),
        "H005": (lambda x: x.get("gap", 0) >= 64 and x["bwd"] is not None and x["bwd"] >= 20,
                 lambda x: x.get("gap", 0) >= 70 and x["bwd"] is not None and abs(x["bwd"]) <= 19, "ex_win"),
        "H011_A_down": (lambda x: x.get("prev_fin") and x["prev_fin"] >= 4 and rank(x.get("prev_cls")) is not None
                        and rank(x["prev_cls"]) > rank(x["grade"]),
                        lambda x: x.get("prev_fin") and x["prev_fin"] >= 4 and x.get("prev_cls") == x["grade"], "ex_top3"),
        "H038": (lambda x: x["cond"] in ("重", "不良") and x["bw"] is not None and x["bw"] <= 480,
                 lambda x: x["cond"] in ("重", "不良") and x["bw"] is not None and x["bw"] > 480, "ex_top3"),
    }
    if "--counts" in sys.argv:  # 件数だけ(着順は見ない)
        print({k: (sum(1 for x in rows if tr(x)), sum(1 for x in rows if ct(x))) for k, (tr, ct, _q) in defs.items()}, len(races), len(rows))
        return 0
    rnd = random.Random(SEED)
    res = {"period": [FROM, TO], "races": len(races), "horses": len(rows), "diffs_from_original": DIFFS}
    for hid_, (tr, ct, q) in defs.items():
        t_rows = [x for x in rows if tr(x)]
        c_rows = [x for x in rows if ct(x)]
        by_day = defaultdict(lambda: ([], []))
        for x in t_rows:
            by_day[x["date"]][0].append(x[q])
        for x in c_rows:
            by_day[x["date"]][1].append(x[q])
        days = list(by_day)

        def diff(ds):
            t = [v for k in ds for v in by_day[k][0]]
            c = [v for k in ds for v in by_day[k][1]]
            return (sum(t) / len(t) - sum(c) / len(c)) if t and c else None
        est = diff(days)
        boots = sorted(b for b in (diff([rnd.choice(days) for _ in days]) for _ in range(B)) if b is not None)
        res[hid_] = {"n_treated": len(t_rows), "n_control": len(c_rows), "quantity": q,
                     "treated_excess_pt": round(sum(x[q] for x in t_rows) / len(t_rows) * 100, 2) if t_rows else None,
                     "diff_pt": round(est * 100, 2) if est is not None else None,
                     "ci95_pt": [round(boots[int(0.025 * len(boots))] * 100, 2), round(boots[int(0.975 * len(boots)) - 1] * 100, 2)] if boots else None}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
