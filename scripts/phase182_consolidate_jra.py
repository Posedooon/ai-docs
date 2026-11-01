"""phase182 の追加(v1.2): 中央の買い目A(A1)を単勝・複勝に集約したら(記述。ユーザーの問い 2026-11-01「中央で同じことをすると」)。

- 窓: 中央 2021-01-01〜2024-12-31(履歴は 2020-01-01 から、db_window.load_window)。research_policy 15.3 A6 の範囲。
  2025-01〜2026-09 は読まない(R5・使い切り・取り置き)。予想は今の本命と同じ A1(HorseRaceAdvisor のスコア + β、λ = 1、
  config/betting_rules.json の今の版、fade_check・backtest_bets と同じ作り方)。取消のあるレースは load_race_cases が外す。
- 軸・形・差は phase182_consolidate(地方)と同じ。帯: 全体・1 番人気の確定単勝・規則・判定(買い・少額)・期間
  (β の当てはめの前 2021-01〜2023-09 / 重なる 2023-10〜2024-12)。
- 出力 reports/phase182_logs/consolidate_jra.json(あれば止まる)。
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

from db_window import load_window  # noqa: E402
from phase182_consolidate import FORMS  # noqa: E402
from phase182_nar_bettype import FAV_BANDS, MIN_STARTERS, Acc, Diff, fav_band, price  # noqa: E402

from keiba_ai.backtest_bets import load_race_cases  # noqa: E402
from keiba_ai.betting import scores_to_win_probabilities  # noqa: E402
from keiba_ai.model import HorseRaceAdvisor  # noqa: E402
from keiba_ai.payouts import combination_key  # noqa: E402
from keiba_ai.probabilities import compute_finish_probabilities  # noqa: E402
from keiba_ai.recommend import build_plan_a, decide_skip, load_rules  # noqa: E402

OUT = ROOT / "reports" / "phase182_logs" / "consolidate_jra.json"
HIST_FROM, WIN = "2020-01-01", ("2021-01-01", "2024-12-31")
LIMIT = "2024-12-31"  # 2025-01 以降は読まない
SPLIT = "2023-10-01"  # β の当てはめの期間の始まり


def main() -> int:
    if OUT.exists():
        raise SystemExit(f"{OUT} がある(上書きしない)")
    if WIN[1] > LIMIT:
        raise SystemExit("中央は 2024-12-31 より後を読まない")
    t0 = time.time()
    rules = load_rules()
    conn = load_window(HIST_FROM, WIN[1])
    cases = [c for c in load_race_cases(conn, HorseRaceAdvisor().score) if WIN[0] <= c.date <= WIN[1]]
    max_date = conn.execute("SELECT max(date) FROM races").fetchone()[0]
    conn.close()
    accs = defaultdict(lambda: {f: Acc() for f in FORMS})
    diffs = defaultdict(lambda: {f: Diff() for f in FORMS if f != "as_is"})
    used = skipped = 0
    for c in cases:
        odds = [o for o in c.win_odds.values() if o]
        pay = defaultdict(dict)
        for (bt, comb), yen in c.payouts.items():
            pay[bt][comb] = yen or 0
        if len(c.keys) < MIN_STARTERS or not odds or "単勝" not in pay or "複勝" not in pay:
            skipped += 1
            continue
        probs = scores_to_win_probabilities(dict(zip(c.keys, c.scores)), beta=rules.beta)
        fp = compute_finish_probabilities(probs)
        plan = build_plan_a(fp, rules.disabled_rules)
        if plan is None:
            skipped += 1
            continue
        num = lambda k: str(c.horse_numbers[k])  # noqa: E731
        bets = [(b.bet_type, [combination_key([c.horse_numbers[k] for k in b.horses], b.bet_type)]) for b in plan.bets]
        axis = num(plan.bets[0].horses[0])
        members = list(dict.fromkeys(num(h) for b in plan.bets for h in b.horses))
        w = pay["単勝"].get(axis, 0) or 0
        p = pay["複勝"].get(axis, 0) or 0
        n = len(plan.bets)
        res = {"as_is": (n, price(pay, bets)), "axis_win": (1, w), "axis_place": (1, p), "axis_win_place": (2, w + p),
               "all_place": (len(members), sum(pay["複勝"].get(h, 0) or 0 for h in members)), "axis_place_same_yen": (n, p * n)}
        if res["as_is"][1] is None:
            skipped += 1
            continue
        used += 1
        dec = decide_skip(fp, conditions=c.conditions, race_name=c.race_name, race_date_known=True,
                          missing_id_rows=0, no_history_share=c.no_history_share, rules=rules)
        bands = ["all", fav_band(min(odds)), f"rule:{plan.rule_key}", "period:2021-01〜2023-09" if c.date < SPLIT else "period:2023-10〜2024-12"]
        if dec.verdict in ("買い", "少額"):
            bands.append("verdict:買い・少額")
        for band in bands:
            for f, (pts, yen) in res.items():
                accs[band][f].add(c.date, pts, yen)
                if f != "as_is":
                    diffs[band][f].add(c.date, 100 * pts, yen, 100 * res["as_is"][0], res["as_is"][1])
    order = ("all", "verdict:買い・少額", "period:2021-01〜2023-09", "period:2023-10〜2024-12", *(lab for lab, _lo, _hi in FAV_BANDS),
             *sorted(b for b in accs if b.startswith("rule:")))
    out = {"phase": "phase182 v1.2", "made_at": datetime.now().isoformat(timespec="seconds"),
           "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
           "window": {"history_from": HIST_FROM, "from": WIN[0], "to": WIN[1], "max_date_loaded": max_date},
           "rules": {"beta": rules.beta, "disabled_rules": list(rules.disabled_rules)},
           "races_used": used, "races_skipped": skipped, "forms": FORMS,
           "bands": {b: {"forms": {f: a.out() for f, a in accs[b].items()}, "diff_vs_as_is": {f: x.out() for f, x in diffs[b].items()}}
                     for b in order if b in accs},
           "seconds": round(time.time() - t0, 1)}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("ok", OUT, out["seconds"], "秒")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
