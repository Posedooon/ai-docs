"""phase51 12章 重大3 の確認(1回): 取り込み済みのレース(判定の期間の外)の出馬表を取得・解析し、keiba_nar.db の entries と
項目ごとの一致率、「出馬表で作った X」と「DB の entries で作った X」の差を記録する。

使い方: python scripts/nar_shutuba_check.py 2026-10-08 2026-10-09 [--per-day 10] [--fixture]
- 取得は nar_predict.LiveRunner(3 秒間隔)。出馬表は nar_shutuba に保存する。結果は reports/phase51_logs/shutuba_check.json。
- --fixture: 1 ページを tests/fixtures/nar_shutuba_sample.html に保存する(私的利用。外部に出さない)。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import zlib
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import nar_predict as npd  # noqa: E402
from keiba_ai import nar  # noqa: E402
from keiba_ai import nar_model as nm  # noqa: E402

FIELDS = ("horse_id", "post_position", "jockey_id", "trainer_name", "weight_carried", "sex_age")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("days", nargs="+")
    ap.add_argument("--per-day", type=int, default=10)
    ap.add_argument("--fixture", action="store_true")
    a = ap.parse_args(argv)
    if any(npd.HOLDOUT[0] <= d <= npd.HOLDOUT[1] for d in a.days):
        print("判定の期間の日付は使わない")
        return 1
    conn = sqlite3.connect(npd.NAR_DB, timeout=30)
    npd.ensure_schema(conn)
    runner = npd.LiveRunner(conn)
    art = nm.load_artifact()
    out = {"days": a.days, "races": [], "field_match": {f: [0, 0] for f in FIELDS}, "race_fields": {"distance_m": [0, 0], "conditions": [0, 0]}}
    fixture_done = False
    for d in a.days:
        rids = [r[0] for r in conn.execute("SELECT race_id FROM races WHERE date=? AND substr(race_id,5,2) <> '65' ORDER BY race_id", (d,))]
        # 場をまたいで均等に選ぶ
        by_track: dict[str, list[str]] = {}
        for r in rids:
            by_track.setdefault(r[4:6], []).append(r)
        chosen: list[str] = []
        while len(chosen) < min(a.per_day, len(rids)):
            for t in list(by_track):
                if by_track[t] and len(chosen) < a.per_day:
                    chosen.append(by_track[t].pop(len(by_track[t]) // 2))
        parsed = {}
        for rid in chosen:
            html = runner.get(nar.NAR_SHUTUBA_URL.format(race_id=rid), cache=False)
            conn.execute("INSERT INTO nar_shutuba (race_id, fetched_at, sha256, body) VALUES (?,?,?,?) ON CONFLICT DO NOTHING",
                         (rid, npd.now_iso(), npd.sha256_bytes(html.encode("utf-8")), zlib.compress(html.encode("utf-8"))))
            conn.commit()
            parsed[rid] = nar.parse_nar_shutuba(html, rid)
            if a.fixture and not fixture_done and parsed[rid]["entries"]:
                fx = ROOT / "tests" / "fixtures"
                fx.mkdir(exist_ok=True)
                (fx / "nar_shutuba_sample.html").write_text(html, encoding="utf-8")
                (fx / "nar_shutuba_sample.json").write_text(json.dumps({"race_id": rid, "n": len(parsed[rid]["entries"]),
                                                                         "distance_m": parsed[rid]["race"]["distance_m"]}), encoding="utf-8")
                fixture_done = True
        extra = {e["horse_id"] for p in parsed.values() for e in p["entries"] if e.get("horse_id")}
        hist, hinfo = nm.build_history(d, extra, db_start=art.periods["warmup"][0])
        for rid, p in parsed.items():
            db_race = conn.execute("SELECT distance_m, conditions, track_condition, race_name FROM races WHERE race_id=?", (rid,)).fetchone()
            ents = [dict(zip(nm.ENTRY_COLS, x)) for x in conn.execute(f"SELECT {','.join(nm.ENTRY_COLS)} FROM entries WHERE race_id=?", (rid,))]
            runners = sorted((e for e in ents if e["win_odds"] and e["horse_id"]), key=lambda e: e["horse_number"])
            sh = {e["horse_number"]: e for e in p["entries"]}
            rec = {"race_id": rid, "n_db_runners": len(runners), "n_shutuba": len(p["entries"]),
                   "scratched_shutuba": sum(e["scratched"] for e in p["entries"]), "mismatch": []}
            out["race_fields"]["distance_m"][1] += 1
            out["race_fields"]["distance_m"][0] += int(p["race"].get("distance_m") == db_race[0])
            out["race_fields"]["conditions"][1] += 1
            out["race_fields"]["conditions"][0] += int(nm.prize_log(p["race"].get("conditions")) == nm.prize_log(db_race[1]))
            for e in runners:
                s = sh.get(e["horse_number"])
                for f in FIELDS:
                    out["field_match"][f][1] += 1
                    ok = s is not None and s.get(f) == e.get(f)
                    out["field_match"][f][0] += int(ok)
                    if not ok and len(rec["mismatch"]) < 10:
                        rec["mismatch"].append({"num": e["horse_number"], "field": f, "db": e.get(f), "shutuba": None if s is None else s.get(f)})
            race = {"race_id": rid, "date": d, "track_code": rid[4:6], "distance_m": db_race[0], "track_condition": db_race[2],
                    "conditions": db_race[1], "race_name": db_race[3]}
            x_db = np.array([[f[n] for n in nm.FEATURES] for f in hist.features_for_race(race, runners)])
            # 出馬表の値で、DB と同じ馬(出走した馬)を並べる
            act = [sh[e["horse_number"]] for e in runners if e["horse_number"] in sh]
            if len(act) == len(runners):
                race_s = {**race, "distance_m": p["race"].get("distance_m"), "conditions": p["race"].get("conditions")}
                x_sh = np.array([[f[n] for n in nm.FEATURES] for f in hist.features_for_race(race_s, act)])
                diff = np.abs(x_sh - x_db)
                rec["x_max_abs_diff"] = float(diff.max())
                rec["x_diff_features"] = [nm.FEATURES[j] for j in np.flatnonzero(diff.max(axis=0) > 1e-9)]
            else:
                rec["x_max_abs_diff"] = None
            out["races"].append(rec)
    out["field_match_rate"] = {f: (m / n if n else None) for f, (m, n) in out["field_match"].items()}
    out["race_field_match_rate"] = {f: (m / n if n else None) for f, (m, n) in out["race_fields"].items()}
    xs = [r["x_max_abs_diff"] for r in out["races"] if r["x_max_abs_diff"] is not None]
    out["x_max_abs_diff_all"] = max(xs) if xs else None
    out["x_races_identical"] = sum(1 for x in xs if x <= 1e-9)
    log_dir = ROOT / "reports" / "phase51_logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "shutuba_check.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("field_match_rate", "race_field_match_rate", "x_max_abs_diff_all", "x_races_identical")},
                     ensure_ascii=False), len(out["races"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
