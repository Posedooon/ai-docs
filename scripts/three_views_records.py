"""phase277 「3 つの見方がそろう」札の発走前の記録(data/three_views/<年-月>.jsonl)の件数だけを数える(設計 reports/phase277_three_views_tag_design.md 1.3)。

  uv run python scripts/three_views_records.py counts [--from 2026-11-28] [--to 2026-12-31]

- 読むのは記録のファイルだけ。結果・払戻・着順の DB は開かない(このファイルは sqlite3 を import しない)。
- 数えるのはレースごとの発走前の最後の行(built_at が最大)。「オッズ待ち」の理由の行の後に値の行が来れば、値の行が勝つ。
- 出すのは件数だけ: 記録したレース・日数・値の行のレースと頭数・札の頭数・推す数ごとの頭数・馬場状態なしの割合と出どころ・理由の内訳。
- 表は 1.4 の時期(2027-04・2027-10・2028-04)に別の道具で 1 回ずつ。それまで開かない。
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOG_DIR = ROOT / "data" / "three_views"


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


def counts(log_dir: Path = LOG_DIR, lo: str = "0000-00-00", hi: str = "9999-99-99") -> dict:
    rows = last_rows(log_dir, lo, hi)
    ok = [r for r in rows.values() if r.get("ok")]
    out = {"races": len(rows), "days": len({r["date"] for r in rows.values()}), "races_ok": len(ok), "horses": 0, "tagged": 0,
           "up": Counter(), "going_none_share": None, "going_src": Counter(), "why": Counter(), "model_sha": Counter(),
           "feat_files": 0, "feat_guard": Counter(), "ped_files": sorted(x.stem for x in Path(log_dir).glob("ped_*.json"))}
    for r in rows.values():
        if not r.get("ok"):
            out["why"][r.get("why")] += 1
            continue
        out["going_src"][r.get("going_src") or "なし"] += 1
        out["model_sha"][(r.get("model_sha") or "")[:12]] += 1
        for h in (r.get("horses") or {}).values():
            out["horses"] += 1
            out["tagged"] += int(bool(h.get("tag")))
            out["up"][str(h.get("up"))] += 1
    if ok:
        out["going_none_share"] = round(sum(1 for r in ok if r.get("going") is None) / len(ok), 4)
    for path in sorted(Path(log_dir).glob("feat_*.json")):
        if lo <= path.stem[5:] <= hi:
            out["feat_files"] += 1
    for path in sorted(Path(log_dir).glob("feat_*.try")):
        if lo <= path.stem[5:] <= hi:
            out["feat_guard"][path.stem[5:]] += 1
    for k in ("up", "going_src", "why", "model_sha", "feat_guard"):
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
