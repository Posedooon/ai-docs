"""phase94 地方の馬単・馬連の見込みの楽観の確かめと、変更案の比較(reports/phase94_nar_pair_design.md)。読み取りのみ・ネットワークなし。

- 前向きの記録(10/11〜)で、馬単の規則が選ばれる帯(馬単の見込み 15〜25%)で馬単だけが大きく外れ、上位の馬の勝率は合っていた。
  開発期間の地方モデルの予想(nar_rules と同じ部品で作り直す。学習に使った期間なので勝率は当てはめ済み)で同じ形が出るかを見る。
- 変更案: (1) λ2・λ3 を「1・2・3 着の並び」の尤度で当てはめ直す(2024〜2025 で当てはめ、2026-01〜06 で確かめ)、
  (2) 馬単の規則を止める(build_plan_a の disabled_rules)。規則ごとの見込み・実際・回収率(払戻の記録)で比べる。
- 使い方: python scripts/phase94_nar_pair_check.py → reports/phase94_logs/check.json(あれば止まる)
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import nar_predict as npd  # noqa: E402
from keiba_ai import nar_display as nd  # noqa: E402
from keiba_ai import nar_model as nm  # noqa: E402
from keiba_ai.payouts import combination_key  # noqa: E402
from keiba_ai.probabilities import compute_finish_probabilities  # noqa: E402
from keiba_ai.recommend import bet_hits, build_plan_a  # noqa: E402

OUT = ROOT / "reports" / "phase94_logs" / "check.json"
FIT, TEST = ("2024-01-01", "2025-12-31"), ("2026-01-01", "2026-06-30")
GRID2 = [round(x, 2) for x in np.arange(0.50, 1.21, 0.05)]
BANDS = ((0, .10, "<10%"), (.10, .15, "10-15%"), (.15, .20, "15-20%"), (.20, .25, "20-25%"), (.25, 1.01, "25%+"))


def races() -> list[dict]:
    """開発期間の各レース: 馬番 → 勝率・2着内・3着内(表示と同じ補正の前)、着順、日付。"""
    art = nm.load_artifact()
    out = []
    for r in nm.build_dataset(end=TEST[1], rows_from=FIT[0]):
        if not (FIT[0] <= r.date <= TEST[1]):
            continue
        win, top2, top3 = npd.race_probs(art, r.X)
        nums = [r.horse_numbers[k] for k in r.keys]
        fin = {r.horse_numbers[k]: r.finish.get(k) for k in r.keys}
        out.append({"race_id": r.race_id, "date": r.date, "horses": [{"horse_number": n, "win": float(w), "top2": float(a), "top3": float(b),
                                                                         "scratched": False} for n, w, a, b in zip(nums, win, top2, top3)],
                    "fin": fin})
    return out


def order_of(fin: dict) -> tuple[str, ...]:
    return tuple(str(n) for n, f in sorted(((n, f) for n, f in fin.items() if f), key=lambda x: x[1])[:3])


def exacta_ll(rs: list[dict], lam2: float, lam3: float) -> float:
    """1・2 着の並びの対数尤度(馬単)。"""
    ll = 0.0
    for r in rs:
        o = order_of(r["fin"])
        if len(o) < 2:
            continue
        win = {str(h["horse_number"]): h["win"] for h in r["horses"]}
        s = sum(win.values())
        fp = compute_finish_probabilities({k: v / s for k, v in win.items()}, lam2, lam3)
        ll += np.log(max(fp.pair[fp.index(o[0]), fp.index(o[1])], 1e-12))
    return float(ll)


def band_table(rs: list[dict], lam2: float, lam3: float) -> dict:
    acc = defaultdict(lambda: [0, 0.0, 0.0, 0.0, 0.0])
    for r in rs:
        o = order_of(r["fin"])
        fp = nd.finish_probs(r["horses"], lam2, lam3)
        if fp is None or len(o) < 2:
            continue
        w = fp.win
        h = sorted(w, key=lambda k: -w[k])
        ex = float(fp.pair[fp.index(h[0]), fp.index(h[1])])
        b = next(lb for lo, hi, lb in BANDS if lo <= ex < hi)
        a = acc[b]
        a[0] += 1
        a[1] += ex
        a[2] += float(o[0] == h[0] and o[1] == h[1])
        a[3] += w[h[0]]
        a[4] += float(o[0] == h[0])
    return {b: {"n": n, "exacta_pred": sp / n, "exacta_actual": sy / n, "top_win_pred": sw / n, "top_win_actual": swy / n}
            for b, (n, sp, sy, sw, swy) in acc.items() if n}


def payouts(rids: set[str]) -> dict:
    c = sqlite3.connect(f"file:{(ROOT / 'keiba_nar.db').as_posix()}?mode=ro", uri=True)
    out = defaultdict(dict)
    for rid, bt, comb, yen in c.execute("SELECT race_id, bet_type, combination, payout_yen FROM payouts"):
        if rid in rids:
            out[rid][(bt, comb)] = out[rid].get((bt, comb), 0) + int(yen or 0)
    c.close()
    return out


def rule_table(rs: list[dict], lam2: float, lam3: float, pays: dict, disabled=()) -> dict:
    acc = defaultdict(lambda: [0, 0.0, 0, 0, 0])  # 件数・見込みの和・的中・点数・払戻
    for r in rs:
        o = order_of(r["fin"])
        if len(o) < 3 or r["race_id"] not in pays:
            continue
        fp = nd.finish_probs(r["horses"], lam2, lam3)
        plan = build_plan_a(fp, disabled) if fp is not None else None
        if plan is None:
            continue
        hits = [bet_hits(b, o, len(r["horses"])) for b in plan.bets]
        yen = sum(pays[r["race_id"]].get((b.bet_type, combination_key([int(x) for x in b.horses], b.bet_type)), 0)
                  for b, h in zip(plan.bets, hits) if h)
        a = acc[plan.rule_key]
        a[0] += 1
        a[1] += plan.hit_probability
        a[2] += any(hits)
        a[3] += len(plan.bets)
        a[4] += yen
    tot = [sum(v[i] for v in acc.values()) for i in range(5)]
    out = {k: {"n": n, "pred": sp / n, "actual": h / n, "roi": yen / (pts * 100) if pts else None} for k, (n, sp, h, pts, yen) in acc.items()}
    out["_all"] = {"n": tot[0], "pred": tot[1] / tot[0], "actual": tot[2] / tot[0], "roi": tot[4] / (tot[3] * 100)} if tot[0] else {}
    return out


def run() -> dict:
    if OUT.exists():
        raise SystemExit("check.json がある(1 回だけ)")
    t0 = time.time()
    rs = races()
    fit = [r for r in rs if r["date"] <= FIT[1]]
    test = [r for r in rs if r["date"] >= TEST[0]]
    lam2, lam3 = nd.model_lambdas()
    ll = {l2: exacta_ll(fit, l2, lam3) for l2 in GRID2}
    best2 = max(ll, key=ll.get)
    pays = payouts({r["race_id"] for r in rs})
    out = {"n_races": {"fit": len(fit), "test": len(test)}, "current": {"lam2": lam2, "lam3": lam3}, "best_lam2_exacta_ll(2024-25)": best2,
           "exacta_ll_fit": ll, "exacta_ll_test": {"current": exacta_ll(test, lam2, lam3), "refit": exacta_ll(test, best2, lam3)},
           "band_fit_current": band_table(fit, lam2, lam3), "band_test_current": band_table(test, lam2, lam3),
           "band_test_refit": band_table(test, best2, lam3),
           "rules_test_current": rule_table(test, lam2, lam3, pays), "rules_test_refit": rule_table(test, best2, lam3, pays),
           "rules_test_no_exacta": rule_table(test, lam2, lam3, pays, ("exacta",)),
           "rules_fit_current": rule_table(fit, lam2, lam3, pays), "rules_fit_no_exacta": rule_table(fit, lam2, lam3, pays, ("exacta",)),
           "note": "地方モデルは 2024〜2026-06 で学習している(勝率は当てはめ済み)。λ の当てはめ直しは 2024〜2025、確かめは 2026-01〜06。回収率は確定の払戻"}
    out["elapsed_sec"] = round(time.time() - t0, 1)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


if __name__ == "__main__":
    run()
    print("ok", OUT)
