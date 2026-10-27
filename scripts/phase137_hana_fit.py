"""phase137 ハナのモデルの当てはめと評価(reports/phase137_hana_model_design.md)。読み取りのみ・ネットワークなし。

- 中央は db_window.load_window、地方は db_window_nar.load_window_nar(2026-06-30 より後は読まない)で期間を絞る。
- 試しの当てはめ → 試しの評価(記述、α なし)で表示の 3 基準を判定し、本番の期間で当てはめ直して config/hana_model.json に書く。
- 基準を満たさない系は show = false(係数は残すがサイトに出さない)。

使い方: uv run python scripts/phase137_hana_fit.py
"""
from __future__ import annotations

import json
import subprocess
import sys
from collections import defaultdict, deque
from pathlib import Path

import numpy as np
from scipy.optimize import minimize

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from keiba_ai import hana  # noqa: E402

LOG = ROOT / "reports" / "phase137_logs"
PLAN = {
    "jra": {"hist": "2020-01-01", "trial_fit": ("2021-01-01", "2023-12-31"), "trial_test": ("2024-01-01", "2024-12-31"),
            "final": ("2021-01-01", "2024-12-31")},
    "nar": {"hist": "2023-10-01", "trial_fit": ("2024-01-01", "2025-06-30"), "trial_test": ("2025-07-01", "2026-06-30"),
            "final": ("2024-01-01", "2026-06-30")},
}
BANDS = (0.0, 0.05, 0.10, 0.20, 0.40, 1.0000001)
BAND_MIN, RATIO_LO, RATIO_HI, TOP_GAP = 200, 0.85, 1.15, 0.03


class Jockeys:
    """騎手ごとの前日までの 365 日の (騎乗数, ハナの数)。日付順に足し、古い物を落とす。"""

    def __init__(self) -> None:
        self.q: dict[str, deque] = defaultdict(deque)
        self.leads: dict[str, int] = defaultdict(int)

    def add(self, jid: str | None, date: str, led: bool) -> None:
        if jid:
            self.q[jid].append((date, led))
            self.leads[jid] += int(led)

    def get(self, jid: str | None, date: str) -> tuple[int, int]:
        if not jid or jid not in self.q:
            return 0, 0
        lo, q = hana.days_before(date, hana.LOOKBACK), self.q[jid]
        while q and q[0][0] < lo:
            self.leads[jid] -= int(q.popleft()[1])
        return len(q), self.leads[jid]


def read_rows(conn, nar: bool) -> dict[str, dict[str, dict]]:
    """{date: {race_id: {"dist", "heads", "ents": [(horse_id, jockey_id, num, passing, finish)]}}}(対象の系のレースだけ)。"""
    sql = (f"SELECT r.date, r.race_id, r.distance_m, {hana.HEADS_SQL}, e.horse_id, e.jockey_id, e.horse_number, "
           f"e.passing_order, e.finish_position FROM entries e JOIN races r USING(race_id) WHERE {hana.eligible_sql(nar)} "
           "ORDER BY r.date, r.race_id, e.horse_number")
    days: dict[str, dict[str, dict]] = defaultdict(dict)
    for d, rid, dist, heads, hid, jid, num, po, fin in conn.execute(sql):
        r = days[d].setdefault(rid, {"dist": dist, "heads": heads, "ents": []})
        r["ents"].append((hid, jid, num, po, fin))
    return days


def target(r: dict) -> tuple[list[tuple], int] | None:
    """目的変数に使えるレースなら (着順のある馬, ハナの馬の位置)。全員に通過順・馬番があり、最初の値が 1 の馬がちょうど 1 頭。"""
    fin = [x for x in r["ents"] if x[4] is not None]
    if len(fin) < 2 or any(not x[2] or not hana.passing_values(x[3]) for x in fin):
        return None
    led = [i for i, x in enumerate(fin) if hana.passing_values(x[3])[0] == 1]
    return (fin, led[0]) if len(led) == 1 else None


