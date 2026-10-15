"""地方で市場に上積みする情報を探す(reports/phase67_nar_beyond_market_design.md v2、H026・H027)。

使い方: python scripts/nar_beyond_market.py dev     開発(学習 2024-01〜2025-12、検証 2026-01〜06、確定オッズ)
- 基準は M0(市場の項だけ、phase66 と同じ節・当てはめ方)。候補ごとに M0 + 候補 の勝ちの対数損失の差を見る。
  - C1(H026): b_day × c。b_day は同じ日・同じ場・同じ芝ダで、レース番号が今回 − 2 以下の確定したレースだけから作る
    (過去のレースに発走時刻が無いため、「発走 −50 分より前」を R−2 以前で近似する。設計 11章)。普段の差は past_only
    (2023-10-01〜前日。phase52 の leave-one-day-out は使わない)。作れないレースは 0。
  - C2(H027): 馬体重の増減(kg)、その絶対値、不明の印(不明は増減 0)。
  - 参考: M0 + FEATURES + C1 + C2(合否に使わない)。
- 確認の期間(2026-07〜09)は読まない(dev は 2026-06-30 まで)。
- 出力: reports/phase67_logs/dev.json
"""
from __future__ import annotations

import json
import math
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import horse_aptitude as ha  # noqa: E402
import nar_bias_check as nbc  # noqa: E402
import track_bias_check as tb  # noqa: E402
import track_bias_live as tbl  # noqa: E402
import train_nar as tn  # noqa: E402
import train_nar_market as tm  # noqa: E402
from keiba_ai import nar_model as nm  # noqa: E402

JST = timezone(timedelta(hours=9))
TRAIN, VALID = tm.TRAIN, tm.VALID
HIST_FROM = "2023-10-01"
LOG_DIR = ROOT / "reports" / "phase67_logs"
GAP = 2  # 今回 − 2 以前のレースだけ


def rnum(rid: str) -> int:
    return int(rid[10:12])


def c1_bday(end: str, db: Path = nm.NAR_DB) -> dict[str, float | None]:
    """race_id → b_day(作れなければ None)。日付順に past_only の普段の差を足していく(その日の分は、その日の後に足す)。"""
    market = nbc.display_stage()["market"]
    conn = sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True)
    races = [r for r in ha.load_races(conn, end=end) if r.date >= HIST_FROM and r.track != "65"]
    conn.close()
    ha.market(races, fixed=market)
    by_day = defaultdict(list)
    for r in races:
        by_day[r.date].append(r)
    pb, out = tbl.PastBaseline(), {}
    for d in sorted(by_day):
        rs = by_day[d]
        rr = {r.race_id: tbl.race_r(r, False) for r in rs}
        for r in rs:
            prior = [(rr[p.race_id], pb.base(tbl.course_key(p))) for p in rs
                     if p.track == r.track and p.surface == r.surface and rnum(p.race_id) <= rnum(r.race_id) - GAP
                     and rr[p.race_id] is not None]
            out[r.race_id] = tbl.b_day(prior)
        for r in rs:
            if rr[r.race_id] is not None:
                pb.add(tbl.course_key(r), rr[r.race_id])
    return out


def c2_weights(db: Path = nm.NAR_DB) -> dict[tuple[str, str], float | None]:
    conn = sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True)
    out = {(rid, hid): d for rid, hid, d in conn.execute(
        "SELECT e.race_id, e.horse_id, e.body_weight_diff FROM entries e JOIN races r ON r.race_id=e.race_id WHERE r.date>=?",
        (HIST_FROM,))}
    conn.close()
    return out


def cand_cols(r, which: tuple[str, ...], bday: dict, wt: dict) -> np.ndarray:
    cols = []
    if "C1" in which:
        b = bday.get(r.race_id) or 0.0
        c = tb.positions([r.horse_numbers[k] for k in r.keys])
        cols.append(b * c)
    if "C2" in which:
        d = [wt.get((r.race_id, k)) for k in r.keys]
        cols.append(np.array([x if x is not None else 0.0 for x in d], dtype=float))
        cols.append(np.array([abs(x) if x is not None else 0.0 for x in d], dtype=float))
        cols.append(np.array([0.0 if x is not None else 1.0 for x in d], dtype=float))
    return np.column_stack(cols)


