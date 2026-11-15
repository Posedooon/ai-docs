"""nar_origin_kochi_split.py の 6 本の回収率の補い(的中の本数・一番大きい 1 本を除く)。同じ旗の読み直しで、切り口は足さない。

使い方: uv run python reports/nar_origin_2026-11-15_logs/nar_origin_kochi_split_roi.py --run(json があれば止まる)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import nar_origin as no  # noqa: E402
import nar_origin_roi as nr  # noqa: E402

OUT = HERE / "nar_origin_kochi_split_roi.json"
BASE = "M_交流_高知"


def run() -> dict:
    if OUT.exists():
        raise SystemExit("nar_origin_kochi_split_roi.json がある(1 回だけ)")
    races, mk, aff, trans, race_aff, ents, max_date = no.build()
    b = no.flag_fns(aff, trans, race_aff, ents)[BASE]
    rows = no.p83.make_rows(races, no.PERIOD, ents, None, {BASE: b})
    split = json.loads((HERE / "nar_origin_kochi_split.json").read_text(encoding="utf-8"))["results"]
    tests = {f"{BASE}|馬場 {g}": (lambda rw, r, g=g: no.going_band(r.condition) == g) for g in ("良", "稍重", "重・不良")}
    tests.update({f"{BASE}|枠 {pb}": (lambda rw, r, pb=pb: ents[(rw.race_id, rw.horse_id)]["post"] == pb) for pb in ("内", "中", "外")})
    by_id = {r.race_id: r for r in races}
    out = {"commit": no.head(), "max_date_read": max_date, "results": {}}
    for h, t in tests.items():
        sel = [rw for rw in rows if rw.flags.get(BASE) and t(rw, by_id[rw.race_id])]
        if len(sel) != split[h]["matched"]["n"]:
            raise SystemExit(f"{h}: 件数が違う {len(sel)} != {split[h]['matched']['n']}")
        out["results"][h] = {"win": nr.roi_block([rw.win_ret for rw in sel]), "place": nr.roi_block([rw.place_ret for rw in sel])}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    if "--run" in sys.argv:
        o = run()
        for h, r in o["results"].items():
            w, p = r["win"], r["place"]
            print(f"{h}: 単勝 {w['hits']}/{w['n']} {w['roi'] * 100:.0f}% 最大除き {w['roi_without_max'] * 100:.0f}% (最大 {w['max_single'] * 100:.0f}円)"
                  f" | 複勝 {p['hits']}/{p['n']} {p['roi'] * 100:.0f}% 最大除き {p['roi_without_max'] * 100:.0f}% (最大 {p['max_single'] * 100:.0f}円)")
    else:
        print(__doc__)
