"""phase85 地方の隊列予想の当たり具合(reports/phase85_nar_formation_design.md 3章)。探索の測定で、仮説の検定ではない。

対象: 2024-01-01〜2026-06-30(状態の準備は 2023-10 から。取り置きの 2026-07〜09 は使わない)。
方法: B(pace.PaceState)/ B_nojra(中央の走を使わない)/ B_fallback(地方の走が無いときだけ中央の走)/ A(直近3走の地方の4角の平均、縮小なし)/ umaban(馬番の順)。
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai import nar_formation as nf  # noqa: E402
from keiba_ai import pace  # noqa: E402

EVAL_FROM, EVAL_TO = "2024-01-01", "2026-07-01"  # EVAL_TO は含まない
MIN_HORSES = 5
OUT = ROOT / "reports" / "phase85_logs" / "formation_eval.json"


def spearman(pred: list[float], actual: list[float]) -> float | None:
    if len(pred) < 3:
        return None
    a, b = pace._rank_norm(pred), pace._rank_norm(actual)
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    sa = math.sqrt(sum((x - ma) ** 2 for x in a))
    sb = math.sqrt(sum((y - mb) ** 2 for y in b))
    if sa < 1e-12 or sb < 1e-12:
        return None
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (sa * sb)


def lead_hit(pred: list[float], actual: list[float], nums: list[int]) -> int:
    top = min(range(len(pred)), key=lambda i: (pred[i], nums[i]))
    return int(actual[top] <= min(actual) + 1e-12)


def method_values(eng: nf.Engine, race: dict, ents: list[dict], d: str) -> dict[str, tuple[list[float], list[float]]]:
    """方法 -> (3角の予想, 4角の予想)。小さいほど前。"""
    b = eng.expect(race, ents, d, use_jra=True)
    bn = eng.expect(race, ents, d, use_jra=False)
    bf = eng.expect(race, ents, d, use_jra="fallback")
    a = []
    for x in ents:
        p4 = [r.pos4 for r in eng.history(x["horse_id"], d, use_jra=False)[-3:] if r.pos4 is not None]
        a.append(sum(p4) / len(p4) if p4 else 0.5)
    um = [float(x["horse_number"] or 0) for x in ents]
    return {"B": (b.adj_pos3, b.exp_pos4), "B_nojra": (bn.adj_pos3, bn.exp_pos4), "B_fallback": (bf.adj_pos3, bf.exp_pos4),
            "A": (a, a), "umaban": (um, um)}


def heads_bin(n: int) -> str:
    return "5-8" if n <= 8 else ("9-12" if n <= 12 else "13+")


def summarize(acc: dict) -> dict:
    out = {}
    for key, m in acc.items():
        out[key] = {meth: {"races": len(v["rho3"]), "rho3": round(sum(v["rho3"]) / len(v["rho3"]), 3) if v["rho3"] else None,
                           "rho4": round(sum(v["rho4"]) / len(v["rho4"]), 3) if v["rho4"] else None,
                           "lead": round(sum(v["lead"]) / len(v["lead"]), 3) if v["lead"] else None}
                    for meth, v in m.items()}
    return out


def pearson(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    sy = math.sqrt(sum((y - my) ** 2 for y in ys))
    return None if sx < 1e-12 or sy < 1e-12 else sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy)


def run_pace(nar_db: Path = nf.NAR_DB, jra_dbs=nf.JRA_DBS) -> dict:
    """phase86 4 章 7: 予想ペース(中央の pressure_z)と実際のペース(race_pace_z)の相関。開発期間だけ。
    状態のペースの基準は日ごとに予想の後で更新(中央の update_day と同じ順)。1200m 未満は実際のペースが欠損。"""
    conn = nf._ro(nar_db)
    days = nf.load_nar(conn, until=EVAL_TO)
    conn.close()
    ids = {x["horse_id"] for races in days.values() for _r, ents, _p in races for x in ents if x["horse_id"]}
    eng = nf.Engine(days, nf.load_jra(ids, jra_dbs))
    pred, act, by_track = [], [], defaultdict(lambda: ([], []))
    for d in sorted(days):
        upd = []
        for race, ents, pos in days[d]:
            st = [x for x in ents if x.get("win_odds") and x["horse_number"]]
            if len(st) < MIN_HORSES:
                upd.append((race, ents, pos, None, None))
                continue
            exp = eng.expect(race, st, d)
            pz = eng.state.pressure_z(exp.pressure) if eng.state.pressure_stats[0] >= pace.MIN_STATS else None
            raw, az = eng.state.race_pace_z(race, ents)
            if d >= EVAL_FROM and pz is not None and az is not None:
                pred.append(pz)
                act.append(az)
                by_track[race["track_code"]][0].append(pz)
                by_track[race["track_code"]][1].append(az)
            upd.append((race, ents, pos, raw, exp.pressure))
        for race, ents, pos, raw, pr in upd:
            eng.state.update(race, ents, pos, raw, pr)
    res = {"period": [EVAL_FROM, EVAL_TO], "races": len(pred), "pace_corr": pearson(pred, act),
           "by_track": {t: {"races": len(a), "pace_corr": pearson(p, a)} for t, (p, a) in sorted(by_track.items())}}
    (OUT.parent / "pace_eval.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


def run_forward(nar_db: Path = nf.NAR_DB, jra_dbs=nf.JRA_DBS, start: str = "2026-10-01") -> dict:
    """phase86 4 章 5: 前向きの期間(start 以降)の当たり具合(記述、α なし)。状態は前日までの全部の走で作る
    (取り置きの 2026-07〜09 は状態の材料に入るが、その期間の当たり具合は測らない)。"""
    conn = nf._ro(nar_db)
    days = nf.load_nar(conn)
    conn.close()
    ids = {x["horse_id"] for races in days.values() for _r, ents, _p in races for x in ents if x["horse_id"]}
    eng = nf.Engine(days, nf.load_jra(ids, jra_dbs))
    acc: dict[str, dict] = defaultdict(lambda: defaultdict(lambda: {"rho3": [], "rho4": [], "lead": []}))
    for d in sorted(days):
        if d >= start:
            for race, ents, pos in days[d]:
                idx = [i for i, (p3, p4) in enumerate(pos) if p3 is not None and p4 is not None and ents[i]["horse_number"]]
                if len(idx) < MIN_HORSES:
                    continue
                sub = [ents[i] for i in idx]
                act3, act4 = [pos[i][0] for i in idx], [pos[i][1] for i in idx]
                nums = [int(x["horse_number"]) for x in sub]
                b = eng.expect(race, sub, d)
                for key in ("all", f"track_{race['track_code']}"):
                    slot = acc[key]["B_fallback"]
                    r3, r4 = spearman(b.adj_pos3, act3), spearman(b.exp_pos4, act4)
                    if r3 is not None:
                        slot["rho3"].append(r3)
                    if r4 is not None:
                        slot["rho4"].append(r4)
                    slot["lead"].append(lead_hit(b.adj_pos3, act3, nums))
        eng.update_day(d)
    res = {"period": [start, max(days) if days else None], "min_horses": MIN_HORSES, "results": summarize(acc)}
    (OUT.parent / "formation_forward.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


def run(nar_db: Path = nf.NAR_DB, jra_dbs=nf.JRA_DBS) -> dict:
    conn = nf._ro(nar_db)
    days = nf.load_nar(conn, until=EVAL_TO)
    conn.close()
    ids = {x["horse_id"] for races in days.values() for _r, ents, _p in races for x in ents if x["horse_id"]}
    eng = nf.Engine(days, nf.load_jra(ids, jra_dbs))
    acc: dict[str, dict] = defaultdict(lambda: defaultdict(lambda: {"rho3": [], "rho4": [], "lead": []}))
    for d in sorted(days):
        if d >= EVAL_FROM:
            for race, ents, pos in days[d]:
                idx = [i for i, (p3, _p4) in enumerate(pos) if p3 is not None and pos[i][1] is not None and ents[i]["horse_number"]]
                if len(idx) < MIN_HORSES:
                    continue
                sub = [ents[i] for i in idx]
                act3 = [pos[i][0] for i in idx]
                act4 = [pos[i][1] for i in idx]
                nums = [int(x["horse_number"]) for x in sub]
                vals = method_values(eng, race, sub, d)
                for key in ("all", f"track_{race['track_code']}", f"heads_{heads_bin(len(sub))}"):
                    for meth, (v3, v4) in vals.items():
                        r3, r4 = spearman(v3, act3), spearman(v4, act4)
                        slot = acc[key][meth]
                        if r3 is not None:
                            slot["rho3"].append(r3)
                        if r4 is not None:
                            slot["rho4"].append(r4)
                        slot["lead"].append(lead_hit(v3, act3, nums))
        eng.update_day(d)
    res = {"period": [EVAL_FROM, EVAL_TO], "min_horses": MIN_HORSES, "results": summarize(acc)}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pace", action="store_true", help="地方のペースの予想の相関(phase86 4 章 7)")
    ap.add_argument("--forward", action="store_true", help="前向きの期間の当たり具合(phase86 4 章 5)")
    a = ap.parse_args()
    if a.pace:
        r = run_pace()
        print({k: r[k] for k in ("races", "pace_corr")})
        return
    if a.forward:
        r = run_forward()
        print(r["period"], r["results"]["all"])
        return
    res = run()
    for meth, v in res["results"]["all"].items():
        print(meth, v)


if __name__ == "__main__":
    main()
