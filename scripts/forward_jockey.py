"""騎手補正の規則の前向きの確認(reports/phase25_jockey_adj_and_history_design.md A4・D 中4)。途中経過(判定ではない)。

- 対象: R1(C18 三浦のダート人気馬)・R2(C23a 北村友の新馬・勝率)・R3(C04 岩田望の人気馬×阪神京都中京)。
- 期間: 2026-10-03 以降(phase24 の検定に使っていない新しいレース)。人気は確定オッズの順位(phase24 と同じ)。
- 方法: phase24 と同じ(同じ条件の他の騎手との差、見込みの補正は phase24 と同じ期間で作る)。判定は 24 週後。
- あわせて、一括の予想で騎手補正を使った馬について、補正前と補正後の3着内率の対数損失を比べる(補正が当たりに近づけたか)。
- DB は読み取り専用。
"""

from __future__ import annotations

import json
import math
import sqlite3
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import jockey_lore as jl  # noqa: E402
from keiba_ai.probabilities import compute_finish_probabilities, fit_place_lambdas  # noqa: E402
from undervalued_factors import apply_logistic, fit_logistic  # noqa: E402

FORWARD_FROM = "2026-10-03"
JUDGE_ON = (date.fromisoformat(FORWARD_FROM) + timedelta(weeks=24)).isoformat()
RULES = {"C18": "R1 三浦皇成・ダートの人気馬(3着内率)", "C23a": "R2 北村友一・新馬(勝率)", "C04": "R3 岩田望来・人気馬×阪神京都中京(3着内率)"}


def rows_with_expectation(conn, end: str) -> list:
    jl.END = end
    rows, lam_races = jl.load(conn)
    lam = fit_place_lambdas(lam_races)
    by_race = defaultdict(list)
    for r in rows:
        by_race[r.race_id].append(r)
    for rs in by_race.values():
        fp = compute_finish_probabilities({i: r.q for i, r in enumerate(rs)}, *lam)
        top = fp.top3 if fp.top3 is not None else fp.top2
        for i, r in enumerate(rs):
            r.h3 = top[i]
    calib = [r for r in rows if r.surface is not None and jl.CALIB[0] <= r.date <= jl.CALIB[1]]
    ab_w = fit_logistic(np.array([r.q for r in calib]), np.array([r.win for r in calib], float))
    ab_3 = fit_logistic(np.array([r.h3 for r in calib]), np.array([r.top3 for r in calib], float))
    ew = apply_logistic(np.array([r.q for r in rows]), ab_w)
    e3 = apply_logistic(np.array([r.h3 for r in rows]), ab_3)
    for r, a, b in zip(rows, ew, e3):
        r.exp_win, r.exp_top3 = float(a), float(max(b, a))
    return rows


def rule_progress(rows) -> list[dict]:
    sub = [r for r in rows if r.date >= FORWARD_FROM]
    if not sub:
        return []
    dates = sorted({r.date for r in sub})
    pos = {d: i for i, d in enumerate(dates)}
    cache = {m: jl.metric_arrays(sub, m) for m in ("win", "top3", "winshare")}
    cache["blk"], cache["nb"] = np.array([pos[r.date] for r in sub]), len(dates)
    specs = {s["id"]: s for s in jl.claims()}
    rng = np.random.default_rng(0)
    out = []
    for cid, label in RULES.items():
        r = jl.evaluate(sub, specs[cid], cache, rng)
        r["rule_label"] = label
        out.append(r)
    return out


