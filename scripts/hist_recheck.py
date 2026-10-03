"""過去データ(2020〜2023-09)での騎手の規則の確かめ直し(reports/phase25_jockey_adj_and_history_design.md B3・D 中8)。

- keiba_hist.db と keiba.db を読み取り専用で結合して読む(一時ビュー。どちらの DB にも書かない)。
- 事前に固定した確認: 2020-04-01〜2023-09-30 で R1(=C18 三浦ダート人気馬)・R2(=C23a 北村友の新馬・勝率)・C27(荻野の新潟・中山)。
  方法は phase24 と同じ(同じ条件の他の騎手との差、開催日ブロックのブートストラップ 10,000 回、seed 0、件数の下限)。
  判定: 区間が0を含まず同じ向き → 過去でも再現 / 逆向きで0を含まない → 参考表示から外す提案 / それ以外 → 過去では確認できない。
- 探索: 2020-04〜2026-09 を合わせて全項目を BH 法(10%)。新しい規則には加えない。
- 2020-01〜03 は履歴の慣らし。R3(岩田望の「今は」)は対象外。

使い方: python scripts/hist_recheck.py
"""

from __future__ import annotations

import json
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import jockey_lore as jl  # noqa: E402
from keiba_ai.probabilities import compute_finish_probabilities, fit_place_lambdas  # noqa: E402
from undervalued_factors import apply_logistic, fit_logistic  # noqa: E402

HIST_DB = ROOT / "keiba_hist.db"
MAIN_DB = ROOT / "keiba.db"
WARMUP_END = "2020-03-31"
RECHECK = ("2020-04-01", "2023-09-30")
COMBINED = ("2020-04-01", "2026-09-27")
TARGETS = {"C18": "R1", "C23a": "R2", "C27": "C27"}
OUT_DIR = ROOT / "reports" / "phase25_logs"
TABLES = {
    "races": "race_id, date, track_code, track_name, race_number, race_name, grade, surface, distance_m, direction, weather, "
             "track_condition, head_count, conditions",
    "entries": "race_id, horse_id, post_position, horse_number, horse_name, sex_age, weight_carried, jockey_name, jockey_id, "
               "trainer_name, affiliation, body_weight, body_weight_diff, finish_position, time, margin, passing_order, final_3f, "
               "win_odds, popularity",
    "payouts": "race_id, bet_type, combination, payout_yen, popularity_rank",
}


def union_connection(hist: Path = HIST_DB, main: Path = MAIN_DB) -> sqlite3.Connection:
    """2つの DB を読み取り専用で ATTACH し、同じ名前の一時ビューで結合する(同じ race_id は過去 DB を優先)。"""
    conn = sqlite3.connect(":memory:", uri=True)
    conn.execute(f"ATTACH DATABASE 'file:{hist.as_posix()}?mode=ro' AS h")
    conn.execute(f"ATTACH DATABASE 'file:{main.as_posix()}?mode=ro' AS m")
    for t, cols in TABLES.items():
        conn.execute(f"CREATE TEMP VIEW {t} AS SELECT {cols} FROM h.{t} UNION ALL "
                     f"SELECT {cols} FROM m.{t} WHERE race_id NOT IN (SELECT race_id FROM h.races)")
    return conn


def prepare(conn) -> list:
    jl.WARMUP_END = WARMUP_END
    rows, lam_races = jl.load(conn)
    lam = fit_place_lambdas(lam_races)  # λ・補正は phase24 と同じ期間(2023-12-31〜2025-11-01)で作る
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


def evaluate_period(rows, period, specs, seed=0) -> list[dict]:
    sub = [r for r in rows if period[0] <= r.date <= period[1]]
    dates = sorted({r.date for r in sub})
    pos = {d: i for i, d in enumerate(dates)}
    cache = {m: jl.metric_arrays(sub, m) for m in ("win", "top3", "winshare")}
    cache["blk"], cache["nb"] = np.array([pos[r.date] for r in sub]), len(dates)
    rng = np.random.default_rng(seed)
    return [jl.evaluate(sub, s, cache, rng) for s in specs]


def verdict(r: dict) -> str:
    if not r.get("eligible"):
        return "件数不足"
    lo, hi = r["diff_ci95"]
    if (r["dir"] > 0 and lo > 0) or (r["dir"] < 0 and hi < 0):
        return "過去でも再現"
    if (r["dir"] > 0 and hi < 0) or (r["dir"] < 0 and lo > 0):
        return "逆(参考表示から外す提案)"
    return "過去では確認できない"


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    conn = union_connection()
    n_hist = conn.execute("SELECT count(*), min(date), max(date) FROM h.races").fetchone()
    rows = prepare(conn)
    specs = {s["id"]: s for s in jl.claims()}
    pre = evaluate_period(rows, RECHECK, [specs[c] for c in TARGETS])
    for r in pre:
        r["rule"], r["verdict"] = TARGETS[r["id"]], verdict(r)
    explore = evaluate_period(rows, COMBINED, [s for s in specs.values() if not s["ref"]])
    sig = jl.bh({r["id"]: r["p_two_sided"] for r in explore if r.get("eligible")})
    for r in explore:
        r["verdict"] = ("件数不足" if not r.get("eligible") else "差なし" if not sig[r["id"]]
                        else "支持(探索)" if np.sign(r["diff"]) == r["dir"] else "逆(探索)")
    out = {"hist_db": {"races": n_hist[0], "from": n_hist[1], "to": n_hist[2]}, "recheck_period": RECHECK, "prereg": pre,
           "combined_period": COMBINED, "explore": explore}
    (OUT_DIR / "hist_recheck.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"過去 DB: {n_hist[0]} レース({n_hist[1]}〜{n_hist[2]})")
    print("事前に固定した確認(" + "〜".join(RECHECK) + ")")
    print("| 規則 | 経験則 | 指標 | 件数 | 実際 | 見込み | 他の騎手との差(95%区間) | 判定 |")
    print("|---|---|---|---|---|---|---|---|")
    for r in pre:
        ci = f"{r['diff']:+.1%} ({r['diff_ci95'][0]:+.1%}〜{r['diff_ci95'][1]:+.1%})" if "diff_ci95" in r else f"{r.get('diff', 0):+.1%}"
        print(f"| {r['rule']} | {r['label']} | {r['metric']} | {r['n']} | {r.get('actual_rate', 0):.1%} | {r.get('expected_rate', 0):.1%} | {ci} | {r['verdict']} |")
    print("\n探索(" + "〜".join(COMBINED) + "、BH 10%)で差なし以外:")
    for r in explore:
        if r["verdict"] not in ("差なし", "件数不足"):
            print(f"- {r['id']} {r['label']}: {r['diff']:+.1%} ({r['diff_ci95'][0]:+.1%}〜{r['diff_ci95'][1]:+.1%}) p={r['p_two_sided']:.4f} → {r['verdict']}")


if __name__ == "__main__":
    main()
