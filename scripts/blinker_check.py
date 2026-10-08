"""初ブリンカーの検証(reports/phase35_blinker_design.md v2、5章を優先)。読み取りのみ・ネットワークなし。

- 初ブリンカー: 今回着用し、今回より前の中央の走(障害も含む、単勝オッズのある走)が1走以上あり、そのすべてで着用していない。
  前走のどれか1走でも着用の情報が無い(blinker_races が ok でない・馬番がつながらない)なら「確認できない」(判定しない)。
- 対照: 今回着用していない、前走があり前走の情報がすべてそろう馬(主)。感度分析: 一度も着用していない馬だけ。
- 物差しは phase31 と同じ(λ・補正は reports/phase31_logs/run.json の値で固定)。対象レースは phase31 の条件。
  主指標: 超過3着内率の差(期待3着内率の十分位で重みづけ)、開催日ブロック 10,000 回・seed 0・両側 5%。
- 期間 2021-01-01〜2025-12-31(2020 年は着用の履歴の取り込み。2026 年は使わない)。
- 除外: 地方の走がある馬(keiba_nar.db に同じ horse_id)は主集計から外して別に集計。horse_id が4桁の年で始まらない馬
  (外国産・外国馬の id の形)も外す。感度分析: horse_id の先頭4桁(生年)が 2018 以降の馬だけ。

使い方:
  python scripts/blinker_check.py --counts   件数・見分けられる最小の差(結果は見ない)
  python scripts/blinker_check.py --run      検定(1回だけ。reports/phase35_logs/run.json があれば止まる)
"""
from __future__ import annotations

import json
import math
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import horse_aptitude as ha  # noqa: E402
from fade_check import materialize  # noqa: E402

PERIOD = ("2021-01-01", "2025-12-31")
OUT_DIR = ROOT / "reports" / "phase35_logs"
N_BOOT = 10_000


def load_blinker(path: Path = ROOT / "keiba_extra.db") -> tuple[set, dict]:
    c = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    ok = {r[0] for r in c.execute("SELECT race_id FROM blinker_races WHERE status='ok'")}
    b = {(rid, num): (bl, place) for rid, num, bl, place in c.execute("SELECT race_id, horse_number, blinker, place FROM blinker")}
    return ok, b


def all_runs(conn) -> dict[str, list[tuple[str, str, int]]]:
    """馬 → [(日付, race_id, 馬番)](単勝オッズのある走、障害も含む、日付順)。"""
    runs: dict[str, list] = defaultdict(list)
    for hid, rid, num, d in conn.execute(
            "SELECT e.horse_id, e.race_id, e.horse_number, r.date FROM entries e JOIN races r ON r.race_id = e.race_id "
            "WHERE e.horse_id IS NOT NULL AND e.win_odds > 0 AND r.date IS NOT NULL"):
        runs[hid].append((d, rid, num))
    for v in runs.values():
        v.sort()
    return runs


def nar_horses(path: Path = ROOT / "keiba_nar.db") -> set:
    if not path.exists():
        return set()
    c = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    return {r[0] for r in c.execute("SELECT DISTINCT horse_id FROM entries WHERE horse_id IS NOT NULL")}


def status_of(rid: str, num: int, ok: set, b: dict) -> int | None:
    """着用 1 / なし 0 / 分からない None。"""
    if rid not in ok or (rid, num) not in b:
        return None
    return int(b[(rid, num)][0])


def classify(cur: int | None, prior: list[int | None]) -> dict:
    """今回と前走の着用から、各区分の当てはまり(True/False/None)。"""
    if cur is None or not prior or any(p is None for p in prior):
        return {"first": None, "never_ctrl": None, "repeat": None, "removed": None}
    ever = any(prior)
    return {
        "first": True if (cur == 1 and not ever) else (False if cur == 0 else None),  # 主: 対照 = 今回着用なし
        "never_ctrl": True if (cur == 1 and not ever) else (False if (cur == 0 and not ever) else None),
        "repeat": True if (cur == 1 and ever) else (False if cur == 0 else None),  # 参考: 着用の継続
        "removed": True if (cur == 0 and prior[-1] == 1) else (False if (cur == 0 and not ever) else None),  # 参考: 外し
    }


def build_rows(races, runs, ok, b, nar: set) -> list[ha.Row]:
    rows = []
    for r in races:
        if not (PERIOD[0] <= r.date <= PERIOD[1]):
            continue
        ranks = {x.horse_id: 1 + sum(1 for y in r.runners if y.odds < x.odds) for x in r.runners}
        for x in r.runners:
            prior = [status_of(rid, num, ok, b) for d, rid, num in runs.get(x.horse_id, []) if d < r.date]
            f = classify(status_of(r.race_id, x.number, ok, b), prior)
            byear = int(x.horse_id[:4]) if x.horse_id[:4].isdigit() else None
            excluded = x.horse_id in nar or byear is None
            row = ha.Row(r.race_id, r.date, x.horse_id, x.exp3, x.expw, x.top3, x.win,
                         (r.win_pay.get(x.number, 0) / 100.0) if r.has_win_pay else float("nan"),
                         (r.place_pay.get(x.number, 0) / 100.0) if r.has_place_pay else float("nan"))
            row.flags = {**{k: (None if excluded else v) for k, v in f.items()},
                         "first_nar": f["first"] if x.horse_id in nar else None,
                         "first_born2018": f["first"] if (not excluded and byear >= 2018) else None,
                         "popularity": ranks[x.horse_id], "surface": r.surface}
            rows.append(row)
    return rows


