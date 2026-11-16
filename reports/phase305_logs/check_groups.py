"""phase305 の確かめ: 本番の分け方(scripts/site_nar_venue.py)と、数えたときの関数(phase299)が同じか(設計 3 章)。

- keiba_nar.db を mode=ro で開き、nar_predictions の全部の日の最後の行(nar_predict.latest_rows。site_nar._load と同じ読み方。
  horses は horses_json をそのまま、race は race_json)の、status が ok・ok_stale のレースで比べる。
  (a) 枠: site_nar_venue.gate_sides と gate.gate_groups(0 = 内・1 = 中・2 = 外)が全頭で同じ。
  (b) 掛けるレース: race_ok と「class_front.nar_level の場が None でない・新馬でない・取消を除いて 5 頭以上」が同じ。
      nar_level の場の名前と NAR_NAME[場の番号] の一致も数える(NAR_NAME に無い場は別に数える)。
  (c) 初めて: 園田(50)・高知(54)のレースの全頭(取消でなく horse_id のある馬)で、first_timers と
      experience.classify の経験 2 が同じ。classify の idx は keiba_nar.db の全部の走(SQL_RUNS、日付で絞らない)。
  (d) 対象の 6 場のレースで、races に行があれば surface が ダート・direction が 直 でない(NULL とダート以外は分けて数える)。
- 着順は classify の「この場で 3着内があるか」の分けにだけ使う。成績(3着内率・回収率)は出さない。
- 使い方: uv run python reports/phase305_logs/check_groups.py → check_groups.json
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "reports" / "phase299_logs"))

import experience as ex  # noqa: E402
import gate  # noqa: E402
import class_front as cf  # noqa: E402
import nar_predict  # noqa: E402
import site_nar_venue as sv  # noqa: E402

DB = ROOT / "keiba_nar.db"
OUT = HERE / "check_groups.json"
TARGET = ("30", "45", "48", "50", "51", "54")
FIRST = ("50", "54")
SIDE = {0: "内", 1: "中", 2: "外"}


def main() -> None:
    conn = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    days = [d for (d,) in conn.execute("SELECT DISTINCT race_date FROM nar_predictions ORDER BY race_date")]
    rows = []
    for d in days:
        for r in nar_predict.latest_rows(conn, d):
            row = dict(r)
            if row["status"] not in ("ok", "ok_stale"):
                continue
            row["race"] = json.loads(row["race_json"]) if row.get("race_json") else {}
            row["horses"] = json.loads(row["horses_json"]) if row.get("horses_json") else []
            rows.append(row)
    conn.row_factory = None

    # 全部の走(別の接続で読む)
    c2 = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    idx, pst, _ = ex.past_index(c2.execute(ex.SQL_RUNS), "nar", set(), ())
    races_tbl = {rid: (s, dr) for rid, s, dr in c2.execute("SELECT race_id, surface, direction FROM races")}

    a = {"races": 0, "horses": 0, "diff": 0, "dup_numbers": 0, "examples": []}
    b = {"races": 0, "diff": 0, "race_ok_true": 0, "name_match": 0, "name_mismatch": 0, "name_none": 0,
         "code_not_in_NAR_NAME": {}, "examples": [], "name_mismatch_examples": []}
    c = {"races": 0, "horses": 0, "no_horse_id": 0, "diff": 0, "first_true": 0, "examples": []}
    dd = {"races": 0, "no_row": 0, "surface_null": 0, "surface_not_dirt": 0, "direction_straight": 0, "examples": []}
    heads = 0
    for row in rows:
        act = [h for h in row["horses"] if not h.get("scratched") and h.get("horse_number") is not None]
        heads += len(act)
        code, _ = sv.race_key(row)
        cond = (row["race"] or {}).get("conditions")
        # (a)
        nums = [int(h["horse_number"]) for h in act]
        if nums:
            a["races"] += 1
            a["horses"] += len(nums)
            try:
                g = gate.gate_groups(nums)
            except SystemExit:
                a["dup_numbers"] += 1
                g = None
            if g is not None:
                s = sv.gate_sides(nums)
                bad = [n for n in nums if s[n] != SIDE[g[n]]]
                if bad:
                    a["diff"] += len(bad)
                    if len(a["examples"]) < 10:
                        a["examples"].append({"race_id": row["race_id"], "numbers": bad})
        # (b)
        b["races"] += 1
        place, _lv = cf.nar_level(cond)
        race = row["race"] or {}
        new = "新馬" in (cond or "") or "新馬" in (race.get("race_name") or "")
        other = place is not None and not new and len(act) >= 5
        ok = sv.race_ok(row)
        b["race_ok_true"] += ok
        if ok != other:
            b["diff"] += 1
            if len(b["examples"]) < 10:
                b["examples"].append({"race_id": row["race_id"], "race_ok": ok, "phase299": other, "conditions": cond})
        if code not in cf.NAR_NAME:
            b["code_not_in_NAR_NAME"][code] = b["code_not_in_NAR_NAME"].get(code, 0) + 1
        elif place is None:
            b["name_none"] += 1
        elif place == cf.NAR_NAME[code]:
            b["name_match"] += 1
        else:
            b["name_mismatch"] += 1
            if len(b["name_mismatch_examples"]) < 10:
                b["name_mismatch_examples"].append({"race_id": row["race_id"], "code": code, "place": place})
        # (c)
        if code in FIRST:
            c["races"] += 1
            hs = [h for h in act if h.get("horse_id")]
            c["no_horse_id"] += len(act) - len(hs)
            ids = [h["horse_id"] for h in hs]
            runs = sv.past_runs(c2, ids, row["race_date"])
            mine = sv.first_timers(runs, ids, code)
            for hid in ids:
                c["horses"] += 1
                theirs = ex.classify(idx, "nar", hid, row["race_date"], code, "ダート", False, None)[0] == 2
                c["first_true"] += hid in mine
                if (hid in mine) != theirs:
                    c["diff"] += 1
                    if len(c["examples"]) < 10:
                        c["examples"].append({"race_id": row["race_id"], "horse_id": hid, "mine": hid in mine, "phase299": theirs})
        # (d)
        if code in TARGET:
            dd["races"] += 1
            t = races_tbl.get(row["race_id"])
            if t is None:
                dd["no_row"] += 1
                continue
            surf, dr = t
            bad = []
            if surf is None:
                dd["surface_null"] += 1
                bad.append("surface NULL")
            elif surf != "ダート":
                dd["surface_not_dirt"] += 1
                bad.append(f"surface {surf}")
            if dr == "直":
                dd["direction_straight"] += 1
                bad.append("direction 直")
            if bad and len(dd["examples"]) < 10:
                dd["examples"].append({"race_id": row["race_id"], "bad": bad})

    out = {"phase": 305, "db": "keiba_nar.db(mode=ro)",
           "days": {"first": days[0] if days else None, "last": days[-1] if days else None, "n": len(days)},
           "races_ok": len(rows), "horses_active": heads,
           "past_index": {k: int(v) for k, v in pst.items()},
           "a_gate": a, "b_race_ok": b, "c_first": c, "d_surface": dd,
           "note": "成績(3着内率・回収率)は出さない。着順は classify の「この場で 3着内があるか」の分けにだけ使う。"}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("days", "races_ok", "horses_active")}, ensure_ascii=False))
    for k in ("a_gate", "b_race_ok", "c_first", "d_surface"):
        print(k, json.dumps({x: y for x, y in out[k].items() if not x.endswith("examples")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
