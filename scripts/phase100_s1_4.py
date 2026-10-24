"""phase100 P100-S1 の S1-4(序盤の推定 E1・E2 の比べ、前後の b の版の固定)(reports/phase100_nar_bias_forward_design.md 3.3)。
読み取りのみ・ネットワークなし。前向きの記録は開かない。位置予測・勝ち・オッズの対数損失は使わない。

- r・e は phase87 の build_fb と同じ(地方、ダート、帯広・直線を除く、実際の最後のコーナー)。普段の差は past_only(前日までの同じ場×芝ダ×距離の平均、30 件未満は 0)。
- 当てる物: その日の後のレースの残り y = r − 普段の差。予測は E1 = Σy_前/(n + 2)、E2 = (Σy_前 + K·w·b_prev)/(n + K)。前が無ければ E1 は 0、E2 は w·b_prev。
- b_prev = 同じ場の前の開催日(14 日以内)の全レースの Σy/(n + 2)。無ければ 0。主の情報は R−2 以前、副は R より前。
- 採用: 二乗誤差の最小。E1 との差が 1 SE(開催日ブロック 10,000 回・seed 0)の内なら E1。全期間と、S1-6 の 6 折の初日より前で選ぶ。
- 使い方: python scripts/phase100_s1_4.py --counts(件数だけ) / --run(1 回だけ、reports/phase100_logs/s1_4.json)
"""
from __future__ import annotations

import json
import sys
import time
from collections import defaultdict
from datetime import date as _date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import horse_aptitude as ha  # noqa: E402
import market_lore_check as ml  # noqa: E402
import nar_bias_check as nbc  # noqa: E402
import phase83_lore_explore as le  # noqa: E402
import phase87_front_bias as p87  # noqa: E402
import track_bias_check as tb  # noqa: E402
import track_bias_live as tbl  # noqa: E402

OUT = ROOT / "reports" / "phase100_logs" / "s1_4.json"
PERIOD = p87.NAR_PERIOD
PREV_DAYS = 14
# E1 が先頭(K = 2・w = 0 と同じ)。同点は並びの先
CANDS = (("E1", 2.0, 0.0), ("E2_K2_w0.5", 2.0, 0.5), ("E2_K2_w1", 2.0, 1.0),
         ("E2_K4_w0", 4.0, 0.0), ("E2_K4_w0.5", 4.0, 0.5), ("E2_K4_w1", 4.0, 1.0))
FOLD_STARTS = ("2025-01-01", "2025-04-01", "2025-07-01", "2025-10-01", "2026-01-01", "2026-04-01")
INFO = {"R-2(主)": 2, "R-1(副)": 1}  # 今回の R から何レース前までを使えるか
N_BOOT, SEED = 10_000, 0


# ---- 計算(テストあり) -----------------------------------------------------------------------
def predict(prior: list[float], b_prev: float, k: float, w: float) -> float:
    return (sum(prior) + k * w * b_prev) / (len(prior) + k)


def day_b(ys: list[float]) -> float | None:
    return sum(ys) / (len(ys) + tb.K) if ys else None


def prev_b(day_bs: dict[str, dict[str, float]], track: str, d: str) -> float:
    """同じ場の前の開催日(d より前、14 日以内)の b。無ければ 0。"""
    best = None
    for pd in day_bs.get(track, {}):
        if pd < d and (_date.fromisoformat(d) - _date.fromisoformat(pd)).days <= PREV_DAYS and (best is None or pd > best):
            best = pd
    return day_bs[track][best] if best else 0.0


def past_base(rows: list[dict]) -> None:
    """rows(日付順でなくてよい)に base(past_only)と y を書く。r の無い行は y = None。"""
    pb = tbl.PastBaseline()
    cur, buf = None, []
    for x in sorted(rows, key=lambda x: (x["date"], x["race_id"])):
        if x["date"] != cur:
            for k, v in buf:
                pb.add(k, v)
            buf, cur = [], x["date"]
        x["base"] = pb.base(x["key"])
        x["y"] = x["r"] - x["base"] if x["r"] is not None else None
        if x["r"] is not None:
            buf.append((x["key"], x["r"]))


def build_preds(rows: list[dict], lag: int) -> list[dict]:
    """期間の中で y のある行ごとに、各候補の予測と n_prior。"""
    by_day = defaultdict(list)
    for x in rows:
        by_day[(x["date"], x["track"])].append(x)
    day_bs = defaultdict(dict)
    for (d, t), v in by_day.items():
        b = day_b([x["y"] for x in v if x["y"] is not None])
        if b is not None:
            day_bs[t][d] = b
    out = []
    for (d, t), v in by_day.items():
        if not (PERIOD[0] <= d <= PERIOD[1]):
            continue
        bp = prev_b(day_bs, t, d)
        for x in v:
            if x["y"] is None:
                continue
            prior = [y["y"] for y in v if y["R"] <= x["R"] - lag and y["y"] is not None]
            out.append({"date": d, "y": x["y"], "n_prior": len(prior), "has_prev": bp != 0.0,
                        "pred": [predict(prior, bp, k, w) for _n, k, w in CANDS]})
    return out


