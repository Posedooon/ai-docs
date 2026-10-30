"""0B41 がどこまでさかのぼれるかの試し(総点検 2026-10-30 の決め 2「試す」、phase162 STATUS)。1 レースずつ、keiba_jv_odds.db には書かない。

使い方:
  python scripts/jvodds/probe_floor.py RACE_ID YYYY-MM-DD   例: 201906010111 2019-01-05(重賞の DB の race_id と日付。結果は読まない)

報告するのは JVRTOpen の戻り値・レコード数・データ区分ごとの数・発表時刻の最初と最後だけ。オッズの値は出さない。
生のファイルは data/raw/jravan/odds_ts_probe/(git 除外の data/ の下)。守りは fetch.py と同じ(JV-Link の lock・調教の枠の待ち)。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from jvodds import fetch as f0  # noqa: E402
from jvodds import o1  # noqa: E402

OUT_DIR = ROOT / "data" / "raw" / "jravan" / "odds_ts_probe"
LOG = ROOT / "reports" / "phase162_logs"


def summarize(raw: Path) -> dict:
    kinds: dict[str, int] = {}
    ats: list[str] = []
    bad = 0
    if raw.exists():
        for line in raw.read_text(encoding="cp932", errors="replace").splitlines():
            if "\t" not in line:
                continue
            rec = line.split("\t", 1)[1]
            if not rec.startswith("O1"):
                continue
            try:
                r = o1.parse_o1(rec)
            except o1.ParseError:
                bad += 1
                continue
            kinds[r.data_kind] = kinds.get(r.data_kind, 0) + 1
            if r.announced_at:
                ats.append(r.announced_at)
    ats.sort()
    return {"kinds": kinds, "bad": bad, "n_announced": len(set(ats)), "first": ats[0] if ats else None, "last": ats[-1] if ats else None}


def probe(race_id: str, race_date: str) -> dict:
    key = o1.rt_key(race_id, race_date)
    stamp = datetime.now(f0.JST).strftime("%Y%m%d%H%M%S")
    raw = OUT_DIR / f"{race_id}_{stamp}.txt"
    summary = OUT_DIR / f"{race_id}_{stamp}.summary.json"
    with f0.Lock():
        f0.wait_for_training_slot()
        s = f0.run_ps(key, raw, summary)
    out = {"race_id": race_id, "date": race_date, "key": key, "probed_at": f0.now_iso(),
           "init_rc": s.get("init_rc"), "open_rc": s.get("open_rc"), "read_rc": s.get("read_rc"), "records": s.get("records"),
           "exception": s.get("exception"), **summarize(raw),
           "note": "オッズの値・着順は読んでいない。keiba_jv_odds.db には書いていない"}
    LOG.mkdir(parents=True, exist_ok=True)
    (LOG / f"probe_floor_{race_id}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    print(json.dumps(probe(sys.argv[1], sys.argv[2]), ensure_ascii=False, indent=1))