def collect(conn, nar: bool, start: str, end: str) -> dict:
    """start〜end の目的変数のレースの特徴(jlead は後で p0 から)。過去走は conn の全期間の前日までから作る。"""
    days = read_rows(conn, nar)
    runs: dict[str, list[hana.Run]] = defaultdict(list)
    jk = Jockeys()
    X, rides, leads, y, gid, rids = [], [], [], [], [], []
    p_rides = p_leads = 0
    for d in sorted(days):
        if start <= d <= end:
            for rid, r in days[d].items():
                t = target(r)
                if t is None:
                    continue
                fin, w = t
                g = len(rids)
                rids.append(rid)
                for i, (hid, jid, num, _po, _f) in enumerate(fin):
                    jr, jl = jk.get(jid, d)
                    X.append(hana.horse_features(hana.recent(runs.get(hid, []), d), int(num), int(r["heads"]), r["dist"], 0.0))
                    rides.append(jr)
                    leads.append(jl)
                    y.append(i == w)
                    gid.append(g)
        for r in days[d].values():  # その日の走を過去走に足す(同じ日のレースは使わない)
            for hid, jid, _num, po, fin in r["ents"]:
                run = None if fin is None else hana.parse_run(d, po, r["heads"], r["dist"])
                if run is None:
                    continue
                if hid:
                    runs[hid].append(run)
                jk.add(jid, d, run.led)
                if start <= d <= end:
                    p_rides += 1
                    p_leads += int(run.led)
    return {"X": np.array(X, dtype=float), "rides": np.array(rides, dtype=float), "leads": np.array(leads, dtype=float),
            "y": np.array(y, dtype=bool), "gid": np.array(gid), "races": len(rids), "p0": p_leads / max(p_rides, 1)}


def with_jlead(data: dict, p0: float) -> np.ndarray:
    X = data["X"].copy()
    X[:, hana.NAMES.index("jlead")] = (data["leads"] + hana.PRIOR_A * p0) / (data["rides"] + hana.PRIOR_A)
    return X


