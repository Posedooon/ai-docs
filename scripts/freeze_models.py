"""確認期間の前にモデルを凍結する(phase6 設計 レビュー指摘3)。

config/ の全ファイルと、コード(git のコミット)のハッシュを reports/model_freeze.json に記録する。
凍結後に再学習したら、確認期間はそこから数え直す。既存の記録は上書きせず history に残す。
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


def git(*args: str) -> str:
    return subprocess.run([str(GIT), *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()


def main() -> None:
    if git("status", "--porcelain"):
        sys.exit("未コミットの変更があります。コミットしてから凍結してください。")
    confirm_from = sys.argv[1] if len(sys.argv) > 1 else "2026-10-03"
    record = {
        "frozen_at": datetime.now(timezone(timedelta(hours=9))).isoformat(timespec="seconds"),
        "confirm_from": confirm_from,
        "git_commit": git("rev-parse", "HEAD"),
        "config_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((ROOT / "config").glob("*.json"))},
    }
    history = []
    if OUT.exists():
        prev = json.loads(OUT.read_text(encoding="utf-8"))
        history = prev.get("history", []) + [{k: v for k, v in prev.items() if k != "history"}]
    OUT.write_text(json.dumps({**record, "history": history}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(record, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
