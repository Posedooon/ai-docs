"""過小評価されがちな馬の条件探し(reports/phase23_undervalued_design.md v2)。

- 条件(F1〜F10)の判定はレースより前の事実データだけで行う(オッズは使わない)。
- 確定単勝オッズ・払戻は採点(期待3着内率との差、複勝の回収率)にだけ使う。
- DB は読み取り専用。ネットワークなし。結果は reports/phase23_logs/ に JSON で保存する。

使い方: python scripts/undervalued_factors.py [--validate]
  既定は訓練期間の集計(Holm 法で検証に進む条件を決める)。--validate で検証期間を1回だけ集計する。
"""

from __future__ import annotations

import json
import math
import sqlite3
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date as _date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai.features import _RECENT_FORM_WINDOW, _normalized_position_score  # noqa: E402
from keiba_ai.probabilities import compute_finish_probabilities, fit_place_lambdas  # noqa: E402

WARMUP_END = "2023-12-30"  # ここまでは過去走の取り込みだけ
TRAIN = ("2023-12-31", "2025-11-01")
VALID = ("2025-11-02", "2026-09-27")
FACTORS = ("F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9", "F10")
FACTOR_LABELS = {
    "F1": "前走 上がり3F 3位以内で6着以下", "F2": "前走 位置取りがいつもより後ろで6着以下",
    "F3": "前走10着以下・その前3走に3着内", "F4": "前走 重・不良で6着以下→今回良",
    "F5": "休み明け2走目", "F6": "200m以上の距離短縮", "F7": "斤量2kg以上減",
    "F8": "騎手の強化(スコア差 上位25%)", "F9": "芝⇔ダート替わり", "F10": "外枠不利コースで前走8枠→今回1〜4枠",
}
MIN_TRAIN_COUNT = 300
N_BOOT = 10_000
OUT_DIR = ROOT / "reports" / "phase23_logs"


@dataclass
class Run:
    """1頭の1走(過去走として使う事実データ)。finish は中止なら None。"""
    date: str
    surface: str
    distance: int | None
    condition: str | None
    finish: int | None
    head_count: int
    f3_rank: int | None
    pos_ratio: float | None
    weight: float | None
    jockey: str | None
    waku: int | None
    course: tuple


@dataclass
class Row:
    race_id: str
    date: str
    horse_id: str
    exp_raw: float  # 市場の勝率から Harville で出した3着内率(補正前、採点用)
    top3: int
    place_payout: float  # 複勝の払戻(100円あたり、外れは0。そのレースの払戻が無ければ nan)
    factors: dict = field(default_factory=dict)


def is_bad(run: Run) -> bool:
    """6着以下(中止を含む)。"""
    return run.finish is None or run.finish >= 6


def finish_or_last(run: Run) -> int:
    return run.finish if run.finish is not None else run.head_count


def parse_first_ratio(passing: str | None, head_count: int) -> float | None:
    if not passing or not head_count:
        return None
    try:
        vals = [int(x) for x in str(passing).split("-") if x.strip()]
    except ValueError:
        return None
    return vals[0] / head_count if len(vals) >= 2 else None