VERSIONS = {"M0": ((), False), "M0+C1": (("C1",), False), "M0+C2": (("C2",), False),
            "ref:M0+FEATURES+C1+C2": (("C1", "C2"), True)}


def rows_for(pairs, knots, which, with_model, bday, wt) -> list:
    import dataclasses
    out = []
    for r, lq in pairs:
        parts = [tm.market_cols(lq, knots)]
        if with_model:
            parts.append(r.X)
        if which:
            parts.append(cand_cols(r, which, bday, wt))
        out.append(dataclasses.replace(r, X=np.hstack(parts)))
    return out


def power(diff: np.ndarray, dates: list[str], confirm_days: float, alpha: float = 0.025) -> dict:
    """確認の期間の検出力の見積もり(開催日の平均の差の標準誤差を日数で縮める。正規近似。Holm 2本の最初の閾値 α/2)。"""
    ud = sorted(set(dates))
    day_mean = np.array([diff[[i for i, d in enumerate(dates) if d == u]].mean() for u in ud])
    mu, sd = float(diff.mean()), float(day_mean.std(ddof=1))
    se = sd / math.sqrt(confirm_days)
    z = mu / se if se > 0 else 0.0
    from statistics import NormalDist
    nd = NormalDist()
    return {"effect": mu, "day_sd": sd, "confirm_days_assumed": confirm_days, "power": 1 - nd.cdf(nd.inv_cdf(1 - alpha) - z)}


def run_dev() -> dict:
    tn.check_central_freeze()
    rows = nm.build_dataset(end=VALID[1], rows_from=TRAIN[0])
    tr_pairs, _ = tm.prepare(tn.in_period(rows, TRAIN))
    va_pairs, _ = tm.prepare(tn.in_period(rows, VALID))
    knots = tm.knots_of(tr_pairs)
    bday, wt = c1_bday(VALID[1]), c2_weights()
    va_raw = [r for r, _ in va_pairs]
    dates = [r.date for r in va_raw]
    res, ll = {}, {}
    for v, (which, with_model) in VERSIONS.items():
        tr = rows_for(tr_pairs, knots, which, with_model, bday, wt)
        va = rows_for(va_pairs, knots, which, with_model, bday, wt)
        l2, m, tau, scores = tm.fit_select(tr, va)
        p = tn.probs_of(m, va, tau)
        ll[v] = tn.race_ll(p, va)
        ncand = (1 if "C1" in which else 0) + (3 if "C2" in which else 0)
        res[v] = {"l2": l2, "tau": tau, "logloss": float(ll[v].mean()),
                  "coef_candidates": [float(x) for x in list(m.coef)[len(m.coef) - ncand:]] if ncand else []}
    days_valid = len(set(dates))
    out = {"made_at": datetime.now(JST).isoformat(timespec="seconds"), "periods": {"train": TRAIN, "valid": VALID},
           "rows": {"train": len(tr_pairs), "valid": len(va_pairs), "valid_days": days_valid},
           "c1_coverage_valid": float(np.mean([bday.get(r.race_id) is not None for r in va_raw])),
           "c2_coverage_valid": float(np.mean([wt.get((r.race_id, k)) is not None for r in va_raw for k in r.keys])),
           "versions": res, "vs_M0": {}}
    for v in VERSIONS:
        if v == "M0":
            continue
        d = ll["M0"] - ll[v]  # 正 = 候補を足すと良い
        out["vs_M0"][v] = {"mean": float(d.mean()), "ci95": tn.block_ci(d, dates),
                           "power_confirm": power(d, dates, confirm_days=days_valid / 2)}
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    (LOG_DIR / "dev.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    tn.check_central_freeze()
    return out


def main(argv: list[str]) -> int:
    if not argv or argv[0] != "dev":
        print(__doc__)
        return 1
    out = run_dev()
    print(json.dumps({"rows": out["rows"], "c1_coverage": out["c1_coverage_valid"], "c2_coverage": out["c2_coverage_valid"],
                      "logloss": {v: round(x["logloss"], 5) for v, x in out["versions"].items()},
                      "vs_M0": {v: {"mean": round(x["mean"], 5), "ci95": [round(c, 5) for c in x["ci95"]],
                                    "power": round(x["power_confirm"]["power"], 3)} for v, x in out["vs_M0"].items()}},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
