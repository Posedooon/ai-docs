"""phase288・289 の当日の天候・馬場の記録で、中央と地方が共通に使う置き場と書き出し(設計 reports/phase288・289 の置き場の章)。

置き場は data/weather_live/。JSON は一時のファイルに書いてから置き換える(読み手が途中の物を読まない)。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data" / "weather_live"
JST = timezone(timedelta(hours=9))
UNKNOWN = "確認できない"


def now_iso() -> str:
    return datetime.now(JST).isoformat(timespec="seconds")


def write_json(p: Path, obj: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def append_jsonl(p: Path, row: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def read_json(p: Path) -> dict | None:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
