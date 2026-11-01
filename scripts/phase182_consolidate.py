"""phase182 の追加(v1.1): 買い目A を単勝・複勝に集約したら(記述。ユーザーの問い 2026-11-01「全部単勝・複勝に集約するなら」)。

- 窓・モデル・補正・除外は phase182 の B と同じ(地方 2026-01〜06、表示の補正 g は 2026-11-01 の版、見送りを使わず全レース)。
- 軸 = 買い目A の 1 点目の 1 頭目(馬単・馬連の規則は勝率 1 位、他は複勝の確率 1 位)。相手 = 買い目に出るほかの馬。
- 形: そのまま / 軸の単勝 1 点 / 軸の複勝 1 点 / 軸の単勝・複勝 各 1 点 / 買い目に出る馬全部の複勝 /
  軸の複勝を買い目A と同じ点数(同じ金額。レースの重みが買い目A と同じになる)。
- そのままとの差は同じレースで、開催日のまとまりの 95%。出力 reports/phase182_logs/consolidate.json(あれば止まる)。
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from db_window_nar import NAR_LIMIT, load_window_nar  # noqa: E402
from phase182_nar_bettype import BANEI, FAV_BANDS, G_DATE, MIN_STARTERS, MODEL_WIN, Acc, Diff, fav_band, month_races, months, price, starters  # noqa: E402

from keiba_ai.payouts import combination_key  # noqa: E402

OUT = ROOT / "reports" / "phase182_logs" / "consolidate.json"
FORMS = {
    "as_is": "買い目A そのまま",
    "axis_win": "軸の単勝 1 点",
    "axis_place": "軸の複勝 1 点",
    "axis_win_place": "軸の単勝・複勝 各 1 点",
    "all_place": "買い目に出る馬全部の複勝(各 1 点)",
    "axis_place_same_yen": "軸の複勝を買い目A と同じ点数(同じ金額)",
}


def main() -> int:
    if OUT.exists():
        raise SystemExit(f"{OUT} がある(上書きしない)")
    import nar_predict as npd
    from keiba_ai import nar_display as nd
    from keiba_ai import nar_model as nm
    from keiba_ai.recommend import build_plan_a

    t0 = time.time()
    art = nm.load_artifact()
    rows = [r for r in nm.build_dataset(end=MODEL_WIN[1], rows_from=MODEL_WIN[0]) if MODEL_WIN[0] <= r.date <= MODEL_WIN[1]]
    if rows and max(r.date for r in rows) > NAR_LIMIT:
        raise SystemExit("地方の上限より後の行がある")
    conn = load_window_nar(*MODEL_WIN)
    by_rid = {rid: (starters(ent), pay) for d0, d1 in months(*MODEL_WIN) for rid, _d, ent, pay in month_races(conn, d0, d1, (BANEI,))}
    conn.close()
    lam2, lam3 = nd.model_lambdas()
    accs = defaultdict(lambda: {f: Acc() for f in FORMS})  # 帯("all"・単勝の帯・"rule:規則")→ 形 → Acc
    diffs = defaultdict(lambda: {f: Diff() for f in FORMS if f != "as_is"})
    used = skipped = 0
    for r in rows:
        st, pay = by_rid.get(r.race_id, (None, {}))
        if st is None or "単勝" not in pay or "複勝" not in pay:
            skipped += 1
            continue
        win, top2, top3 = npd.race_probs(art, r.X)
        horses = [{"horse_number": r.horse_numbers[k], "win": float(w), "top2": float(a), "top3": float(b), "scratched": False}
                  for k, w, a, b in zip(r.keys, win, top2, top3)]
        fp = nd.finish_probs(nd.display_horses(horses, G_DATE), lam2, lam3)
        if fp is None or len(fp.win) < MIN_STARTERS:
            skipped += 1
            continue
        plan = build_plan_a(fp)
        bets = [(b.bet_type, [combination_key([int(x) for x in b.horses], b.bet_type)]) for b in plan.bets]
        axis = plan.bets[0].horses[0]
        members = list(dict.fromkeys(h for b in plan.bets for h in b.horses))
        w = pay["単勝"].get(axis, 0) or 0
        p = pay["複勝"].get(axis, 0) or 0
        n = len(plan.bets)
        res = {"as_is": (n, price(pay, bets)), "axis_win": (1, w), "axis_place": (1, p), "axis_win_place": (2, w + p),
               "all_place": (len(members), sum(pay["複勝"].get(h, 0) or 0 for h in members)), "axis_place_same_yen": (n, p * n)}
        if res["as_is"][1] is None:
            skipped += 1
            continue
        used += 1
        d = r.date
        for band in ("all", fav_band(st[0][2]), f"rule:{plan.rule_key}"):
            for f, (pts, yen) in res.items():
                accs[band][f].add(d, pts, yen)
                if f != "as_is":
                    diffs[band][f].add(d, 100 * pts, yen, 100 * res["as_is"][0], res["as_is"][1])
    order = ("all", *(lab for lab, _lo, _hi in FAV_BANDS), *sorted(b for b in accs if b.startswith("rule:")))
    out = {"phase": "phase182 v1.1", "made_at": datetime.now().isoformat(timespec="seconds"),
           "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
           "window": {"from": MODEL_WIN[0], "to": MODEL_WIN[1], "rows": len(rows), "max_row_date": max(r.date for r in rows) if rows else None},
           "g_date": G_DATE, "races_used": used, "races_skipped": skipped, "forms": FORMS,
           "bands": {b: {"forms": {f: a.out() for f, a in accs[b].items()}, "diff_vs_as_is": {f: x.out() for f, x in diffs[b].items()}}
                     for b in order if b in accs},
           "seconds": round(time.time() - t0, 1)}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("ok", OUT, out["seconds"], "秒")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
