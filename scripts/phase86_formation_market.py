"""phase86 地方の隊列予想 × 市場の見込み(reports/phase86_formation_market_design.md)。読み取りのみ・ネットワークなし。

- 探索(α なし、正式な判定なし)。量は phase83 と同じ(当てはまる馬の超過 3着内率と、対照との差 ha.matched_diff)。
- 隊列の予想は phase85 の nar_formation(B_fallback、前日までの走だけ)。期間 2024-01〜2026-06、市場は 2023-10〜2025-06 で推定。
- 使い方: python scripts/phase86_formation_market.py --counts(件数だけ) / --run(1 回だけ、reports/phase86_logs/explore.json)
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import horse_aptitude as ha  # noqa: E402
import phase83_lore_explore as le  # noqa: E402
from keiba_ai import nar_formation as nf  # noqa: E402
from keiba_ai import pace  # noqa: E402

OUT = ROOT / "reports" / "phase86_logs" / "explore.json"
PERIOD = ("2024-01-01", "2026-06-30")  # 状態の準備は 2023-10 から。2026-07〜09 は取り置き
UNTIL = "2026-07-01"  # 読み込みの上限(含まない、レビュー 3)
MAIN = ("H045", "H046", "H048_heavy", "H048_good")  # 次に進む条件を見る主の版は H045・H046・H048(差の差)の 3 本(多重性 3)
HEAVY, GOOD = ("重", "不良"), ("良",)


def pos_group(rank: int, n: int) -> str:
    """表示と同じ前・中・後(build_site.pos_group と同じ式)。"""
    k = max(1, round(n / 3))
    return "前" if rank <= k else ("後" if rank > n - k else "中")


def race_formation(adj: list[float], has: list[bool], ids: list[str]) -> dict[str, dict]:
    """1 レースの馬ごとの {grp, leader, lone}。過去走の無い馬は grp None。単騎逃げ = 予想の先頭が 2 番手より LONE_GAP 以上前。"""
    idx = sorted((i for i in range(len(adj)) if has[i]), key=lambda i: (adj[i], i))
    k = len(idx)
    out = {h: {"grp": None, "leader": False, "lone": False} for h in ids}
    for r, i in enumerate(idx, 1):
        out[ids[i]]["grp"] = pos_group(r, k)
    if k >= 2:
        lead = ids[idx[0]]
        out[lead]["leader"] = True
        out[lead]["lone"] = adj[idx[1]] - adj[idx[0]] >= pace.LONE_GAP
    return out


def j_front(f: dict | None) -> bool | None:
    """H045: 予想の「前」か(対照は中・後)。"""
    return None if not f or f["grp"] is None else f["grp"] == "前"


def j_lone(f: dict | None) -> bool | None:
    """H046: 予想の先頭の馬のうち、単騎逃げの予想か(対照は単騎でない先頭)。"""
    return None if not f or not f["leader"] else f["lone"]


def j_front_in(f: dict | None, cond: str | None, conds: tuple) -> bool | None:
    """H048 の部品: 馬場が conds のレースだけの H045(前 vs 同じレースの中・後)。"""
    return j_front(f) if cond in conds else None


def did(a: dict, b: dict) -> dict:
    """H048 の主の量: 差の差(重・不良の「前 − 中・後」 − 良の「前 − 中・後」)。区間は 2 つの区間からの正規近似
    (重・不良と良はほぼ別のレースだが、同じ開催日に別の場で重なることがあり、その相関は無視している)。"""
    if not a or not b or a.get("diff") is None or b.get("diff") is None:
        return {}
    se = lambda x: (x["ci95"][1] - x["ci95"][0]) / 3.92  # noqa: E731
    d = a["diff"] - b["diff"]
    s = (se(a) ** 2 + se(b) ** 2) ** 0.5
    return {"diff": d, "ci95": [d - 1.96 * s, d + 1.96 * s]}


def formation_map(until: str, db=None) -> tuple[dict[tuple[str, str], dict], str | None]:
    """((race_id, horse_id) → 隊列の予想, 読み込んだ最大の日付)。出走(単勝オッズあり)の馬で予想する。until は含まない。"""
    conn = nf._ro(db or nf.NAR_DB)
    days = nf.load_nar(conn, until=until)
    conn.close()
    ids = {x["horse_id"] for races in days.values() for _r, ents, _p in races for x in ents if x["horse_id"]}
    eng = nf.Engine(days, nf.load_jra(ids))
    out = {}
    for d in sorted(days):
        if d >= PERIOD[0]:
            for race, ents, _pos in days[d]:
                st = [x for x in ents if x.get("win_odds") and x["horse_id"] and x["horse_number"]]
                if len(st) < 2:
                    continue
                exp = eng.expect(race, st, d)
                for h, f in race_formation(exp.adj_pos3, exp.has_history, [x["horse_id"] for x in st]).items():
                    out[(race["race_id"], h)] = f
        eng.update_day(d)
    return out, (max(days) if days else None)


def build_rows():
    import market_lore_check as ml
    form, form_max = formation_map(until=UNTIL)
    conn = nf._ro(nf.NAR_DB)
    races = [r for r in ha.load_races(conn, end=PERIOD[1]) if r.track != nf.BANEI]
    mk = ha.market(races, fit_period=le.NAR_FIT)
    ents = ml.load_entries(conn)
    conn.close()
    g = lambda r, x: form.get((r.race_id, x.horse_id))  # noqa: E731
    fns = {
        "H045": lambda r, x, e, s, p: j_front(g(r, x)),
        "H046": lambda r, x, e, s, p: j_lone(g(r, x)),
        "H048_heavy": lambda r, x, e, s, p: j_front_in(g(r, x), r.condition, HEAVY),
        "H048_good": lambda r, x, e, s, p: j_front_in(g(r, x), r.condition, GOOD),
    }
    for tc in sorted({r.track for r in races if r.track}):
        fns[f"H047_{tc}"] = lambda r, x, e, s, p, tc=tc: j_front(g(r, x)) if r.track == tc else None
    rows = le.make_rows(races, PERIOD, ents, None, fns)
    loaded = {"formation_max_date": form_max, "races_max_date": max(r.date for r in races) if races else None}
    return rows, fns, mk, loaded


def counts(rows, fns) -> dict:
    out = {}
    for h in fns:
        c = Counter(rw.flags.get(h) for rw in rows)
        out[h] = {"true": c[True], "false": c[False], "horses_true": len({rw.horse_id for rw in rows if rw.flags.get(h)})}
    return out


def run() -> dict:
    if OUT.exists():
        raise SystemExit("explore.json がある(1 回だけ)")
    t0 = time.time()
    rows, fns, mk, loaded = build_rows()
    if max(loaded["races_max_date"] or "", loaded["formation_max_date"] or "") > PERIOD[1]:
        raise SystemExit(f"期間の外を読んだ: {loaded}")
    deciles = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    res = {h: le.summarize(rows, h, deciles, by_pop=h in MAIN) for h in fns}
    hv, gd = res["H048_heavy"], res["H048_good"]
    res["H048"] = {"did_top3": did(hv["matched"].get("excess_top3"), gd["matched"].get("excess_top3")),
                   "did_horse_block": did(hv["matched_horse_block"], gd["matched_horse_block"]),
                   "by_year_did": {y: (hv["by_year"][y]["diff"] - gd["by_year"][y]["diff"])
                                   if hv["by_year"].get(y, {}).get("diff") is not None and gd["by_year"].get(y, {}).get("diff") is not None
                                   else None for y in sorted(set(hv["by_year"]) | set(gd["by_year"]))}}
    out = {"commit": head, "period": PERIOD, "nar_market_fit": le.NAR_FIT, "loaded": loaded, "market": mk, "n_rows": len(rows),
           "counts": counts(rows, fns), "results": res,
           "note": "探索(α なし)。開発のデータの上の記述で、効果の有無を判定しない。単位は割合(0.01 = 1pt)。H047 は記述だけ。"
                   "H048 の主の量は差の差(did_top3)"}
    out["elapsed_sec"] = round(time.time() - t0, 1)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    if "--counts" in sys.argv:
        rows, fns, _mk, loaded = build_rows()
        print(json.dumps({"n_rows": len(rows), "loaded": loaded, "counts": counts(rows, fns)}, ensure_ascii=False))
    elif "--run" in sys.argv:
        run()
        print("ok", OUT)
    else:
        print(__doc__)
