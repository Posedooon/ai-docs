"""地方 v4(市場 + ずれの補正)の特徴の群(reports/phase122_nar_v4_design.md 2 章)。読み取りのみ。

- 土台は市場の項 M0(scripts/train_nar_market の制限つき 3 次スプライン + log q × 頭数)。ここでは群 G1〜G7 の列だけを作る。
- 群の定義と閾値は元の phase のまま(新しい閾値を作らない)。判定できない値は 0 にして「欠けの印」の列を別に持つ。
- nar_model.py・phase116 のコードは変えない(呼ぶだけ)。
- 列はすべて馬ごと。レースごとに一定の量(エントロピーなど)は条件付きロジットで消えるので、馬ごとの量との積にする。
"""
from __future__ import annotations

import math
import sqlite3
from collections import defaultdict
from pathlib import Path

import numpy as np

from keiba_ai.model_v2 import RaceRow

ROOT = Path(__file__).resolve().parents[2]
NAR_DB = ROOT / "keiba_nar.db"
EXTRA_DB = ROOT / "keiba_extra.db"

GROUPS = ("G2", "G3", "G4", "G5", "G6", "G7", "G1")  # 前進選択の固定の順序(設計 2 章)
POP_BANDS = ((1, 1), (2, 2), (3, 7), (8, 10), (11, 99))  # 穴バイアスの帯(人気順位)。phase116 1 章の帯
HEAD_BANDS = ((0, 10), (11, 12), (13, 99))  # 頭数の帯(H095)
R_NAMES = ("R1", "R2", "R3", "R4", "R5", "R6", "R7")
PED_SHRINK = 30.0
ADJ_GAP = 2  # N-H6 の「馬番の差が 2 以内」


# ---- 市場の量(馬ごと) -------------------------------------------------------------------
def market_q(r: RaceRow) -> np.ndarray | None:
    odds = np.array([r.win_odds.get(k) or 0.0 for k in r.keys], dtype=float)
    if not (odds > 0).all():
        return None
    inv = 1.0 / odds
    return inv / inv.sum()


def pop_ranks(r: RaceRow, q: np.ndarray) -> np.ndarray:
    """人気順位(1 始まり)。同じ q は馬番の小さい方を上(phase116 と同じ)。"""
    nums = [r.horse_numbers[k] for k in r.keys]
    order = sorted(range(len(q)), key=lambda i: (-q[i], nums[i]))
    rank = np.empty(len(q), dtype=int)
    for pos, i in enumerate(order):
        rank[i] = pos + 1
    return rank


# ---- G3 穴バイアスの帯 / G4 市場の形 / G7 隣の馬番 -------------------------------------------
def g3_cols(r: RaceRow, q: np.ndarray) -> np.ndarray:
    """人気の帯 × 頭数の帯の指示変数(基準は 3〜7 番人気 × ≤10 頭を落とす)。"""
    rank, n = pop_ranks(r, q), len(q)
    cols = []
    for (plo, phi) in POP_BANDS:
        for (hlo, hhi) in HEAD_BANDS:
            if (plo, phi) == (3, 7) and (hlo, hhi) == (0, 10):
                continue
            cols.append(np.array([1.0 if plo <= rk <= phi and hlo <= n <= hhi else 0.0 for rk in rank]))
    return np.column_stack(cols)


def g4_cols(r: RaceRow, q: np.ndarray) -> np.ndarray:
    """市場の形: log q × 正規化したエントロピー、1 番人気の印 × 1〜2 番人気の log オッズの差、2 番人気の印 × 同じ差。"""
    n = len(q)
    ent = float(-(q * np.log(q)).sum() / math.log(n)) if n > 1 else 0.0
    rank = pop_ranks(r, q)
    s = np.sort(q)[::-1]
    gap = float(math.log(s[0]) - math.log(s[1])) if n > 1 else 0.0
    lq = np.log(q)
    return np.column_stack([lq * ent, (rank == 1) * gap, (rank == 2) * gap])


