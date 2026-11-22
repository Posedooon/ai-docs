"""phase332 地方の予想1 を直した別の版の材料(reports/phase332_nar_v1b_design.md v0.4 の 1.1〜1.3・1.5)。

- nar_model.NarHistory を継ぐ。nar_model.py は変えない。親の 32 列はそのまま "v1:<列名>" で残す(基準と「1.2 を抜いた副」に使う)。
- 親は 365 日 + 1 日で走を捨てるので、730 日ぶんの地方の走・最後の走の日(期限なし)・場の並びは子の側で別に持つ。
- 新しい列の更新は親と同じく日付が変わるとき(update_day)だけ。同じ日の他のレースの結果は使わない。
  中央の走は update_day を通らないので、特徴量を作る時点で「レースの日 d より前」だけを読む。
- 「観測履歴なし」= 見える期間に走が 1 つも無い馬。新馬とは断定しない。
"""
from __future__ import annotations

import bisect
import math
import sqlite3
from collections import Counter, defaultdict, deque
from datetime import date as _date
from pathlib import Path

import numpy as np

from keiba_ai import nar_model as nm
from keiba_ai.model_v2 import DNF_POSITION, RaceRow

NAR_LIMIT = "2026-06-30"          # これより後の地方の行は読まない
JRA_VENUE = "中央"                # 1.1: 中央からの移動は A = 「中央」1 つにまとめる
REST_DAYS = 365                   # 1.2: 「1 年以上の休み明け」
LONG_WINDOW = 730                 # 1.2: 365 日に走が無いときだけ読む範囲・1.3 の参照
MOVE_WINDOW = 365                 # 1.1: 事例の 3 走目の日が今日より前の 365 日以内
MOVE_SHRINK = 100.0               # 1.1: Σ値 ÷(件数 + 100)
MOVE_RUNS = 3                     # 1.1: B で続けて 3 走
COND_SHRINK = 3.0                 # 1.3: n ÷(n + 3)
DIST_EDGES = (1000, 1400, 1800)   # 1.3: 〜1000・1001〜1400・1401〜1800・1801〜
SEQ_KEEP = 7                      # 1.1 の判定に要る直近の走の数(A 最大 3 + B 3 + 1)

# ---- 列 -----------------------------------------------------------------------------------------
V1_COLS = tuple(f"v1:{n}" for n in nm.FEATURES)                                      # 今の 32 列(親の値そのまま)
REMOVED = ("no_history", "mkt_missing")                                              # 1.2 で名前を替える・1.5 で外す
FROM_PARENT = tuple(n for n in nm.FEATURES if n not in REMOVED)                      # 1.2 の読み方の 30 列
COLS_12 = ("no_obs_history", "rest_1y")
COLS_11 = ("move_track",)
COLS_13 = ("track_rel", "band_rel", "track_runs_log", "band_runs_log", "first_track")
FIXED_COLS = FROM_PARENT + COLS_12 + COLS_11 + COLS_13                               # 直した 1 次式の列(1.1〜1.3・1.5)
ALL_COLS = V1_COLS + FIXED_COLS
# 副: 直し 1.1〜1.3 を 1 つずつ抜いた版(直した 1 次式で)
DROP_11_COLS = tuple(c for c in FIXED_COLS if c not in COLS_11)
DROP_13_COLS = tuple(c for c in FIXED_COLS if c not in COLS_13)
DROP_12_COLS = tuple(f"v1:{n}" for n in FROM_PARENT) + ("v1:no_history",) + COLS_11 + COLS_13  # 1.2 の読み方を親に戻す


def _ord(d: str) -> int:
    return _date.fromisoformat(d).toordinal()


def dist_band(m) -> int | None:
    if not m:
        return None
    for i, edge in enumerate(DIST_EDGES):
        if m <= edge:
            return i
    return len(DIST_EDGES)


