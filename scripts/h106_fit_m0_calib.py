"""phase150 H106 の市場の見込み(M0 の勝率 → 3着内)の λ を、開発の期間の S1 のレースで 1 回だけ当てはめる(設計 v2 D5)。

- 期間: 地方 2024-01-01〜2026-06-30(load_window_nar、races・entries だけ。payouts は写さない)。前走の参照は要らない。
- 対象: ばんえい・芝を除く。確定の単勝のある馬が 4 頭以上で、最も低い単勝 < 1.5 のレース(S1。前走の条件は使わない)。
- M0 = config/nar_v4_model.json の m0・knots(確定の単勝 → 勝率)。λ2・λ3 = nar_model.fit_top3_calibration(方法1)。
- 出力: config/h106_m0_calib.json(1 回。あれば止める)。着順は λ の当てはめにだけ使い、ほかの量は出さない。
"""
from __future__ import annotations

import hashlib
import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import nar_v4_forward as fw  # noqa: E402
import train_nar_market as tm  # noqa: E402
from db_window import TABLES, describe  # noqa: E402
from db_window_nar import load_window_nar  # noqa: E402
from keiba_ai import nar_model as nm  # noqa: E402
from keiba_ai import nar_v4 as v4  # noqa: E402

START, END = "2024-01-01", "2026-06-30"
ODDS_MAX = 1.5
OUT = ROOT / "config" / "h106_m0_calib.json"


def rows_of(conn) -> list:
    races = {rid: d for rid, d, tc, surf in conn.execute("SELECT race_id, date, track_code, surface FROM races")
             if d >= START and tc != nm.BANEI and surf == "ダート"}
    ents = defaultdict(list)
    for rid, hid, num, pos, odds in conn.execute(
            "SELECT race_id, horse_id, horse_number, finish_position, win_odds FROM entries WHERE win_odds IS NOT NULL AND horse_id IS NOT NULL"):
        if rid in races:
            ents[rid].append((hid, num, pos, odds))
    out = []
    for rid in sorted(races):
        es = ents.get(rid, [])
        if len(es) < 4 or len({e[0] for e in es}) != len(es) or not 0 < min(e[3] for e in es) < ODDS_MAX:
            continue
        rec = {"rid": rid, "date": races[rid], "runners": [{"horse_id": h, "horse_number": n, "odds": o} for h, n, _p, o in es],
               "finish": {h: p for h, _n, p, _o in es}}
        out.append(fw.to_row(rec))
    return out


def main() -> int:
    if OUT.exists():
        raise SystemExit(f"{OUT.name} があるので止める(1 回)")
    tables = {k: TABLES[k] for k in ("races", "entries")}
    conn = load_window_nar(START, END, tables=tables)
    info = describe(conn, START, END, tables)
    rows = rows_of(conn)
    art = json.loads(fw.MODEL_PATH.read_text(encoding="utf-8"))
    m0, _mv4, knots, _g = fw.load_models(art)
    p0s = [m0.win_probabilities(tm.market_cols(np.log(v4.market_q(r)), knots)) for r in rows]
    calib = nm.fit_top3_calibration(p0s, rows, nm.METHOD_LAMBDA)
    ids = hashlib.sha256("\n".join(r.race_id for r in rows).encode()).hexdigest()
    out = {"calib": calib, "made_at": datetime.now(fw.JST).isoformat(timespec="seconds"), "head": fw.head(), "period": [START, END],
           "races": len(rows), "races_sha256": ids, "window": info, "v4_calib_for_reference": art["calib"],
           "note": "phase150 H106 の市場の見込み専用(M0 の勝率に合わせた λ)。v4 の calib は v4 の勝率に合わせた物で流用しない(reviewer 指摘 3)"}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("calib", "races", "races_sha256", "v4_calib_for_reference")}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
