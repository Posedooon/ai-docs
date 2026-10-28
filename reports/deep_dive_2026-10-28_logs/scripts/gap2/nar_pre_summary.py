"""nar_pre の jsonl(10/11〜10/28)から、日ごとの結果の件数・skipped の理由と時刻・failed・同じ race_id の重複・取得の時刻を数える。
読むだけ。値(予想・オッズ)は見ない。race_id の場コード(5〜6 桁目)と R 番号だけ使う。"""
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

D = Path(r"C:/Users/kudou/競馬AI/logs/nar_pre")
days = [f"2026-10-{d:02d}" for d in range(11, 29)]
for day in days:
    p = D / f"{day}.jsonl"
    if not p.exists():
        continue
    rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
    res = Counter(r.get("result") for r in rows)
    rids = Counter(r["race_id"] for r in rows)
    multi = {k: v for k, v in rids.items() if v > 1}
    skipped = [(r["at"][11:19], r["race_id"], r.get("why")) for r in rows if r.get("result") == "skipped"]
    failed = [(r["at"][11:19], r["race_id"], (r.get("why") or "")[:60]) for r in rows if r.get("result") == "failed"]
    fetched = [r for r in rows if r.get("shutuba_sha")]
    venues = Counter(r["race_id"][4:6] for r in rows)
    shas = Counter(r.get("shutuba_sha") for r in fetched)
    budget = json.loads((D / f"budget_{day}.json").read_text(encoding="utf-8"))["pages"] if (D / f"budget_{day}.json").exists() else None
    print(f"== {day} rows={len(rows)} unique_rids={len(rids)} fetched_rows={len(fetched)} budget_pages={budget} results={dict(res)} venues={dict(venues)}")
    print(f"   first={rows[0]['at'][11:19]} last={rows[-1]['at'][11:19]}")
    if multi:
        print(f"   race_id 複数行: {multi}")
    for s in skipped:
        print(f"   skipped {s}")
    for f in failed:
        print(f"   failed {f}")
    dup_sha = {k: v for k, v in shas.items() if v > 1}
    if dup_sha:
        print(f"   同じ sha の取得が複数: {len(dup_sha)}")
