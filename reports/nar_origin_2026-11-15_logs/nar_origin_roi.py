"""nar_origin.py の主 4 本と 1 本(移籍_兵庫|人気 1〜3)の回収率の補い(2026-11-15、結果を見た後の記述)。

同じ行・同じ旗。対象の馬の単勝・複勝の的中の本数、回収率、一番大きい 1 本を除いた回収率だけを出す(新しい切り口は足さない)。
使い方: uv run python reports/nar_origin_2026-11-15_logs/nar_origin_roi.py --run(nar_origin_roi.json があれば止まる)
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import nar_origin as no  # noqa: E402

OUT = HERE / "nar_origin_roi.json"
TARGETS = ("M_移籍_高知", "M_移籍_兵庫", "M_交流_高知", "M_交流_兵庫", "M_移籍_兵庫|人気 1〜3")


def roi_block(vals: list[float]) -> dict:
    v = [x for x in vals if not math.isnan(x)]
    if not v:
        return {"n": 0}
    hits = [x for x in v if x > 0]
    top = max(v)
    rest = sum(v) - top
    return {"n": len(v), "hits": len(hits), "roi": sum(v) / len(v), "max_single": top,
            "roi_without_max": rest / (len(v) - 1) if len(v) > 1 else None}


def run() -> dict:
    if OUT.exists():
        raise SystemExit("nar_origin_roi.json がある(1 回だけ)")
    races, mk, aff, trans, race_aff, ents, max_date = no.build()
    fns = no.flag_fns(aff, trans, race_aff, ents)
    rows = no.p83.make_rows(races, no.PERIOD, ents, None, {k: fns[k] for k in TARGETS})
    base = json.loads((HERE / "nar_origin.json").read_text(encoding="utf-8"))
    out = {"commit": no.head(), "max_date_read": max_date, "results": {}}
    for h in TARGETS:
        sel = [rw for rw in rows if rw.flags.get(h)]
        n_base = base["results"][h]["matched"]["n"]
        if len(sel) != n_base:
            raise SystemExit(f"{h}: 件数が nar_origin.json と違う {len(sel)} != {n_base}")
        out["results"][h] = {"win": roi_block([rw.win_ret for rw in sel]), "place": roi_block([rw.place_ret for rw in sel])}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    if "--run" in sys.argv:
        o = run()
        for h, r in o["results"].items():
            print(h, r)
    else:
        print(__doc__)