def g7_cols(r: RaceRow, q: np.ndarray) -> np.ndarray:
    """隣の馬番(差 ADJ_GAP 以内)の市場の確率の和と、隣に 1 番人気がいる印(N-H6「馬番の差が 2 以内」の馬ごとの形)。"""
    nums = np.array([r.horse_numbers[k] for k in r.keys])
    rank = pop_ranks(r, q)
    near = [np.array([0 < abs(nums[j] - nums[i]) <= ADJ_GAP for j in range(len(q))]) for i in range(len(q))]
    adj_q = np.array([float(q[m].sum()) for m in near])
    adj_fav = np.array([1.0 if (rank[m] == 1).any() else 0.0 for m in near])
    return np.column_stack([adj_q, adj_fav])


# ---- G2 危険度 R1〜R7 ---------------------------------------------------------------------
def g2_cols(r: RaceRow, rflags: dict) -> np.ndarray:
    """R1〜R7 の各列(True 1 / False 0 / None 0)と欠けの印の数、和 R。rflags は (race_id, horse_id) → {R1: bool|None, ...}。"""
    rows = []
    for k in r.keys:
        f = rflags.get((r.race_id, k)) or {}
        vals = [1.0 if f.get(n) else 0.0 for n in R_NAMES]
        miss = float(sum(1 for n in R_NAMES if f.get(n) is None))
        rows.append(vals + [miss, float(sum(vals))])
    return np.array(rows, dtype=float)


# ---- G5 血統(walk-forward、前日までの結果) --------------------------------------------------
def load_pedigree(path: Path = EXTRA_DB) -> dict[str, tuple[str | None, str | None]]:
    if not path.exists():
        return {}
    c = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    out = {h: (s, d) for h, s, d in c.execute("SELECT horse_id, sire_id, dam_sire_id FROM pedigree WHERE status='ok'")}
    c.close()
    return out


def _dist_band(d: int | None) -> str:
    return "?" if not d else "S" if d <= 1400 else "M" if d <= 1800 else "L"


class PedigreeStats:
    """父・母父ごとの 3着内率(全体へ縮小)の対数比。update_day で前日までの結果だけを足す。"""

    def __init__(self, ped: dict):
        self.ped = ped
        self.stats: dict[tuple, list[int]] = defaultdict(lambda: [0, 0])

    def _rate(self, key, base_key) -> float:
        b3, bn = self.stats[base_key]
        base = (b3 + 0.2 * 100) / (bn + 100)
        s3, sn = self.stats[key]
        return math.log(((s3 + PED_SHRINK * base) / (sn + PED_SHRINK)) / base)

    def features(self, hid: str, dist: int | None) -> list[float]:
        """[父×距離帯, 父×全体, 母父×距離帯, 欠けの印]。"""
        sire, dsire = self.ped.get(hid, (None, None))
        band = _dist_band(dist)
        if not sire:
            return [0.0, 0.0, 0.0, 1.0]
        return [self._rate(("s", sire, band), ("all", band)), self._rate(("s", sire, "*"), ("all", "*")),
                self._rate(("d", dsire, band), ("all", band)) if dsire else 0.0, 0.0]

    def update_day(self, results: list[tuple[str, int | None, bool]]) -> None:
        """results = [(horse_id, distance_m, 3着内)]。"""
        for hid, dist, top3 in results:
            sire, dsire = self.ped.get(hid, (None, None))
            band = _dist_band(dist)
            t = int(bool(top3))
            for key in (("all", band), ("all", "*")):
                self.stats[key][0] += t
                self.stats[key][1] += 1
            if sire:
                for key in (("s", sire, band), ("s", sire, "*")):
                    self.stats[key][0] += t
                    self.stats[key][1] += 1
            if dsire:
                self.stats[("d", dsire, band)][0] += t
                self.stats[("d", dsire, band)][1] += 1


