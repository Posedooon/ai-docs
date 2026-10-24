"""中央モデル v3 の追加の特徴量(reports/phase29_v3_draft.md)。凍結の対象(model_v2 など)は呼ぶだけで編集しない。

- 騎手の経験則: phase24 の 46 項目(障害の参考3項目を除く)の当てはまり(0/1)と、その合計点(経験則の向きで ±1)。
  人気・穴馬は今回のレースのオッズの人気で判定(ユーザーの決定、phase29 8章)。jockey_lore.load の行を使う。
- 血統: 父・母父の産駒の3着内率(芝ダ別・距離帯別・馬場別)。前日までの結果だけで作る(日付が変わるときに更新)。
  縮小推定で、件数が少ない種牡馬は全体の率に寄せる。自身のその芝ダでの出走数との組み合わせも入れる。
- 馬場(reports/phase103_v3_going_design.md 3章): 芝ダ×馬場状態の自身の成績・道悪の得意度・道悪の fig・
  父・母父の芝ダ×馬場状態の成績。前日までの結果だけで作る。道悪 = 稍重・重・不良。
"""

from __future__ import annotations

import math
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import jockey_lore as jl  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402
from keiba_ai import storage  # noqa: E402

EXTRA_DB = ROOT / "keiba_extra.db"
PED_SHRINK = 30.0
PED_FEATURES = ("ped_sire_surf", "ped_sire_dist", "ped_sire_cond", "ped_dsire_surf", "ped_dsire_dist",
                "ped_sire_surf_new", "own_surf_runs_log", "ped_missing")
GOING_SHRINK = 3.0
WET = ("稍重", "重", "不良")
GOING_FEATURES = ("own_sc_apt", "own_sc_runs_log", "wet_runs_log", "wet_diff_today",
                  "fig_wet_rel_today", "fig_wet_missing", "ped_sire_sc", "ped_dsire_sc", "ped_sire_sc_new")
GOING_DEFAULT = np.array([0.0] * 5 + [1.0] + [0.0] * 3)  # 履歴の無い馬(fig_wet_missing だけ 1)


def lore_specs() -> list[dict]:
    return [s for s in jl.claims() if not s["ref"]]


LORE_IDS = tuple(s["id"] for s in lore_specs())
LORE_FEATURES = tuple(f"lore_{i}" for i in LORE_IDS) + ("lore_score",)


def lore_flags(conn: sqlite3.Connection, end: str) -> dict[tuple[str, str], np.ndarray]:
    """(race_id, horse_id) → 経験則の当てはまり(項目ごとの 0/1 と合計点)。"""
    jl.WARMUP_END = "2000-01-01"
    jl.END = end
    rows, _ = jl.load(conn)
    specs = lore_specs()
    dirs = np.array([s["dir"] for s in specs], dtype=float)
    out = {}
    for r in rows:
        if r.surface is None or r.horse_id is None:
            continue
        f = np.array([1.0 if (r.jockey in s["jockeys"] and s["cond"](r)) else 0.0 for s in specs])
        out[(r.race_id, r.horse_id)] = np.append(f, float(f @ dirs))
    return out


def dist_band(d: int | None) -> str:
    if not d:
        return "?"
    return "S" if d <= 1400 else "M" if d <= 1800 else "I" if d <= 2200 else "L"


def load_pedigree(path: Path = EXTRA_DB) -> dict[str, tuple[str | None, str | None]]:
    if not path.exists():
        return {}
    c = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    return {h: (s, d) for h, s, d in c.execute("SELECT horse_id, sire_id, dam_sire_id FROM pedigree WHERE status='ok'")}


def _ped_rate(stats: dict, key, base_key) -> float:
    """産駒の3着内率の対数比(全体の率へ PED_SHRINK で縮小)。"""
    b3, bn = stats[base_key]
    base = (b3 + 0.2 * 100) / (bn + 100)
    s3, sn = stats[key]
    return math.log(((s3 + PED_SHRINK * base) / (sn + PED_SHRINK)) / base)


