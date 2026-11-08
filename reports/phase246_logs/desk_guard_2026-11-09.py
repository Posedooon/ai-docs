"""机上: 調教の取得の守り(始まりの 2 分前〜N 分後)の幅で、phase246・240・242 の回が時間割で始められないレースの割合。
読むのは発走時刻(phase146 の post_times.json)と races の日付だけ。lock の待ちは数えない(時間割だけの効果)。"""
import json
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(r"C:\Users\kudou\競馬AI")
sys.path.insert(0, str(ROOT / "scripts"))
from db_window import load_window  # noqa: E402

ops = json.loads((ROOT / "config" / "hour_move_ops.json").read_text(encoding="utf-8"))
post = json.loads((ROOT / "reports" / "phase146_logs" / "post_times.json").read_text(encoding="utf-8"))["races"]
conn = load_window("2023-01-01", "2024-12-31")
by_day = defaultdict(dict)
for rid, date in conn.execute("SELECT race_id, date FROM races WHERE date BETWEEN '2023-01-01' AND '2024-12-31'"):
    e = post.get(rid)
    if len(rid) == 12 and rid[4:6] in {f"{i:02d}" for i in range(1, 11)} and e and e.get("post") and e.get("n") == 1:
        by_day[date][rid] = datetime.fromisoformat(f"{date}T{e['post']}:00")
S = timedelta(seconds=1)
g = ops["guard"]
worst = timedelta(seconds=ops["worst_call_sec"])
# phase240 / phase242 の回(始める窓。1 回目・取り直し)。config/late_odds.json・late_drop.json と同じ値
P240 = {"T10": [(-600, -570), (-540, -420)], "T2": [(-120, -100), (-95, -80)]}
P242 = {"T10": [(-575, -450)], "TL": [(-105, -100)]}


def can_start(p, windows, blocked):
    return any(not blocked(p + s * S) for lo_s, hi_s in windows for s in range(lo_s, hi_s + 1))


out = {}
for after in (15, 5, 3, 2):
    tot = 0
    lost = defaultdict(int)
    for date, posts in sorted(by_day.items()):
        day0 = datetime.fromisoformat(f"{date}T00:00:00")
        guards = [(day0 + timedelta(hours=h, minutes=m) - timedelta(minutes=2), day0 + timedelta(hours=h, minutes=m + after))
                  for h, m in ((8, 0), (11, 0), (14, 0))]
        wins = [(p + a * S, p + b * S) for p in posts.values() for a, b in (g["late_t10"], g["late_t2"], g["drop_tl"])]

        def short(t):
            return any(a <= t <= b for a, b in guards)
        for rid, p in posts.items():
            tot += 1
            if not any(not short(p + s * S) and not any(p + s * S < b and p + s * S + worst > a for a, b in wins)
                       for s in range(ops["call"]["earliest_sec"], ops["call"]["until_sec"] + 1)):
                lost["phase246"] += 1
            for slot, w in P240.items():
                if not can_start(p, w, short):
                    lost[f"phase240 {slot}"] += 1
            for slot, w in P242.items():
                if not can_start(p, w, short):
                    lost[f"phase242 {slot}"] += 1
    out[f"2 分前〜{after} 分後"] = {"races": tot, **{k: f"{v} ({v / tot:.1%})" for k, v in sorted(lost.items())}}
print(json.dumps({"days": len(by_day), "results": out}, ensure_ascii=False, indent=1))
