"""★1 完了後の再評価(phase6 検証計画1)。DB はすべて読み取り専用で開く。

出力: reports/phase6_logs/*_post_expansion.json
- expansion_eval: ★1 の効果(A 拡充前 / B 履歴のみ拡充 / C 学習も拡充、元の4場の OOF)
- ranking_eval: ★2 の効果(拡充後データ)
- speed_figure_eval: 指数の効果(拡充後データ、参考)
- pace_eval: 隊列予想の精度と展開特徴量の効果(拡充後データ)
"""
import json
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # scripts/archive/ に移したため(phase30)
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai.eval_expansion import evaluate_expansion  # noqa: E402
from keiba_ai.eval_pace import evaluate_pace_features, position_accuracy, until_date_for_training  # noqa: E402
from keiba_ai.eval_ranking import evaluate_ranking  # noqa: E402
from keiba_ai.eval_speed_figure import evaluate_speed_figure  # noqa: E402
from keiba_ai.model import HorseRaceAdvisor  # noqa: E402
from keiba_ai.model_v2 import build_dataset  # noqa: E402

OUT = ROOT / "reports" / "phase6_logs"


def ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)


def dump(name: str, obj) -> None:
    (OUT / f"{name}_post_expansion.json").write_text(
        json.dumps(obj, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"saved {name} ({time.strftime('%H:%M:%S')})", flush=True)


def main() -> None:
    score = HorseRaceAdvisor().score
    after = ro(ROOT / "keiba.db")
    before = ro(ROOT / "backups" / "keiba_20261002_pre_phase6.db")
    only = set(sys.argv[1:])

    if not only or "expansion" in only:
        dump("expansion_eval", evaluate_expansion(before, after, score))
    rows = None
    if not only or only & {"ranking", "pace", "speed"}:
        rows = build_dataset(after, score)
        print(f"dataset {len(rows)} races", flush=True)
    if not only or "ranking" in only:
        dump("ranking_eval", evaluate_ranking(after, score, rows=rows))
    if not only or "speed" in only:
        dump("speed_figure_eval", evaluate_speed_figure(after, score))
    if not only or "pace" in only:
        until = until_date_for_training(rows)
        res = {"db": "拡充後(keiba.db)", "until(訓練期間の終わり、この日以降は見ない)": until,
               "position_accuracy": position_accuracy(after, until),
               "pace_features": evaluate_pace_features(after, score, rows=rows)}
        dump("pace_eval", res)


if __name__ == "__main__":
    main()
