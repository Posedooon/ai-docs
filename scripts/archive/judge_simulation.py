"""展開シミュレーションの本判定(phase11 設計 9章、phase13 で2段階サンプリング+後半期間を追加。各構成1回だけ)。cli の train-simulation と同じ処理に、
記録用の exclude_ids(拡充前のバックアップDBにあるレース=試作に使ったレース)を加える。DB は読み取り専用。"""
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # scripts/archive/ に移したため(phase30)
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai.model import HorseRaceAdvisor  # noqa: E402
from keiba_ai.model_v2 import load_artifact  # noqa: E402
from keiba_ai.simulation import DEFAULT_SIM_PATH, run_simulation_training, save_simulation  # noqa: E402


def main() -> None:
    conn = sqlite3.connect(f"file:{(ROOT / 'keiba.db').as_posix()}?mode=ro", uri=True)
    proto = sqlite3.connect(f"file:{(ROOT / 'backups' / 'keiba_20261002_pre_phase6.db').as_posix()}?mode=ro", uri=True)
    exclude = frozenset(r for (r,) in proto.execute("SELECT race_id FROM races"))
    art = load_artifact()
    l2 = (art.metrics.get("best_l2") if art is not None else None) or 0.01
    artifact, res = run_simulation_training(conn, HorseRaceAdvisor().score, l2, db_name="keiba.db", exclude_ids=exclude)
    save_simulation(artifact, DEFAULT_SIM_PATH)
    out = ROOT / "reports" / "phase12_logs" / "simulation_judgment.json"
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"l2={l2} 除外(記録用)={len(exclude)} 有効な基準モデル: {artifact.enabled_for or 'なし'}")
    print(json.dumps({k: {"oof": {"passed": v.get("passed"), "races": v.get("races")},
                          "later": {"passed": v["later_period"].get("passed"), "races": v["later_period"].get("races")},
                          "all_passed": v.get("all_passed")} for k, v in res["checks"].items()}, ensure_ascii=False))
    print("先頭ロジット:", res["lead_logit"], "ブロック別:", res["lead_logit_by_block"])


if __name__ == "__main__":
    main()
