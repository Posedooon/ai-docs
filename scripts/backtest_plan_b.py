"""買い目B(連系・参考、phase21)の過去の的中率(記述的な確認、報告書だけに残す)。

- A1(既定の重み + config/betting_rules.json の β)で walk-forward の予想を作り、確認期間より前の期間について
  券種 × 形ごとに「実際の的中率」と「モデルが見込んだ的中確率の平均」を並べる。
- 的中は着順から判定する(recommend.bet_hits)。回収率は計算しない。頭数・点数はこの結果で変えない(固定値)。
- DB は読み取りのみ。ネットワークなし。

使い方: python scripts/backtest_plan_b.py [開始日 終了日]  (既定: 2025-11-02 〜 2026-09-27 = A1 の基準を作った期間の後)
"""
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai.backtest_bets import load_race_cases, scores_to_win_probabilities  # noqa: E402
from keiba_ai.model import HorseRaceAdvisor  # noqa: E402
from keiba_ai.plan_b import BET_TYPES, FORM_LABELS, FORMS, build_plan_b  # noqa: E402
from keiba_ai.probabilities import compute_finish_probabilities  # noqa: E402
from keiba_ai.recommend import Bet, bet_hits  # noqa: E402


def main(argv: list[str]) -> None:
    start, end = (argv[0], argv[1]) if len(argv) >= 2 else ("2025-11-02", "2026-09-27")
    beta = json.loads((ROOT / "config" / "betting_rules.json").read_text(encoding="utf-8"))["beta"]
    conn = sqlite3.connect(f"file:{ROOT / 'keiba.db'}?mode=ro", uri=True)
    cases = [c for c in load_race_cases(conn, HorseRaceAdvisor().score) if start <= c.date <= end]
    stats = {(bt, f): {"n": 0, "hit": 0, "pred": 0.0, "points": 0} for bt in BET_TYPES for f in FORMS}
    for c in cases:
        if len(set(c.finish.values())) != len(c.finish):  # 同着は除く(着順が一意に決まらない)
            continue
        fp = compute_finish_probabilities(scores_to_win_probabilities(dict(zip(c.keys, c.scores)), beta=beta))
        plan = build_plan_b(fp)
        if plan is None:
            continue
        order = tuple(sorted(c.keys, key=lambda k: c.finish[k]))
        for f in plan["forms"]:
            if not f["available"]:
                continue
            s = stats[(f["type"], f["form"])]
            s["n"] += 1
            s["points"] += len(f["bets"])
            s["pred"] += f["hit_probability"]
            s["hit"] += any(bet_hits(Bet(f["type"], tuple(b["horses"]), 0.0), order, c.head_count) for b in f["bets"])
    print(f"期間 {start}〜{end}、A1(β={beta:.3f})、同着を除く")
    print("| 券種 | 形 | レース数 | 平均点数 | 実際の的中率 | 見込んだ的中確率 |")
    print("|---|---|---|---|---|---|")
    for (bt, f), s in stats.items():
        if s["n"]:
            print(f"| {bt} | {FORM_LABELS[f]} | {s['n']} | {s['points'] / s['n']:.1f} | {s['hit'] / s['n']:.1%} | {s['pred'] / s['n']:.1%} |")


if __name__ == "__main__":
    main(sys.argv[1:])
