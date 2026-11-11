"""phase268 予想3 の発走前の記録(data/yosou3/<年-月>.jsonl)の件数だけを数える(設計 reports/phase268_central_yosou3_design.md 1.8)。

  uv run python scripts/yosou3_records.py counts [--from 2026-11-21] [--to 2026-12-31]

- 読むのは記録のファイルだけ。結果・払戻・着順の DB は開かない(このファイルは sqlite3 を import しない。テストで固定)。
- 出すのは件数だけ: レース数・日数・頭数、言葉ごとの頭数、オッズの古さの帯ごとのレース数、日ごとの材料のファイルの数と守りの理由。
- 成績の表は 2027-04 の半年の見直しで 1 回(別の道具。look・最後の report の済んでいない札の馬と未勝利戦は除く)。それまで開かない。
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOG_DIR = ROOT / "data" / "yosou3"
AGE_BANDS = ((0, 60), (60, 90), (90, 120))


def last_rows(log_dir: Path = LOG_DIR, lo: str = "0000-00-00", hi: str = "9999-99-99") -> dict[str, dict]:
    """レースごとの発走前の最後の行(built_at が最大)。lo ≤ 日付 ≤ hi。"""
    out: dict[str, dict] = {}
    for path in sorted(Path(log_dir).glob("*.jsonl")):
        if not (lo[:7] <= path.stem <= hi[:7]):
            continue
        with path.open(encoding="utf-8") as f:
            for line in f:
                try:
                    x = json.loads(line)
                except ValueError:
                    continue
                d = x.get("date") or ""
                if not (lo <= d <= hi) or not x.get("race_id"):
                    continue
                cur = out.get(x["race_id"])
                if cur is None or (x.get("built_at") or "") >= (cur.get("built_at") or ""):
                    out[x["race_id"]] = x
    return out


def _age(x: dict) -> float | None:
    from datetime import datetime
    try:
        return (datetime.fromisoformat(x["post_time"]) - datetime.fromisoformat(x["odds_at"])).total_seconds() / 60.0
    except (KeyError, TypeError, ValueError):
        return None


def counts(log_dir: Path = LOG_DIR, lo: str = "0000-00-00", hi: str = "9999-99-99") -> dict:
    rows = last_rows(log_dir, lo, hi)
    out = {"races": len(rows), "days": len({r["date"] for r in rows.values()}), "horses": 0, "labels": Counter(),
           "odds_src": Counter(), "age_band": Counter(), "model_sha": Counter(), "feat_files": 0, "feat_guard": Counter()}
    for r in rows.values():
        out["odds_src"][r.get("odds_src")] += 1
        out["model_sha"][(r.get("model_sha") or "")[:12]] += 1
        a = _age(r)
        out["age_band"][next((f"{lo_}-{hi_}" for lo_, hi_ in AGE_BANDS if a is not None and lo_ <= a <= hi_), "その他")] += 1
        for h in (r.get("horses") or {}).values():
            out["horses"] += 1
            out["labels"]["来そう" if h.get("label") == 1 else ("来にくい" if h.get("label") == -1 else "どおり")] += 1
    for path in sorted(Path(log_dir).glob("feat_*.json")):
        d = path.stem[5:]
        if lo <= d <= hi:
            out["feat_files"] += 1
    for path in sorted(Path(log_dir).glob("feat_*.try")):
        d = path.stem[5:]
        if lo <= d <= hi:
            out["feat_guard"][d] += 1
    for k in ("labels", "odds_src", "age_band", "model_sha", "feat_guard"):
        out[k] = dict(sorted(out[k].items(), key=lambda x: str(x[0])))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("counts",))
    ap.add_argument("--from", dest="lo", default="0000-00-00")
    ap.add_argument("--to", dest="hi", default="9999-99-99")
    a = ap.parse_args(argv)
    print(json.dumps(counts(LOG_DIR, a.lo, a.hi), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
