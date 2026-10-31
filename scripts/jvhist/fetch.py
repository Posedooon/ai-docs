"""蓄積系 RACE の取得(fetch_race.ps1 の起こし方と守り。phase163 設計 D5・D5'・D5''・D7)。

**2026-10-31 §8: 経路は TARGET の手元のファイル(scripts/jvhist/target_src.py)に替えた。この fetch は JV-Link の予備(option 4)で、
fromtime は「提供された時刻」なので option 1 では過去のレースは取れない(D5''-結果)。**

使い方(各 1 回。実行の直前にユーザーの明示の承認が要る):
  python scripts/jvhist/fetch.py trial            D5':  2012-01 の 1 か月を CountOnly(戻り値・readcount・downloadcount だけ)
  python scripts/jvhist/fetch.py dev              D5'': 2021-01-01〜2024-12-31 → data/raw/jravan/race_hist/dev_*.txt → keiba_jv_hist_dev.db
  python scripts/jvhist/fetch.py main             D5:   2012-01-01〜2019-12-31 → keiba_jv_hist.db(registration.json と台帳の登録の行が要る)
  --option 4    option 1 で古い差分が返らないときの再承認の後だけ

守り: JV-Link の lock(0B41・0B42・調教と共有)、調教の枠の直後は待つ、土日の 09:00〜17:30(開催日の昼)は始めない(--force で無視)。
main はブロックの期間(2014-06-07〜2019-12-28)を含むので、登録(registration.json・台帳の行)が無ければ始めない(設計 D7「登録の前にブロックの期間の物は取らない」)。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from jvodds.fetch import PS32, Lock, wait_for_training_slot  # noqa: E402

PS_SCRIPT = ROOT / "scripts" / "jvhist" / "fetch_race.ps1"
RAW_DIR = ROOT / "data" / "raw" / "jravan" / "race_hist"
LOG = ROOT / "reports" / "phase163_logs"
REG = LOG / "registration.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
LEDGER_MARK = "phase163 過去ブロックの登録の行"
BLOCK = ("2014-06-07", "2019-12-28")
MODES = {
    "trial": {"from": "2012-01-01", "to": "2012-01-31", "count_only": True, "db": None},
    "dev": {"from": "2021-01-01", "to": "2024-12-31", "count_only": False, "db": "keiba_jv_hist_dev.db"},
    "main": {"from": "2012-01-01", "to": "2019-12-31", "count_only": False, "db": "keiba_jv_hist.db"},
}
RACE_DAY_HOURS = (9, 17.5)


def _rel(p: Path) -> str:
    return str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p)


def fromtime(d_from: str, d_to: str) -> str:
    return f"{d_from.replace('-', '')}000000-{d_to.replace('-', '')}235959"


def overlaps_block(d_from: str, d_to: str) -> bool:
    return d_from <= BLOCK[1] and d_to >= BLOCK[0]


def race_day_noon(now: datetime) -> bool:
    h = now.hour + now.minute / 60
    return now.weekday() >= 5 and RACE_DAY_HOURS[0] <= h < RACE_DAY_HOURS[1]


def registered() -> list[str]:
    """main の前の守り。足りない物を返す(空なら通る)。"""
    missing = []
    if not REG.exists():
        missing.append(f"{_rel(REG)} が無い")
    if not LEDGER.exists() or LEDGER_MARK not in LEDGER.read_text(encoding="utf-8"):
        missing.append(f"台帳に「{LEDGER_MARK}」が無い")
    return missing


def run_ps(ft: str, raw: Path, summary: Path, option: int, count_only: bool, run=subprocess.run) -> dict:
    raw.parent.mkdir(parents=True, exist_ok=True)
    summary.parent.mkdir(parents=True, exist_ok=True)
    cmd = [PS32, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(PS_SCRIPT),
           "-FromTime", ft, "-RawPath", str(raw), "-SummaryPath", str(summary), "-Option", str(option)]
    if count_only:
        cmd.append("-CountOnly")
    r = run(cmd, capture_output=True, timeout=6 * 3600)
    if not summary.exists():
        err = (getattr(r, "stderr", b"") or b"")[:2000]
        return {"exception": "summary が無い(PowerShell が落ちた)", "stderr": err.decode("utf-8", "replace") if isinstance(err, bytes) else str(err)}
    return json.loads(summary.read_text(encoding="utf-8"))


def fetch(mode: str, option: int = 1, force: bool = False, now=datetime.now, run=subprocess.run, do_load: bool = True,
          fromtime_override: str | None = None) -> dict:
    m = MODES[mode]
    if option not in (1, 4):
        raise SystemExit("option は 1 か 4")
    if fromtime_override is not None and not (mode == "trial" and m["count_only"]):
        raise SystemExit("fromtime の上書きは trial(CountOnly)だけ")
    if mode == "main":
        miss = registered()
        if miss:
            raise SystemExit("登録が済んでいないので main は始めない: " + "、".join(miss))
    elif overlaps_block(m["from"], m["to"]):
        raise SystemExit("trial・dev がブロックの期間に掛かっている(設計の誤り)")
    if race_day_noon(now()) and not force:
        raise SystemExit("土日の 09:00〜17:30(開催日の昼)は始めない(--force で無視)")
    stamp = now().strftime("%Y%m%d%H%M%S")
    raw = RAW_DIR / f"{mode}_{stamp}.txt"
    summary = LOG / f"fetch_{mode}_{stamp}.json"
    with Lock():
        wait_for_training_slot()
        s = run_ps(fromtime_override or fromtime(m["from"], m["to"]), raw, summary, option, m["count_only"], run=run)
    out = {"mode": mode, "raw": _rel(raw) if raw.exists() else None, "summary": _rel(summary), "jv": s}
    if m["db"] and do_load and raw.exists() and s.get("read_rc") == 0 and not s.get("exception"):
        from jvhist import load as L
        conn = L.connect(ROOT / m["db"])
        out["load"] = L.load_file(conn, raw, m["from"], m["to"])
        out["counts"] = L.counts(conn)
        conn.close()
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=tuple(MODES))
    ap.add_argument("--option", type=int, default=1)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--no-load", action="store_true", help="取るだけ(load は後で scripts/jvhist/load.py)")
    ap.add_argument("--fromtime", default=None, help="trial だけ: fromtime の上書き(YYYYMMDDhhmmss か 開始-終了。件数だけ見る)")
    a = ap.parse_args(argv)
    out = fetch(a.mode, a.option, a.force, do_load=not a.no_load, fromtime_override=a.fromtime)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
