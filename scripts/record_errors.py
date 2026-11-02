"""前向きの記録(印・平場の影・地方の ◎ の複勝)の書き込みの失敗を数える(2026-11-03 の夜間の点検)。

- 今までは build_site・site_nar が記録の例外を黙って捨てていて、10/31〜11/03 の平場の影の 0 件のように、欠けに気づくのが遅れた。
- サイトは止めない。標準エラーに 1 行(launcher が build_site のログに残す)と、logs/record_errors_<日>.json の種類ごとのレース。
- サイトは作り直しのたびに全部のレースを作るので、数えるのはその日のレースだけで、同じレースは 1 回(n = レースの数)。
- live_launcher の check_records がこのファイルを読んで警告する。記録の中身・書く条件は変えない(呼ぶ側の except に足すだけ)。
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOG_DIR = ROOT / "logs"
JST = timezone(timedelta(hours=9))
MAX_RIDS = 200


def path_of(day: str, log_dir: Path = LOG_DIR) -> Path:
    return log_dir / f"record_errors_{day}.json"


def note(kind: str, rid, race_date: str | None, exc: BaseException, log_dir: Path = LOG_DIR,
         now: datetime | None = None) -> bool:
    """その日のレースの失敗を数える(数えたら True)。ほかの日のレースは数えない。ここで失敗してもサイトは止めない。"""
    now = now or datetime.now(JST)
    day = now.date().isoformat()
    if race_date != day:
        return False
    msg = f"{type(exc).__name__}: {str(exc)[:200]}"
    try:
        p = path_of(day, log_dir)
        d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        en = d.setdefault(kind, {"n": 0, "rids": [], "last": ""})
        if str(rid) in en["rids"]:
            return False
        if len(en["rids"]) < MAX_RIDS:
            en["rids"].append(str(rid))
        en["n"] += 1
        en["last"] = f"{now:%H:%M} {rid}: {msg}"
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, p)
    except Exception:  # noqa: BLE001
        pass
    try:
        print(f"記録の失敗({kind}) {rid}: {msg}", file=sys.stderr)
    except Exception:  # noqa: BLE001
        pass
    return True


def counts(day: str, log_dir: Path = LOG_DIR) -> dict[str, dict]:
    """その日の {種類: {n, rids, last}}。無い・読めないなら空。"""
    try:
        return json.loads(path_of(day, log_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
