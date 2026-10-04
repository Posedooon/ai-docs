"""中央モデル v3 の追加の特徴量(reports/phase29_v3_draft.md)。凍結の対象(model_v2 など)は呼ぶだけで編集しない。

- 騎手の経験則: phase24 の 46 項目(障害の参考3項目を除く)の当てはまり(0/1)と、その合計点(経験則の向きで ±1)。
  人気・穴馬は今回のレースのオッズの人気で判定(ユーザーの決定、phase29 8章)。jockey_lore.load の行を使う。
- 血統: 父・母父の産駒の3着内率(芝ダ別・距離帯別・馬場別)。前日までの結果だけで作る(日付が変わるときに更新)。
  縮小推定で、件数が少ない種牡馬は全体の率に寄せる。自身のその芝ダでの出走数との組み合わせも入れる。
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

EXTRA_DB = ROOT / "keiba_extra.db"
PED_SHRINK = 30.0
PED_FEATURES = ("ped_sire_surf", "ped_sire_dist", "ped_sire_cond", "ped_dsire_surf", "ped_dsire_dist",
                "ped_sire_surf_new", "own_surf_runs_log", "ped_missing")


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
        b3, bn = stats[base_key]
        base = (b3 + 0.2 * 100) / (bn + 100)
        s3, sn = stats[key]
        return math.log(((s3 + PED_SHRINK * base) / (sn + PED_SHRINK)) / base)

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
