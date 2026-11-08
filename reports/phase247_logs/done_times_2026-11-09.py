"""phase247 の確かめ: 今の調教のログで、各枠が「終わった」(両方の end か slot の行)と分かる時刻は枠の何分後か。
行の型・種類・時刻だけを読む(取れた件数・分類の集計はしない)。scripts/jvlink_slots の判定(training_slot_done)を使う。"""
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, r"C:\Users\kudou\競馬AI\scripts")
import jvlink_slots as S  # noqa: E402

p = Path(r"C:\Users\kudou\競馬AI\data\raw\jravan\daily\fetch_log.jsonl")
rows = [json.loads(x) for x in p.read_bytes().splitlines() if x.strip()]


def t_of(r: dict):
    k = {"end": "ended", "slot": "slot"}.get(r.get("type"), "at")
    try:
        return S._t(r.get(k))
    except ValueError:
        return None


times = [t for t in (t_of(r) for r in rows) if t is not None]
first, last = min(times), max(times)
SLOTS = ("08:00", "11:00", "14:00", "18:00", "23:30")
mins, never = [], []
d = first.date()
while d <= last.date():
    for s_ in SLOTS:
        s = datetime.combine(d, datetime.strptime(s_, "%H:%M").time())
        if s < first or s > last - timedelta(minutes=20):
            continue
        done_at, seen = None, []
        for r in rows:  # 行の時刻の順に足していき、終わったと分かる最初の時刻を探す
            t = t_of(r)
            if t is None or t > s + timedelta(minutes=15):
                continue
            seen.append(r)
            try:
                ok = t >= s and S.training_slot_done(seen, s, ["SLOP", "WOOD"])
            except ValueError:
                ok = False
            if ok:
                done_at = t
                break
        if done_at is None:
            never.append(f"{s:%m/%d %H:%M}")
        else:
            mins.append((done_at - s).total_seconds() / 60)
    d += timedelta(days=1)
v = np.array(mins)
print(json.dumps({"slots": len(mins) + len(never), "done_within_15min": len(mins),
                  "done_after_slot_min": {"median": round(float(np.median(v)), 2), "p90": round(float(np.quantile(v, 0.9)), 2),
                                          "p99": round(float(np.quantile(v, 0.99)), 2), "max": round(float(v.max()), 2)},
                  "done_by_3min": int((v <= 3).sum()), "not_done_in_15min": never, "n_not_done": len(never)},
                 ensure_ascii=False, indent=1))