def judge(cur: dict, hist: list[Run], jockey_now: float | None, jockey_prev: float | None, ctx: dict) -> dict:
    """今回の条件(cur: surface, distance, condition, weight, jockey, waku)と過去走(古い順)から F1〜F10 を判定。
    判定できない条件は None(集計から外す)。"""
    prev = hist[-1]
    out: dict[str, bool | None] = {}
    out["F1"] = None if prev.f3_rank is None else (prev.f3_rank <= 3 and is_bad(prev))
    earlier = [r.pos_ratio for r in hist[:-1] if r.pos_ratio is not None][-5:]
    if prev.pos_ratio is None or len(earlier) < 3:
        out["F2"] = None
    else:
        out["F2"] = prev.pos_ratio - sum(earlier) / len(earlier) >= 0.30 and is_bad(prev)
    before = hist[-4:-1]
    out["F3"] = None if not before else (finish_or_last(prev) >= 10 and any(r.finish is not None and r.finish <= 3 for r in before))
    out["F4"] = None if not prev.condition or not cur["condition"] else (
        prev.condition in ("重", "不良") and is_bad(prev) and cur["condition"] == "良")
    out["F5"] = None if len(hist) < 2 else (_date.fromisoformat(prev.date) - _date.fromisoformat(hist[-2].date)).days >= 90
    out["F6"] = None if not prev.distance or not cur["distance"] else cur["distance"] <= prev.distance - 200
    out["F7"] = None if prev.weight is None or cur["weight"] is None else cur["weight"] <= prev.weight - 2
    th = ctx.get("jockey_threshold")
    if th is None or jockey_now is None or jockey_prev is None or not cur["jockey"] or not prev.jockey:
        out["F8"] = None
    else:
        out["F8"] = cur["jockey"] != prev.jockey and jockey_now - jockey_prev >= th
    out["F9"] = prev.surface != cur["surface"]
    bad_courses = ctx.get("outer_bad_courses")
    if bad_courses is None or prev.waku is None or cur["waku"] is None:
        out["F10"] = None
    else:
        out["F10"] = prev.course in bad_courses and prev.waku == 8 and cur["waku"] <= 4
    return out


def load(conn: sqlite3.Connection, ctx: dict, end: str) -> tuple[list[Row], list, dict]:
    """walk-forward で各馬の行を作る。戻り値: 行、λ 推定用のレース、訓練期間の補助集計(騎手の差・枠の成績)。"""
    races = conn.execute(
        "SELECT race_id, date, track_code, surface, distance_m, track_condition, race_name, conditions FROM races "
        "WHERE date <= ? ORDER BY date, race_id", (end,)).fetchall()
    pays = defaultdict(dict)
    for rid, comb, yen in conn.execute("SELECT race_id, combination, payout_yen FROM payouts WHERE bet_type='複勝'"):
        pays[rid][comb] = yen
    history: dict[str, list[Run]] = defaultdict(list)
    jockey_hist: dict[str, list[float]] = defaultdict(list)
    rows: list[Row] = []
    lam_races = []
    aux = {"jockey_diffs": [], "waku": defaultdict(lambda: [0, 0]), "course_all": defaultdict(lambda: [0, 0])}

    def jscore(name):
        h = jockey_hist.get(name) if name else None
        return sum(h[-_RECENT_FORM_WINDOW:]) / len(h[-_RECENT_FORM_WINDOW:]) if h else None

    for rid, d, tc, surface, dist, cond, rname, conds in races:
        ents = conn.execute(
            "SELECT horse_id, horse_number, post_position, jockey_name, weight_carried, finish_position, passing_order, "
            "final_3f, win_odds FROM entries WHERE race_id=?", (rid,)).fetchall()
        runners = [e for e in ents if e[8] and e[0]]
        if surface is None or len(runners) < 2:
            continue
        hc = len(runners)
        course = (tc, surface, dist)
        f3s = sorted(e[7] for e in runners if e[7] is not None)
        debut = "新馬" in (rname or "") or "新馬" in (conds or "")
        scoring = d > WARMUP_END and not debut
        inv = {e[0]: 1.0 / e[8] for e in runners}
        s = sum(inv.values())
        q = {k: v / s for k, v in inv.items()}
        exp_top = None
        if scoring:
            fp = compute_finish_probabilities(q, *ctx.get("lam", (1.0, 1.0)))
            exp_top = fp.top3 if fp.top3 is not None else fp.top2
        order = [e[0] for e in sorted(runners, key=lambda e: e[5] or 99) if e[5]]
        if scoring and TRAIN[0] <= d <= TRAIN[1] and len(order) >= 3:
            lam_races.append((q, order[:3]))
        for e in runners:
            hid, num, waku, jockey, weight, fin, passing, f3, odds = e
            in_train = TRAIN[0] <= d <= TRAIN[1]
            if in_train:
                top3 = int(bool(fin) and fin <= 3)
                aux["course_all"][course][0] += top3
                aux["course_all"][course][1] += 1
                if waku == 8:
                    aux["waku"][course][0] += top3
                    aux["waku"][course][1] += 1
            hist = history.get(hid)
            if scoring and hist:
                cur = {"surface": surface, "distance": dist, "condition": cond, "weight": weight, "jockey": jockey, "waku": waku}
                jn, jp = jscore(jockey), jscore(hist[-1].jockey)
                if in_train and jockey and hist[-1].jockey and jockey != hist[-1].jockey and jn is not None and jp is not None:
                    aux["jockey_diffs"].append(jn - jp)
                row = Row(rid, d, hid, exp_top[hid], int(bool(fin) and fin <= 3),
                          (pays[rid].get(str(num), 0) or 0) / 100.0 if rid in pays else math.nan)
                row.factors = judge(cur, hist, jn, jp, ctx)
                rows.append(row)
        # 結果を蓄積に反映(以降のレースだけが使う)
        for e in runners:
            hid, num, waku, jockey, weight, fin, passing, f3, odds = e
            rank = (1 + sum(1 for x in f3s if x < f3)) if f3 is not None else None
            history[hid].append(Run(d, surface, dist, cond, fin, hc, rank, parse_first_ratio(passing, hc), weight, jockey, waku, course))
            if jockey:
                jockey_hist[jockey].append(_normalized_position_score(fin or hc, hc))
    return rows, lam_races, aux