def _groups(gid: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    starts = np.r_[0, np.flatnonzero(np.diff(gid)) + 1]
    return starts, np.diff(np.r_[starts, len(gid)])


def race_probs(X: np.ndarray, gid: np.ndarray, b: np.ndarray) -> np.ndarray:
    starts, cnt = _groups(gid)
    u = X @ b
    e = np.exp(u - np.repeat(np.maximum.reduceat(u, starts), cnt))
    return e / np.repeat(np.add.reduceat(e, starts), cnt)


def fit(X: np.ndarray, y: np.ndarray, gid: np.ndarray) -> np.ndarray:
    starts, cnt = _groups(gid)
    nr = len(starts)

    def f(b):
        u = X @ b
        m = np.maximum.reduceat(u, starts)
        e = np.exp(u - np.repeat(m, cnt))
        s = np.add.reduceat(e, starts)
        p = e / np.repeat(s, cnt)
        ll = u[y].sum() - (np.log(s) + m).sum()
        g = X[y].sum(0) - (p[:, None] * X).sum(0)
        return -ll / nr, -g / nr

    res = minimize(f, np.zeros(X.shape[1]), jac=True, method="L-BFGS-B")
    if not res.success:
        raise RuntimeError(f"当てはめが収束しない: {res.message}")
    return res.x


def evaluate(p: np.ndarray, y: np.ndarray, gid: np.ndarray) -> dict:
    starts, cnt = _groups(gid)
    top_idx = np.array([s + int(np.argmax(p[s:s + c])) for s, c in zip(starts, cnt)])
    bands = []
    for lo, hi in zip(BANDS[:-1], BANDS[1:]):
        k = (p >= lo) & (p < hi)
        n = int(k.sum())
        bands.append({"band": f"{lo:.2f}-{min(hi, 1.0):.2f}", "n": n, "pred": float(p[k].mean()) if n else None,
                      "actual": float(y[k].mean()) if n else None, "ratio": float(y[k].sum() / p[k].sum()) if n else None})
    return {"races": len(starts), "logloss": float(-np.log(p[y]).mean()), "top1_hit": float(y[top_idx].mean()),
            "mean_top_prob": float(p[top_idx].mean()), "uniform_logloss": float(np.log(cnt).mean()), "bands": bands}


def criteria(m: dict, a0: dict) -> dict:
    c1 = m["logloss"] < a0["logloss"]
    c2 = abs(m["mean_top_prob"] - m["top1_hit"]) <= TOP_GAP
    big = [b for b in m["bands"] if b["n"] >= BAND_MIN]
    c3 = bool(big) and all(RATIO_LO <= b["ratio"] <= RATIO_HI for b in big)
    return {"c1_logloss_lt_A0": c1, "c2_top_gap_le_3pt": c2, "c3_bands_in_085_115": c3, "show": bool(c1 and c2 and c3)}


def run_circuit(key: str) -> dict:
    nar = key == "nar"
    pl = PLAN[key]
    last = pl["final"][1]
    if nar:
        from db_window_nar import load_window_nar
        conn = load_window_nar(pl["hist"], last)
    else:
        from db_window import load_window
        conn = load_window(pl["hist"], last)
    a0i = [hana.NAMES.index("exp3")]
    tr = collect(conn, nar, *pl["trial_fit"])
    te = collect(conn, nar, *pl["trial_test"])
    Xtr, Xte = with_jlead(tr, tr["p0"]), with_jlead(te, tr["p0"])
    b = fit(Xtr, tr["y"], tr["gid"])
    b0 = fit(Xtr[:, a0i], tr["y"], tr["gid"])
    m = evaluate(race_probs(Xte, te["gid"], b), te["y"], te["gid"])
    a0 = evaluate(race_probs(Xte[:, a0i], te["gid"], b0), te["y"], te["gid"])
    crit = criteria(m, a0)
    fi = collect(conn, nar, *pl["final"])
    bf = fit(with_jlead(fi, fi["p0"]), fi["y"], fi["gid"])
    return {"plan": pl, "trial": {"fit_races": tr["races"], "p0": tr["p0"], "coef": dict(zip(hana.NAMES, b.tolist())),
                                  "test": m, "A0_test": a0, "A0_coef": float(b0[0]), "criteria": crit},
            "final": {"races": fi["races"], "p0": fi["p0"], "coef": dict(zip(hana.NAMES, bf.tolist()))}}


def main() -> None:
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    out = {"head": head, "names": list(hana.NAMES), "prior_a": hana.PRIOR_A, "n_runs": hana.N_RUNS,
           "lookback": hana.LOOKBACK, "dist_step": hana.DIST_STEP}
    cfg = {"source": "reports/phase137_logs/fit.json", "head": head}
    for key in ("jra", "nar"):
        r = run_circuit(key)
        out[key] = r
        t = r["trial"]["test"]
        cfg[key] = {"show": r["trial"]["criteria"]["show"], "coef": r["final"]["coef"], "p0": r["final"]["p0"],
                    "fit": list(r["plan"]["final"]),
                    "test": {"period": list(r["plan"]["trial_test"]), "top1_hit": t["top1_hit"],
                             "mean_top_prob": t["mean_top_prob"], "logloss": t["logloss"]}}
        print(key, json.dumps(r["trial"]["criteria"], ensure_ascii=False),
              f"test races {t['races']} ll {t['logloss']:.4f} (A0 {r['trial']['A0_test']['logloss']:.4f}, "
              f"一様 {t['uniform_logloss']:.4f}) top1 {t['top1_hit']:.3f} meantop {t['mean_top_prob']:.3f}")
        for bd in t["bands"]:
            print("  ", bd)
    LOG.mkdir(parents=True, exist_ok=True)
    (LOG / "fit.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    hana.CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