def day_sse(preds: list[dict]) -> tuple[list[str], np.ndarray, np.ndarray]:
    """開催日ごとの各候補の二乗誤差の合計と件数。"""
    days = sorted({p["date"] for p in preds})
    pos = {d: i for i, d in enumerate(days)}
    sse, cnt = np.zeros((len(days), len(CANDS))), np.zeros(len(days))
    for p in preds:
        i = pos[p["date"]]
        sse[i] += (np.array(p["pred"]) - p["y"]) ** 2
        cnt[i] += 1
    return days, sse, cnt


def select(preds: list[dict], n_boot: int = N_BOOT, seed: int = SEED) -> dict:
    """二乗誤差の最小。E1 との差が 1 SE の内なら E1。"""
    days, sse, cnt = day_sse(preds)
    mse = sse.sum(axis=0) / cnt.sum()
    pick = np.random.default_rng(seed).integers(0, len(days), size=(n_boot, len(days)))
    bm = sse[pick].sum(axis=1) / cnt[pick].sum(axis=1)[:, None]  # (n_boot, 候補)
    se_diff = (bm - bm[:, :1]).std(axis=0, ddof=1)
    best = int(np.argmin(mse))  # 同点は並びの先
    chosen = 0 if best == 0 or mse[0] - mse[best] <= se_diff[best] else best
    return {"chosen": CANDS[chosen][0], "best_raw": CANDS[best][0], "races": int(cnt.sum()), "days": len(days),
            "mse": {c[0]: float(m) for c, m in zip(CANDS, mse)},
            "diff_vs_E1": {c[0]: {"value": float(mse[i] - mse[0]), "se": float(se_diff[i])} for i, c in enumerate(CANDS)}}


def mse_of(preds: list[dict]) -> dict:
    if not preds:
        return {"races": 0}
    a = np.array([p["pred"] for p in preds])
    y = np.array([p["y"] for p in preds])
    return {"races": len(preds), **{c[0]: float(((a[:, i] - y) ** 2).mean()) for i, c in enumerate(CANDS)}}


# ---- 作る ---------------------------------------------------------------------------------
def load() -> tuple[list[dict], dict]:
    _conn, races, dirs, _conds = nbc.load(PERIOD[1])
    ha.market(races, fit_period=le.NAR_FIT)
    rows = []
    for r in races:
        if r.date > PERIOD[1] or dirs.get(r.race_id) == "直":
            continue
        ca = p87.centered_rank([x.corner for x in r.runners])
        e = np.array([float(x.top3) - x.exp3 for x in r.runners])
        top3_ok = sum(1 for x in r.runners if x.finish is not None and x.finish <= 3) == 3
        rows.append({"race_id": r.race_id, "date": r.date, "track": r.track, "R": tb.rnum(r.race_id),
                     "key": tbl.course_key(r), "r": tb.race_slope(e, ca) if (top3_ok and ca is not None) else None})
    loaded = {"min_date": min(x["date"] for x in rows), "max_date": max(x["date"] for x in rows)}
    if loaded["max_date"] > PERIOD[1]:
        raise SystemExit(f"期間の外を読んだ: {loaded}")
    past_base(rows)
    return rows, loaded


def analyse(rows: list[dict]) -> dict:
    out = {}
    for name, lag in INFO.items():
        preds = build_preds(rows, lag)
        folds = []
        for k, t in enumerate(FOLD_STARTS):
            end = FOLD_STARTS[k + 1] if k + 1 < len(FOLD_STARTS) else "2026-07-01"
            sel = select([p for p in preds if p["date"] < t])
            folds.append({"fold": k + 1, "select_until": t, "chosen": sel["chosen"], "best_raw": sel["best_raw"],
                          "select_races": sel["races"], "eval_mse(記述)": mse_of([p for p in preds if t <= p["date"] < end])})
        out[name] = {"full(記録の版)": select(preds), "folds(S1-6 の副)": folds,
                     "by_n_prior": {g: mse_of([p for p in preds if f(p["n_prior"])])
                                    for g, f in (("0", lambda n: n == 0), ("1-2", lambda n: 1 <= n <= 2), ("3+", lambda n: n >= 3))},
                     "has_prev_share": sum(p["has_prev"] for p in preds) / len(preds)}
    return out


def counts(rows: list[dict]) -> dict:
    inp = [x for x in rows if PERIOD[0] <= x["date"] <= PERIOD[1]]
    return {"rows_all": len(rows), "rows_period": len(inp), "with_y": sum(1 for x in inp if x["y"] is not None),
            "days": len({x["date"] for x in inp})}


def run(counts_only: bool = False) -> dict:
    if not counts_only and OUT.exists():
        raise SystemExit("s1_4.json がある(1 回だけ)")
    t0 = time.time()
    rows, loaded = load()
    if counts_only:
        return {"loaded": loaded, "counts": counts(rows)}
    out = {"commit": ml.git_head(), "period": PERIOD, "loaded": loaded, "counts": counts(rows),
           "candidates": [list(c) for c in CANDS], "fold_starts": FOLD_STARTS, "s1_4": analyse(rows),
           "note": "探索(開発の再使用、α なし)。r の二乗誤差だけで選ぶ(勝ち・オッズの対数損失は見ない)。full は記録の版、folds は S1-6 の副(2 項の版)用"}
    out["elapsed_sec"] = round(time.time() - t0, 1)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    if "--counts" in sys.argv:
        print(json.dumps(run(counts_only=True), ensure_ascii=False))
    elif "--run" in sys.argv:
        run()
        print("ok", OUT)
    else:
        print(__doc__)
