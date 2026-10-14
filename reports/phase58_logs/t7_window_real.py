"""phase58 T7: 本物の DB で load_window → build_dataset。年ごとのレース数・馬の数・欠けの印の割合を phase57 2章と比べる。
着順・払戻・予測の性能は表示・集計しない。materialize は走らせない。実行された SQL を記録し、h・m の表の読み込みに条件があるか数える。"""
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(r"C:\Users\kudou\競馬AI")
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

import numpy as np  # noqa: E402

import db_window as dw  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402
from keiba_ai.model import HorseRaceAdvisor  # noqa: E402

PHASE57 = {"2021": (3320, 46055, 0.103), "2022": (3327, 45599, 0.104), "2023": (3326, 45998, 0.105),
           "2024": (3321, 45515, 0.108)}


def stat(p):
    s = os.stat(p)
    return {"size": s.st_size, "mtime": s.st_mtime}


out = {"db_before": {p.name: stat(p) for p in (dw.HIST_DB, dw.MAIN_DB)}}
seen = []
orig = dw.attach


def traced(*a, **k):
    c = orig(*a, **k)
    c.set_trace_callback(seen.append)
    return c


dw.attach = traced
t0 = time.monotonic()
conn = dw.load_window("1900-01-01", "2024-12-31")
out["load_sec"] = round(time.monotonic() - t0, 1)
conn.set_trace_callback(None)
reads = [s for s in seen if re.search(r"\b[hm]\.(races|entries|payouts)\b", s)]
out["sql_reads_of_attached"] = len(reads)
out["sql_reads_unfiltered"] = sum(
    1 for s in reads for f in re.finditer(r"FROM [hm]\.\w+", s)
    if not re.match(r"\s+WHERE (race_id >= |race_id IN \(SELECT race_id FROM _win)", s[f.end():]))
out["window"] = dw.describe(conn, "1900-01-01", "2024-12-31")

t0 = time.monotonic()
data = m2.build_dataset(conn, HorseRaceAdvisor().score)
out["build_dataset_sec"] = round(time.monotonic() - t0, 1)
idx = {n: i for i, n in enumerate(m2.FEATURE_NAMES)}
per_year, match = {}, True
for y, (r57, h57, nh57) in PHASE57.items():
    rs = [r for r in data if r.date.startswith(y)]
    X = np.vstack([r.X for r in rs])
    nh = float(X[:, idx["no_history"]].mean())
    per_year[y] = {"races": len(rs), "horses": int(X.shape[0]), "no_history": round(nh, 4),
                   "nonfinite": int((~np.isfinite(X)).sum())}
    per_year[y]["no_history_phase57_table"] = nh57  # phase57 の表は % の小数1桁だけ(生の出力は残っていない)
    match &= len(rs) == r57 and X.shape[0] == h57  # 件数は完全一致を求める
out["per_year"] = per_year
out["match_phase57_races_horses"] = bool(match)
out["first_row_date"], out["last_row_date"] = data[0].date, data[-1].date
out["db_after"] = {p.name: stat(p) for p in (dw.HIST_DB, dw.MAIN_DB)}
print(json.dumps(out, ensure_ascii=False, indent=1))
