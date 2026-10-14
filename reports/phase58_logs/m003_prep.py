"""M003 の準備(phase56 の承認された準備作業 1・3・4)。結果の列(着順・払戻・予測性能)は表示しない。
- 1: 2021-01-01〜2024-12-31 の特徴量の単位の件数と欠けの割合(41 特徴のうち欠けの印・既定値の割合)
- 3: 特徴量の作成の所要時間と、合成のデータでの条件付きロジットの1回の学習の所要時間
- 4: 2024 年のレース数の内訳(races の日付・場・R 番号だけ)
DB は fade_check.materialize(読み取り専用の ATTACH → メモリ)で読み、end = 2024-12-31。
"""
import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(r"C:\Users\kudou\競馬AI")
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

import numpy as np  # noqa: E402

from fade_check import materialize  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402
from keiba_ai.model import HorseRaceAdvisor  # noqa: E402

END = "2024-12-31"
out = {}

# 4: 2024 のレース数(races の date・track・race_id だけ)
t0 = time.monotonic()
conn = materialize(end=END)
out["materialize_sec"] = round(time.monotonic() - t0, 1)
max_date = conn.execute("SELECT max(date) FROM races").fetchone()[0]
assert max_date <= END, max_date
out["max_date_in_memory"] = max_date
rows = conn.execute("SELECT date, race_id FROM races WHERE date BETWEEN '2024-01-01' AND '2024-12-31'").fetchall()
by_day_track = Counter((d, rid[4:6]) for d, rid in rows)
short = {f"{d} 場{t}": n for (d, t), n in by_day_track.items() if n != 12}
rnums = {}
for d, rid in rows:
    rnums.setdefault((d, rid[4:6]), set()).add(int(rid[-2:]))
missing_r = {f"{d} 場{t}": sorted(set(range(1, max(s) + 1)) - s) for (d, t), s in rnums.items() if set(range(1, max(s) + 1)) - s}
out["y2024"] = {"races": len(rows), "day_track": len(by_day_track), "not_12": short, "missing_R_numbers": missing_r}

# 1・3: 特徴量の作成(結果の列は X の外。finish などは表示しない)
t0 = time.monotonic()
data = m2.build_dataset(conn, HorseRaceAdvisor().score)
out["build_dataset_sec"] = round(time.monotonic() - t0, 1)
names = list(m2.FEATURE_NAMES)
idx = {n: i for i, n in enumerate(names)}
per_year = {}
for y in ("2021", "2022", "2023", "2024"):
    rs = [r for r in data if r.date.startswith(y)]
    X = np.vstack([r.X for r in rs]) if rs else np.zeros((0, len(names)))
    flags = {f: float(X[:, idx[f]].mean()) for f in
             ("mkt_missing", "margin_missing", "fig_missing", "umaban_missing", "no_history", "no_history_outside_db")}
    nonfinite = int((~np.isfinite(X)).sum())
    per_year[y] = {"races": len(rs), "horses": int(X.shape[0]), "missing_flag_rate": {k: round(v, 4) for k, v in flags.items()},
                   "nonfinite_values": nonfinite}
out["features"] = {"n_features": len(names), "per_year": per_year,
                   "first_row_date": data[0].date if data else None, "last_row_date": data[-1].date if data else None}

print(json.dumps(out, ensure_ascii=False, indent=1), flush=True)
# 3: 合成のデータで1回の学習の時間(実データの結果は使わない)
rng = np.random.default_rng(0)
n_races = per_year["2022"]["races"] * 3 or 10000
synth = []
for i in range(n_races):
    h = 14
    X = rng.normal(size=(h, len(names)))
    keys = [f"h{j}" for j in range(h)]
    perm = rng.permutation(h)
    synth.append(m2.RaceRow(race_id=f"s{i}", date="2000-01-01", keys=keys, X=X,
                            finish={k: int(p) + 1 for k, p in zip(keys, perm)},
                            horse_numbers={k: j + 1 for j, k in enumerate(keys)}, win_odds={k: None for k in keys},
                            conditions=None, race_name=None, no_history_share=0.0, a1_scores={k: 0.0 for k in keys}))
t0 = time.monotonic()
m2.fit_conditional_logit(synth, 0.001, names, (1.0, 0.5, 0.25))
out["synthetic_fit"] = {"races": n_races, "features": len(names), "sec": round(time.monotonic() - t0, 1)}
print(json.dumps(out, ensure_ascii=False, indent=1))