def adj_logloss(conn) -> dict:
    """一括の予想で騎手補正を使った馬の、補正前・補正後の3着内率の対数損失(R2 は勝率)。結果が出たものだけ。"""
    if "jockey_adj_json" not in {r[1] for r in conn.execute("PRAGMA table_info(predictions)")}:
        return {"horses": 0}  # まだ列が無い(騎手補正を入れてから一括の予想を作っていない)
    preds = conn.execute("SELECT race_id, jockey_adj_json FROM predictions WHERE pre_race_flag='batch' AND model_kind='a1:general' "
                         "AND race_date >= ? AND jockey_adj_json IS NOT NULL ORDER BY predicted_at", (FORWARD_FROM,)).fetchall()
    latest = {rid: j for rid, j in preds}
    res = {"horses": 0, "logloss_before": 0.0, "logloss_after": 0.0}
    for rid, raw in latest.items():
        adj = json.loads(raw)
        for x in adj.get("applied", []):
            fin = conn.execute("SELECT finish_position FROM entries WHERE race_id=? AND horse_id=?", (rid, x["horse"])).fetchone()
            if fin is None or fin[0] is None:
                continue
            y = int(fin[0] == 1) if x["metric"] == "win" else int(fin[0] <= 3)
            for key, p in (("logloss_before", x["before"]), ("logloss_after", x["after"])):
                p = min(max(p, 1e-6), 1 - 1e-6)
                res[key] += -(y * math.log(p) + (1 - y) * math.log(1 - p))
            res["horses"] += 1
    if res["horses"]:
        res["logloss_before"] /= res["horses"]
        res["logloss_after"] /= res["horses"]
    return res


def section(end: str, db: Path = ROOT / "keiba.db") -> list[str]:
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    rows = rows_with_expectation(conn, end)
    prog = rule_progress(rows)
    ll = adj_logloss(conn)
    lines = ["## 騎手補正の前向きの確認(参考・判定ではない)",
             f"- {FORWARD_FROM} 以降の新しいレースで、phase24 と同じ方法(同じ条件の他の騎手との差)。判定は {JUDGE_ON} ごろ(24週)。",
             "| 規則 | 件数 | 実際 | 見込み | 他の騎手との差 | 95%区間 |", "|---|---|---|---|---|---|"]
    for r in prog:
        ci = f"{r['diff_ci95'][0]:+.1%} 〜 {r['diff_ci95'][1]:+.1%}" if "diff_ci95" in r else "件数が少なく未計算"
        diff = f"{r['diff']:+.1%}" if "diff" in r else "—"
        rate = lambda k: f"{r[k]:.1%}" if k in r else "—"  # noqa: E731
        lines.append(f"| {r['rule_label']} | {r['n']} | {rate('actual_rate')} | {rate('expected_rate')} | {diff} | {ci} |")
    if not prog:
        lines.append("| (まだ結果のあるレースがありません) | | | | | |")
    if ll["horses"]:
        better = "補正後のほうが良い" if ll["logloss_after"] < ll["logloss_before"] else "補正前のほうが良い"
        lines.append(f"- 一括の予想で補正を使った馬 {ll['horses']} 頭: 対数損失 補正前 {ll['logloss_before']:.3f} / 補正後 {ll['logloss_after']:.3f}({better}。小さいほど良い)")
    else:
        lines.append("- 一括の予想で補正を使った馬: まだ結果のあるものがありません")
    lines.append("")
    return lines


STAGE_B_END = "2027-03-10"  # phase78 段 B の期間の終わり。これまでは候補 R1〜R3 の値を週次に出さない(phase133 P-6)


def section_counts(end: str, db: Path = ROOT / "keiba.db") -> list[str]:
    """段 B の期間中の週次の版: 規則ごとの件数と、補正を使った馬の頭数だけ(率・差・区間・対数損失は出さない)。"""
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    rows = rows_with_expectation(conn, end)
    prog = rule_progress(rows)
    ll = adj_logloss(conn)
    lines = ["## 騎手補正の前向きの確認(件数だけ)",
             f"- {STAGE_B_END} まで(phase78 段 B の期間)は R1〜R3 の率・差・区間と補正前後の対数損失を出さない(段 B は途中で見ない。phase133 P-6)。"
             f"判定は {JUDGE_ON} ごろ。",
             "| 規則 | 件数 |", "|---|---|"]
    for r in prog:
        lines.append(f"| {r['rule_label']} | {r['n']} |")
    if not prog:
        lines.append("| (まだ結果のあるレースがありません) | |")
    lines.append(f"- 一括の予想で補正を使った馬(結果あり): {ll['horses']} 頭")
    lines.append("")
    return lines


if __name__ == "__main__":
    print("\n".join(section(sys.argv[1] if len(sys.argv) > 1 else date.today().isoformat())))