def fit_logistic(x: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    """logit(p) = a + b·logit(x) の最尤推定(ニュートン法)。"""
    z = np.log(np.clip(x, 1e-6, 1 - 1e-6) / (1 - np.clip(x, 1e-6, 1 - 1e-6)))
    X = np.column_stack([np.ones_like(z), z])
    w = np.array([0.0, 1.0])
    for _ in range(50):
        p = 1 / (1 + np.exp(-X @ w))
        g = X.T @ (y - p)
        h = X.T @ (X * (p * (1 - p))[:, None])
        step = np.linalg.solve(h, g)
        w += step
        if np.abs(step).max() < 1e-10:
            break
    return float(w[0]), float(w[1])


def apply_logistic(x: np.ndarray, ab: tuple[float, float]) -> np.ndarray:
    z = np.log(np.clip(x, 1e-6, 1 - 1e-6) / (1 - np.clip(x, 1e-6, 1 - 1e-6)))
    return 1 / (1 + np.exp(-(ab[0] + ab[1] * z)))


def expected_top3(rows: list[Row]) -> np.ndarray:
    return np.array([r.exp_raw for r in rows])


def date_blocks(rows: list[Row]) -> tuple[np.ndarray, int]:
    dates = sorted({r.date for r in rows})
    pos = {d: i for i, d in enumerate(dates)}
    return np.array([pos[r.date] for r in rows]), len(dates)


def bootstrap(per_block: np.ndarray, rng, n_boot: int = N_BOOT) -> np.ndarray:
    """per_block: (ブロック数, k) の合計。ブロックを復元抽出した合計 (n_boot, k)。"""
    nb = per_block.shape[0]
    counts = rng.multinomial(nb, np.full(nb, 1.0 / nb), size=n_boot).astype(float)  # 各ブロックが選ばれた回数
    return counts @ per_block


def analyze(rows: list[Row], exp: np.ndarray, deciles: np.ndarray, seed: int = 0, cluster: str = "date") -> dict:
    rng = np.random.default_rng(seed)
    n_boot = N_BOOT if cluster == "date" else 1_000  # 馬ごとのブロックは数が多いので回数を減らす(感度分析)
    top3 = np.array([r.top3 for r in rows], dtype=float)
    pay = np.array([r.place_payout for r in rows], dtype=float)
    has_pay = ~np.isnan(pay)
    if cluster == "date":
        blk, nb = date_blocks(rows)
    else:
        ids = sorted({r.horse_id for r in rows})
        pos = {h: i for i, h in enumerate(ids)}
        blk, nb = np.array([pos[r.horse_id] for r in rows]), len(ids)
    dec = np.searchsorted(deciles, exp)
    nd = len(deciles) + 1
    result = {}
    for f in FACTORS:
        val = np.array([r.factors.get(f) for r in rows], dtype=object)
        known = np.array([v is not None for v in val])
        m = known & np.array([bool(v) for v in val])
        c = known & ~m
        n = int(m.sum())
        if n == 0:
            result[f] = {"n": 0}
            continue
        # 主指標: 超過3着内率
        pb = np.zeros((nb, 2))
        np.add.at(pb, blk[m], np.column_stack([top3[m] - exp[m], np.ones(n)]))
        boot = bootstrap(pb, rng, n_boot)
        ex_boot = boot[:, 0] / boot[:, 1]
        ex = float(pb[:, 0].sum() / n)
        p_two = float(min(1.0, 2 * min((ex_boot <= 0).mean(), (ex_boot >= 0).mean())))
        # 副指標: 複勝回収率 − 対照(期待3着内率の十分位をそろえる)
        mp, cp = m & has_pay, c & has_pay
        arr = np.zeros((nb, nd * 4))
        for k, (mask, col) in enumerate(((mp, 0), (mp, 1), (cp, 2), (cp, 3))):
            vals = np.ones(mask.sum()) if col in (0, 2) else pay[mask]
            np.add.at(arr, (blk[mask], dec[mask] + nd * col), vals)

        def roi_diff(tot):
            tot = np.atleast_2d(tot)
            mc, mpay, cc, cpay = (tot[:, nd * j:nd * (j + 1)] for j in range(4))
            roi_m = mpay.sum(1) / np.maximum(mc.sum(1), 1)
            w = mc / np.maximum(mc.sum(1, keepdims=True), 1)
            roi_c = (w * (cpay / np.maximum(cc, 1))).sum(1)
            return roi_m, roi_c

        rm, rc = roi_diff(arr.sum(0))
        bm, bc = roi_diff(bootstrap(arr, rng, n_boot))
        d_boot = bm - bc
        result[f] = {
            "label": FACTOR_LABELS[f], "n": n, "horses": len({rows[i].horse_id for i in np.where(m)[0]}),
            "actual_top3": float(top3[m].mean()), "expected_top3": float(exp[m].mean()),
            "excess": ex, "excess_ci95": [float(np.quantile(ex_boot, 0.025)), float(np.quantile(ex_boot, 0.975))],
            "p_two_sided": p_two,
            "place_roi": float(rm[0]), "place_roi_control": float(rc[0]), "roi_diff": float(rm[0] - rc[0]),
            "roi_diff_ci90": [float(np.quantile(d_boot, 0.05)), float(np.quantile(d_boot, 0.95))],
        }
    return result


def holm(pvals: dict[str, float], alpha: float = 0.05) -> dict[str, bool]:
    order = sorted(pvals, key=pvals.get)
    out, stop = {}, False
    for i, k in enumerate(order):
        ok = not stop and pvals[k] <= alpha / (len(order) - i)
        stop = stop or not ok
        out[k] = ok
    return out


def cap_per_horse(rows: list[Row], cap: int = 3) -> list[int]:
    seen = defaultdict(int)
    keep = []
    for i, r in enumerate(rows):
        seen[r.horse_id] += 1
        if seen[r.horse_id] <= cap:
            keep.append(i)
    return keep


def main(argv: list[str]) -> None:
    validate = "--validate" in argv
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(f"file:{ROOT / 'keiba.db'}?mode=ro", uri=True)
    # 1回目: 訓練期間の補助(騎手の差のしきい値、外枠不利コース、λ)を作る
    rows, lam_races, aux = load(conn, {}, TRAIN[1])
    diffs = sorted(aux["jockey_diffs"])
    jth = float(np.quantile(diffs, 0.75))
    bad = []
    for course, (w3, wn) in aux["waku"].items():
        a3, an = aux["course_all"][course]
        if wn >= 100 and an and (w3 / wn) < 0.8 * (a3 / an):
            bad.append(course)
    lam = fit_place_lambdas(lam_races)
    ctx = {"jockey_threshold": jth, "outer_bad_courses": set(bad), "lam": lam}
    end = VALID[1] if validate else TRAIN[1]
    rows, _, _ = load(conn, ctx, end)
    train = [r for r in rows if TRAIN[0] <= r.date <= TRAIN[1]]
    exp_train_raw = expected_top3(train)
    ab = fit_logistic(exp_train_raw, np.array([r.top3 for r in train], dtype=float))
    exp_train = apply_logistic(exp_train_raw, ab)
    deciles = np.quantile(exp_train, np.linspace(0.1, 0.9, 9))
    meta = {"lam": list(lam), "calibration_ab": list(ab), "jockey_threshold": jth, "outer_bad_courses": [list(c) for c in bad],
            "deciles": deciles.tolist()}
    if not validate:
        res = analyze(train, exp_train, deciles)
        eligible = {f: v["p_two_sided"] for f, v in res.items() if v.get("n", 0) >= MIN_TRAIN_COUNT}
        passed = holm(eligible)
        horse = analyze(train, exp_train, deciles, cluster="horse")
        keep = cap_per_horse(train)
        capped = analyze([train[i] for i in keep], exp_train[keep], deciles)
        out = {"period": TRAIN, "meta": meta, "rows": len(train), "result": res, "holm_pass": passed,
               "sensitivity_horse_cluster": {f: v.get("excess_ci95") for f, v in horse.items()},
               "sensitivity_cap3": {f: {"n": v.get("n"), "excess": v.get("excess"), "ci95": v.get("excess_ci95")} for f, v in capped.items()}}
        (OUT_DIR / "train.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        print_table(res, passed, "訓練期間 " + "〜".join(TRAIN))
    else:
        tr = json.loads((OUT_DIR / "train.json").read_text(encoding="utf-8"))
        targets = [f for f, ok in tr["holm_pass"].items() if ok]
        valid = [r for r in rows if VALID[0] <= r.date <= VALID[1]]
        exp_valid = apply_logistic(expected_top3(valid), ab)
        res = analyze(valid, exp_valid, deciles, seed=1)
        verdict = {f: bool(res[f]["n"] and res[f]["excess_ci95"][0] > 0 and res[f]["roi_diff_ci90"][0] > 0) for f in targets}
        out = {"period": VALID, "meta": meta, "rows": len(valid), "targets": targets, "result": res, "pass": verdict,
               "calibration_check": {"mean_expected": float(exp_valid.mean()), "mean_actual": float(np.mean([r.top3 for r in valid]))}}
        (OUT_DIR / "validate.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        print_table(res, verdict, "検証期間 " + "〜".join(VALID) + f"(検証の対象: {', '.join(targets) or 'なし'})")


def print_table(res: dict, flags: dict, title: str) -> None:
    print(title)
    print("| # | 条件 | 件数 | 実際の3着内率 | 期待 | 超過(95%区間) | p | 複勝回収率 | 対照 | 差(90%区間) | 判定 |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for f, v in res.items():
        if not v.get("n"):
            print(f"| {f} | {FACTOR_LABELS[f]} | 0 | | | | | | | | |")
            continue
        flag = {True: "○", False: "×"}.get(flags.get(f), "対象外")
        print(f"| {f} | {v['label']} | {v['n']:,} | {v['actual_top3']:.1%} | {v['expected_top3']:.1%} | "
              f"{v['excess']:+.1%} ({v['excess_ci95'][0]:+.1%}〜{v['excess_ci95'][1]:+.1%}) | {v['p_two_sided']:.4f} | "
              f"{v['place_roi']:.1%} | {v['place_roi_control']:.1%} | {v['roi_diff']:+.1%} ({v['roi_diff_ci90'][0]:+.1%}〜{v['roi_diff_ci90'][1]:+.1%}) | {flag} |")


if __name__ == "__main__":
    main(sys.argv[1:])