class NarHistoryV1b(nm.NarHistory):
    def __init__(self, jra_runs, db_start: str):
        super().__init__(jra_runs, db_start)
        self._fallback = False
        self.nar730: dict[str, list] = defaultdict(list)            # (Run, 場コード)。730 日 + 1 日で捨てる
        self.last_nar: dict[str, str] = {}                           # 最後の地方の走の日(期限なし)
        self.tracks_ever: dict[str, set] = defaultdict(set)          # 走った地方の場(期限なし)
        self.seq: dict[str, list] = defaultdict(list)                # 直近の走 (日付, 場, 規格化着順)。中央も混ぜる
        self.jra_ptr: dict[str, int] = defaultdict(int)              # seq に流した中央の走の数
        self.move_events: dict[tuple, deque] = defaultdict(deque)    # (A, B) → (3 走目の日の序数, 値)
        self.move_total: Counter = Counter()                         # counts 用: 組ごとの事例の数(全期間)
        self._jra_dates: dict[str, list] = {}

    # --- 1.2: 365 日に走が無いときだけ 730 日 ---
    def _window(self, hid: str, d: str):
        w = super()._window(hid, d)
        if w or not self._fallback:
            return w
        cut = _ord(d) - LONG_WINDOW
        nar = [r for r, _tc in self.nar730.get(hid, ()) if _ord(r.date) >= cut]
        jra = [r for r in self.jra.get(hid, ()) if r.date < d and _ord(r.date) >= cut]
        return sorted(nar + jra, key=lambda r: r.date)

    def _jra_before(self, hid: str, d: str) -> list:
        runs = self.jra.get(hid, ())
        if not runs:
            return []
        dates = self._jra_dates.get(hid)
        if dates is None:
            dates = self._jra_dates[hid] = [r.date for r in runs]
        return runs[:bisect.bisect_left(dates, d)]

    def _last_run_date(self, hid: str, d: str) -> str | None:
        jb = self._jra_before(hid, d)
        cands = [x for x in (self.last_nar.get(hid), jb[-1].date if jb else None) if x]
        return max(cands) if cands else None

    def _seq_until(self, hid: str, d: str) -> list:
        """直近の走の並び(地方は前日まで、中央は d より前)。"""
        s = list(self.seq.get(hid, ()))
        jb = self._jra_before(hid, d)
        for r in jb[self.jra_ptr.get(hid, 0):]:
            s.append((r.date, JRA_VENUE, r.finish_norm))
        return s

    # --- 特徴量 ---
    def features_for_race(self, race: dict, entries: list[dict]) -> list[dict[str, float]]:
        d, tc = race["date"], race["track_code"]
        dord = _ord(d)
        band = dist_band(race.get("distance_m"))
        self._fallback = False
        v1 = super().features_for_race(race, entries)
        self._fallback = True
        try:
            fx = super().features_for_race(race, entries)
        finally:
            self._fallback = False
        out = []
        for e, a, b in zip(entries, v1, fx):
            hid = e["horse_id"]
            f = {f"v1:{k}": a[k] for k in nm.FEATURES}
            for k in FROM_PARENT:
                f[k] = b[k]
            # 1.2 休み明け(最後の走の日は期間を切らない)
            last = self._last_run_date(hid, d)
            no_obs = last is None
            days = None if no_obs else dord - _ord(last)
            f["no_obs_history"] = 1.0 if no_obs else 0.0
            f["days_since_log"] = math.log1p(days) if days is not None else 0.0
            f["rest_1y"] = 1.0 if days is not None and days >= REST_DAYS else 0.0
            f["runs_365_log"] = math.log1p(len(nm.NarHistory._window(self, hid, d)))   # 名前のとおり 365 日の走の数
            # 1.3 場・距離帯の実績(730 日)
            cut = dord - LONG_WINDOW
            runs = [(r.finish_norm, t, dist_band(r.distance)) for r, t in self.nar730.get(hid, ()) if _ord(r.date) >= cut]
            runs += [(r.finish_norm, None, dist_band(r.distance)) for r in self._jra_before(hid, d) if _ord(r.date) >= cut]
            mean_all = float(np.mean([x[0] for x in runs])) if runs else 0.0
            for name, sel in (("track", [x[0] for x in runs if x[1] == tc]),
                              ("band", [x[0] for x in runs if band is not None and x[2] == band])):
                n = len(sel)
                f[f"{name}_rel"] = n / (n + COND_SHRINK) * (float(np.mean(sel)) - mean_all) if n else 0.0
                f[f"{name}_runs_log"] = math.log1p(n)
            f["first_track"] = 1.0 if (not no_obs and tc not in self.tracks_ever.get(hid, ())) else 0.0
            # 1.1 場の移動の実績
            f["move_track"] = self._move_value(hid, d, dord, tc)
            out.append(f)
        return out

    def _move_value(self, hid: str, d: str, dord: int, tc: str) -> float:
        s = self._seq_until(hid, d)
        k = 0
        while k < len(s) and s[-1 - k][1] == tc:
            k += 1
        if k > MOVE_RUNS - 1 or k >= len(s):      # 今の場に移ってから 3 走目より後・前の場が無い
            return 0.0
        ev = self.move_events.get((s[-1 - k][1], tc))
        if not ev:
            return 0.0
        lo = dord - MOVE_WINDOW
        vals = [v for o, v in ev if lo <= o < dord]
        return float(sum(vals)) / (len(vals) + MOVE_SHRINK) if vals else 0.0

    # --- 日付が変わるときの更新 ---
    def update_day(self, day) -> None:
        if not day:
            return
        super().update_day(day)
        today = day[0][0]["date"]
        tord = _ord(today)
        taken: dict[str, int] = defaultdict(int)
        for race, entries in day:
            tc = race["track_code"]
            for e in entries:
                hid = e["horse_id"]
                todays = [r for r in self.runs[hid] if r.date == today]
                run = todays[taken[hid]]
                taken[hid] += 1
                self.nar730[hid].append((run, tc))
                self.last_nar[hid] = today
                self.tracks_ever[hid].add(tc)
                s = self.seq[hid]
                jb = self._jra_before(hid, today)              # 中央の走を先に流す(B で続けて 3 走を中央が切る)
                for r in jb[self.jra_ptr[hid]:]:
                    s.append((r.date, JRA_VENUE, r.finish_norm))
                self.jra_ptr[hid] = len(jb)
                s.append((today, tc, run.finish_norm))
                self._check_move(s, tord)
                del s[:-SEQ_KEEP]
        cut = tord - LONG_WINDOW - 1
        for runs in self.nar730.values():
            while runs and _ord(runs[0][0].date) < cut:
                runs.pop(0)
        mcut = tord - MOVE_WINDOW
        for dq in self.move_events.values():
            while dq and dq[0][0] < mcut:
                dq.popleft()

    def _check_move(self, s: list, tord: int) -> None:
        """B で続けて 3 走を終えた移動(直前の走の場 A ≠ B)を事例に足す。3 走の途中で別の場へ出た物は B の並びが切れて入らない。"""
        if len(s) < MOVE_RUNS + 1:
            return
        b = s[-1][1]
        if any(x[1] != b for x in s[-MOVE_RUNS:]) or s[-MOVE_RUNS - 1][1] == b:
            return
        a = s[-MOVE_RUNS - 1][1]
        a_runs = []
        for x in reversed(s[:-MOVE_RUNS]):            # 移動の直前に A で続いた走、最大 3
            if x[1] != a or len(a_runs) == MOVE_RUNS:
                break
            a_runs.append(x[2])
        v = float(np.mean([x[2] for x in s[-MOVE_RUNS:]])) - float(np.mean(a_runs))
        self.move_events[(a, b)].append((tord, v))
        self.move_total[(a, b)] += 1


