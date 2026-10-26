"""phase115 K: 登録済みの旧版(e40d947)と新版の v3_forward.run の主の出力が、同じ合成の入力で一致することを確かめる。
実データ・成績は読まない(行は乱数、係数は config の実物)。"""
import hashlib
import importlib.util
import json
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(r"C:\Users\kudou\競馬AI")
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import train_v3 as t3  # noqa: E402
import v3_forward as new  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402

spec = importlib.util.spec_from_file_location("v3_forward_old", Path(__file__).with_name("v3_forward_old.py"))
old = importlib.util.module_from_spec(spec)
spec.loader.exec_module(old)
old.ROOT = ROOT  # 旧版は __file__ から ROOT を決めるので、本体のフォルダに向ける

rng = np.random.default_rng(123)
N_V2 = len(m2.FEATURE_NAMES)
N_ALL = len(t3.ALL_NAMES)
pairs, conf, union, h1_odds = [], {}, {}, {}
for d in range(12):
    date = f"2026-11-{d + 1:02d}"
    for r in range(4):
        rid = f"2026{d:02d}{r:02d}"
        n = int(rng.integers(8, 16))
        keys = [f"h{rid}_{i}" for i in range(n)]
        w = int(rng.integers(0, n))
        finish = {k: (1 if i == w else i + 2) for i, k in enumerate(keys)}
        nums = {k: i + 1 for i, k in enumerate(keys)}
        odds = {k: float(rng.uniform(1.5, 80)) for k in keys}
        x2 = rng.normal(size=(n, N_V2)) * 0.3
        x3 = np.hstack([x2, rng.normal(size=(n, N_ALL - N_V2)) * 0.3])
        common = dict(race_id=rid, date=date, finish=finish, horse_numbers=nums, win_odds=odds, conditions=None, race_name=None,
                      no_history_share=0.0, a1_scores=[0.0] * n)
        r3 = m2.RaceRow(keys=keys, X=x3, **common)
        r2 = m2.RaceRow(keys=list(reversed(keys)), X=x2[::-1].copy(), **common)  # 並びを変えて index の対応も試す
        rc = m2.RaceRow(keys=keys, X=x3 + rng.normal(size=x3.shape) * 0.01, **common)
        ru = m2.RaceRow(keys=keys, X=x2 + rng.normal(size=x2.shape) * 0.05, **common)
        pairs.append((r3, r2))
        conf[rid] = rc
        union[rid] = ru
        h1_odds[rid] = {k: v * 1.1 for k, v in odds.items()}


def prep():
    return {"pairs": pairs, "conf": conf, "match": {}, "excluded": {}, "n_target": len(pairs), "h1_ids": {}, "h1_odds": h1_odds,
            "days_without_digest": [], "union": union, "union_counts": {"paired": len(union), "keys_mismatch": 0, "missing": 0},
            "ped_coverage": {"horses": 1, "with_pedigree": 1, "share": 1.0}}


results = {}
for name, mod in (("old", old), ("new", new)):
    tmp = Path(tempfile.mkdtemp())
    mod.OUT_DIR = tmp
    mod.COUNTS_PATH, mod.RESULT_PATH, mod.STARTED_PATH = tmp / "c.json", tmp / "r.json", tmp / "s.json"
    mod._common_guards = lambda: None
    mod.verify = lambda: []
    mod.head = lambda: "equiv"
    mod._prepare = prep
    (tmp / "c.json").write_text(json.dumps({"usable": len(pairs), "exclude_share": 0.05, "db": {"x": 1}, "digest": {}}), encoding="utf-8")
    ledger = tmp / "ledger.md"
    ledger.write_text(mod.LEDGER_MARK, encoding="utf-8")
    t3.LEDGER = ledger
    t3.db_fingerprint = lambda: {"x": 1}
    out = mod.run()
    results[name] = {"primary": out["primary(θ = v2 − v3、H1 の人気)"], "mean": out["mean_logloss_win"], "decision": out["decision"],
                     "races": out["races"], "days": out["days"]}
    if name == "new":
        results["new_secondary_keys"] = list(out["secondary(判定に使わない)"].keys())
        su = out["secondary(判定に使わない)"]["S-u 結合 DB の v2"]
        results["new_s_u_races"] = su["races"]
        results["new_s_m_h1_races"] = out["secondary(判定に使わない)"]["S-m 市場 + モデル(市場 = H1 の発走前オッズ)"]["races"]

same = results["old"]["primary"] == results["new"]["primary"] and results["old"]["mean"] == results["new"]["mean"] \
    and results["old"]["decision"] == results["new"]["decision"]
digest = hashlib.sha256(json.dumps(results["new"]["primary"], sort_keys=True).encode()).hexdigest()
print(json.dumps({"identical_primary": same, "old": results["old"], "new": results["new"], "primary_sha256": digest,
                  "new_secondary_keys": results["new_secondary_keys"], "s_u_races": results["new_s_u_races"],
                  "s_m_h1_races": results["new_s_m_h1_races"],
                  "old_sha256": hashlib.sha256(Path(__file__).with_name("v3_forward_old.py").read_bytes()).hexdigest()[:16]},
                 ensure_ascii=False, indent=1, default=float))