def pedigree_features(conn: sqlite3.Connection, end: str, ped: dict) -> dict[tuple[str, str], np.ndarray]:
    """walk-forward で (race_id, horse_id) → 血統の特徴量。conn は races・entries を持つ(結合の一時ビューでよい)。"""
    stats: dict[tuple, list[int]] = defaultdict(lambda: [0, 0])  # key -> [3着内, 出走]
    own: dict[tuple[str, str], int] = defaultdict(int)  # (馬, 芝ダ) -> 出走数
    out: dict[tuple[str, str], np.ndarray] = {}
    races = conn.execute("SELECT race_id, date, surface, distance_m, track_condition FROM races WHERE date IS NOT NULL AND date <= ? "
                         "ORDER BY date, race_id", (end,)).fetchall()
    pending: list[tuple] = []
    cur = None

    def rate(key, base_key) -> float:
        return _ped_rate(stats, key, base_key)

    for rid, d, surf, dist, cond in races:
        if d != cur:
            for keys, top3 in pending:  # 前日までの結果だけを使う
                for k in keys:
                    stats[k][0] += top3
                    stats[k][1] += 1
            pending, cur = [], d
        ents = conn.execute("SELECT horse_id, finish_position, win_odds FROM entries WHERE race_id=?", (rid,)).fetchall()
        if surf is None:
            continue
        band = dist_band(dist)
        for hid, fin, odds in ents:
            if not hid or not odds:
                continue
            sire, dsire = ped.get(hid, (None, None))
            n_own = own[(hid, surf)]
            if sire:
                s_surf = rate(("s", sire, surf), ("all", surf))
                f = [s_surf, rate(("s", sire, band), ("all", band)), rate(("s", sire, cond), ("all", cond)),
                     rate(("d", dsire, surf), ("all", surf)) if dsire else 0.0, rate(("d", dsire, band), ("all", band)) if dsire else 0.0,
                     s_surf / (1 + n_own), math.log1p(n_own), 0.0]
            else:
                f = [0.0] * 5 + [0.0, math.log1p(n_own), 1.0]
            out[(rid, hid)] = np.array(f)
            top3 = int(bool(fin) and fin <= 3)
            keys = [("all", surf), ("all", band), ("all", cond)]
            if sire:
                keys += [("s", sire, surf), ("s", sire, band), ("s", sire, cond)]
            if dsire:
                keys += [("d", dsire, surf), ("d", dsire, band)]
            pending.append((keys, top3))
            own[(hid, surf)] += 1  # 自身の出走数は出走の事実なので当日中に数えてよい(結果は使わない)
    return out


class _FigRecorder(m2.HorseHistoryV2):
    """model_v2 の fig(馬場差補正タイム指数)を (race_id, 馬) ごとに写すだけ。計算は model_v2 のまま。"""

    def __init__(self) -> None:
        super().__init__()
        self.figs: dict[tuple[str, str], float] = {}

    def update_race(self, race, entries, keys, figs=None, extra=None) -> None:
        for k, v in (figs or {}).items():
            self.figs[(race.get("race_id"), k)] = v
        super().update_race(race, entries, keys, figs, extra)


def collect_figs(conn: sqlite3.Connection, end: str) -> dict[tuple[str, str], float]:
    """end までの全レースを model_v2 と同じ日付単位の更新で走らせ、各走の fig を集める(m2.build_history と同じ順序)。"""
    history = _FigRecorder()
    for d, race_ids in m2._races_by_date(conn):
        if d > end:
            break
        day = []
        for rid in race_ids:
            race = storage.get_race(conn, rid) or {}
            entries = storage.get_entries_for_race(conn, rid)
            day.append((race, entries, [e.get("horse_id") or str(e.get("horse_number")) for e in entries]))
        history.update_day(day)
    return history.figs