# ---- 駆動(本体の読み込みとテストで同じ) -------------------------------------------------------------
def build_rows_from_stream(stream, hist: NarHistoryV1b, rows_from: str | None = None) -> tuple[list[RaceRow], dict]:
    """nar_model.build_dataset と同じ順: 日付が変わるときに前の日を update_day、その日のレースは更新の前に特徴量を作る。
    行の X は ALL_COLS の並び。外した理由ごとの件数(rows_from 以降のレース、月ごと)も返す。"""
    rows: list[RaceRow] = []
    drop: dict[str, Counter] = defaultdict(Counter)
    day: list = []
    cur = None
    for race, runners in stream:
        d = race["date"]
        if d != cur:
            hist.update_day(day)
            day, cur = [], d
        day.append((race, runners))
        if rows_from and d < rows_from:
            continue
        finish = [e["finish_position"] or DNF_POSITION for e in runners]
        keys = [e["horse_id"] for e in runners]
        reason = ("lt3_runners" if len(runners) < 3 else "winner_not_one" if finish.count(1) != 1
                  else "dup_horse" if len(set(keys)) != len(keys) else "no_horse_number" if not all(e["horse_number"] for e in runners)
                  else None)
        if reason:
            drop[d[:7]][reason] += 1
            continue
        feats = hist.features_for_race(race, runners)
        rows.append(RaceRow(
            race_id=race["race_id"], date=d, keys=keys, X=np.array([[f[n] for n in ALL_COLS] for f in feats], dtype=float),
            finish=dict(zip(keys, finish)), horse_numbers={e["horse_id"]: e["horse_number"] for e in runners},
            win_odds={e["horse_id"]: e["win_odds"] for e in runners}, conditions=race.get("conditions"),
            race_name=race.get("race_name"), no_history_share=float(np.mean([f["no_obs_history"] for f in feats])), a1_scores=[],
            course=f"{race['track_code']}|{race.get('distance_m')}"))
    return rows, {m: dict(c) for m, c in sorted(drop.items())}


