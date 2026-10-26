"""phase115 K: 10/25(期間の前)の乾式で、旧版と新版の _prepare の除外の理由・件数が一致することを確かめる(成績は出さない)。
旧版(登録の sha a165efb5…、commit e40d947)は scripts/ に一時的に写して import する(__file__ から ROOT・logs の場所を決めるため)。"""
import hashlib
import importlib
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(r"C:\Users\kudou\競馬AI")
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
import v3_forward as new  # noqa: E402

tmp = ROOT / "scripts" / "_v3_forward_old_tmp.py"
shutil.copy(Path(__file__).with_name("v3_forward_old.py"), tmp)
try:
    old = importlib.import_module("_v3_forward_old_tmp")
    out = {"old_sha256_normalized": None}
    for name, mod in (("old", old), ("new", new)):
        mod.SPEC["period"] = ["2026-10-25", "2026-10-25"]
        p = mod._prepare()
        reasons = {}
        for v in p["excluded"].values():
            reasons[v] = reasons.get(v, 0) + 1
        out[name] = {"target": p["n_target"], "usable": len(p["pairs"]), "excluded": reasons, "match": p["match"],
                     "days_without_digest": p["days_without_digest"],
                     "usable_ids_sha": hashlib.sha256("\n".join(sorted(a.race_id for a, _ in p["pairs"])).encode()).hexdigest()[:16],
                     "h1_ids_sha": hashlib.sha256(json.dumps(p["h1_ids"], sort_keys=True).encode()).hexdigest()[:16]}
        if name == "new":
            out["new_extra"] = {"union_counts": p["union_counts"], "ped_coverage": p["ped_coverage"], "h1_odds_races": len(p["h1_odds"])}
    out["identical"] = out["old"] == out["new"]
    print(json.dumps(out, ensure_ascii=False, indent=1))
finally:
    tmp.unlink(missing_ok=True)
    for c in (ROOT / "scripts" / "__pycache__").glob("_v3_forward_old_tmp*"):
        c.unlink()
