"""交流戦の高知の馬を馬場・枠で分ける(2026-11-15、ユーザー「わけてみる」。結果を見た後の追加の記述)。

- nar_origin.py の M_交流_高知 と同じ旗・同じ行・同じ市場。足すのは 6 本(馬場 良 / 稍重 / 重・不良、枠 内 / 中 / 外)。
  試した本数は 38 + 6 = 44。条件の中で、対象だけの 実際 − 見込み(3着内)と、対象 − 対照(同じレースの他の所属)を出す。
- 1 つが 100〜200 走なので幅が広い前提。主の件数が nar_origin.json と違えば止まる。
- 使い方: uv run python reports/nar_origin_2026-11-15_logs/nar_origin_kochi_split.py --run(nar_origin_kochi_split.json があれば止まる)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import nar_origin as no  # noqa: E402

OUT = HERE / "nar_origin_kochi_split.json"
BASE = "M_交流_高知"


def run() -> dict:
    if OUT.exists():
        raise SystemExit("nar_origin_kochi_split.json がある(1 回だけ)")
    races, mk, aff, trans, race_aff, ents, max_date = no.build()
    allf = no.flag_fns(aff, trans, race_aff, ents)
    b = allf[BASE]

    def cond(test):
        def f(r, x, e, s, p):
            v = b(r, x, e, s, p)
            if v is None or not test(r, x, e, s, p):
                return None
            return v
        return f

    fns = {BASE: b}
    for g in ("良", "稍重", "重・不良"):
        fns[f"{BASE}|馬場 {g}"] = cond(lambda r, x, e, s, p, g=g: no.going_band(r.condition) == g)
    for pb in ("内", "中", "外"):
        fns[f"{BASE}|枠 {pb}"] = cond(lambda r, x, e, s, p, pb=pb: ents[(r.race_id, x.horse_id)]["post"] == pb)
    rows = no.p83.make_rows(races, no.PERIOD, ents, None, fns)
    deciles = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
    base = json.loads((HERE / "nar_origin.json").read_text(encoding="utf-8"))
    n_base = base["results"][BASE]["matched"]["n"]
    n_now = sum(1 for rw in rows if rw.flags.get(BASE))
    if n_now != n_base:
        raise SystemExit(f"件数が nar_origin.json と違う {n_now} != {n_base}")
    res = {h: no.summarize(rows, h, deciles, main=False) for h in fns if h != BASE}
    out = {"commit": no.head(), "max_date_read": max_date, "base_n": n_base, "n_tried_total": 38 + len(res),
           "results": res, "note": "結果を見た後の追加の記述。44 本の中の数字で、確認ではない"}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    if "--run" in sys.argv:
        o = run()
        print("ok", OUT, o["n_tried_total"])
    else:
        print(__doc__)
