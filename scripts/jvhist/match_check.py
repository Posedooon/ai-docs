"""phase163 D5'': R2〜R4 の JV 版(rules.py、keiba_jv_hist_dev.db)が、既存の実装(phase116 r_flags: keiba_hist.db・keiba.db の前走)と
2021〜2024 の同じレース・同じ馬で一致するかを数える(1 回。開発期間なので結果を読んでも漏れは無い)。
転入馬(JV の直前の走が地方・海外)の件数も数える(設計 D5'' 注 1)。

使い方: python scripts/jvhist/match_check.py  → reports/phase163_logs/match_check.json
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from jvhist import retro_common as rc  # noqa: E402
from jvhist import rules as RU  # noqa: E402

OUT = rc.LOG / "match_check.json"
R_KEYS = ("R2", "R3", "R4")


def compare(old: dict[tuple[str, str], tuple[str, dict]], idx: RU.Index, in_dev: set[tuple[str, str]]) -> dict:
    """old: (rid, hid) → (date, {R2..R4}) 既存の実装。idx: JV 版。"""
    tally = {k: Counter() for k in R_KEYS}
    local_prev, no_prev_jv, missing = 0, 0, 0
    for (rid, hid), (date, flags) in old.items():
        if (rid, hid) not in in_dev:
            missing += 1
            continue
        jv = idx.r_flags(hid, date)
        p = idx.prev_run(hid, date)
        if p is None:
            no_prev_jv += 1
        elif p.kind in RU.LOCAL_KINDS:
            local_prev += 1
        for k in R_KEYS:
            a, b = flags.get(k), jv.get(k)
            if a is None and b is None:
                tally[k]["both_none"] += 1
            elif a is None:
                tally[k]["old_none_jv_bool"] += 1
            elif b is None:
                tally[k]["old_bool_jv_none"] += 1
            elif bool(a) == bool(b):
                tally[k]["agree_true" if a else "agree_false"] += 1
            else:
                tally[k]["disagree_old_true" if a else "disagree_old_false"] += 1
    out = {"runners_old": len(old), "runners_missing_in_dev": missing, "jv_prev_local_or_overseas": local_prev, "jv_no_prev": no_prev_jv, "R": {}}
    for k in R_KEYS:
        t = tally[k]
        both = t["agree_true"] + t["agree_false"] + t["disagree_old_true"] + t["disagree_old_false"]
        out["R"][k] = {**dict(t), "both_bool": both,
                       "disagree_share": round((t["disagree_old_true"] + t["disagree_old_false"]) / both, 4) if both else None}
    return out


def main() -> int:
    if OUT.exists():
        raise SystemExit(f"{OUT.name} がある(1 回だけ)")
    if not rc.DEV_DB.exists():
        raise SystemExit(f"{rc.DEV_DB.name} が無い(fetch.py dev の後)")
    import phase116_payout_explore as p116
    reg = p116.load_jra(with_model=False)
    old = {}
    for s in reg["races"]:
        for x in s["runners"]:
            old[(s["rid"], x["hid"])] = (s["date"], {k: x["R"].get(k) for k in R_KEYS})
    conn = rc.ro(rc.DEV_DB)
    in_dev = set()
    for r in rc.target_races(conn, rc.DEV):
        for n, x in rc.runners_pre(conn, r["rid"]).items():
            in_dev.add((r["rid"], x["hid"]))
    idx = RU.Index.from_db(conn, "2025-01-01")
    conn.close()
    out = {"made_at": datetime.now(rc.JST).isoformat(timespec="seconds"), "head": rc.head(), "period": list(rc.DEV),
           "rules_sha": rc.sha(ROOT / "scripts/jvhist/rules.py"), "runners_dev": len(in_dev), **compare(old, idx, in_dev),
           "note": "既存の R1 は隊列の予想なので比べない。地方 DB は読んでいない(JV の前走の区分で数える)"}
    rc.LOG.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