def going_features(conn: sqlite3.Connection, end: str, ped: dict, figs: dict,
                   proxy: str = "race") -> dict[tuple[str, str], np.ndarray]:
    """walk-forward で (race_id, 馬) → 馬場の特徴量(GOING_FEATURES)。

    proxy="race" は今日の馬場 = そのレースの発走前の発表(DB の値)。proxy="first" は同じ日・同じ場・同じ芝ダの
    最初のレースの馬場(朝の予想の代わりの参考、phase103 R1)。履歴の更新はどちらも実際の馬場で行う。
    """
    races = conn.execute("SELECT race_id, date, track_code, surface, track_condition, conditions FROM races "
                         "WHERE date IS NOT NULL AND date <= ? ORDER BY date, race_id", (end,)).fetchall()
    first: dict[tuple, str | None] = {}
    for rid, d, tc, surf, cond, _c in races:
        first.setdefault((d, tc or rid[4:6], surf), cond)
    own_c: dict[tuple, list[float]] = defaultdict(lambda: [0.0, 0])  # (馬, 芝ダ, 馬場) -> [正規化着順の合計, 件数]
    own_s: dict[tuple, list[float]] = defaultdict(lambda: [0.0, 0])  # (馬, 芝ダ)
    fig_s: dict[tuple, list[float]] = defaultdict(lambda: [0.0, 0])  # (馬, 芝ダ) -> fig
    fig_w: dict[tuple, list[float]] = defaultdict(lambda: [0.0, 0])  # (馬, 芝ダ) の道悪 -> fig
    stats: dict[tuple, list[int]] = defaultdict(lambda: [0, 0])  # 産駒 -> [3着内, 出走]
    out: dict[tuple[str, str], np.ndarray] = {}
    pending: list[tuple] = []
    cur = None
    k = GOING_SHRINK

    def shrunk(cell, m):
        return (cell[0] + k * m) / (cell[1] + k)

    for rid, d, tc, surf, cond, conditions in races:
        if d != cur:
            for hid, s, c, fn, fg, sire, dsire, top3 in pending:  # 前日までの結果だけを使う
                if fn is not None:
                    for tbl, key in ((own_s, (hid, s)), (own_c, (hid, s, c))):
                        tbl[key][0] += fn
                        tbl[key][1] += 1
                if fg is not None:
                    for tbl in ((fig_s, fig_w) if c in WET else (fig_s,)):
                        tbl[(hid, s)][0] += fg
                        tbl[(hid, s)][1] += 1
                keys = [("all", s, c)] + ([("s", sire, s, c)] if sire else []) + ([("d", dsire, s, c)] if dsire else [])
                for key in keys:
                    stats[key][0] += top3
                    stats[key][1] += 1
            pending, cur = [], d
        if surf is None or m2.is_jump_race(conditions, surf):
            continue
        runners, _ = m2.split_runners(storage.get_entries_for_race(conn, rid))
        n = len(runners)
        today = cond if proxy == "race" else first.get((d, tc or rid[4:6], surf))
        sign = 1.0 if today in WET else -1.0 if today == "良" else 0.0
        for e in runners:
            hid = e.get("horse_id") or str(e.get("horse_number"))
            sire, dsire = ped.get(hid, (None, None))
            ss = own_s[(hid, surf)]
            n_c = own_c[(hid, surf, today)][1] if today else 0
            f = GOING_DEFAULT.copy()
            if ss[1]:
                m = ss[0] / ss[1]
                wet = [sum(own_c[(hid, surf, c)][i] for c in WET) for i in (0, 1)]
                f[0] = shrunk(own_c[(hid, surf, today)], m) - m if today else 0.0
                f[2] = math.log1p(wet[1])
                f[3] = (shrunk(wet, m) - shrunk(own_c[(hid, surf, "良")], m)) * sign
            f[1] = math.log1p(n_c)
            fs, fw = fig_s[(hid, surf)], fig_w[(hid, surf)]
            if fs[1] and fw[1]:
                fm = fs[0] / fs[1]
                f[4], f[5] = (shrunk(fw, fm) - fm) * sign, 0.0
            if today:
                f[6] = _ped_rate(stats, ("s", sire, surf, today), ("all", surf, today)) if sire else 0.0
                f[7] = _ped_rate(stats, ("d", dsire, surf, today), ("all", surf, today)) if dsire else 0.0
                f[8] = f[6] / (1 + n_c)
            out[(rid, hid)] = f
            pos = e.get("finish_position")
            fn = (1.0 - (pos - 1) / (n - 1)) if (pos is not None and n > 1) else None
            pending.append((hid, surf, cond, fn, figs.get((rid, hid)), sire, dsire, int(bool(pos) and pos <= 3)))
    return out
