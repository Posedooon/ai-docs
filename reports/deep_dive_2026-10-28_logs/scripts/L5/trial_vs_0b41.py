"""調教の試行の fetch_log.jsonl(読むだけ。結果の中身ではなく取得の戻り値と時刻だけ)を 10/27 以降で見て、
0B41 の段 1(10/27 12:4x〜)と同じ時間に JV-Link の失敗が出ていないかを数える。時計・戻り値だけを出す。"""
import json, sys, io, collections
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
P = r"C:/Users/kudou/競馬AI/data/raw/jravan/daily/fetch_log.jsonl"
keys = collections.Counter(); rows = []
for line in open(P, encoding="utf-8"):
    try:
        d = json.loads(line)
    except ValueError:
        continue
    keys.update(d.keys())
    rows.append(d)
print("n rows", len(rows))
print("keys", list(keys)[:30])
tkey = next((k for k in ("at", "ts", "started_at", "time", "fetched_at") if k in keys), None)
print("time key", tkey)
recent = [r for r in rows if str(r.get(tkey, ""))[:10] >= "2026-10-26"]
for r in recent:
    slim = {k: r.get(k) for k in r if k in (tkey, "spec", "dataspec", "kind", "rc", "open_rc", "read_rc", "init_rc", "result", "status", "class", "error", "records", "n_records", "slot")}
    print(json.dumps(slim, ensure_ascii=False)[:300])
