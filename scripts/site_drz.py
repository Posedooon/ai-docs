"""複勝の傾き(phase164、H110 の印、表示だけ): 発走 10 分前の単勝から見た 3着内の見込み × 複勝の最低 ≥ 1 の馬。

- 値段は T3 の T−10(keiba_odds.db の odds_capture_quotes)。見込みは phase152 と同じ M-a で、母数は
  reports/phase152_logs/candidates.json の ma_2020(2020 で固定)。確率・判定・買い目・記録には入れない。
- 読めない・足りないときは None を返すだけ(サイトは止めない)。設計 reports/phase164_drz_soon_design.md。
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from keiba_ai.probabilities import compute_finish_probabilities  # noqa: E402

ODDS_DB = ROOT / "keiba_odds.db"
CANDS = ROOT / "reports" / "phase152_logs" / "candidates.json"
V_MIN = 1.0  # phase152 の V_MAIN
MAX_WIN_ODDS = 50.0  # phase152 v1.2
MIN_RUNNERS = 8  # phase152 の MIN_RUNNERS
LABEL = "複勝の傾き"


def load_params(path: Path = CANDS) -> dict | None:
    try:
        par = json.loads(path.read_text(encoding="utf-8"))["ma_2020"]
        return {k: par[k] for k in ("lam2", "lam3", "calib_top3")}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _logistic(x: np.ndarray, ab) -> np.ndarray:
    """undervalued_factors.apply_logistic と同じ式。"""
    x = np.clip(x, 1e-6, 1 - 1e-6)
    return 1 / (1 + np.exp(-(ab[0] + ab[1] * np.log(x / (1 - x)))))


def e3_of(win: dict[int, float], par: dict) -> dict[int, float]:
    """phase152 の e3_fixed と同じ: 1÷単勝の正規化 → Harville → 3着内のロジスティック → 合計 3。"""
    s = sum(1.0 / o for o in win.values())
    q = {n: (1.0 / o) / s for n, o in win.items()}
    fp = compute_finish_probabilities({str(n): p for n, p in q.items()}, par["lam2"], par["lam3"])
    nums = list(q)
    raw = np.array([fp.top3[str(n)] if fp.top3 else 0.0 for n in nums])
    e3 = _logistic(raw, par["calib_top3"])
    e3 = np.clip(e3 * 3.0 / e3.sum(), 0.0, 0.999)
    return dict(zip(nums, map(float, e3)))


def marks(win: dict[int, float], place_low: dict[int, float], par: dict) -> list[dict] | None:
    """印の馬(v の大きい順)。生きている馬が MIN_RUNNERS 未満なら None。win・place_low は取消を除いた馬番 → オッズ。"""
    win = {n: o for n, o in win.items() if o and o > 0}
    if len(win) < MIN_RUNNERS:
        return None
    e3 = e3_of(win, par)
    out = []
    for n, e in e3.items():
        lo = place_low.get(n)
        if lo is None or lo <= 0 or win[n] >= MAX_WIN_ODDS:
            continue
        v = e * lo
        if v >= V_MIN:
            out.append({"num": n, "v": round(v, 3), "e3": round(e, 4), "win": win[n], "place_low": lo})
    return sorted(out, key=lambda m: -m["v"])


def t10_quotes(rid: str, db: Path = ODDS_DB) -> tuple[dict[int, float], dict[int, float], str] | None:
    """T3 の T−10 の (単勝, 複勝の最低, odds_as_of)。記録が無ければ None。読みは mode=ro で 1 回だけ。"""
    if not db.exists():
        return None
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=5)
    try:
        row = conn.execute("SELECT odds_as_of FROM odds_capture_runs WHERE race_id=? AND target_label='T-10' AND odds_as_of IS NOT NULL",
                           (rid,)).fetchone()
        if not row:
            return None
        win, place = {}, {}
        for n, bt, lo in conn.execute("SELECT horse_number, bet_type, odds_low FROM odds_capture_quotes WHERE race_id=? AND target_label='T-10' "
                                      "AND odds_low IS NOT NULL AND is_scratched_display=0 AND invalid_reason IS NULL", (rid,)):
            if n is None:
                continue
            (win if bt == "win" else place if bt == "place" else {})[int(n)] = float(lo)
        return win, place, row[0]
    finally:
        conn.close()


_PAR: dict = {}


def for_race(rid: str, db: Path = ODDS_DB) -> dict | None:
    """直前の画面の材料。{"status": "before" | "ok", "marks": [...], "as_of"}。読めなければ None。"""
    try:
        if "p" not in _PAR:
            _PAR["p"] = load_params()
        par = _PAR["p"]
        if par is None:
            return None
        q = t10_quotes(rid, db)
        if q is None:
            return {"status": "before", "marks": [], "as_of": None}
        ms = marks(q[0], q[1], par)
        return None if ms is None else {"status": "ok", "marks": ms, "as_of": q[2]}
    except (sqlite3.Error, OSError, ValueError, KeyError):
        return None