def main(argv: list[str]) -> None:
    run = "--run" in argv
    if not run and "--counts" not in argv:
        print(__doc__)
        return
    out_path = OUT_DIR / "run.json"
    if run and out_path.exists():
        print(f"{out_path} が既にあります。検定は1回だけのため実行しません。")
        return
    fixed = json.loads((ROOT / "reports" / "phase31_logs" / "run.json").read_text(encoding="utf-8"))["market"]
    conn = materialize(end=PERIOD[1])
    races = ha.load_races(conn, end=PERIOD[1])
    ha.market(races, fixed=fixed)
    ok, b = load_blinker()
    rows = build_rows(races, all_runs(conn), ok, b, nar_horses())
    first = [rw for rw in rows if rw.flags["first"]]
    judged = [rw for rw in rows if rw.flags["first"] is not None]
    unknown = sum(1 for rw in rows if rw.flags["first"] is None)
    sd = float(np.std([rw.top3 - rw.exp3 for rw in judged])) if judged else 0.0
    result = {"period": PERIOD, "races_with_blinker_ok": len(ok), "rows": len(rows), "first_n": len(first),
              "judged": len(judged), "not_judged": unknown,
              "first_nar_n": sum(1 for rw in rows if rw.flags["first_nar"]),
              "first_born2018_n": sum(1 for rw in rows if rw.flags["first_born2018"]),
              "first_popularity_1_5": sum(1 for rw in first if rw.flags["popularity"] <= 5),
              "blinker_rate_by_year": {}, "mde_top3": (1.96 + 0.842) * sd / math.sqrt(max(len(first), 1)) * 1.15}
    by_year = defaultdict(lambda: [0, 0])
    for (rid, num), (bl, _) in b.items():
        if rid in ok:
            by_year[rid[:4]][0] += 1
            by_year[rid[:4]][1] += int(bl)
    result["blinker_rate_by_year"] = {y: v[1] / v[0] for y, v in sorted(by_year.items())}
    if run:
        deciles = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
        res = {k: ha.matched_diff(rows, k, deciles, np.random.default_rng(0), N_BOOT)
               for k in ("first", "never_ctrl", "first_born2018", "first_nar", "repeat", "removed")}
        bands = {}
        for name, cond in (("1-5番人気", lambda rw: rw.flags["popularity"] <= 5), ("6番人気以下", lambda rw: rw.flags["popularity"] > 5),
                           ("芝", lambda rw: rw.flags["surface"] == "芝"), ("ダート", lambda rw: rw.flags["surface"] == "ダート")):
            bands[name] = ha.matched_diff([rw for rw in rows if cond(rw)], "first", deciles, np.random.default_rng(0), N_BOOT)
        horse = ha.matched_diff(rows, "first", deciles, np.random.default_rng(0), ha.N_BOOT_HORSE, cluster="horse")
        raw = {"first_top3": float(np.mean([rw.top3 for rw in first])) if first else None,
               "all_judged_top3": float(np.mean([rw.top3 for rw in judged])) if judged else None,
               "first_expected_top3": float(np.mean([rw.exp3 for rw in first])) if first else None}
        main_r = res["first"]
        e = main_r.get("excess_top3", {})
        same = all((res[k].get("excess_top3", {}).get("diff", 0) * e.get("diff", 0)) > 0 for k in ("never_ctrl", "first_born2018"))
        hb = horse.get("excess_top3", {}).get("ci95", [0, 0])
        if not e:
            verdict = "件数なし"
        elif e["p_two_sided"] <= 0.05 and same and (hb[0] > 0 or hb[1] < 0):
            verdict = "過小評価(人気より来る)" if e["diff"] > 0 else "過大評価(人気ほど来ない)"
        elif e["p_two_sided"] <= 0.05:
            verdict = "有意だが感度分析で向きが揃わない(確認できない)"
        else:
            verdict = "人気を考えると差は確認できない"
        result.update({"raw": raw, "results": res, "by_band": bands, "horse_block_ci95": hb, "verdict": verdict})
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / ("run.json" if run else "counts.json")).write_text(
        json.dumps(result, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k not in ("results", "by_band")}, ensure_ascii=False, indent=1, default=float))


if __name__ == "__main__":
    main(sys.argv[1:])
