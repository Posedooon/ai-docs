"""調教の取得(phase50 の trial_launcher)が JV-Link を使っていた時間の長さ(枠の時刻からの分)。
fetch_log.jsonl の start・end の行の時刻だけを読む(取れた件数・分類は読まない)。"""
import json
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

p = Path(r"C:\Users\kudou\競馬AI\data\raw\jravan\daily\fetch_log.jsonl")
SLOTS = ("08:00", "11:00", "14:00", "18:00", "23:30")
rows = [json.loads(x) for x in p.read_bytes().splitlines() if x.strip()]


def slot_of(t: datetime) -> datetime | None:
    best = None
    for d in (t.date(), t.date() - timedelta(days=1)):
        for s in SLOTS:
            st = datetime.combine(d, datetime.strptime(s, "%H:%M").time()).astimezone(t.tzinfo)
            if st <= t <= st + timedelta(minutes=60) and (best is None or st > best):
                best = st
    return best


spans = defaultdict(lambda: {"start": None, "end": None})
for r in rows:
    if r.get("type") == "start" and r.get("at"):
        t = datetime.fromisoformat(r["at"])
        s = slot_of(t)
        if s is not None:
            x = spans[s]
            x["start"] = t if x["start"] is None else min(x["start"], t)
    elif r.get("type") == "end" and r.get("ended"):
        t = datetime.fromisoformat(r["ended"])
        s = slot_of(t)
        if s is not None:
            x = spans[s]
            x["end"] = t if x["end"] is None else max(x["end"], t)
st_off, en_off, dur = [], [], []
by_slot = defaultdict(list)
weekend = defaultdict(list)
for s, x in spans.items():
    if x["start"] is None or x["end"] is None:
        continue
    a = (x["start"] - s).total_seconds() / 60
    b = (x["end"] - s).total_seconds() / 60
    st_off.append(a)
    en_off.append(b)
    dur.append(b - a)
    by_slot[s.strftime("%H:%M")].append(b)
    if s.weekday() >= 5 and s.strftime("%H:%M") in ("11:00", "14:00"):
        weekend[s.strftime("%H:%M")].append(b)


def q(v):
    v = np.array(v)
    return {"n": int(len(v)), "median": round(float(np.median(v)), 2), "p90": round(float(np.quantile(v, 0.9)), 2),
            "p99": round(float(np.quantile(v, 0.99)), 2), "max": round(float(v.max()), 2)} if len(v) else {"n": 0}


print(json.dumps({"slots_with_fetch": len(dur), "start_after_slot_min": q(st_off), "end_after_slot_min": q(en_off), "duration_min": q(dur),
                  "end_after_slot_by_slot": {k: q(v) for k, v in sorted(by_slot.items())},
                  "end_after_slot_weekend_11_14": {k: q(v) for k, v in sorted(weekend.items())},
                  "over_3min": sorted([f"{s:%m/%d %H:%M} {((x['end'] - s).total_seconds() / 60):.1f}" for s, x in spans.items()
                                       if x['end'] and x['start'] and (x['end'] - s).total_seconds() > 180])[:20]},
                 ensure_ascii=False, indent=1))