def build_rows(nar_db: Path, jra_dbs, end: str, rows_from: str) -> tuple[list[RaceRow], dict, NarHistoryV1b]:
    """写しの DB から行を作る。end が NAR_LIMIT より後・写しに NAR_LIMIT より後の行があれば止まる。"""
    from db_window import WindowError  # scripts/ にある(呼び出し側が sys.path に入れる)

    if end > NAR_LIMIT:
        raise WindowError(f"地方は {NAR_LIMIT} より後を読まない: end = {end}")
    conn = sqlite3.connect(f"file:{Path(nar_db).as_posix()}?mode=ro", uri=True)
    try:
        mx = conn.execute("SELECT max(date) FROM races").fetchone()[0]
        if mx and mx > NAR_LIMIT:
            raise WindowError(f"写しに {NAR_LIMIT} より後の行がある: {mx}")
        races = nm._races_until(conn, end)
        if not races:
            return [], {}, None
        horse_ids = {r[0] for r in conn.execute("SELECT DISTINCT horse_id FROM entries WHERE horse_id IS NOT NULL")}
        hist = NarHistoryV1b(nm.load_jra_runs(horse_ids, jra_dbs), races[0][1])
        n_period = Counter(r[1][:7] for r in races if r[1] >= rows_from)
        rows, drop = build_rows_from_stream(nm._iter_races(conn, races), hist, rows_from)
    finally:
        conn.close()
    kept = Counter(r.date[:7] for r in rows)
    for m, n in n_period.items():   # _iter_races が飛ばした物(単勝オッズのある馬が 2 頭未満)
        c = drop.setdefault(m, {})
        c["lt2_runners"] = n - kept.get(m, 0) - sum(c.values())
    return rows, {"races_in_period_by_month": dict(sorted(n_period.items())), "dropped_by_month": dict(sorted(drop.items())),
                  "db_start": hist.db_start}, hist


def subset_cols(rows: list[RaceRow], names) -> list[RaceRow]:
    idx = [ALL_COLS.index(n) for n in names]
    out = []
    for r in rows:
        c = RaceRow(**{**r.__dict__})
        c.X = r.X[:, idx]
        out.append(c)
    return out
