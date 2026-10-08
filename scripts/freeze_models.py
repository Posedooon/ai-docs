"""確認期間の前にモデルを凍結する(phase6 設計 レビュー指摘3、phase13 5.5-2 で区分を分割)。

区分:
- main(本命の確率): 勝率・買い目・見送りに関わる設定ファイルとコードのハッシュ、回帰確認の記録のハッシュ。
  ここが変わったら確認期間は数え直し。
- display(展開の表示): シナリオ・シミュレーション・コース図・隊列の精度表示。本命の確率に入らないので、変わっても数え直さない。
既存の記録は上書きせず history に残す。

使い方: python scripts/freeze_models.py [confirm_from] [理由]
"""
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reports" / "model_freeze.json"
GIT = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "MinGit" / "cmd" / "git.exe"
MAIN_CONFIG = ("model_v2.json", "betting_rules.json", "betting_rules_v2.json", "calibration.json")
MAIN_CODE = ("model.py", "model_v2.py", "pace.py", "features.py", "probabilities.py", "recommend.py", "calibration.py", "train_v2.py")
DISPLAY_CODE = ("plan_b.py", "jockey_adj.py")  # 連系の買い目B(phase21)・騎手補正(phase25)。どちらも参考で判定に入らない
MAIN_REGRESSION ="reports/phase13_logs/regression_before.json"  # scripts/regression_snapshot.py の出力(本命の出力の基準)


def git(*args: str) -> str:
    return subprocess.run([str(GIT), *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()


def sha(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def main() -> None:
    if git("status", "--porcelain"):
        sys.exit("未コミットの変更があります。コミットしてから凍結してください。")
    confirm_from = sys.argv[1] if len(sys.argv) > 1 else "2026-10-03"
    reason = sys.argv[2] if len(sys.argv) > 2 else ""
    configs = sorted((ROOT / "config").glob("*.json"))
    record = {
        "frozen_at": datetime.now(timezone(timedelta(hours=9))).isoformat(timespec="seconds"),
        "confirm_from": confirm_from,
        "git_commit": git("rev-parse", "HEAD"),
        "reason": reason,
        "main": {
            "config_sha256": {p.name: sha(p) for p in configs if p.name in MAIN_CONFIG},
            "code_sha256": {n: sha(ROOT / "src" / "keiba_ai" / n) for n in MAIN_CODE},
            "regression_snapshot_sha256": {MAIN_REGRESSION: sha(ROOT / MAIN_REGRESSION)},
            "rule": "この区分が変わったら確認期間は数え直し。cli.py の変更時は scripts/regression_snapshot.py で本命の出力の一致を確かめる",
        },
        "display": {
            "config_sha256": {p.name: sha(p) for p in configs if p.name not in MAIN_CONFIG},
            "code_sha256": {n: sha(ROOT / "src" / "keiba_ai" / n) for n in DISPLAY_CODE},
            "rule": "本命の確率・買い目・見送りに入らない。変わっても確認期間は数え直さない",
        },
    }
    history = []
    if OUT.exists():
        prev = json.loads(OUT.read_text(encoding="utf-8"))
        history = prev.get("history", []) + [{k: v for k, v in prev.items() if k != "history"}]
    OUT.write_text(json.dumps({**record, "history": history}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(record, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