def pedigree_map(rows: list[RaceRow], ped: dict, nar_db: Path = NAR_DB, hist_from: str = "2023-10-01") -> dict[tuple[str, str], list[float]]:
    """(race_id, horse_id) → 血統の列。rows のレースの日より前の結果だけを使う(同じ日は使わない)。"""
    conn = sqlite3.connect(f"file:{nar_db.as_posix()}?mode=ro", uri=True)
    end = max(r.date for r in rows)
    recs = conn.execute("SELECT r.date, r.race_id, r.distance_m, e.horse_id, e.finish_position FROM entries e JOIN races r USING(race_id) "
                        "WHERE r.date BETWEEN ? AND ? AND e.horse_id IS NOT NULL AND e.win_odds > 0 ORDER BY r.date, r.race_id",
                        (hist_from, end)).fetchall()
    conn.close()
    by_date = sorted({r.date for r in rows})
    rows_by_date = defaultdict(list)
    for r in rows:
        rows_by_date[r.date].append(r)
    dist_of = {r.race_id: int(r.course.split("|")[1]) if r.course and r.course.split("|")[1] not in ("None", "") else None for r in rows}
    ps, out = PedigreeStats(ped), {}
    i, n = 0, len(recs)
    for d in by_date:
        pending = []
        while i < n and recs[i][0] < d:
            pending.append((recs[i][3], recs[i][2], recs[i][4] is not None and recs[i][4] <= 3))
            i += 1
        ps.update_day(pending)
        for r in rows_by_date[d]:
            for k in r.keys:
                out[(r.race_id, k)] = ps.features(k, dist_of.get(r.race_id))
    return out


def g5_cols(r: RaceRow, pedmap: dict) -> np.ndarray:
    return np.array([pedmap.get((r.race_id, k)) or [0.0, 0.0, 0.0, 1.0] for k in r.keys], dtype=float)


# ---- G6 当日の偏り ----------------------------------------------------------------------
def positions(numbers: list[int]) -> np.ndarray:
    """track_bias_check.positions と同じ: 馬番の順位から c = u − 0.5。"""
    n = len(numbers)
    order = np.argsort(np.argsort(numbers))
    return order / (n - 1) - 0.5 if n > 1 else np.zeros(n)


def g6_cols(r: RaceRow, bday: dict[str, float | None]) -> np.ndarray:
    """b_day × c(C1、phase67 と同じ形)と、b_day が作れない印。"""
    b = bday.get(r.race_id)
    c = positions([r.horse_numbers[k] for k in r.keys])
    if b is None:
        return np.column_stack([np.zeros(len(c)), np.ones(len(c))])
    return np.column_stack([b * c, np.zeros(len(c))])


# ---- 設計行列 ---------------------------------------------------------------------------
def group_cols(r: RaceRow, q: np.ndarray, g: str, aux: dict) -> np.ndarray:
    if g == "G1":
        return r.X
    if g == "G2":
        return g2_cols(r, aux["rflags"])
    if g == "G3":
        return g3_cols(r, q)
    if g == "G4":
        return g4_cols(r, q)
    if g == "G5":
        return g5_cols(r, aux["pedmap"])
    if g == "G6":
        return g6_cols(r, aux["bday"])
    if g == "G7":
        return g7_cols(r, q)
    raise ValueError(g)


def design(r: RaceRow, q: np.ndarray, market: np.ndarray, groups: tuple[str, ...], aux: dict) -> np.ndarray:
    parts = [market] + [group_cols(r, q, g, aux) for g in groups]
    return np.hstack(parts)


def group_width(g: str, n_features: int) -> int:
    return {"G1": n_features, "G2": len(R_NAMES) + 2, "G3": len(POP_BANDS) * len(HEAD_BANDS) - 1, "G4": 3, "G5": 4, "G6": 2, "G7": 2}[g]
