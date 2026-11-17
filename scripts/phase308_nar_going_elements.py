"""phase308 地方の馬場を要素ごとに(設計 reports/phase308_nar_going_elements_design.md)。測るだけで、予想・画面・記録は変えない。

  uv run python scripts/phase308_nar_going_elements.py counts        件数・守りの値・所要の見込み(結果と合わせない。1 回だけ)
  uv run python scripts/phase308_nar_going_elements.py run           a・b・c・騎手(1 回だけ。台帳 6 章の開始の行が要る)
  uv run python scripts/phase308_nar_going_elements.py shuffle-fit   d = 入れ替えた馬場で 2b を当て直す(run の後に 1 回だけ)

- 行・読み込み・当てはめ・層の式は phase306 の道具(scripts/phase306_nar_going.py)をそのまま呼ぶ(import だけ。変えない)。
- 読むのは keiba_nar.db の 2023-10-01〜2026-06-30 の写しだけ(取り置きと 10 月からの窓は開かない)。
- 量 = レースごとの値を、場 × 年月の層の中で(道悪の平均 − 良の平均)にし、層の道悪のレース数で重み付けした平均。
- 偶然との見分け = 馬場の発表を、開催(同じ場で続く開催日のまとまり)ごと、場 × 年 × 四半期の層の中で入れ替える。
  雨も馬場の偏りも数日続くので、開催の中の日の並び・日の中のレースの並びは保ったまま移す。芝のレースの馬場は動かさない。
- 土日・21:30〜07:30 は動かさない(--off-hours はユーザーの指示のときだけ。夜はパドックの夜の処理の STOP を求める)。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pickle
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import warnings
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from datetime import date as _date
from pathlib import Path

import numpy as np
from scipy import sparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase306_nar_going as p  # noqa: E402
from db_window_nar import NAR_LIMIT, WindowError, load_window_nar  # noqa: E402
from keiba_ai import nar_display, nar_model as nm  # noqa: E402
from keiba_ai.model_v2 import ConditionalLogit  # noqa: E402

THIS = Path(__file__).resolve()
OUT_DIR = ROOT / "reports" / "phase308_logs"
P306_DIR = ROOT / "reports" / "phase306_logs"
LEDGER = p.LEDGER
LEDGER_MARK = "phase308 run の開始の行"
CODE_FILES = (THIS, *p.CODE_FILES)

RAW = ("良", "稍重", "重", "不良")
RAW_CODE = {g: k for k, g in enumerate(RAW)}
GRP_OF_RAW = np.array([0, 1, 2, 2, -1])  # 4 区分の番号 → 群の番号(良・稍重・重不良)。最後は「無し」(添字 −1)
CONTRASTS = {"道悪": [1, 2, 3], "重不良": [2, 3], "稍重": [1], "重": [2], "不良": [3]}  # 良と比べる側の 4 区分の番号
LEVELS = {"全部の日": [0, 1, 2, 3], "道悪の日": [1, 2, 3]}  # 水準(差ではなく、その日の値の平均)
C_NAMES = tuple(CONTRASTS) + tuple(LEVELS)
A_CONTRASTS, BC_CONTRASTS = ("道悪", "稍重", "重", "不良"), ("道悪", "重不良")
A_NAMES = ("時計", "4角の前後", "逃げた馬", "1番人気", "勝ち馬が4番人気以下")
ELEMENTS = ("枠", "脚質", "馬体重", "同じ馬場の実績", "持ち時計", "年齢", "性別", "斤量", "人気")
OWN = ELEMENTS.index("同じ馬場の実績")
RESID = ("実際", "市場との差", "予想との差", "市場の見込み")  # [3着内] − 3/頭数、− 市場の見込み、− 予想の見込み、市場の見込み − 3/頭数
RESID_FAMILY = ("b", "c市場", "c予想", "市場の見込み")
LEVEL_FAMILY = "実績の水準"
FAMILIES = ("a", *RESID_FAMILY, LEVEL_FAMILY)
ALL_FAMILIES = "全部"
DECISION = ("c予想", LEVEL_FAMILY)  # 判断に使う族(実績の水準は「予想との差」の行)
POOLED = ("全場", "道悪で速くなる10場", "道悪でかかる4場", "速い側−かかる側")
FLIPPED = POOLED[-1]
N_A, N_COL = len(A_NAMES), len(A_NAMES) + len(ELEMENTS) * len(RESID)
SCALE = np.array([1.0] + [100.0] * (N_COL - 1))  # 時計は 秒/1000m、ほかは pt

MEET_GAP_DAYS = 3  # 同じ場でこの日数以内に続く開催日は 1 つの開催
SHUFFLE_MODE = "rotate"  # 層の中で開催の並びを回す(設計 4 章)
MIN_CELL = 100  # 道悪か良がこれ未満のセルは参考(族に入れない)
N_PERM, N_BOOT, SEED = 2000, 2000, 0
FIT_SEEDS = tuple(range(30))
JOCKEY_MIN, JOCKEY_MIN_HALF = 100, 50
HALF_FROM = "2025-10-01"  # 後半の始まり(塊 2・3)
TIME_MIN_RACES = 30  # 場 × 距離の時計の平均に要るレース数
FRONT_HI, FRONT_LO = 0.67, 0.33
POST_OUT, POST_IN = (6, 7, 8), (1, 2, 3)
AGE_YOUNG, AGE_OLD = 4.0, 7.0
WEIGHT_KG = 1.0
Z_HINT = 2.0
ALPHA = 0.05  # 族の中の偶然の度合い(入れ替えの世界で、族の最大の |z| が自分以上だった割合)の線。設計 4 章
WEAK_RATIO = 2.0  # 行の |z| の上限の見込みが族の線のこの倍に満たない行は「見分ける力が弱い」(月 1 回開催の場など)
F_FRONT, F_TZ, F_TZ_MISS, F_AGE, F_FEMALE, F_WDEV = (nm.FEATURES.index(n) for n in
                                                    ("front", "time_z_best3", "time_missing", "age", "is_female", "weight_dev"))


def col_of(elem: int, resid: int) -> int:
    return N_A + elem * len(RESID) + resid


def col_name(c: int) -> tuple[str, str]:
    """(名前, 残りの種類。a の値は "")。"""
    if c < N_A:
        return A_NAMES[c], ""
    e, t = divmod(c - N_A, len(RESID))
    return ELEMENTS[e], RESID[t]


def family_of(cname: str, row: str, c: int) -> str | None:
    """量(対比か水準 × 行 × 値)の族。数えない組み合わせは None。"""
    if cname in LEVELS:
        return LEVEL_FAMILY if c >= N_A and (c - N_A) // len(RESID) == OWN and row != FLIPPED else None
    if c < N_A:
        return "a" if cname in A_CONTRASTS else None
    return RESID_FAMILY[(c - N_A) % len(RESID)] if cname in BC_CONTRASTS else None


# ---- 馬場の入れ替え ------------------------------------------------------------------------------
@dataclass
class Shuffle:
    """単位 = 場 × 開催(同じ場で間が MEET_GAP_DAYS 日以内に続く開催日のまとまり)、層 = 場 × 年 × 四半期(開催の初日で決める)。
    開催の中の日の並び・日の中のレースの並びを保ったまま移す。動かすのはダートのレースだけ(芝の馬場は元のまま)。
    レースの並び = 動かすレース(場・日付・race_id の順)→ 動かさないレース。"""
    race_ids: list
    raw: np.ndarray  # [A] 動かすレースの馬場の 4 区分の番号(無しは −1)
    fixed_raw: np.ndarray  # [F] 動かさないレースの馬場
    day: np.ndarray  # [A] 開催日(場 × 日)の番号
    pos: np.ndarray  # [A] その日の中の順番
    day_first: np.ndarray  # [D] その日の最初のレースの位置
    day_size: np.ndarray  # [D] その日のレース数
    meet: np.ndarray  # [D] 開催の番号
    day_pos: np.ndarray  # [D] 開催の中の日の順番
    meet_first: np.ndarray  # [K] 開催の最初の日の番号
    meet_size: np.ndarray  # [K] 開催の日数
    stratum: np.ndarray  # [K] 層の番号
    day_keys: list  # [D] (場, 日付)
    stratum_keys: list  # (場, 年, 四半期)

    @classmethod
    def build(cls, races: list[tuple]) -> "Shuffle":
        """races = [(race_id, 日付, 場, 馬場の文字, 動かすか)]。2026-06-30 より後の日付があれば止める。"""
        if any(r[1] > NAR_LIMIT for r in races):
            raise WindowError(f"地方は {NAR_LIMIT} より後を読まない")
        rows = sorted((r for r in races if r[4]), key=lambda r: (r[2], r[1], r[0]))
        fixed = sorted((r for r in races if not r[4]), key=lambda r: (r[2], r[1], r[0]))
        day, pos, dfirst, dsize, dkeys, meet, dpos, mfirst, msize, strat, skeys = [], [], [], [], [], [], [], [], [], [], {}
        prev = None
        for a, (_rid, d, tc, _g, _m) in enumerate(rows):
            if not dkeys or dkeys[-1] != (tc, d):
                o = _date.fromisoformat(d).toordinal()
                if prev is None or prev[0] != tc or o - prev[1] > MEET_GAP_DAYS:
                    mfirst.append(len(dkeys))
                    msize.append(0)
                    strat.append(skeys.setdefault((tc, int(d[:4]), (int(d[5:7]) - 1) // 3), len(skeys)))
                prev = (tc, o)
                dkeys.append((tc, d))
                dfirst.append(a)
                dsize.append(0)
                meet.append(len(mfirst) - 1)
                dpos.append(msize[-1])
                msize[-1] += 1
            day.append(len(dkeys) - 1)
            pos.append(dsize[-1])
            dsize[-1] += 1
        i64 = lambda x: np.array(x, dtype=np.int64)  # noqa: E731
        code = lambda rs: i64([RAW_CODE.get(r[3], -1) for r in rs])  # noqa: E731
        return cls(race_ids=[r[0] for r in rows] + [r[0] for r in fixed], raw=code(rows), fixed_raw=code(fixed), day=i64(day),
                   pos=i64(pos), day_first=i64(dfirst), day_size=i64(dsize), meet=i64(meet), day_pos=i64(dpos),
                   meet_first=i64(mfirst), meet_size=i64(msize), stratum=i64(strat), day_keys=dkeys, stratum_keys=list(skeys))

    @property
    def raw_all(self) -> np.ndarray:
        return np.concatenate([self.raw, self.fixed_raw])

    def identity(self) -> np.ndarray:
        return np.arange(len(self.day_size))

    def donors(self, rng) -> np.ndarray:
        """層の中で開催の馬場を移したときの、馬場を提供する開催日の番号 [D](日数の違う開催どうしは順番の割合で当てる)。
        SHUFFLE_MODE = "rotate": 層の中の開催の並びを、層ごとに 0〜(開催の数 − 1) だけ回す(雨の続き方・集まり方を開催をまたいで保つ)。
        "permute": 層の中で開催をばらばらに並べ替える(物差しの確かめで比べるためだけに残す)。"""
        K = len(self.meet_size)
        if SHUFFLE_MODE == "permute":
            order = np.lexsort((np.arange(K), self.stratum))  # 層ごと・時間の順
            dm = np.empty(K, dtype=np.int64)
            dm[order] = np.lexsort((rng.random(K), self.stratum))
            return self._days_from(dm)
        sizes = np.bincount(self.stratum)
        return self.turned((rng.random(len(sizes)) * sizes).astype(np.int64))

    def turned(self, turn: np.ndarray) -> np.ndarray:
        """層ごとに turn[層] だけ開催の並びを回したときの、馬場を提供する開催日の番号 [D]。"""
        K = len(self.meet_size)
        order = np.lexsort((np.arange(K), self.stratum))  # 層ごと・時間の順
        sizes = np.bincount(self.stratum)
        start = np.cumsum(sizes) - sizes
        s = self.stratum[order]
        dm = np.empty(K, dtype=np.int64)
        dm[order] = order[start[s] + (np.arange(K) - start[s] + turn[s]) % sizes[s]]
        return self._days_from(dm)

    def _days_from(self, dm: np.ndarray) -> np.ndarray:
        src = dm[self.meet]
        return self.meet_first[src] + (self.day_pos * self.meet_size[src]) // self.meet_size[self.meet]

    def distinct_turns(self, keep: np.ndarray) -> np.ndarray:
        """層ごとの「回して出来る違う並び」の数(keep[全レース] のレースの馬場だけを見る。開催が 1 つ・馬場が全部同じなら 1)。"""
        sizes = np.bincount(self.stratum)
        race_strat = self.stratum[self.meet[self.day]]
        out = np.ones(len(sizes), dtype=np.int64)
        for s in np.flatnonzero(sizes >= 2):
            sel = keep[:len(self.raw)] & (race_strat == s)
            if not sel.any():
                continue
            seen = set()
            for r in range(sizes[s]):
                turn = np.zeros(len(sizes), dtype=np.int64)
                turn[s] = r
                seen.add(self.labels(self.turned(turn))[:len(self.raw)][sel].tobytes())
            out[s] = len(seen)
        return out

    def labels(self, donor_day: np.ndarray) -> np.ndarray:
        """提供する日の馬場の並びを、順番の割合で当てた 4 区分の番号(全レース。レース数の違う日どうしでも当たる)。"""
        d = donor_day[self.day]
        moved = self.raw[self.day_first[d] + (self.pos * self.day_size[d]) // self.day_size[self.day]]
        return np.concatenate([moved, self.fixed_raw])


# ---- 同じ馬場の実績(g_own)の作り直し ---------------------------------------------------------------
@dataclass
class Own:
    """馬場の群の並びを替えて g_own を作り直すための組。式は phase306 の GoingHistory(前日までの 365 日・縮小 OWN_K)。"""
    entry_race: np.ndarray  # [E] 評価の行の馬のレース → 全レースの位置(Shuffle の並び)
    pair_entry: np.ndarray  # [P] 馬 → その馬の過去の走
    pair_race: np.ndarray  # [P] 過去の走のレース → 全レースの位置
    pair_fn: np.ndarray  # [P] 過去の走の正規化着順
    n_all: np.ndarray  # [E]
    m_all: np.ndarray  # [E]

    def values(self, grp_all: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """(g_own[E], 今日の群での走の数[E])。grp_all = 全レースの群の番号(無しは −1)。"""
        E = len(self.entry_race)
        today = grp_all[self.entry_race]
        same = ((grp_all[self.pair_race] == today[self.pair_entry]) & (today[self.pair_entry] >= 0)).astype(float)
        n_in = np.bincount(self.pair_entry, weights=same, minlength=E)
        s_in = np.bincount(self.pair_entry, weights=same * self.pair_fn, minlength=E)
        g = np.where((self.n_all > 0) & (today >= 0), (s_in + p.OWN_K * self.m_all) / (n_in + p.OWN_K) - self.m_all, 0.0)
        return g, n_in


def read_runs(conn: sqlite3.Connection, index: dict) -> tuple[list, np.ndarray, np.ndarray, np.ndarray]:
    """nm._iter_races と同じ読み方で、全部の走の(馬・日付の序数・全レースの位置・正規化着順)。"""
    horse, ordn, race, fn = [], [], [], []
    for r, runners in nm._iter_races(conn, nm._races_until(conn, NAR_LIMIT)):
        o, a, head = _date.fromisoformat(r["date"]).toordinal(), index[r["race_id"]], len(runners)
        for e in runners:
            horse.append(e["horse_id"])
            ordn.append(o)
            race.append(a)
            fn.append(nm._finish_norm(e.get("finish_position"), head)[0])
    return horse, np.array(ordn, dtype=np.int64), np.array(race, dtype=np.int64), np.array(fn, dtype=float)


def build_own(runs: tuple, ent_horse: list, ent_ord: np.ndarray, ent_race_all: np.ndarray) -> Own:
    """評価の行の馬ごとに、前日までの 365 日の走(日付の序数が 今日 − 365 以上・今日より前)を組にする。"""
    horse, ordn, race, fn = runs
    codes = {h: k for k, h in enumerate(sorted(set(horse) | set(ent_horse)))}
    key = np.array([codes[h] for h in horse], dtype=np.int64) * 1_000_000 + ordn  # 序数は 74 万台
    order = np.argsort(key, kind="stable")
    eh = np.array([codes[h] for h in ent_horse], dtype=np.int64) * 1_000_000
    lo = np.searchsorted(key[order], eh + ent_ord - nm.WINDOW_DAYS, "left")
    cnt = np.searchsorted(key[order], eh + ent_ord, "left") - lo
    E = len(ent_horse)
    pair_entry = np.repeat(np.arange(E), cnt)
    pr = order[np.repeat(lo, cnt) + np.arange(int(cnt.sum())) - np.repeat(np.cumsum(cnt) - cnt, cnt)]
    s_all = np.bincount(pair_entry, weights=fn[pr], minlength=E)
    return Own(entry_race=ent_race_all, pair_entry=pair_entry, pair_race=race[pr], pair_fn=fn[pr], n_all=cnt.astype(float),
               m_all=s_all / np.maximum(cnt, 1))


# ---- 評価の行の枠組み(結果を使わない部分) ---------------------------------------------------------------
@dataclass
class Frame:
    ev: np.ndarray  # [Re] Data の行の番号(評価の行)
    n: np.ndarray  # [Re] 頭数
    ent_race: np.ndarray  # [E] 評価の行の番号
    ent_slot: np.ndarray  # [E] Data の列の番号
    A: np.ndarray  # [要素, E] bool(「同じ馬場の実績」の行は馬場ごとに作る)
    B: np.ndarray
    strat: np.ndarray  # [Re] 層(場 × 年月)の番号
    S: int
    strat_keys: list  # (場, 年月)
    rows_sign: np.ndarray  # [行, S]
    rows_abs: np.ndarray
    row_names: list
    half: np.ndarray  # [Re] 0 = 前半・1 = 後半
    date_id: np.ndarray  # [Re] 開催日の番号
    n_dates: int
    week_id: np.ndarray  # [Re] 週(土〜金)の番号
    n_weeks: int
    race_all: np.ndarray  # [Re] 全レースの位置(Shuffle の並び)
    track: np.ndarray  # [Re]
    dist: np.ndarray  # [Re]
    shuffle: Shuffle
    own: Own
    jockey: np.ndarray  # [E] 騎手の番号(騎手の無い馬は −1)
    n_jockey: int
    c4: np.ndarray  # [E] 4 角の位置 ÷ 頭数(無ければ nan)
    lead: np.ndarray  # [E] 最初のコーナー先頭
    time: np.ndarray  # [E] 走破時計(無ければ nan)
    odds: np.ndarray  # [E]
    num: np.ndarray  # [E]
    t_lo: float = float("nan")  # g_own の境(良い側 1/3)
    t_hi: float = float("nan")
    meet_strat: np.ndarray | None = None  # [Re] 開催ごとの層の番号(同じ開催の中だけで比べる確かめ用)
    meet_S: int = 0
    meet_rows_sign: np.ndarray | None = None  # [行, 開催]
    meet_rows_abs: np.ndarray | None = None
    fixed_kinds: dict | None = None  # 入れ替えで動かさないレースの(場|芝ダ)ごとの数
    row_bound: np.ndarray | None = None  # [行] |z| の上限の見込み √Σ(層ごとの回して出来る違う並びの数 − 1)
    turns: np.ndarray | None = None  # [入れ替えの層] 回して出来る違う並びの数

    def code(self, raw_all: np.ndarray) -> np.ndarray:
        return raw_all[self.race_all]

    def own_flags(self, grp_all: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        g, n_in = self.own.values(grp_all)
        has = n_in >= 1
        return has & (g <= self.t_lo), has & (g >= self.t_hi)


def third_flags(vals: np.ndarray, valid: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """レースの中の上位 1/3(自分より大きい馬が 有効な頭数 ÷ 3 未満)・下位 1/3。両方に入る馬(同じ値が並ぶ)はどちらにも入れない。"""
    k = int(valid.sum())
    if k < 2:
        z = np.zeros(len(vals), dtype=bool)
        return z, z
    v = vals[valid]
    hi = np.array([bool(ok) and (v > x).sum() < k / 3 for x, ok in zip(vals, valid)])
    lo = np.array([bool(ok) and (v < x).sum() < k / 3 for x, ok in zip(vals, valid)])
    return hi & ~lo, lo & ~hi


def read_extra(conn: sqlite3.Connection) -> dict:
    """race_id → horse_id → (枠番, 馬体重, 騎手, 通過順, 時計)。"""
    out: dict = defaultdict(dict)
    for rid, hid, post, bw, jid, jname, pas, tm in conn.execute(
            "SELECT race_id, horse_id, post_position, body_weight, jockey_id, jockey_name, passing_order, time FROM entries "
            "WHERE horse_id IS NOT NULL"):
        out[rid][hid] = (post, bw, jid or jname, pas, tm)
    return out


def _passing(pas, head: int) -> tuple[float, bool]:
    vals = [x for x in str(pas or "").split("-") if x.strip().isdigit()]
    c4 = nm.last_corner_ratio(pas, head)
    return (float("nan") if c4 is None else c4), bool(vals) and int(vals[0]) == 1


def build_frame(data: p.Data, conn: sqlite3.Connection) -> Frame:
    races = nm._races_until(conn, NAR_LIMIT)
    surf = dict(conn.execute("SELECT race_id, surface FROM races"))
    sh = Shuffle.build([(rid, d, tc or rid[4:6], cond, surf.get(rid) == p.DIRT) for rid, d, tc, _dm, cond, _c, _n in races])
    index = {rid: a for a, rid in enumerate(sh.race_ids)}
    dist_of = {rid: dm for rid, _d, _tc, dm, _cond, _c, _n in races}
    extra = read_extra(conn)
    ev = np.flatnonzero(data.block >= 0)
    n = data.n[ev]
    E = int(n.sum())
    ent_race, ent_slot = np.repeat(np.arange(len(ev)), n), np.concatenate([np.arange(k) for k in n])
    A, B = np.zeros((len(ELEMENTS), E), dtype=bool), np.zeros((len(ELEMENTS), E), dtype=bool)
    c4, lead, tm = np.full(E, np.nan), np.zeros(E, dtype=bool), np.full(E, np.nan)
    jkeys: dict = {}
    jockey, ent_horse = np.full(E, -1, dtype=np.int64), []
    off = 0
    for i, k in zip(ev, n):
        row, sl = data.rows[i], slice(off, off + k)
        ex = [extra[row.race_id].get(h, (None,) * 5) for h in row.keys]
        x = data.X[i, :k]
        post = np.array([e[0] or 0 for e in ex])
        A[0, sl], B[0, sl] = np.isin(post, POST_OUT), np.isin(post, POST_IN)
        A[1, sl], B[1, sl] = x[:, F_FRONT] >= FRONT_HI, x[:, F_FRONT] <= FRONT_LO
        bw = np.array([float(e[1] or 0) for e in ex])
        A[2, sl], B[2, sl] = third_flags(bw, bw > 0)
        A[4, sl], B[4, sl] = third_flags(x[:, F_TZ], x[:, F_TZ_MISS] == 0)
        A[5, sl], B[5, sl] = x[:, F_AGE] <= AGE_YOUNG, x[:, F_AGE] >= AGE_OLD
        A[6, sl], B[6, sl] = x[:, F_FEMALE] == 1, x[:, F_FEMALE] != 1
        A[7, sl], B[7, sl] = x[:, F_WDEV] >= WEIGHT_KG, x[:, F_WDEV] <= -WEIGHT_KG
        fav = min(range(k), key=lambda j: (data.odds[i, j], data.num[i, j]))
        A[8, off + fav] = True
        B[8, sl] = ~A[8, sl]
        for j, e in enumerate(ex):
            c4[off + j], lead[off + j] = _passing(e[3], k)
            tm[off + j] = float(e[4]) if e[4] else np.nan
            if e[2]:
                jockey[off + j] = jkeys.setdefault(e[2], len(jkeys))
        ent_horse += list(row.keys)
        off += k
    track = data.track[ev]
    dates = [data.rows[i].date for i in ev]
    skeys = sorted({(t, d[:7]) for t, d in zip(track, dates)})
    sidx = {k: s for s, k in enumerate(skeys)}
    present = {k[0] for k in skeys}
    codes = [t for t in p.TRACKS if t in present] + sorted(present - set(p.TRACKS))
    names = [p.TRACKS.get(t, t) for t in codes] + list(POOLED)

    def row_weights(tracks_of_strata: list) -> tuple[np.ndarray, np.ndarray]:
        """行 × 層の重み(その行に入る層は 1。「速い側 − かかる側」の行だけ、かかる 4 場の符号を逆)。"""
        ab, sg = np.zeros((len(names), len(tracks_of_strata))), np.zeros((len(names), len(tracks_of_strata)))
        for s, t in enumerate(tracks_of_strata):
            slow = t in p.SLOW_WHEN_WET
            for r, on, sign in ((codes.index(t), True, 1.0), (len(codes), True, 1.0), (len(codes) + 1, not slow, 1.0),
                                (len(codes) + 2, slow, 1.0), (len(codes) + 3, True, -1.0 if slow else 1.0)):
                if on:
                    ab[r, s], sg[r, s] = 1.0, sign
        return ab, sg

    rows_abs, rows_sign = row_weights([t for t, _m in skeys])
    race_all = np.array([index[data.rows[i].race_id] for i in ev], dtype=np.int64)
    if (race_all >= len(sh.raw)).any():
        raise RuntimeError("評価の行に、入れ替えで動かさないレース(ダート以外)がある")
    meets, meet_strat = np.unique(sh.meet[sh.day[race_all]], return_inverse=True)  # 評価の行のある開催
    meet_abs, meet_sign = row_weights([sh.day_keys[sh.meet_first[m]][0] for m in meets])
    kinds: dict = defaultdict(int)
    for rid, _d, tc, _dm, _cond, _c, _n in races:
        if surf.get(rid) != p.DIRT:
            kinds[f"{p.TRACKS.get(tc or rid[4:6], tc or rid[4:6])}|{surf.get(rid)}"] += 1
    # 行ごとの |z| の上限の見込み = √Σ(層ごとの回して出来る違う並びの数 − 1)(評価の行の馬場だけを見る。設計 4 章)
    keep = np.zeros(len(sh.raw) + len(sh.fixed_raw), dtype=bool)
    keep[race_all] = True
    turns = sh.distinct_turns(keep)
    venue_of = np.array([k[0] for k in sh.stratum_keys])
    slow_set = set(p.SLOW_WHEN_WET)
    row_venues = [[t] for t in codes] + [codes, [t for t in codes if t not in slow_set], [t for t in codes if t in slow_set], codes]
    row_bound = np.array([float(np.sqrt((turns[np.isin(venue_of, vs)] - 1).sum())) for vs in row_venues])
    ords = np.array([_date.fromisoformat(d).toordinal() for d in dates], dtype=np.int64)
    weeks, week_id = np.unique((ords + 1) // 7, return_inverse=True)  # 土曜から金曜を 1 つの週にする
    own = build_own(read_runs(conn, index), ent_horse, ords[ent_race], race_all[ent_race])
    return Frame(ev=ev, n=n, ent_race=ent_race, ent_slot=ent_slot, A=A, B=B,
                 strat=np.array([sidx[(t, d[:7])] for t, d in zip(track, dates)]), S=len(skeys), strat_keys=skeys,
                 rows_sign=rows_sign, rows_abs=rows_abs, row_names=names, half=np.array([int(d >= HALF_FROM) for d in dates]),
                 date_id=data.date_id[ev], n_dates=data.n_dates, week_id=week_id, n_weeks=len(weeks), race_all=race_all, track=track,
                 dist=np.array([dist_of.get(data.rows[i].race_id) or 0 for i in ev], dtype=float), shuffle=sh, own=own,
                 jockey=jockey, n_jockey=len(jkeys), c4=c4, lead=lead, time=tm, odds=data.odds[ev][ent_race, ent_slot],
                 num=data.num[ev][ent_race, ent_slot], meet_strat=meet_strat, meet_S=len(meets), meet_rows_sign=meet_sign,
                 meet_rows_abs=meet_abs, fixed_kinds=dict(kinds), row_bound=row_bound, turns=turns)


def own_thresholds(fr: Frame) -> tuple[float, float]:
    """g_own の境: 実際の馬場で、今日の群で走ったことのある馬の 1/3・2/3 の点(小さい = 良い)。"""
    g, n_in = fr.own.values(GRP_OF_RAW[fr.shuffle.raw_all])
    lo, hi = np.quantile(g[n_in >= 1], [1 / 3, 2 / 3])
    return float(lo), float(hi)


# ---- 値(レースごと) ----------------------------------------------------------------------------
def ab_diff(fr: Frame, r: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """レースの中の(A の馬の平均 − B の馬の平均)。どちらかがいないレースは nan。"""
    Re = len(fr.ev)
    na, nb = np.bincount(fr.ent_race, weights=a, minlength=Re), np.bincount(fr.ent_race, weights=b, minlength=Re)
    sa, sb = np.bincount(fr.ent_race, weights=r * a, minlength=Re), np.bincount(fr.ent_race, weights=r * b, minlength=Re)
    ok = (na > 0) & (nb > 0)
    return np.where(ok, sa / np.where(ok, na, 1.0) - sb / np.where(ok, nb, 1.0), np.nan)


def a_available(fr: Frame) -> np.ndarray:
    """a の 5 値があるか [Re, 5](0 か nan)。着順は読まない(counts 用。時計は「誰かの時計がある」で数える)。"""
    Re = len(fr.ev)
    out = np.zeros((Re, N_A))
    has_t = (np.bincount(fr.ent_race, weights=np.isfinite(fr.time), minlength=Re) > 0) & (fr.dist > 0)
    cell: dict = defaultdict(list)
    for r in np.flatnonzero(has_t):
        cell[(fr.track[r], fr.dist[r])].append(r)
    ok = np.zeros(Re, dtype=bool)
    for idx in cell.values():
        if len(idx) >= TIME_MIN_RACES:
            ok[idx] = True
    out[~ok, 0] = np.nan
    out[~np.isfinite(ab_diff(fr, np.zeros(len(fr.ent_race)), (fr.c4 <= FRONT_LO).astype(float), (fr.c4 >= FRONT_HI).astype(float))), 1] = np.nan
    out[np.bincount(fr.ent_race, weights=fr.lead, minlength=Re) == 0, 2] = np.nan
    return out


def a_values(fr: Frame, fin: np.ndarray) -> np.ndarray:
    """a の 5 値 [Re, 5]。fin[E] = 着順(中止は 99)。"""
    Re = len(fr.ev)
    y = (fin <= 3).astype(float)
    raw = y - 3.0 / fr.n[fr.ent_race]
    out = np.full((Re, N_A), np.nan)
    win = fin == 1
    wt = np.full(Re, np.inf)
    np.minimum.at(wt, fr.ent_race[win & np.isfinite(fr.time)], fr.time[win & np.isfinite(fr.time)])
    ok = np.isfinite(wt) & (fr.dist > 0)
    cell: dict = defaultdict(list)
    for r in np.flatnonzero(ok):
        cell[(fr.track[r], fr.dist[r])].append(r)
    for idx in cell.values():
        if len(idx) >= TIME_MIN_RACES:
            idx = np.array(idx)
            out[idx, 0] = (wt[idx] - wt[idx].mean()) / fr.dist[idx] * 1000.0
    out[:, 1] = ab_diff(fr, raw, (fr.c4 <= FRONT_LO).astype(float), (fr.c4 >= FRONT_HI).astype(float))
    nl = np.bincount(fr.ent_race, weights=fr.lead, minlength=Re)
    out[:, 2] = np.where(nl > 0, np.bincount(fr.ent_race, weights=y * fr.lead, minlength=Re) / np.maximum(nl, 1), np.nan)
    out[:, 3] = np.bincount(fr.ent_race, weights=y * fr.A[8], minlength=Re)
    wo, wn = np.full(Re, np.inf), np.full(Re, np.inf)
    key = fr.num.astype(float)
    np.minimum.at(wn, fr.ent_race[win], key[win])  # 同着なら馬番の小さい方を勝ち馬にする
    is_w = win & (key == wn[fr.ent_race])
    wo[fr.ent_race[is_w]] = fr.odds[is_w]
    better = (fr.odds < wo[fr.ent_race]) | ((fr.odds == wo[fr.ent_race]) & (key < wn[fr.ent_race]))
    out[:, 4] = np.where(np.isfinite(wo), (1 + np.bincount(fr.ent_race, weights=better, minlength=Re) >= 4).astype(float), np.nan)
    return out


def race_values(fr: Frame, resid: np.ndarray, avals: np.ndarray, grp_all: np.ndarray) -> np.ndarray:
    """V[Re, 列] = a の 5 値 + 要素 9 × 残り 4 種(レースの中の A − B)。「同じ馬場の実績」は grp_all の馬場で A・B を作る。"""
    V = np.full((len(fr.ev), N_COL), np.nan)
    V[:, :N_A] = avals
    a4, b4 = fr.own_flags(grp_all)
    for e in range(len(ELEMENTS)):
        a, b = (a4, b4) if e == OWN else (fr.A[e], fr.B[e])
        for t in range(len(RESID)):
            V[:, col_of(e, t)] = ab_diff(fr, resid[t], a.astype(float), b.astype(float))
    return V


# ---- 量(層の中の差・水準) ------------------------------------------------------------------------
def cell_sums(V0: np.ndarray, W: np.ndarray, cell: np.ndarray, n_cell: int, weight: np.ndarray | None = None):
    """層 × 4 区分ごとの和と数 [n_cell, M]。cell < 0 のレースは入れない。"""
    keep = np.flatnonzero(cell >= 0)
    w = np.ones(len(keep)) if weight is None else weight[keep]
    Z = sparse.csr_matrix((w, (cell[keep], keep)), shape=(n_cell, len(cell)))
    return Z @ V0, Z @ W


def contrast_stats(S: int, rows_sign: np.ndarray, rows_abs: np.ndarray, sums: np.ndarray, cnts: np.ndarray):
    """全部の量 T[対比と水準, 行, M](割合のまま)と、使ったレース数(道悪・良。水準は両方とも同じ数)。
    対比 = 層の中の(道悪の平均 − 良の平均)を層の道悪の数で重み付け。どちらかの側が無い層は外す(phase306 の strat_diff と同じ式)。
    水準 = その行のレースの値の平均(全部の日・道悪の日)。"""
    M = sums.shape[1]
    s, c = sums.reshape(S, 4, M), cnts.reshape(S, 4, M)
    T, N1, N0, F = [], [], [], []
    for codes in CONTRASTS.values():
        s1, n1, s0, n0 = s[:, codes].sum(1), c[:, codes].sum(1), s[:, 0], c[:, 0]
        ok = (n1 > 0) & (n0 > 0)
        diff = np.where(ok, s1 / np.where(ok, n1, 1.0) - s0 / np.where(ok, n0, 1.0), 0.0)
        w = np.where(ok, n1, 0.0)
        den = rows_abs @ w
        T.append(np.where(den > 0, (rows_sign @ (w * diff)) / np.where(den > 0, den, 1.0), np.nan))
        N1.append(den)
        N0.append(rows_abs @ np.where(ok, n0, 0.0))
        # 並びによる分散の倍率(レースの値のばらつきが同じと見たとき): Σ w²(1/道悪の数 + 1/良の数) ÷ (Σ w)²
        v = np.where(ok, w * w * (1.0 / np.where(ok, n1, 1.0) + 1.0 / np.where(ok, n0, 1.0)), 0.0)
        F.append(np.where(den > 0, (rows_abs @ v) / np.where(den > 0, den * den, 1.0), np.nan))
    for codes in LEVELS.values():
        den = rows_abs @ c[:, codes].sum(1)
        T.append(np.where(den > 0, (rows_abs @ s[:, codes].sum(1)) / np.where(den > 0, den, 1.0), np.nan))
        N1.append(den)
        N0.append(den)
        F.append(np.where(den > 0, 1.0 / np.where(den > 0, den, 1.0), np.nan))
    return np.stack(T), np.stack(N1), np.stack(N0), np.stack(F)


def stats_of(fr: Frame, V0: np.ndarray, W: np.ndarray, code: np.ndarray, weight: np.ndarray | None = None, by_meet: bool = False):
    """量。層は 場 × 年月。by_meet = True なら層を開催にする(同じ開催の中の道悪の日と良の日だけを比べる確かめ)。"""
    strat, S, sg, ab = (fr.meet_strat, fr.meet_S, fr.meet_rows_sign, fr.meet_rows_abs) if by_meet else (fr.strat, fr.S, fr.rows_sign, fr.rows_abs)
    cell = np.where(code >= 0, strat * 4 + code, -1)
    return contrast_stats(S, sg, ab, *cell_sums(V0, W, cell, S * 4, weight))


def jockey_sets(fr: Frame, code: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """実際の馬場で、道悪・良とも JOCKEY_MIN 騎乗以上の騎手と、そのうち前半・後半とも各 JOCKEY_MIN_HALF 以上の騎手。"""
    grp = GRP_OF_RAW[code][fr.ent_race]
    j, h = fr.jockey, fr.half[fr.ent_race]
    ok = j >= 0
    cnt = lambda m: np.bincount(j[ok & m], minlength=fr.n_jockey)  # noqa: E731
    main = (cnt(grp >= 1) >= JOCKEY_MIN) & (cnt(grp == 0) >= JOCKEY_MIN)
    halves = main.copy()
    for k in (0, 1):
        halves &= (cnt((grp >= 1) & (h == k)) >= JOCKEY_MIN_HALF) & (cnt((grp == 0) & (h == k)) >= JOCKEY_MIN_HALF)
    return main, halves


def jockey_stats(fr: Frame, resid: np.ndarray, code: np.ndarray, main: np.ndarray, halves: np.ndarray) -> np.ndarray:
    """[残り 3 種, 2] = 騎手ごとの(道悪 − 良)の残りの差 d の、ばらつき(Σ w d² ÷ Σ w、pt²)と、前半・後半の d の重み付きの相関。"""
    grp = GRP_OF_RAW[code][fr.ent_race]
    j, h = fr.jockey, fr.half[fr.ent_race]
    ok = j >= 0
    J = fr.n_jockey

    def diff(r, m):
        sel_w, sel_g = ok & m & (grp >= 1), ok & m & (grp == 0)
        nw, ng = np.bincount(j[sel_w], minlength=J).astype(float), np.bincount(j[sel_g], minlength=J).astype(float)
        both = (nw > 0) & (ng > 0)
        d = np.where(both, np.bincount(j[sel_w], weights=r[sel_w], minlength=J) / np.maximum(nw, 1)
                     - np.bincount(j[sel_g], weights=r[sel_g], minlength=J) / np.maximum(ng, 1), 0.0)
        return d, np.where(both, nw * ng / np.maximum(nw + ng, 1), 0.0)

    out = np.full((3, 2), np.nan)
    every = np.ones(len(j), dtype=bool)
    for t in range(3):
        d, w = diff(resid[t], every)
        w = w * main
        if w.sum() > 0:
            out[t, 0] = float((w * d * d).sum() / w.sum()) * 1e4
        (d1, w1), (d2, w2) = diff(resid[t], h == 0), diff(resid[t], h == 1)
        ww = np.minimum(w1, w2) * halves
        if (ww > 0).sum() >= 3:
            m1, m2 = (ww * d1).sum() / ww.sum(), (ww * d2).sum() / ww.sum()
            v1, v2 = (ww * (d1 - m1) ** 2).sum(), (ww * (d2 - m2) ** 2).sum()
            if v1 > 0 and v2 > 0:
                out[t, 1] = float((ww * (d1 - m1) * (d2 - m2)).sum() / np.sqrt(v1 * v2))
    return out


# ---- a・b・c・騎手の全部 ----------------------------------------------------------------------------
def _boot(fr: Frame, V0: np.ndarray, W: np.ndarray, code: np.ndarray, block: np.ndarray, n_block: int, n_boot: int, seed: int):
    M = np.random.default_rng(seed).multinomial(n_block, np.full(n_block, 1.0 / n_block), size=n_boot)
    return np.stack([stats_of(fr, V0, W, code, M[b, block].astype(float))[0] for b in range(n_boot)]).astype(np.float32)


def analyze(fr: Frame, resid: np.ndarray, avals: np.ndarray, n_perm: int = N_PERM, n_boot: int = N_BOOT, seed: int = SEED,
            log=print) -> dict:
    """実際の馬場での量・区間(週のブロック。診断に開催日のブロックも)・前後半と、馬場を入れ替えた n_perm 回の量。"""
    sh = fr.shuffle
    raw = sh.raw_all
    code = fr.code(raw)
    V = race_values(fr, resid, avals, GRP_OF_RAW[raw])
    V0, W = np.nan_to_num(V), np.isfinite(V).astype(float)
    T, N1, N0, F = stats_of(fr, V0, W, code)  # F = 並びの分散の倍率(z の作りに使う。設計 4 章)
    T_meet, M1, _M0, _F = stats_of(fr, V0, W, code, by_meet=True)  # 同じ開催の中の道悪の日と良の日だけを比べた量
    halves = [stats_of(fr, V0, W, np.where(fr.half == k, code, -1))[0] for k in (0, 1)]
    boots = _boot(fr, V0, W, code, fr.week_id, fr.n_weeks, n_boot, seed)
    boots_day = _boot(fr, V0, W, code, fr.date_id, fr.n_dates, n_boot, seed)
    jmain, jhalf = jockey_sets(fr, code)
    J = jockey_stats(fr, resid, code, jmain, jhalf)
    log(f"  実際の馬場の量と区間まで({n_boot} 回 × 2)")
    rng = np.random.default_rng(seed)
    perm = np.zeros((n_perm,) + T.shape, dtype=np.float32)
    perm_F = np.zeros((n_perm,) + T.shape, dtype=np.float32)  # 入れ替えのたびの並びの分散の倍率
    perm_h = np.zeros((n_perm, 2) + T.shape, dtype=np.float32)  # 前半・後半それぞれの入れ替えの量
    jperm = np.zeros((n_perm,) + J.shape)
    V0p, Wp = V0.copy(), W.copy()
    changed = 0.0
    for b in range(n_perm):
        raw_b = sh.labels(sh.donors(rng))
        code_b = fr.code(raw_b)
        a4, b4 = fr.own_flags(GRP_OF_RAW[raw_b])
        for t in range(len(RESID)):
            v = ab_diff(fr, resid[t], a4.astype(float), b4.astype(float))
            V0p[:, col_of(OWN, t)], Wp[:, col_of(OWN, t)] = np.nan_to_num(v), np.isfinite(v)
        Tb, _n1, _n0, Fb = stats_of(fr, V0p, Wp, code_b)
        perm[b], perm_F[b] = Tb, Fb
        for k in (0, 1):
            perm_h[b, k] = stats_of(fr, V0p, Wp, np.where(fr.half == k, code_b, -1))[0]
        jperm[b] = jockey_stats(fr, resid, code_b, jmain, jhalf)
        changed += float((GRP_OF_RAW[code_b] != GRP_OF_RAW[code]).mean())
        if (b + 1) % 500 == 0:
            log(f"  入れ替え {b + 1}/{n_perm}")
    return {"T": T, "F": F, "N1": N1, "N0": N0, "T_meet": T_meet, "M1": M1, "halves": halves, "boots": boots, "boots_day": boots_day,
            "perm": perm, "perm_F": perm_F, "perm_h": perm_h, "jockey": J, "jockey_perm": jperm,
            "jockey_n": [int(jmain.sum()), int(jhalf.sum())], "changed_share": changed / max(n_perm, 1)}


def zscores(T: np.ndarray, F: np.ndarray, perm: np.ndarray, perm_F: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(z, 入れ替えのたびの z, 入れ替えの平均 mu)。設計 4 章。
    先に元の単位で入れ替えの平均 mu を引き、並びごとの分散の倍率で割る: u = (T − mu) ÷ √F(本当の並びも入れ替えた並びも同じ式)。
    その後、入れ替えの u の平均とばらつきで z にする。割ってから平均を引くと、mu が 0 でない量で z がずれ、向きと逆になりうる。"""
    with np.errstate(invalid="ignore", divide="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        mu = np.nanmean(perm, axis=0)
        u, ub = (T - mu) / np.sqrt(F), (perm - mu[None]) / np.sqrt(perm_F)
        mu_u, sd_u = np.nanmean(ub, axis=0), np.nanstd(ub, axis=0)
    ok = np.isfinite(sd_u) & (sd_u > 0) & np.isfinite(u)
    z = np.where(ok, (u - mu_u) / np.where(ok, sd_u, 1.0), np.nan)
    zp = np.where(ok[None], (ub - mu_u[None]) / np.where(ok, sd_u, 1.0)[None], np.nan)
    return z, zp, mu


def family_p(mx_sorted: np.ndarray, zabs) -> np.ndarray:
    """族の中の偶然の度合い = (入れ替えの世界で族の最大の |z| が自分以上だった回数 + 1)÷(回数 + 1)。同じ値のかたまりは「以上」に数える。"""
    n = len(mx_sorted)
    return (1 + n - np.searchsorted(mx_sorted, zabs, side="left")) / (n + 1)


def line_at(mx_sorted: np.ndarray, alpha: float) -> float | None:
    """偶然の度合いが alpha 以下になる |z| の境(これより大きい |z| が通る)。回数が足りず誰も通れないなら None。"""
    n = len(mx_sorted)
    k = int(np.floor(alpha * (n + 1))) - 1  # 許される「自分以上」の回数
    return float(mx_sorted[n - 1 - k]) if 0 <= k < n else None


def summarize(fr: Frame, an: dict) -> dict:
    """z・族の線・読み(設計 4 章)。"""
    T, perm = an["T"], an["perm"].astype(float)
    z, zp, mu = zscores(T, an["F"], perm, an["perm_F"].astype(float))
    with np.errstate(invalid="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        mu_h = np.nanmean(an["perm_h"].astype(float), axis=0)  # [前半・後半, 対比と水準, 行, M]
    okz = np.isfinite(z)
    with np.errstate(invalid="ignore"):
        lo, hi = np.nanpercentile(an["boots"].astype(float), [2.5, 97.5], axis=0)
        dlo, dhi = np.nanpercentile(an["boots_day"].astype(float), [2.5, 97.5], axis=0)
    fam_of = np.empty(T.shape, dtype=object)
    for ci, cname in enumerate(C_NAMES):
        for ri, row in enumerate(fr.row_names):
            for col in range(N_COL):
                fam_of[ci, ri, col] = family_of(cname, row, col)
    enough = (an["N1"] >= MIN_CELL) & (an["N0"] >= MIN_CELL) & okz
    lines, stats, fam_max = {}, [], {}
    in_any = np.zeros(T.shape, dtype=bool)
    for fam in (*FAMILIES, ALL_FAMILIES):  # 最後は全部の族をまとめた線(族が 6 つあるので、どこかで越える偶然も数える)
        m, n_all = ((fam_of == fam) & enough, int((fam_of == fam).sum())) if fam != ALL_FAMILIES else (in_any, int((fam_of != None).sum()))  # noqa: E711
        in_any |= m
        zz = np.nan_to_num(np.abs(np.where(m[None], zp, 0.0))).reshape(len(zp), -1)
        ge2 = (zz >= Z_HINT).sum(1)
        fam_max[fam] = np.sort(zz.max(1))  # 入れ替えごとの族の最大の |z|
        with np.errstate(invalid="ignore", divide="ignore"):
            ratio = (hi - lo)[m] / (dhi - dlo)[m]
        lines[fam] = {"line": line_at(fam_max[fam], ALPHA) if m.any() else None, "n_stats": int(m.sum()),
                      "n_all": n_all, "obs_ge2": int((np.abs(np.nan_to_num(z))[m] >= Z_HINT).sum()),
                      "perm_ge2_mean": float(ge2.mean()), "perm_ge2_p95": float(np.percentile(ge2, 95)),
                      "ci_width_week_over_day_median": float(np.nanmedian(ratio)) if m.any() and np.isfinite(ratio).any() else None,
                      "min_p_same": None}
    for ci, cname in enumerate(C_NAMES):
        for ri, row in enumerate(fr.row_names):
            for col in range(N_COL):
                fam = fam_of[ci, ri, col]
                if fam is None:
                    continue
                sc = SCALE[col]
                est, h1, h2 = T[ci, ri, col], an["halves"][0][ci, ri, col], an["halves"][1][ci, ri, col]
                # 向きは「入れ替えの平均からのずれ」で読む(入れ替えても残る分 = 馬場と関係のない分を引く。前半・後半はそれぞれの平均と比べる)
                d0, d1, d2 = est - mu[ci, ri, col], h1 - mu_h[0, ci, ri, col], h2 - mu_h[1, ci, ri, col]
                zv = z[ci, ri, col]
                same = bool(np.isfinite(d0) and np.isfinite(d1) and np.isfinite(d2) and np.isfinite(zv) and d0 != 0
                            and np.sign(d1) == np.sign(d2) == np.sign(d0) == np.sign(zv))  # 前後半と z の向きも量の向きと同じ
                # 同じ開催の中の道悪の日と良の日だけを比べても同じ向きか(並べるだけで、読みの条件にはしない。水準には無い)
                em = an["T_meet"][ci, ri, col]
                in_meet = None if cname in LEVELS else bool(np.isfinite(em) and np.isfinite(d0) and np.sign(em) == np.sign(d0))
                ok = bool(enough[ci, ri, col])
                pf = float(family_p(fam_max[fam], abs(zv))) if ok else None  # 族の中の偶然の度合い
                pa = float(family_p(fam_max[ALL_FAMILIES], abs(zv))) if ok else None  # 全部の族をまとめた偶然の度合い
                line = lines[fam]["line"]
                can = bool(ok and line is not None and fr.row_bound[ri] > line)  # 開催の数から見て、線を越えうる行か(線は越えて初めて通る)
                weak = bool(ok and line is not None and fr.row_bound[ri] < WEAK_RATIO * line)  # 届いても見分ける力が弱い行
                if not ok:
                    reading = "参考"
                elif pf <= ALPHA and same:
                    reading = "偶然では出にくい"
                elif abs(zv) >= Z_HINT:
                    reading = "手掛かり"
                elif not can:
                    reading = "並びが足りず読めない"  # 開催の数が少なく、どんな並びでも線に届かない行
                else:
                    reading = "確認できない"
                for key, pv in ((fam, pf), (ALL_FAMILIES, pa)):  # 向きのそろった量の中で一番小さい偶然の度合い(物差しの確かめに使う)
                    if ok and same and (lines[key]["min_p_same"] is None or pv < lines[key]["min_p_same"]):
                        lines[key]["min_p_same"] = pv
                f = lambda v: None if not np.isfinite(v) else round(float(v) * sc, 4)  # noqa: E731
                name, rname = col_name(col)
                stats.append({"family": fam, "name": name, "resid": rname, "contrast": cname, "row": row, "est": f(est),
                              "ci95": [f(lo[ci, ri, col]), f(hi[ci, ri, col])], "shuffle_mean": f(mu[ci, ri, col]),
                              "z": None if not np.isfinite(zv) else round(float(zv), 3),
                              "n1": int(an["N1"][ci, ri, col]), "n0": int(an["N0"][ci, ri, col]), "h1": f(h1), "h2": f(h2),
                              "same_sign": same, "within_meet": None if cname in LEVELS else f(em),
                              "within_meet_n1": None if cname in LEVELS else int(an["M1"][ci, ri, col]), "within_meet_same": in_meet,
                              "reading": reading, "p_family": pf, "p_all": pa, "can_reach_line": can,
                              "row_bound": round(float(fr.row_bound[ri]), 3), "weak_power": weak,
                              "over_all_line": bool(reading == "偶然では出にくい" and pa is not None and pa <= ALPHA)})
    jock = {}
    for t in range(3):
        for k, sname in enumerate(("ばらつき", "前後半の一致")):
            obs, col = an["jockey"][t, k], an["jockey_perm"][:, t, k]
            col = col[np.isfinite(col)]
            ok = bool(np.isfinite(obs) and len(col) > 1 and col.std() > 0)
            jock[f"{sname}|{RESID[t]}"] = {"obs": float(obs) if np.isfinite(obs) else None, "perm_mean": float(col.mean()) if len(col) else None,
                                           "z": float((obs - col.mean()) / col.std()) if ok else None,
                                           "perm_ge_share": float((col >= obs).mean()) if ok else None}
    return {"lines": lines, "stats": stats, "jockey": {"riders": an["jockey_n"], "stats": jock},
            "changed_share": an["changed_share"], "n_reported": len(stats) + len(jock), "decision_families": list(DECISION)}


def plain_tables(fr: Frame, y: np.ndarray, avals: np.ndarray) -> dict:
    """表(区間なし・読みには使わない): 要素ごとの A・B の 3着内率を 場 × 群で、a の値を 場 × 4 区分で。"""
    raw = fr.shuffle.raw_all
    code = fr.code(raw)
    grp = GRP_OF_RAW[code]
    a4, b4 = fr.own_flags(GRP_OF_RAW[raw])
    out: dict = {"elements": {}, "a": {}}
    venues = [(p.TRACKS.get(t, t), fr.track == t) for t in p.TRACKS if (fr.track == t).any()] + [("全場", np.ones(len(fr.ev), dtype=bool))]
    for e, ename in enumerate(ELEMENTS):
        a, b = (a4, b4) if e == OWN else (fr.A[e], fr.B[e])
        for vname, vm in venues:
            for g, gname in enumerate(p.GROUPS):
                m = (vm & (grp == g))[fr.ent_race]
                na, nb = int((m & a).sum()), int((m & b).sum())
                out["elements"].setdefault(ename, {}).setdefault(vname, {})[gname] = {
                    "A": float(y[m & a].mean()) if na else None, "B": float(y[m & b].mean()) if nb else None, "nA": na, "nB": nb}
    for vname, vm in venues:
        for k, gname in enumerate(RAW):
            m = vm & (code == k)
            with np.errstate(invalid="ignore"):
                out["a"].setdefault(vname, {})[gname] = {"races": int(m.sum()), **{
                    nme: (None if not np.isfinite(avals[m, c]).any() else float(np.nanmean(avals[m, c]))) for c, nme in enumerate(A_NAMES)}}
    return out


# ---- 見込み(今の予想・市場) ----------------------------------------------------------------------
def model_p3(data: p.Data, art, iso: dict | None) -> np.ndarray:
    """今の予想の 3着内率(全頭)。phase306 の production と同じ呼び方(nar_v1 + 表示の補正の最新版)。"""
    model = ConditionalLogit(**art.model)
    tau = art.calibration.get("tau", 1.0)
    out = np.full(data.mask.shape, np.nan)
    for i in np.flatnonzero(data.block >= 0):
        k = data.n[i]
        x = data.X[i, :k]
        w = nm.apply_tau(model.win_probabilities(x), tau)
        t2, t3 = nm.finish_probs(w, art.calibration, x)
        if iso is not None:
            t2, t3 = nar_display.apply_top3_display(w, t2, t3, iso)
        out[i, :k] = np.asarray(t3, dtype=float)
    return out


def market_p3(data: p.Data, real: p.Outcome) -> tuple[np.ndarray, dict]:
    """確定単勝からの 3着内の見込み(本番と同じ式の直し 4 個を評価の行で当てる)。"""
    ev = data.block >= 0
    q = np.where(data.mask, np.exp(data.logq), 0.0)
    cal = p.fit_calibration(q[ev], data.mask[ev], real.act2[ev], real.act3[ev])
    out = np.full(data.mask.shape, np.nan)
    out[ev] = p.top3_logistic(*p.harville_top23(q[ev], data.mask[ev], cal["lam2"], cal["lam3"]), data.mask[ev], cal["a"], cal["b"])
    return out, cal


def residuals(fr: Frame, data: p.Data, real: p.Outcome, p3_model: np.ndarray, p3_market: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(残り [4, E] = 実際・市場との差・予想との差・市場の見込み、着順 [E])。実際 = 市場との差 + 市場の見込み。"""
    i, j = fr.ev[fr.ent_race], fr.ent_slot
    y, base = real.act3[i, j].astype(float), 3.0 / fr.n[fr.ent_race]
    return np.stack([y - base, y - p3_market[i, j], y - p3_model[i, j], p3_market[i, j] - base]), data.fin[i, j]


# ---- 守り -----------------------------------------------------------------------------------------
def code_hashes() -> dict:
    return {str(f.relative_to(ROOT)).replace("\\", "/"): p._sha(f) for f in CODE_FILES}


def git_dirty() -> bool:
    try:
        paths = [str(f.relative_to(ROOT)).replace("\\", "/") for f in CODE_FILES]
        return bool(subprocess.run(["git", "status", "--porcelain", "--", *paths], cwd=ROOT, capture_output=True, text=True,
                                   check=True).stdout.strip())
    except (OSError, subprocess.CalledProcessError):
        return True


def ledger_guard(text: str) -> None:
    at6 = text.find(p.LEDGER_CH6)
    n_all, n6 = text.count(LEDGER_MARK), (text[at6:].count(LEDGER_MARK) if at6 >= 0 else 0)
    if n_all != 1 or n6 != 1:
        raise SystemExit(f"台帳 6 章に「{LEDGER_MARK}」がちょうど 1 つでない(6 章 {n6}・全体 {n_all})")


def frame_hashes(fr: Frame) -> dict:
    """枠組みの指紋: 入れ替えの単位と馬場・要素の A・B・騎手・g_own の境。"""
    sh = fr.shuffle
    h = hashlib.sha256()
    for arr in (sh.raw, sh.fixed_raw, sh.day, sh.meet, sh.stratum, fr.race_all, fr.strat, fr.meet_strat, np.packbits(fr.A), np.packbits(fr.B),
                fr.jockey):
        h.update(np.ascontiguousarray(arr).tobytes())
    h.update(json.dumps([round(fr.t_lo, 12), round(fr.t_hi, 12), SHUFFLE_MODE, MEET_GAP_DAYS]).encode())
    return {"frame_sha256": h.hexdigest()}


def run_ready(out_dir: Path, name: str, ledger_text: str, counts: dict, now: dict) -> None:
    """run・shuffle-fit の前の守り: 開始の行がちょうど 1 つ・出力がまだ無い・counts の時点と件数・入力・コードが同じ。"""
    if (out_dir / f"{name}_started.json").exists() or (out_dir / f"{name}.json").exists():
        raise SystemExit(f"{name}_started.json か {name}.json が既にある(1 回だけ)")
    ledger_guard(ledger_text)
    for key in ("race_id_sha256", "block_counts", "frame_sha256", "code_sha256"):
        if counts.get(key) != now.get(key):
            raise SystemExit(f"counts の時点と違う: {key}")


def check_p306(data: p.Data, p306_counts: Path | None) -> dict:
    """行・G・使うコードと設定が phase306 の counts の時点と同じ(違えば phase306 の数字を作り直せないので、動かす前に止める)。"""
    now = {**p.data_hashes(data), "code_sha256": p.code_hashes()}
    if p306_counts is not None:
        old = json.loads(p306_counts.read_text(encoding="utf-8"))
        for key in ("race_id_sha256", "block_counts", "g_sha256", "code_sha256"):
            if old.get(key) != now[key]:
                raise SystemExit(f"phase306 の counts の時点と違う: {key}")
    return {"skipped": p306_counts is None, **{k: now[k] for k in ("race_id_sha256", "block_counts", "g_sha256")}}


def identity_G(db: Path, fr: Frame, data: p.Data) -> float:
    """馬場を書き換えない G が phase306 の G と合うこと(d の書き換えの道の確かめ。着順と馬場は突き合わせない)。"""
    diff = float(np.abs(shuffled_G(db, fr.shuffle, fr.shuffle.raw_all, data) - data.G).max())
    if diff > 1e-12:
        raise RuntimeError(f"馬場を書き換えない G が phase306 の G と合わない: {diff:.2e}")
    return diff


def self_checks(fr: Frame, data: p.Data, seed: int = 12345) -> dict:
    """結果を使わない確かめ: g_own が phase306 の G と合う・量の式と区間が strat_diff と合う(乱数の値)・恒等の入れ替えで元に戻る。"""
    sh = fr.shuffle
    raw = sh.raw_all
    g, _ = fr.own.values(GRP_OF_RAW[raw])
    d_own = float(np.abs(g - data.G[fr.ev][fr.ent_race, fr.ent_slot, 0]).max())
    ident = bool(np.array_equal(sh.labels(sh.identity()), raw))
    val = np.random.default_rng(seed).normal(size=len(fr.ev))
    code = fr.code(raw)
    V0, W = np.tile(val[:, None], (1, 2)), np.ones((len(fr.ev), 2))
    T = stats_of(fr, V0, W, code)[0]
    side = np.where(code >= 1, 1, np.where(code == 0, 0, -1))
    strata = np.array([f"{t}|{m}" for t, m in fr.strat_keys])[fr.strat]
    ref = p.strat_diff(val, strata, side, fr.week_id, fr.n_weeks, n_boot=50)
    all_row = fr.row_names.index("全場")
    bt = _boot(fr, V0, W, code, fr.week_id, fr.n_weeks, 50, p.SEED)[:, 0, all_row, 0].astype(float) * 100
    d_pt = abs(float(T[0, all_row, 0]) * 100 - ref["pt"])
    d_ci = float(np.abs(np.nanpercentile(bt, [2.5, 97.5]) - np.array(ref["ci95"])).max())
    if d_own > 1e-9 or not ident or d_pt > 1e-9 or d_ci > 1e-4:  # 区間は float32 に丸めて持つので 1e-4
        raise RuntimeError(f"道具の確かめが通らない: g_own {d_own:.2e}・恒等 {ident}・量 {d_pt:.2e}・区間 {d_ci:.2e}")
    return {"g_own_max_diff": d_own, "identity_shuffle": ident, "strat_diff_pt_diff": d_pt, "strat_diff_ci_diff": d_ci}


def _prepare(nar_db: Path, jra_dbs, log=print):
    art, data, prod = p._prepare(False, nar_db, jra_dbs, log)
    conn = load_window_nar(p.HIST_FROM, p.EVAL[1], nar_db=nar_db)
    try:
        fr = build_frame(data, conn)
    finally:
        conn.close()
    return art, data, prod, fr


# ---- counts ---------------------------------------------------------------------------------------
def availability(fr: Frame, V: np.ndarray) -> dict:
    """値のあるレースの数(場 × 群)と、族に入る量の数(道悪・良とも MIN_CELL 以上)。値の中身は見ない。"""
    code = fr.code(fr.shuffle.raw_all)
    W = np.isfinite(V).astype(float)
    _T, N1, N0, _F = stats_of(fr, np.zeros_like(W), W, code)
    fam_n, fam_all, thin = dict.fromkeys(FAMILIES, 0), dict.fromkeys(FAMILIES, 0), []
    for ci, cname in enumerate(C_NAMES):
        for ri, row in enumerate(fr.row_names):
            for col in range(N_COL):
                fam = family_of(cname, row, col)
                if fam is None:
                    continue
                ok = bool(N1[ci, ri, col] >= MIN_CELL and N0[ci, ri, col] >= MIN_CELL)
                fam_n[fam] += int(ok)
                fam_all[fam] += 1
                if not ok and fam in ("a", "b"):
                    thin.append(f"{col_name(col)[0]}|{cname}|{row}")
    grp = GRP_OF_RAW[code]
    by = {}
    for col in list(range(N_A)) + [col_of(e, 0) for e in range(len(ELEMENTS))]:
        by[col_name(col)[0]] = {g: int((W[:, col] > 0)[grp == k].sum()) for k, g in enumerate(p.GROUPS)}
    return {"family_in": fam_n, "family_all": fam_all, "thin_cells_a_b": thin, "races_with_value": by}


def config_ratios(fr: Frame, V_av: np.ndarray, avail: np.ndarray, n_try: int = 200, seed: int = 4321) -> dict:
    """行ごとの「本当の並びの分散の倍率 ÷ 入れ替えの倍率の平均」(道悪 − 良・道悪の日の水準)と、道悪の日の水準のレース数の比、
    重みの効率(重みを n1·n0/(n1+n0) にしたときの分散 ÷ 今の分散。道悪 − 良・枠の列)。値があるかだけを使い、着順は読まない。"""
    sh = fr.shuffle
    raw = sh.raw_all
    code = fr.code(raw)
    W = np.isfinite(V_av).astype(float)
    _T, N1, _N0, F = stats_of(fr, np.zeros_like(W), W, code)
    rng = np.random.default_rng(seed)
    Fs, Ns = [], []
    Wb = W.copy()
    zeros = np.zeros((len(RESID), len(fr.ent_race)))
    for _ in range(n_try):
        raw_b = sh.labels(sh.donors(rng))
        a4, b4 = fr.own_flags(GRP_OF_RAW[raw_b])
        for t in range(len(RESID)):
            Wb[:, col_of(OWN, t)] = np.isfinite(ab_diff(fr, zeros[t], a4.astype(float), b4.astype(float)))
        _t, n1b, _n0, Fb = stats_of(fr, np.zeros_like(Wb), Wb, fr.code(raw_b))
        Fs.append(Fb)
        Ns.append(n1b)
    with np.errstate(invalid="ignore", divide="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        ratio = F / np.nanmean(np.stack(Fs), axis=0)
        nratio = N1 / np.nanmean(np.stack(Ns), axis=0)
    wet, lev = C_NAMES.index("道悪"), C_NAMES.index("道悪の日")
    b_cols = [col_of(e, 0) for e in range(len(ELEMENTS))]
    # 重みの効率(枠の列)
    cell = np.where(code >= 0, fr.strat * 4 + code, -1)
    _s, c = cell_sums(np.zeros((len(code), 1)), W[:, [col_of(0, 0)]], cell, fr.S * 4)
    c = np.asarray(c).reshape(fr.S, 4)
    n1, n0 = c[:, 1:].sum(1), c[:, 0]
    ok = (n1 > 0) & (n0 > 0)
    h = np.where(ok, n1 * n0 / np.where(ok, n1 + n0, 1.0), 0.0)
    with np.errstate(invalid="ignore", divide="ignore"):
        eff = (1.0 / (fr.rows_abs @ h)) / F[wet, :, col_of(0, 0)]
    r2 = lambda x: None if not np.isfinite(x) else round(float(x), 3)  # noqa: E731
    return {row: {"F_ratio_wet": r2(np.nanmedian(ratio[wet, ri, b_cols])), "F_ratio_level": r2(ratio[lev, ri, col_of(OWN, 0)]),
                  "level_n_ratio": r2(nratio[lev, ri, col_of(OWN, 0)]), "weight_efficiency": r2(eff[ri])}
            for ri, row in enumerate(fr.row_names)}


def shuffle_counts(fr: Frame, n_try: int = 20, seed: int = 999) -> dict:
    """入れ替えの単位と層の数。開催が 1 つだけの層・馬場が全部同じ群の層(入れ替えても何も変わらない)も数える。"""
    sh = fr.shuffle
    per = np.bincount(sh.stratum)
    grp_day = GRP_OF_RAW[sh.raw]
    strat_of_race = sh.stratum[sh.meet[sh.day]]
    same_grp = sum(1 for s in range(len(per)) if len(set(grp_day[strat_of_race == s].tolist())) <= 1)
    rng = np.random.default_rng(seed)
    code = fr.code(sh.raw_all)
    changed = [float((GRP_OF_RAW[fr.code(sh.labels(sh.donors(rng)))] != GRP_OF_RAW[code]).mean()) for _ in range(n_try)]
    wet_m = np.bincount(fr.meet_strat, weights=(code >= 1), minlength=fr.meet_S)
    good_m = np.bincount(fr.meet_strat, weights=(code == 0), minlength=fr.meet_S)
    both = (wet_m > 0) & (good_m > 0)
    return {"mode": SHUFFLE_MODE, "fixed_kinds": fr.fixed_kinds,
            "eval_meets": int(fr.meet_S), "eval_meets_with_both": int(both.sum()),
            "eval_races_in_meets_with_both": [int(wet_m[both].sum()), int(good_m[both].sum())],
            "races_moved": int(len(sh.raw)), "races_fixed": int(len(sh.fixed_raw)), "days": int(len(sh.day_size)),
            "meets": int(len(sh.meet_size)), "strata": int(len(per)), "strata_single_meet": int((per == 1).sum()),
            "strata_all_same_group": int(same_grp), "meets_per_stratum": [int(per.min()), float(np.median(per)), int(per.max())],
            "days_per_meet": [int(sh.meet_size.min()), float(np.median(sh.meet_size)), int(sh.meet_size.max())],
            "group_changed_share_mean": float(np.mean(changed)),
            "row_bound": {r: round(float(b), 2) for r, b in zip(fr.row_names, fr.row_bound)},  # 行ごとの |z| の上限の見込み
            "distinct_turns_total": int((fr.turns - 1).sum())}


def planned(fr: Frame) -> dict:
    out = dict.fromkeys(FAMILIES, 0)
    for cname in C_NAMES:
        for row in fr.row_names:
            for col in range(N_COL):
                fam = family_of(cname, row, col)
                if fam is not None:
                    out[fam] += 1
    out.update({"騎手": 6, "d": 1})
    out["total"] = sum(out.values())
    return out


def run_counts(out_dir: Path = OUT_DIR, nar_db: Path = nm.NAR_DB, jra_dbs=nm.JRA_DBS, off_hours: bool = False, check: bool = True,
               p306_counts: Path | None = P306_DIR / "counts.json", log=print) -> dict:
    if (out_dir / "counts.json").exists():
        raise SystemExit("counts.json が既にある(counts は 1 回だけ)")
    guard = None
    if check:
        if git_dirty():
            raise SystemExit("使うコード・config に未コミットの変更がある")
        guard = p.resource_guard(off_hours)
    t0 = time.monotonic()
    _art, data, _prod, fr = _prepare(nar_db, jra_dbs, log)
    same = check_p306(data, p306_counts)
    fr.t_lo, fr.t_hi = own_thresholds(fr)
    checks = self_checks(fr, data)
    raw = fr.shuffle.raw_all
    code = fr.code(raw)
    E = len(fr.ent_race)
    avail = a_available(fr)  # 着順は読まない
    V_av = race_values(fr, np.zeros((len(RESID), E)), avail, GRP_OF_RAW[raw])
    av = availability(fr, V_av)
    av["config"] = config_ratios(fr, V_av, avail)
    jmain, jhalf = jockey_sets(fr, code)
    t1 = time.monotonic()  # 所要: 乱数の値で、区間 20 回 × 2・入れ替え 20 回を測る(結果は使わない)
    analyze(fr, np.random.default_rng(1).normal(size=(len(RESID), E)), avail, n_perm=20, n_boot=20, log=lambda s: None)
    per = (time.monotonic() - t1) / 60
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:  # d の書き換えの道の確かめと、G の作り直し 1 回の所要
        db = Path(td) / "nar_window.db"
        p.window_copy(db, nar_db)
        t2 = time.monotonic()
        d_ident = identity_G(db, fr, data)
        g_sec = time.monotonic() - t2
    grp = GRP_OF_RAW[code]
    out = {"made_at": p.now_iso(), "commit": p.git_head(), "guard": guard, "p306": same, "self_check": checks,
           "races": int(len(fr.ev)), "entries": int(E), "group_races": {g: int((grp == k).sum()) for k, g in enumerate(p.GROUPS)},
           "raw_races": {g: int((code == k).sum()) for k, g in enumerate(RAW)}, "rows": fr.row_names,
           "stat_strata": int(fr.S), "weeks": int(fr.n_weeks), "dates": int(fr.n_dates),
           "own_thresholds": [fr.t_lo, fr.t_hi], "availability": av, "n_planned": planned(fr),
           "jockeys": {"main": int(jmain.sum()), "halves": int(jhalf.sum()), "with_key": int(fr.n_jockey)},
           "shuffle": shuffle_counts(fr),
           "identity_g_max_diff": d_ident,
           "timing": {"load_sec": round(t1 - t0, 1), "per_iteration_sec": round(per, 4),
                      "run_estimate_sec": round((t1 - t0) + per * (N_PERM + 2 * N_BOOT) + 120, 0), "g_rebuild_sec": round(g_sec, 1),
                      "shuffle_fit_note": "d の所要 = 読み込み + 2b の当てはめ 2 本 +(G の作り直し + 当てはめ 1 本)× 30 ÷ 並べる数。当てはめは d の始めに測る"},
           "code_sha256": code_hashes(), **frame_hashes(fr), "race_id_sha256": same["race_id_sha256"],
           "block_counts": same["block_counts"]}
    p._write(out_dir, "counts.json", out)
    return out


# ---- run -------------------------------------------------------------------------------------------
def run_run(out_dir: Path = OUT_DIR, nar_db: Path = nm.NAR_DB, jra_dbs=nm.JRA_DBS, off_hours: bool = False, n_perm: int = N_PERM,
            n_boot: int = N_BOOT, ledger: Path = LEDGER, check: bool = True, p306_run: Path | None = P306_DIR / "run.json",
            log=print) -> dict:
    cpath = out_dir / "counts.json"
    if not cpath.exists():
        raise SystemExit("counts.json が要る(counts の後)")
    if (out_dir / "run_started.json").exists() or (out_dir / "run.json").exists():
        raise SystemExit("run_started.json か run.json が既にある(run は 1 回だけ)")  # 読み込みの前にも止める
    ledger_guard(ledger.read_text(encoding="utf-8"))
    counts = json.loads(cpath.read_text(encoding="utf-8"))
    guard = None
    if check:
        if git_dirty():
            raise SystemExit("使うコード・config に未コミットの変更がある")
        guard = p.resource_guard(off_hours)
    t0 = time.monotonic()
    art, data, prod, fr = _prepare(nar_db, jra_dbs, log)
    fr.t_lo, fr.t_hi = counts["own_thresholds"]
    now = {"code_sha256": code_hashes(), **frame_hashes(fr), **{k: p.data_hashes(data)[k] for k in ("race_id_sha256", "block_counts")}}
    run_ready(out_dir, "run", ledger.read_text(encoding="utf-8"), counts, now)
    checks = self_checks(fr, data)
    real = p.real_outcome(data)
    # 前の段との一致(始めた印の前。ここで出るのは phase306 で既に出ている数字だけ):
    # phase306 の D・S(場 × 暦の月の層)を phase306 の関数で作り直し、入力と ◎ が同じことを確かめる
    d, e = p.main1_values(data, prod, real.act3)
    st = p.main1_stats(data, d, e, n_boot=1)
    prev = {"D": st["D"]["pt"], "S": st["S"]["pt"]}
    if p306_run is not None:
        old = json.loads(p306_run.read_text(encoding="utf-8"))["main1"]["stats"]
        if abs(prev["D"] - old["D"]["pt"]) > 1e-9 or abs(prev["S"] - old["S"]["pt"]) > 1e-9:
            raise RuntimeError(f"phase306 の D・S を再現できない: {prev} 対 {old['D']['pt']}・{old['S']['pt']}")
    p3m = model_p3(data, art, p.latest_iso())
    if float(np.nanmax(np.abs(p3m[fr.ev, prod["hon"][fr.ev]] - prod["p3h"][fr.ev]))) > 1e-12:
        raise RuntimeError("今の予想の 3着内率が phase306 の ◎ の見込みと合わない")
    p._write(out_dir, "run_started.json", {"started_at": p.now_iso(), "commit": p.git_head(), "guard": guard})  # 新しい結果の前
    p3k, mcal = market_p3(data, real)
    resid, fin = residuals(fr, data, real, p3m, p3k)
    avals = a_values(fr, fin)
    log(f"読み込みと見込みまで {time.monotonic() - t0:.0f} 秒")
    an = analyze(fr, resid, avals, n_perm, n_boot, log=log)
    summ = summarize(fr, an)
    out = {"started_at": json.loads((out_dir / "run_started.json").read_text(encoding="utf-8"))["started_at"], "commit": p.git_head(),
           "self_check": checks, "reproduce_p306": prev, "market_calibration": mcal, "n_perm": n_perm, "n_boot": n_boot,
           "family_in_counts": counts["availability"]["family_in"],  # counts の見込み(a は「誰かの時計がある」で数えた)。実数は lines の n_stats
           "rows": fr.row_names, **summ, "tables": plain_tables(fr, (fin <= 3).astype(float), avals),
           "elapsed_sec": round(time.monotonic() - t0, 1), "finished_at": p.now_iso()}
    p._write(out_dir, "run.json", out)
    (out_dir / "run.md").write_text(report(out), encoding="utf-8")
    return out


def report(res: dict) -> str:
    """読むための短い表(族ごとの線と、線以上・手掛かりの量)。"""
    sg = lambda x: "—" if x is None else f"{x:+.2f}"  # noqa: E731
    L = ["# phase308 run(地方の馬場を要素ごとに)", "",
         f"- 入れ替え {res['n_perm']} 回(開催ごと)・区間 {res['n_boot']} 回(週のブロック)。入れ替えで群が変わるレースの割合 {res['changed_share']:.1%}。",
         f"- 判断に使う族: {'・'.join(res['decision_families'])}。水準(実績の水準)の量は、入れ替えの平均と並べて読む。", "",
         "## 族ごとの線", "", "| 族 | 線(|z|。偶然の度合い 5%) | 族に入る数 | |z| ≥ 2 の数 | 入れ替えの世界の |z| ≥ 2(平均・95% 点) | 区間の幅 週 ÷ 開催日 |",
         "|---|---|---|---|---|---|"]
    for fam, v in res["lines"].items():
        line = "—" if v["line"] is None else f"{v['line']:.2f}"
        wr = "—" if v["ci_width_week_over_day_median"] is None else f"{v['ci_width_week_over_day_median']:.2f}"
        L.append(f"| {fam} | {line} | {v['n_stats']}/{v['n_all']} | {v['obs_ge2']} | {v['perm_ge2_mean']:.1f}・{v['perm_ge2_p95']:.0f} | {wr} |")
    for reading in ("偶然では出にくい", "手掛かり"):
        rows = sorted((s for s in res["stats"] if s["reading"] == reading), key=lambda s: -abs(s["z"] or 0))
        L += ["", f"## {reading}({len(rows)})", "",
              "| 族 | 要素 | 対比・水準 | 行 | 量 | 95% 区間 | 入れ替えの平均 | z | 偶然の度合い(族・全部) | 道悪・良 | 前半・後半 | 同じ開催の中 |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for s in rows:
            L.append(f"| {s['family']} | {s['name']} {s['resid']} | {s['contrast']} | {s['row']} | {sg(s['est'])} | [{sg(s['ci95'][0])}, {sg(s['ci95'][1])}] | "
                     f"{sg(s['shuffle_mean'])} | {sg(s['z'])} | {s['p_family']:.4f}・{s['p_all']:.4f} | {s['n1']}・{s['n0']} | {sg(s['h1'])}・{sg(s['h2'])} | "
                     f"{sg(s['within_meet'])} |")
    unread = [s for s in res["stats"] if s["reading"] == "並びが足りず読めない"]
    weak_rows = [r for r in res["rows"] if any(s["row"] == r and s["weak_power"] for s in res["stats"])]
    L += ["", f"## 並びが足りず読めない({len(unread)})", "",
          "- 開催の数が少なく、どんな並びでも線に届かない量。行ごとの数: "
          + ("・".join(f"{r} {sum(1 for s in unread if s['row'] == r)}" for r in res["rows"] if any(s["row"] == r for s in unread)) or "なし"),
          f"- 見分ける力が弱い行(|z| の上限の見込みが線の {WEAK_RATIO:g} 倍未満。ここの「確認できない」は大きな差でも見逃しうる): "
          + ("・".join(weak_rows) or "なし")]
    L += ["", "## まとめの行(道悪 − 良)", "", "| 族 | 要素 | " + " | ".join(POOLED) + " |", "|---|---|" + "---|" * len(POOLED)]
    key = {(s["family"], s["name"], s["row"]): s for s in res["stats"] if s["contrast"] == "道悪"}
    for fam in ("a", *RESID_FAMILY):
        for name in (A_NAMES if fam == "a" else ELEMENTS):
            cells = []
            for row in POOLED:
                s = key.get((fam, name, row))
                cells.append("—" if s is None or s["est"] is None else f"{sg(s['est'])}(z {sg(s['z'])})")
            L.append(f"| {fam} | {name} | " + " | ".join(cells) + " |")
    L += ["", "## 騎手", "", f"- 対象の騎手 {res['jockey']['riders'][0]} 人(前後半の一致は {res['jockey']['riders'][1]} 人)", "",
          "| 量 | 実際 | 入れ替えの平均 | z | 入れ替えが実際以上の割合 |", "|---|---|---|---|---|"]
    for k, v in res["jockey"]["stats"].items():
        fmt = lambda x: "—" if x is None else f"{x:.3f}"  # noqa: E731
        L.append(f"| {k} | {fmt(v['obs'])} | {fmt(v['perm_mean'])} | {fmt(v['z'])} | {fmt(v['perm_ge_share'])} |")
    return "\n".join(L) + "\n"


# ---- d: 入れ替えた馬場で 2b を当て直す -----------------------------------------------------------------
_FIT: dict = {}


def _fit_init(path: str) -> None:
    with open(path, "rb") as f:
        _FIT.update(pickle.load(f))
    src = Path(_FIT["db"])
    _FIT["my_db"] = src.with_name(f"{src.stem}_{os.getpid()}.db")
    shutil.copyfile(src, _FIT["my_db"])


def shuffled_G(db: Path, sh: Shuffle, raw_all: np.ndarray, data: p.Data) -> np.ndarray:
    """写しの DB の馬場を raw_all(4 区分の番号。無しは NULL)に書き換え、phase306 の going_table で G を作り直す。"""
    conn = sqlite3.connect(db)
    conn.executemany("UPDATE races SET track_condition = ? WHERE race_id = ?",
                     [(RAW[k] if k >= 0 else None, rid) for rid, k in zip(sh.race_ids, raw_all.tolist())])
    conn.commit()
    conn.close()
    gt = p.going_table(db, {r.race_id: dict(zip(r.keys, data.X[i, :len(r.keys), p.FRONT].tolist())) for i, r in enumerate(data.rows)})
    G = np.zeros_like(data.G)
    for i, r in enumerate(data.rows):
        g = gt[r.race_id]
        if g["keys"] != r.keys:
            raise RuntimeError(f"G の馬の並びが違う: {r.race_id}")
        G[i, :len(r.keys)] = g["G"]
    return G


def fit_one(seed: int) -> dict:
    """入れ替え 1 回: 馬場を入れ替えた G で 2b の足した側を当て直し、Δ3 を返す。"""
    t0 = time.monotonic()
    data, sh = _FIT["data"], _FIT["shuffle"]
    raw = sh.labels(sh.donors(np.random.default_rng(seed)))
    d2 = replace(data, G=shuffled_G(_FIT["my_db"], sh, raw, data))
    full = p.fit_arm(d2, *p.arm_matrix(d2, "2b_full", _FIT["g_cols"]), _FIT["l2"], _FIT["real"], real=True)
    res = p.compare(data, _FIT["base"], full, _FIT["real"], n_boot=1)
    return {"seed": seed, "x1000": res["x1000"], "blocks_x1000": res["blocks_x1000"], "dw_x1000": res["dw_x1000"],
            "group_changed_share": float((GRP_OF_RAW[raw] != GRP_OF_RAW[sh.raw_all]).mean()), "sec": round(time.monotonic() - t0, 1)}


def read_fit(obs: float, perms: list[float]) -> dict:
    """設計 5 章の読み。"""
    ge = int(sum(x >= obs for x in perms))
    mean = float(np.mean(perms))
    return {"perm_ge_obs": ge, "perm_mean": mean, "perm_max": float(max(perms)), "specific_x1000": obs - mean,
            "reading": "馬場の発表と結びついた上積みがある(オッズを読まない今の予想には)" if ge == 0 and obs > mean
            else "馬場の発表と結びついた分とは言えない"}


def run_shuffle_fit(out_dir: Path = OUT_DIR, nar_db: Path = nm.NAR_DB, jra_dbs=nm.JRA_DBS, off_hours: bool = False, workers: int = 3,
                    seeds: tuple = FIT_SEEDS, ledger: Path = LEDGER, check: bool = True, p306_run: Path | None = P306_DIR / "run.json",
                    log=print) -> dict:
    cpath = out_dir / "counts.json"
    if not cpath.exists() or not (out_dir / "run.json").exists():
        raise SystemExit("counts.json と run.json が要る(run の後)")
    if (out_dir / "shuffle_fit_started.json").exists() or (out_dir / "shuffle_fit.json").exists():
        raise SystemExit("shuffle_fit_started.json か shuffle_fit.json が既にある(1 回だけ)")
    ledger_guard(ledger.read_text(encoding="utf-8"))
    counts = json.loads(cpath.read_text(encoding="utf-8"))
    guard = None
    if check:
        if git_dirty():
            raise SystemExit("使うコード・config に未コミットの変更がある")
        guard = p.resource_guard(off_hours)
    t0 = time.monotonic()
    art, data, _prod, fr = _prepare(nar_db, jra_dbs, log)
    fr.t_lo, fr.t_hi = counts["own_thresholds"]
    now = {"code_sha256": code_hashes(), **frame_hashes(fr), **{k: p.data_hashes(data)[k] for k in ("race_id_sha256", "block_counts")}}
    run_ready(out_dir, "shuffle_fit", ledger.read_text(encoding="utf-8"), counts, now)
    # 始めた印の前(ここで出るのは phase306 で既に出ている数字だけ): 実際の馬場の 2b を作り直して合うこと・書き換えの道が G を再現すること
    real, l2, g_cols = p.real_outcome(data), float(art.model["l2"]), list(range(len(p.G_NAMES)))
    base = p.fit_arm(data, *p.arm_matrix(data, "2b_base", g_cols), l2, real, real=True)
    full = p.fit_arm(data, *p.arm_matrix(data, "2b_full", g_cols), l2, real, real=True)
    obs = p.compare(data, base, full, real, n_boot=1)
    if p306_run is not None:
        old = json.loads(p306_run.read_text(encoding="utf-8"))["main2"]["2b"]["x1000"]
        if abs(obs["x1000"] - old) > 1e-9:
            raise RuntimeError(f"phase306 の 2b の Δ3 を再現できない: {obs['x1000']} 対 {old}")
    log(f"実際の馬場の 2b: Δ3 {obs['x1000']:+.4f}({time.monotonic() - t0:.0f} 秒)")
    sh = fr.shuffle
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        db = Path(td) / "nar_window.db"
        p.window_copy(db, nar_db)
        d_ident = identity_G(db, fr, data)
        p._write(out_dir, "shuffle_fit_started.json", {"started_at": p.now_iso(), "commit": p.git_head(), "guard": guard})  # 新しい結果の前
        path = str(Path(td) / "fit.pkl")
        with open(path, "wb") as f:
            pickle.dump({"data": data, "shuffle": sh, "base": base, "real": real, "l2": l2, "g_cols": g_cols, "db": str(db)},
                        f, protocol=pickle.HIGHEST_PROTOCOL)
        results = []
        with ProcessPoolExecutor(max_workers=workers, initializer=_fit_init, initargs=(path,)) as ex:
            for r in ex.map(fit_one, list(seeds)):
                results.append(r)
                log(f"  入れ替え seed {r['seed']}: Δ3 {r['x1000']:+.4f}({r['sec']:.0f} 秒)")
    out = {"started_at": json.loads((out_dir / "shuffle_fit_started.json").read_text(encoding="utf-8"))["started_at"],
           "commit": p.git_head(), "identity_g_max_diff": d_ident, "obs": {k: obs[k] for k in ("x1000", "blocks_x1000", "dw_x1000")},
           "perm": results, **read_fit(obs["x1000"], [r["x1000"] for r in results]),
           "elapsed_sec": round(time.monotonic() - t0, 1), "finished_at": p.now_iso()}
    p._write(out_dir, "shuffle_fit.json", out)
    return out


# ---- 入口 ------------------------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="mode", required=True)
    for name in ("counts", "run", "shuffle-fit"):
        sp = sub.add_parser(name)
        sp.add_argument("--off-hours", action="store_true", help="夜・土日に動かす(ユーザーの指示のときだけ)")
        if name == "shuffle-fit":
            sp.add_argument("--workers", type=int, default=3)
    a = ap.parse_args(argv)
    if a.mode == "counts":
        c = run_counts(off_hours=a.off_hours)
        print(json.dumps({k: c[k] for k in ("races", "group_races", "stat_strata", "weeks", "n_planned", "jockeys", "shuffle", "timing",
                                            "self_check")}, ensure_ascii=False, indent=1, default=float))
        print(json.dumps(c["availability"]["family_in"], ensure_ascii=False), json.dumps(c["availability"]["family_all"], ensure_ascii=False))
    elif a.mode == "run":
        r = run_run(off_hours=a.off_hours)
        print(json.dumps({"lines": r["lines"], "jockey": r["jockey"], "reproduce_p306": r["reproduce_p306"], "elapsed_sec": r["elapsed_sec"]},
                         ensure_ascii=False, indent=1, default=float))
    else:
        r = run_shuffle_fit(off_hours=a.off_hours, workers=a.workers)
        print(json.dumps({k: r[k] for k in ("obs", "perm_ge_obs", "perm_mean", "perm_max", "specific_x1000", "reading", "elapsed_sec")},
                         ensure_ascii=False, indent=1, default=float))
    return 0


if __name__ == "__main__":
    sys.exit(main())
