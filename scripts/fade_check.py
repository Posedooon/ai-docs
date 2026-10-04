"""人気の割に来ない馬(危険な人気馬)の確認(reports/phase32_fade_design.md v2、7章を優先)。

- 確認するのは X1 芝⇔ダート替わり(phase23 F9)だけ。期間 2021-01-01〜2023-09-30(X1 をまだ見ていない期間)。
  X2・X3 の 2026 年の集計は v3 の最終確認の後(ここでは行わない)。
- 主: X1 の馬の超過3着内率 − 対照(前走があって替わりでない馬、期待3着内率の十分位で重みづけ)。
  λ・補正は phase31 の値で固定(reports/phase31_logs/run.json の market)。片側(マイナス向き)5%。
  感度分析(1頭3回まで・馬ごとのブロック)で向きが逆なら通らない。
- 副(報告だけ): A1 の買い目A(見送りでないレース)で、(i) X1 の馬を候補から除いて勝率を正規化し直し作り直す、
  (ii) X1 の馬を含む点を外す、の回収率の変化(1点100円、実際の払戻)。
- 中央の DB は読み取り専用(結合した内容をメモリ上に写して読む)。ネットワークなし。

使い方:
  python scripts/fade_check.py --counts   件数・判定の分布だけ(結果は見ない。何度でも可)
  python scripts/fade_check.py --run      確認(1回だけ。reports/phase32_logs/run.json があれば止まる)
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

import horse_aptitude as ha  # noqa: E402
from hist_recheck import HIST_DB, MAIN_DB, TABLES  # noqa: E402
from keiba_ai.backtest_bets import bet_payout_units, load_race_cases  # noqa: E402
from keiba_ai.betting import scores_to_win_probabilities  # noqa: E402
from keiba_ai.model import HorseRaceAdvisor  # noqa: E402
from keiba_ai.probabilities import compute_finish_probabilities  # noqa: E402
from keiba_ai.recommend import build_plan_a, decide_skip, load_rules  # noqa: E402
from undervalued_factors import bootstrap  # noqa: E402

PERIOD = ("2021-01-01", "2023-09-30")
OUT_DIR = ROOT / "reports" / "phase32_logs"
N_BOOT = ha.N_BOOT


def materialize(end: str = PERIOD[1]) -> sqlite3.Connection:
    """2つの DB を読み取り専用で ATTACH し、end までの内容をメモリ上の表に写す(元の DB には書かない)。"""
    conn = sqlite3.connect(":memory:", uri=True)  # uri=True で ATTACH の mode=ro が効く
    conn.execute(f"ATTACH DATABASE 'file:{HIST_DB.as_posix()}?mode=ro' AS h")
    conn.execute(f"ATTACH DATABASE 'file:{MAIN_DB.as_posix()}?mode=ro' AS m")
    keep = ("SELECT race_id FROM h.races WHERE date <= :e UNION ALL SELECT race_id FROM m.races WHERE date <= :e "
            "AND race_id NOT IN (SELECT race_id FROM h.races)")
    for t, cols in TABLES.items():
        conn.execute(f"CREATE TABLE {t} AS SELECT {cols} FROM h.{t} UNION ALL "
                     f"SELECT {cols} FROM m.{t} WHERE race_id NOT IN (SELECT race_id FROM h.races)")
        conn.execute(f"DELETE FROM {t} WHERE race_id NOT IN ({keep})", {"e": end})
        conn.execute(f"CREATE INDEX idx_{t} ON {t}(race_id)")
    conn.commit()
    conn.execute("DETACH DATABASE h")
    conn.execute("DETACH DATABASE m")
    return conn


def x1_rows(races: list[ha.RaceRec], period: tuple[str, str] = PERIOD) -> list[ha.Row]:
    """X1(前走と今回で芝・ダートが違う)。前走は対象条件のレースの直近の1走(年数の制限なし)。前走が無ければ None。"""
    last_surface: dict[str, str] = {}
    rows: list[ha.Row] = []
    i = 0
    while i < len(races):
        day = races[i].date
        j = i
        while j < len(races) and races[j].date == day:
            j += 1
        if period[0] <= day <= period[1]:
            for r in races[i:j]:
                ranks = {x.horse_id: 1 + sum(1 for y in r.runners if y.odds < x.odds) for x in r.runners}
                for x in r.runners:
                    prev = last_surface.get(x.horse_id)
                    row = ha.Row(r.race_id, r.date, x.horse_id, x.exp3, x.expw, x.top3, x.win,
                                 (r.win_pay.get(x.number, 0) / 100.0) if r.has_win_pay else float("nan"),
                                 (r.place_pay.get(x.number, 0) / 100.0) if r.has_place_pay else float("nan"))
                    row.flags = {"X1": None if prev is None else prev != r.surface, "popularity": ranks[x.horse_id]}
                    rows.append(row)
        for r in races[i:j]:
            for x in r.runners:
                last_surface[x.horse_id] = r.surface
        i = j
    return rows


def axis_of(plan) -> set:
    sets = [set(b.horses) for b in plan.bets]
    return set.intersection(*sets) if sets else set()


def plan_eval(cases, flags: dict, rules, beta: float, with_outcome: bool) -> dict:
    """買い目A(見送りでないレース)の、外す前・(i)作り直し・(ii)含む点を外す。with_outcome=False なら件数だけ。"""
    verdicts: dict[str, int] = defaultdict(int)
    conf: list[float] = []
    cat = {"axis_flagged": 0, "partner_only": 0, "unchanged": 0, "unknown_flag": 0}
    by_day: dict[str, np.ndarray] = {}
    for c in cases:
        probs = scores_to_win_probabilities(dict(zip(c.keys, c.scores)), beta=beta)
        fp = compute_finish_probabilities(probs)
        d = decide_skip(fp, conditions=c.conditions, race_name=c.race_name, race_date_known=True,
                        missing_id_rows=0, no_history_share=c.no_history_share, rules=rules)
        verdicts[d.verdict] += 1
        if d.confidence_score is not None:
            conf.append(d.confidence_score)
        if d.verdict == "見送り":
            continue
        plan = build_plan_a(fp, rules.disabled_rules)
        if plan is None:
            continue
        cat["unknown_flag"] += sum(1 for k in c.keys if (c.race_id, k) not in flags)
        flagged = {k for k in c.keys if flags.get((c.race_id, k)) is True}
        used = set().union(*(set(b.horses) for b in plan.bets))
        if flagged & axis_of(plan):
            cat["axis_flagged"] += 1
        elif flagged & used:
            cat["partner_only"] += 1
        else:
            cat["unchanged"] += 1
        if not with_outcome:
            continue
        rest = {k: v for k, v in probs.items() if k not in flagged}
        if flagged and len(rest) >= 3:
            s = sum(rest.values())
            plan_i = build_plan_a(compute_finish_probabilities({k: v / s for k, v in rest.items()}), rules.disabled_rules)
            bets_i = plan_i.bets if plan_i else []
        elif flagged:
            bets_i = []
        else:
            bets_i = plan.bets
        bets_ii = [b for b in plan.bets if not (set(b.horses) & flagged)]
        changed = bool(flagged & used)  # 買い目に当てはまる馬が入っていたレース
        v = np.zeros(8)
        for k, bets in enumerate((plan.bets, bets_i, bets_ii)):
            pays = [bet_payout_units(b, c) for b in bets]
            v[2 * k] += len(bets)
            v[2 * k + 1] += sum(pays)
        v[6] += changed
        v[7] += any(bet_payout_units(b, c) > 0 for b in plan.bets) - any(bet_payout_units(b, c) > 0 for b in bets_i)
        by_day.setdefault(c.date, np.zeros(8))
        by_day[c.date] += v
    out = {"verdicts": dict(verdicts), "categories": cat,
           "confidence_quantiles": [float(q) for q in np.quantile(conf, [0.1, 0.3, 0.5, 0.7, 0.9])] if conf else None}
    if with_outcome and by_day:
        arr = np.array(list(by_day.values()))
        tot = arr.sum(0)
        rng = np.random.default_rng(0)
        boot = bootstrap(arr, rng, N_BOOT)

        def roi(t, k):
            return t[..., 2 * k + 1] / np.maximum(t[..., 2 * k], 1)

        out["roi"] = {"before": float(roi(tot, 0)), "rebuilt_i": float(roi(tot, 1)), "drop_ii": float(roi(tot, 2)),
                      "points": [int(tot[0]), int(tot[2]), int(tot[4])], "races_changed": int(tot[6]),
                      "hit_races_net_lost_by_i": int(tot[7])}  # 外す前に的中して (i) で外れたレース − その逆
        for k, name in ((1, "rebuilt_i"), (2, "drop_ii")):
            dd = roi(boot, k) - roi(boot, 0)
            out["roi"][f"{name}_minus_before_ci90"] = [float(np.quantile(dd, 0.05)), float(np.quantile(dd, 0.95))]
        out["roi"]["judgeable"] = int(tot[6]) >= 100
    return out


def main(argv: list[str]) -> None:
    run = "--run" in argv
    if not run and "--counts" not in argv:
        print(__doc__)
        return
    out_path = OUT_DIR / "run.json"
    if run and out_path.exists():
        print(f"{out_path} が既にあります。確認は1回だけのため実行しません。")
        return
    fixed = json.loads((ROOT / "reports" / "phase31_logs" / "run.json").read_text(encoding="utf-8"))["market"]
    conn = materialize()
    races = ha.load_races(conn, end=PERIOD[1])
    ha.market(races, fixed=fixed)
    rows = x1_rows(races)
    flags = {(rw.race_id, rw.horse_id): rw.flags["X1"] for rw in rows}
    flagged = [rw for rw in rows if rw.flags["X1"]]
    per_horse: dict[str, int] = defaultdict(int)
    for rw in flagged:
        per_horse[rw.horse_id] += 1
    result = {"period": PERIOD, "market_fixed_from_phase31": fixed, "rows": len(rows),
              "x1": {"n_flag": len(flagged), "n_judged": sum(1 for rw in rows if rw.flags["X1"] is not None),
                     "horses": len(per_horse), "max_per_horse": max(per_horse.values()) if per_horse else 0,
                     "flag_popularity_1_5": sum(1 for rw in flagged if rw.flags["popularity"] <= 5),
                     "mean_expected_top3": float(np.mean([rw.exp3 for rw in flagged])) if flagged else None}}
    rules = load_rules()
    eligible = {r.race_id for r in races if PERIOD[0] <= r.date <= PERIOD[1]}
    cases = [c for c in load_race_cases(conn, HorseRaceAdvisor().score) if c.race_id in eligible]
    result["plan_a_races"] = len(cases)
    result["plan_a"] = plan_eval(cases, flags, rules, rules.beta, with_outcome=run)
    if run:
        deciles = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
        main_res = ha.matched_diff(rows, "X1", deciles, np.random.default_rng(0), N_BOOT)
        capd = ha.matched_diff(rows, "X1", deciles, np.random.default_rng(0), ha.N_BOOT_HORSE, cap=3)
        horse = ha.matched_diff(rows, "X1", deciles, np.random.default_rng(0), ha.N_BOOT_HORSE, cluster="horse")
        bands = {}
        for name, cond in (("1-5番人気", lambda p: p <= 5), ("6番人気以下", lambda p: p > 5)):
            sub = [rw for rw in rows if cond(rw.flags["popularity"])]
            bands[name] = ha.matched_diff(sub, "X1", deciles, np.random.default_rng(0), N_BOOT)
        e = main_res["excess_top3"]
        passed = e["diff"] < 0 and e["p_one_sided_negative"] <= 0.05 and capd["excess_top3"]["diff"] < 0
        result.update({"x1_result": main_res, "sensitivity": {"cap3_diff": capd["excess_top3"]["diff"],
                                                              "horse_block_ci95": horse["excess_top3"]["ci95"]},
                       "by_popularity": bands,
                       "verdict": "再現(人気になりすぎ)→ 危険な人気馬(参考)の印へ" if passed else "再現せず"})
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / ("run.json" if run else "counts.json")).write_text(
        json.dumps(result, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=1, default=float))


if __name__ == "__main__":
    main(sys.argv[1:])
