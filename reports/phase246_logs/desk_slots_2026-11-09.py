"""phase246 の机上の確かめ(reviewer 2): 過去の開催日の発走時刻で、−540〜−330 秒に呼び出しを始められないレースの割合。
読むのは発走時刻(phase146 の post_times.json)と races の日付だけ(着順・オッズは読まない)。
守る窓 = 全レースの phase240 の 1 回目 T10 [−602, −570]・T2 [−122, −100] と phase242 の TL と送り [−127, −70](取り直しは無い前提)。
時間割 = 調教の取得の始まりの 2 分前〜15 分後(08:00・11:00・14:00)。呼び出しの最長 35 秒。phase242 の T10 は −560 までに済む前提。"""
import json
import sys
from collections import Counter, defaultdict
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
res = Counter()
by_venues = defaultdict(Counter)
examples = defaultdict(list)
for date, posts in sorted(by_day.items()):
    wins = []
    for rid, p in posts.items():
        for lo_s, hi_s in (g["late_t10"], g["late_t2"], g["drop_tl"]):
            wins.append((p + lo_s * S, p + hi_s * S))
    day0 = datetime.fromisoformat(f"{date}T00:00:00")
    guards = [(day0 + timedelta(hours=h, minutes=m) - timedelta(minutes=2), day0 + timedelta(hours=h, minutes=m + 15))
              for h, m in ((8, 0), (11, 0), (14, 0))]
    nv = len({rid[4:6] for rid in posts})
    for rid, p in posts.items():
        ok_any = guard_only = False
        for s in range(ops["call"]["earliest_sec"], ops["call"]["until_sec"] + 1):
            t = p + s * S
            in_guard = any(a <= t <= b for a, b in guards)
            in_win = any(t < b and t + worst > a for a, b in wins)
            if not in_guard and not in_win:
                ok_any = True
                break
            if not in_win:
                guard_only = True
        k = "始められる" if ok_any else ("調教の取得の時間だけ" if guard_only else "守る窓")
        res[k] += 1
        by_venues[nv][k] += 1
        if not ok_any and len(examples[k]) < 6:
            examples[k].append(f"{date} {p:%H:%M} {rid}")
tot = sum(res.values())
print(json.dumps({"days": len(by_day), "races": tot, "result": dict(res), "share_blocked": round(1 - res["始められる"] / tot, 4),
                  "by_venues": {k: dict(v) for k, v in sorted(by_venues.items())}, "examples": examples}, ensure_ascii=False, indent=1))
