"""隊列予想と展開(ペース)の計算 (reports/phase7_pace_design.md v1)。

- 位置: 3角(passing_order の最後から2番目)と4角(最後)を (順位−1)/(出走頭数−1) で正規化(0=先頭)。
- 位置の予想: 過去走の平均(直近5走、事前値0.5・重み1の縮小推定)+ 騎手の前付け傾向×0.3 + コース別の枠の傾き。
  固定値(0.3 / 前に行きたい馬 0.25 / 単騎逃げの差 0.15)は経験的な目安として事前に決めた値。
- 実際のペース: レース内で「前半600m換算 − 上がり3F」の完走馬中央値を、コース別の累積平均・標準偏差で
  標準化し符号を反転(大きいほどハイペース)。1200m未満は欠損。
- 予想ペース: pressure = 1 − 予想3角位置の小さい3頭の平均。累積で標準化して pressure_z。
状態の更新は、その日の特徴量をすべて作った後(update_day の最後)にまとめて行う(同日リーク防止)。
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass

JOCKEY_WEIGHT = 0.3
FRONT_THRESHOLD = 0.25
LONE_GAP = 0.15
MIN_PACE_DISTANCE = 1200
MIN_STATS = 30
STYLE_PRIOR = 50.0
JOCKEY_PRIOR = 20.0
PACE_FEATURES = ("pos3_pred", "pos4_pred", "pace_x_pos", "lone_speed", "course_style_adv", "style_fit")
STYLE_LABELS = ("逃げ", "先行", "好位", "差し", "追込")


def course_key(race: dict) -> tuple:
    return (race.get("track_code"), race.get("surface"), race.get("distance_m"))


def corner_positions(passing_order: str | None, n: int) -> tuple[float | None, float | None]:
    """(3角, 4角) の正規化位置。値が1つなら3角は欠損。"""
    if not passing_order or n < 2:
        return None, None
    vals = [int(v) for v in passing_order.split("-") if v.isdigit()]
    if not vals:
        return None, None
    norm = lambda p: min(1.0, max(0.0, (p - 1) / (n - 1)))  # noqa: E731
    pos4 = norm(vals[-1])
    pos3 = norm(vals[-2]) if len(vals) >= 2 else None
    return pos3, pos4


def raw_pace_value(entries: list[dict], distance: int | None) -> float | None:
    """前半600m換算 − 上がり3F の完走馬中央値(小さいほど前半が速い)。"""
    if not distance or distance < MIN_PACE_DISTANCE:
        return None
    vals = []
    for e in entries:
        t, f3 = e.get("time"), e.get("final_3f")
        if t is None or f3 is None or not e.get("finish_position"):
            continue
        vals.append((t - f3) * 600.0 / (distance - 600) - f3)
    if not vals:
        return None
    vals.sort()
    mid = len(vals) // 2
    return vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2


def _z(value: float, stats: list[float]) -> float | None:
    n, s, ss = stats
    if n < MIN_STATS:
        return None
    mean = s / n
    var = max(ss / n - mean * mean, 1e-9)
    return (value - mean) / math.sqrt(var)


def _rank_norm(values: list[float]) -> list[float]:
    """レース内で順位化して 0〜1 に正規化(同値は平均順位)。"""
    n = len(values)
    if n < 2:
        return [0.5] * n
    order = sorted(range(n), key=lambda i: values[i])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg = (i + j) / 2
        for k in range(i, j + 1):
            ranks[order[k]] = avg / (n - 1)
        i = j + 1
    return ranks


@dataclass
class RaceExpectation:
    adj_pos3: list[float]
    exp_pos4: list[float]
    has_history: list[bool]
    pressure: float


class PaceState:
    def __init__(self) -> None:
        self.jockey = defaultdict(lambda: [0.0, 0])  # 騎手 -> [Σ(pos3−0.5), n]
        self.slope = defaultdict(lambda: [0, 0.0, 0.0, 0.0, 0.0])  # コース -> [n, Σx, Σy, Σxx, Σxy]
        self.pace_base = defaultdict(lambda: [0, 0.0, 0.0])  # コース -> [n, Σv, Σv²]
        self.pressure_stats = [0, 0.0, 0.0]
        self.pressure_values: list[float] = []
        self.style = defaultdict(lambda: [0, 0])  # (コース, 区分) -> [3着内, n]
        self.style_global = defaultdict(lambda: [0, 0])  # 区分 -> [3着内, n]
        self.top3_global = [0, 0]

    # --- 予想 ---------------------------------------------------------------------------
    def _jockey_dev(self, name: str | None) -> float:
        if not name or name not in self.jockey:
            return 0.0
        s, n = self.jockey[name]
        return s / (n + JOCKEY_PRIOR)

    def _course_slope(self, race: dict) -> float:
        n, sx, sy, sxx, sxy = self.slope.get(course_key(race), [0, 0, 0, 0, 0])
        if n < MIN_STATS:
            return 0.0
        den = sxx - sx * sx / n
        return (sxy - sx * sy / n) / den if den > 1e-9 else 0.0

    def expectations(self, race: dict, entries: list[dict], runs_by_key: list[list]) -> RaceExpectation:
        n = len(entries)
        slope = self._course_slope(race)
        adj, late, has = [], [], []
        for e, runs in zip(entries, runs_by_key):
            last5 = runs[-5:]
            p3 = [r.pos3 for r in last5 if getattr(r, "pos3", None) is not None]
            p4 = [r.pos4 for r in last5 if getattr(r, "pos4", None) is not None]
            exp3 = (sum(p3) + 0.5) / (len(p3) + 1)
            exp4 = (sum(p4) + 0.5) / (len(p4) + 1)
            umaban = e.get("horse_number")
            x = (umaban / n - 0.5) if (umaban and n) else 0.0
            a = exp3 + JOCKEY_WEIGHT * self._jockey_dev(e.get("jockey_name")) + slope * x
            adj.append(min(1.0, max(0.0, a)))
            late.append(exp4)
            has.append(bool(p3 or p4))
        front3 = sorted(adj)[:3] or [0.5]
        return RaceExpectation(adj, late, has, 1.0 - sum(front3) / len(front3))

    def pressure_z(self, pressure: float) -> float:
        z = _z(pressure, self.pressure_stats)
        return z if z is not None else 0.0

    def pace_label(self, pressure: float) -> str:
        vals = sorted(self.pressure_values)
        if len(vals) < MIN_STATS:
            return "確認できない"
        lo, hi = vals[int(len(vals) * 0.33)], vals[int(len(vals) * 0.67)]
        return "スロー" if pressure < lo else ("ハイ" if pressure > hi else "平均")

    def _bucket(self, pos: float) -> str:
        return "front" if pos <= 1 / 3 else ("mid" if pos <= 2 / 3 else "back")

    def course_style_adv(self, race: dict, pos: float) -> float:
        b = self._bucket(pos)
        gt, gn = self.top3_global
        if gn == 0:
            return 0.0
        g_rate = gt / gn
        bt, bn = self.style_global[b]
        b_rate = (bt + STYLE_PRIOR * g_rate) / (bn + STYLE_PRIOR)
        ct, cn = self.style.get((course_key(race), b), [0, 0])
        c_rate = (ct + STYLE_PRIOR * b_rate) / (cn + STYLE_PRIOR)
        return c_rate - g_rate

    def features(self, race: dict, entries: list[dict], runs_by_key: list[list]) -> list[dict[str, float]]:
        exp = self.expectations(race, entries, runs_by_key)
        pos3 = _rank_norm(exp.adj_pos3)
        pos4 = _rank_norm(exp.exp_pos4)
        pz = self.pressure_z(exp.pressure)
        order = sorted(range(len(entries)), key=lambda i: exp.adj_pos3[i])
        lone = [0.0] * len(entries)
        if len(order) >= 2 and exp.adj_pos3[order[1]] - exp.adj_pos3[order[0]] >= LONE_GAP:
            lone[order[0]] = 1.0
        rows = []
        for i, runs in enumerate(runs_by_key):
            hi = [r.top3 for r in runs if getattr(r, "pace_z", None) is not None and r.pace_z > 0.5]
            lo = [r.top3 for r in runs if getattr(r, "pace_z", None) is not None and r.pace_z < -0.5]
            fit = (sum(hi) / len(hi) - sum(lo) / len(lo)) if (hi and lo and len(hi) + len(lo) >= 3) else 0.0
            rows.append({
                "pos3_pred": pos3[i], "pos4_pred": pos4[i], "pace_x_pos": pz * pos3[i], "lone_speed": lone[i],
                "course_style_adv": self.course_style_adv(race, pos3[i]), "style_fit": fit * pz,
                "style_fit_raw": fit,  # シナリオ用(pz を掛ける前。モデルの入力には使わない、phase8)
            })
        return rows

    # --- 更新(update_day の最後) -------------------------------------------------------------
    def race_pace_z(self, race: dict, entries: list[dict]) -> tuple[float | None, float | None]:
        raw = raw_pace_value(entries, race.get("distance_m"))
        if raw is None:
            return None, None
        z = _z(raw, self.pace_base[course_key(race)])
        return raw, (-z if z is not None else None)

    def update(self, race: dict, entries: list[dict], positions: list[tuple], raw_pace: float | None,
               pressure: float | None) -> None:
        n = len(entries)
        ck = course_key(race)
        for e, (p3, _p4) in zip(entries, positions):
            if p3 is None:
                continue
            name = e.get("jockey_name")
            if name:
                self.jockey[name][0] += p3 - 0.5
                self.jockey[name][1] += 1
            umaban = e.get("horse_number")
            if umaban and n:
                x = umaban / n - 0.5
                st = self.slope[ck]
                st[0] += 1
                st[1] += x
                st[2] += p3
                st[3] += x * x
                st[4] += x * p3
            top3 = 1 if (e.get("finish_position") and e["finish_position"] <= 3) else 0
            b = self._bucket(p3)
            self.style[(ck, b)][0] += top3
            self.style[(ck, b)][1] += 1
            self.style_global[b][0] += top3
            self.style_global[b][1] += 1
            self.top3_global[0] += top3
            self.top3_global[1] += 1
        if raw_pace is not None:
            pb = self.pace_base[ck]
            pb[0] += 1
            pb[1] += raw_pace
            pb[2] += raw_pace * raw_pace
        if pressure is not None:
            ps = self.pressure_stats
            ps[0] += 1
            ps[1] += pressure
            ps[2] += pressure * pressure
            self.pressure_values.append(pressure)


def style_label(pos3_pred: float, is_top: bool) -> str:
    """予想3角位置から5分類(STEP6)。"""
    if is_top:
        return STYLE_LABELS[0]
    if pos3_pred <= 0.25:
        return STYLE_LABELS[1]
    if pos3_pred <= 0.5:
        return STYLE_LABELS[2]
    if pos3_pred <= 0.75:
        return STYLE_LABELS[3]
    return STYLE_LABELS[4]
