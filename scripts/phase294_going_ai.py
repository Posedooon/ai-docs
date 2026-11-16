"""phase294 馬場の得意・不得意に特化した AI(中央。血統・成績・枠の 3 つの見方)。設計 reports/phase294_going_aptitude_ai_design.md(v1.1)。

測るだけ。cli.py・model*.py・model_v2.json・v3_features・phase275/275b/291 の道具・凍結・画面は変えない(import して呼ぶだけ)。
外部アクセスなし。2024-03-30 以降(予想2 の学び・2025・取り置きの 2026-01〜09)は開かない。

- 学び(ユーザー 11/16「2 使う」、台帳 6 章の用途の行 1e7ba3f): 2012-01-01〜2015-12-31 = 集計の材料だけ。
  2016-01-01〜2019-12-28 = 物差し(M003 の market_cols を fit_version で)・縮める数・AI の重みを 1 回だけ当てて固定。
  2019 年までは keiba_jv_old.db(phase291 が写しから作った)、2020 年からは keiba_jv.db。父・母父は keiba_jv.db の horses_jv。
- 部品(どの値もその行のレースの日より前の走だけ。深さ 4 年。r = 3着内 − 市場の 3着内の見込み):
  血統 2 列(父・母父の産駒(本人を除く)の r の「芝ダ × 馬場の群の平均 − 芝ダ全体の平均」、前の年の終わりまで)/
  成績 2 列(馬自身の同じ差(前日まで)+ その群の走の数 log(1 + n))/
  枠 1 列(場 × 芝ダ × 距離帯 × 群 × 枠帯(内中外)の r の平均。コース → 芝ダ全体 → 0 の順に縮める。前の年の終わりまで)。
- 評価(dev 1 回): 2022-01-01〜2024-03-29 の phase275 の評価の行のうち道悪。土台 = phase275b の市場2(10 分前の単勝 + 複勝)+ 予想2。

  uv run python scripts/phase294_going_ai.py --fit       学びの行だけで物差し・縮める数・重みを固定(1 回だけ)→ fit.json
  uv run python scripts/phase294_going_ai.py --counts    件数・±1pt に届く割合・見分けられる差・dev へ進む線(結果と合わせない。1 回だけ)
  uv run python scripts/phase294_going_ai.py --dev-dry   dev の空回し(3着内を乱数の結果に替えて最後まで通す。本物の結果・払戻は読まない)→ dev_dry.json
  uv run python scripts/phase294_going_ai.py --dev       量 3 つ(新しい情報・量の物差し β・札の群)と決め(1 回だけ。台帳 6 章の開始の行が要る)
  --off-hours を付けると土日・21:30〜07:30 でも動かす(ユーザーの指示のときだけ。夜はパドックの夜の処理を STOP で止めておく)。
"""
from __future__ import annotations

import hashlib
import inspect
import json
import math
import sqlite3
import subprocess
import sys
import time
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import date as _date, datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import m003_group_compare as mg  # noqa: E402  (M003。呼ぶだけ)
import phase275_three_views as p  # noqa: E402  (phase275。呼ぶだけ)
import yosou3_model as ym  # noqa: E402  (phase268。呼ぶだけ)
from keiba_ai import model_v2 as m2  # noqa: E402

THIS = Path(__file__).resolve()
OUT_DIR = ROOT / "reports" / "phase294_logs"
FIT_JSON, COUNTS_JSON, DEV_JSON = OUT_DIR / "fit.json", OUT_DIR / "counts.json", OUT_DIR / "dev.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
LEDGER_CH6 = "## 6. 表示が登録"
LEDGER_MARK = "phase294 dev の開始の行"
OLD_DB, JV_DB = ROOT / "keiba_jv_old.db", ROOT / "keiba_jv.db"
JV_LOCK = ROOT / "data" / "raw" / "jravan" / "jvlink.lock"
RUN2 = ROOT / "reports" / "phase275_logs" / "run2.json"
DEPS = tuple(dict.fromkeys(("scripts/phase294_going_ai.py", "scripts/phase275b_place_yardstick.py", "scripts/m003_group_compare.py",
                            "scripts/phase286_going.py", "scripts/phase283_web_ideas.py", "scripts/nar_market_base.py",
                            "src/keiba_ai/probabilities.py") + p.DEPS))

# ---- 窓と数(設計 1・2 章。fit の前に固定) -----------------------------------------------------------------
OLD_LOAD = ("2012-01-01", "2019-12-31")     # keiba_jv_old.db(2012-01-05〜2019-12-28)
NEW_LOAD = ("2020-01-01", "2024-03-29")     # keiba_jv.db。評価の行の終わりで止める
LOAD_HI = NEW_LOAD[1]
LEARN = ("2016-01-01", "2019-12-28")        # 物差し・縮める数・重みの当てはめの行(どの行も 4 年の深さがそろう)
EVAL = ("2022-01-01", "2024-03-29")         # phase275 の評価の行
DEPTH = 4                                    # 血統・枠 = 前の年の終わりまでの 4 年、馬自身 = 前日までの 4 年
SURFACES = ("芝", "ダート")
GROUPS3 = ("良", "稍重", "重不良")
GROUPS6 = tuple(f"{s}・{g}" for s in SURFACES for g in GROUPS3)
WET3 = ("稍重", "重不良")
COMPS = ("ped_sire", "ped_dam", "own_diff", "own_logn", "draw")
VALID_FINISH = (None, "降着", "再騎乗")      # この印の行だけ着順を使う(中止・失格は着外)
NOT_STARTED = ("取消", "競走除外", "発走除外")
MIN_RUNNERS = 5                              # 物差しに使うレース(出走 5 頭以上・全馬に確定単勝・勝ち馬 1 頭)
K_CAP, K_MIN = 1000.0, 1.0                   # 縮める数の上限(FG-008 と同じ)・下限
MIN_CELL, MIN_CELL_OWN = 20, 2               # 縮める数の推定と再現の数に使うマスの最小の走の数
C_REG = 1.0                                  # 重みの L2(sklearn の C と同じ意味)
CORE_CONSTS = (OLD_LOAD, NEW_LOAD, LEARN, DEPTH, SURFACES, GROUPS3, COMPS, VALID_FINISH, NOT_STARTED, MIN_RUNNERS, K_CAP, K_MIN,
               MIN_CELL, MIN_CELL_OWN, C_REG)

TAG_PT = 0.01                                # 札の線 ±1pt(phase276)
DETECT_MIN, TAG_SHARE_MIN = 0.20, 0.03       # dev へ進む線(設計 2 章、counts の前に固定)
N_NULL, N_PLANT = 200, 100
TOL = 5e-7                                   # phase275b の数字の再現(小数 6 桁)
SIM_TAG = 294
WMODELS = {"M": (), "M+A": ("A",), "M+G": ("G",), "M+A+G": ("A", "G")}


def log(msg: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


def sha_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def sha_arr(a) -> str:
    return p.sha_arr(a)


def ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True, timeout=30)


def sigmoid(x):
    return 1.0 / (1.0 + np.exp(-np.asarray(x, dtype=float)))


# ---- 読み込み(テスト 2・3) -----------------------------------------------------------------------------
SQL_RACES = ("SELECT r.race_id, r.date, r.track_code, r.surface, r.distance_m, r.track_condition, r.head_count, r.conditions, "
             "j.cancelled, j.holdout FROM races r JOIN races_jv j ON j.race_id = r.race_id "
             "WHERE r.date BETWEEN ? AND ? AND r.surface IN ('芝', 'ダート')")
SQL_ENTRIES = ("SELECT e.race_id, e.horse_number, e.horse_id, e.finish_position, j.abnormal, e.win_odds FROM entries e "
               "JOIN entries_jv j ON j.race_id = e.race_id AND j.horse_number = e.horse_number JOIN races r ON r.race_id = e.race_id "
               "WHERE r.date BETWEEN ? AND ? AND r.surface IN ('芝', 'ダート')")


def check_hi(hi: str) -> None:
    """読む期間の終わりが上限を越えるなら、開く前に止まる。"""
    if hi > LOAD_HI:
        raise SystemExit(f"読む上限 {LOAD_HI} を越える期間を読もうとした: {hi}(2024-03-30 以降・2025・取り置きは開かない)")


def load_db(path: Path, lo: str, hi: str) -> tuple[dict, dict]:
    """1 つの DB の中央の平地(芝・ダート、障害・中止のレースを除く)。→ (races[rid], entries[rid] = 出走の印つきの馬の一覧)。"""
    check_hi(hi)
    if not Path(path).exists():
        raise SystemExit(f"{Path(path).name} が無い")
    conn = ro(path)
    try:
        races = {}
        for rid, d, tc, surf, dist, cond, heads, conds, canc, hold in conn.execute(SQL_RACES, (lo, hi)):
            if hold:
                raise SystemExit(f"取り置きの印のあるレースを読もうとした: {rid} {d}")
            if canc or m2.is_jump_race(conds, surf):
                continue
            races[rid] = {"date": d, "track": tc or rid[4:6], "surface": surf, "band": p.dist_band(dist), "g3": p.going3(cond),
                          "heads": int(heads) if heads else None}
        entries: dict = defaultdict(list)
        for rid, num, hid, fin, ab, odds in conn.execute(SQL_ENTRIES, (lo, hi)):
            if rid not in races or num is None:
                continue
            valid = ab in VALID_FINISH and fin is not None and int(fin) > 0
            entries[rid].append({"num": int(num), "hid": p.pid(hid), "fin": int(fin) if valid else None, "started": ab not in NOT_STARTED,
                                 "odds": float(odds) if odds and odds > 0 else None})
    finally:
        conn.close()
    bad = [r["date"] for r in races.values() if not (lo <= r["date"] <= hi)]
    if bad:
        raise SystemExit(f"{Path(path).name} の行が {lo}〜{hi} の外: {min(bad)}〜{max(bad)}")
    return races, dict(entries)


def join_years(old: tuple[dict, dict], new: tuple[dict, dict]) -> tuple[dict, dict]:
    """2019 年までの古い DB と 2020 年からの keiba_jv.db を 1 本の履歴にする。同じレースが両方にあれば止まる(2 回数えない)。"""
    (o_r, o_e), (n_r, n_e) = old, new
    dup = sorted(set(o_r) & set(n_r))
    if dup:
        raise SystemExit(f"古い年と新しい年の両方に同じレースがある: {dup[:3]}(つなぎ目で 2 回数える)")
    if o_r and max(r["date"] for r in o_r.values()) >= NEW_LOAD[0]:
        raise SystemExit("古い DB に 2020 年からのレースがある")
    if n_r and min(r["date"] for r in n_r.values()) < NEW_LOAD[0]:
        raise SystemExit("keiba_jv.db に 2019 年までのレースがある")
    return {**o_r, **n_r}, {**o_e, **n_e}


def load_parents(path: Path = JV_DB) -> dict:
    conn = ro(path)
    try:
        return {str(h): (p.pid(s), p.pid(dd)) for h, s, dd in conn.execute("SELECT horse_id, sire_id, damsire_id FROM horses_jv")}
    finally:
        conn.close()


def build_runs(races: dict, entries: dict, parents: dict) -> tuple[dict, dict]:
    """レースを日付順に並べ、出走した馬を 1 行ずつ。→ (R = レースの列, runs = 走の列。runs はレースの順にまとまる)。"""
    order = sorted(races, key=lambda rid: (races[rid]["date"], rid))
    R = {"rids": order, "date": [races[x]["date"] for x in order], "track": [races[x]["track"] for x in order],
         "surface": [races[x]["surface"] for x in order], "band": [races[x]["band"] for x in order],
         "g3": [races[x]["g3"] for x in order], "heads": [races[x]["heads"] for x in order]}
    cols: dict = defaultdict(list)
    for gi, rid in enumerate(order):
        for e in sorted((e for e in entries.get(rid, []) if e["started"]), key=lambda e: e["num"]):
            sire, dam = (parents.get(e["hid"]) or (None, None)) if e["hid"] else (None, None)
            cols["race"].append(gi)
            cols["num"].append(e["num"])
            cols["hid"].append(e["hid"])
            cols["fin"].append(e["fin"])
            cols["odds"].append(np.nan if e["odds"] is None else e["odds"])
            cols["sire"].append(sire)
            cols["dam"].append(dam)
            cols["zone"].append(p.gate_of(e["num"], races[rid]["heads"]))
    runs = {"race": np.array(cols["race"], dtype=int), "num": np.array(cols["num"], dtype=int), "hid": cols["hid"], "fin": cols["fin"],
            "odds": np.array(cols["odds"], dtype=float), "sire": cols["sire"], "dam": cols["dam"], "zone": cols["zone"],
            "y": np.array([1.0 if (f is not None and f <= 3) else 0.0 for f in cols["fin"]])}
    return R, runs


def race_spans(runs: dict) -> list[tuple[int, int]]:
    race = runs["race"]
    if not len(race):
        return []
    cut = np.flatnonzero(np.diff(race)) + 1
    starts, ends = np.r_[0, cut], np.r_[cut, len(race)]
    return list(zip(starts.tolist(), ends.tolist()))


# ---- 物差し(設計 1.1。学びの行だけで当てる) ------------------------------------------------------------------
def market_races(R: dict, runs: dict) -> list[dict]:
    """物差しに使えるレース(出走 5 頭以上・全馬に確定単勝・勝ち馬 1 頭)を M003 の形に。"""
    out = []
    for s, e in race_spans(runs):
        gi = int(runs["race"][s])
        odds = runs["odds"][s:e]
        fins = runs["fin"][s:e]
        n = e - s
        if n < MIN_RUNNERS or not np.all(odds > 0) or sum(1 for f in fins if f == 1) != 1:
            continue
        keys = [str(int(x)) for x in runs["num"][s:e]]
        row = m2.RaceRow(race_id=R["rids"][gi], date=R["date"][gi], keys=keys, X=np.zeros((n, 1)),
                         finish={k: (f if f is not None else m2.DNF_POSITION) for k, f in zip(keys, fins)},
                         horse_numbers={k: int(k) for k in keys}, win_odds=dict(zip(keys, odds.tolist())), conditions=None,
                         race_name=None, no_history_share=0.0, a1_scores=[0.0] * n)
        inv = 1.0 / odds
        out.append({"row": row, "year": R["date"][gi][:4], "date": R["date"][gi], "odds": odds, "logq": np.log(inv / inv.sum()),
                    "n": n, "dirt": int(R["surface"][gi] == "ダート"), "span": (s, e)})
    return out


def fit_market(mraces: list[dict], n_runs: int) -> tuple[np.ndarray, dict]:
    """M-c = M003 の market_cols を fit_version の作りで学びの行(2016-01-01〜2019-12-28)だけに当て、全部のレースの 3着内の見込みを付ける。"""
    train = [x for x in mraces if LEARN[0] <= x["date"] <= LEARN[1]]
    if not train or min(x["date"] for x in train) < LEARN[0] or max(x["date"] for x in train) > LEARN[1]:
        raise SystemExit("物差しの当てはめの行が学びの窓の外にある")
    res = mg.fit_version(train, mraces, (True, ()))
    p3 = np.full(n_runs, np.nan)
    for x, v in zip(mraces, res["p3"]):
        s, e = x["span"]
        p3[s:e] = v
    return p3, {"calib": res["calib"], "inner_years": res["inner_years"], "hold_year": res["hold_year"], "knots": res["knots"],
                "train_races": len(train), "races": len(mraces)}


# ---- 部品(テスト 1・3・4) ---------------------------------------------------------------------------------
def years_back(d: str, k: int) -> str:
    """d の k 年前の同じ日(2/29 は前の年が平年なら 2/28)。"""
    y, md = int(d[:4]) - k, d[4:]
    if md == "-02-29" and not (y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)):
        md = "-02-28"
    return f"{y:04d}{md}"


class YearTables:
    """年ごとの [r の和, 走の数](キーごと)。window(Y) = Y−4〜Y−1 の 4 年の和(前の年の終わりまで)。"""

    def __init__(self) -> None:
        self.t: dict = defaultdict(lambda: defaultdict(lambda: [0.0, 0]))
        self._w: dict = {}

    def add(self, year: int, key: tuple, r: float) -> None:
        c = self.t[year][key]
        c[0] += r
        c[1] += 1

    def window(self, Y: int) -> dict:
        if Y not in self._w:
            m: dict = {}
            for y in range(Y - DEPTH, Y):
                for k, (s, n) in self.t.get(y, {}).items():
                    c = m.setdefault(k, [0.0, 0])
                    c[0] += s
                    c[1] += n
            self._w[Y] = m
        return self._w[Y]


def build_tables(R: dict, runs: dict, r: np.ndarray) -> tuple[YearTables, dict]:
    """血統・枠の年ごとの表と、馬自身の走の並び(r のある走だけ)。"""
    T = YearTables()
    own: dict = defaultdict(lambda: ([], [], [], []))       # 馬 → (日付, 芝ダ, 群, r)
    for i in np.flatnonzero(np.isfinite(r)):
        gi = int(runs["race"][i])
        d, s, g = R["date"][gi], R["surface"][gi], R["g3"][gi]
        Y, v = int(d[:4]), float(r[i])
        for tag, par in (("s", runs["sire"][i]), ("d", runs["dam"][i])):
            if par:
                T.add(Y, (tag, par, s, "*"), v)
                if g:
                    T.add(Y, (tag, par, s, g), v)
        z, b = runs["zone"][i], R["band"][gi]
        if g and z and b is not None:
            T.add(Y, ("c", R["track"][gi], s, b, g, z), v)
            T.add(Y, ("z", s, g, z), v)
        h = runs["hid"][i]
        if h:
            lst = own[h]
            lst[0].append(d)
            lst[1].append(s)
            lst[2].append(g)
            lst[3].append(v)
    return T, dict(own)


def eb_diff(sg: float, ng: int, sa: float, na: int, k: float) -> float:
    """(その群の平均 − 全部の平均)を、差の誤差の大きさ (1/ng − 1/na) と縮める数 k で 0 へ縮める。群が無い・全部がその群なら 0。"""
    if ng <= 0 or na <= ng:
        return 0.0
    return (sg / ng - sa / na) / (1.0 + k * (1.0 / ng - 1.0 / na))


def own_sums(own: dict, h: str | None, lo: str, hi: str, s: str, g: str) -> tuple[float, int, float, int]:
    """馬 h の lo ≦ 日付 < hi の走(r のある走)の、その芝ダ × 群・その芝ダ全体の (r の和, 走の数)。"""
    if not h or h not in own:
        return 0.0, 0, 0.0, 0
    dates, surf, grp, rr = own[h]
    i0, i1 = bisect_left(dates, lo), bisect_left(dates, hi)
    sg = sa = 0.0
    ng = na = 0
    for j in range(i0, i1):
        if surf[j] != s:
            continue
        sa += rr[j]
        na += 1
        if grp[j] == g:
            sg += rr[j]
            ng += 1
    return sg, ng, sa, na


def row_values(i: int, R: dict, runs: dict, T: YearTables, own: dict, K: dict) -> list[float] | None:
    """走 i の 5 列(COMPS の順)。今日の馬場の群が分からない・芝ダの外なら None(確認できない。0 で埋めない)。"""
    gi = int(runs["race"][i])
    d, s, g = R["date"][gi], R["surface"][gi], R["g3"][gi]
    if g is None or s not in SURFACES:
        return None
    Y = int(d[:4])
    W = T.window(Y)
    h = runs["hid"][i]
    # 本人の分(血統の集計から除く。同じ 4 年の窓 = Y−4〜Y−1 の走)
    hg, hng, ha, hna = own_sums(own, h, f"{Y - DEPTH:04d}-01-01", f"{Y:04d}-01-01", s, g)

    def ped(tag: str, par: str | None, k: float) -> float:
        if not par:
            return 0.0
        sg, ng = W.get((tag, par, s, g), (0.0, 0))
        sa, na = W.get((tag, par, s, "*"), (0.0, 0))
        return eb_diff(sg - hg, ng - hng, sa - ha, na - hna, k)

    og, ong, oa, ona = own_sums(own, h, years_back(d, DEPTH), d, s, g)
    z, b = runs["zone"][i], R["band"][gi]
    draw = 0.0
    if z and b is not None:
        sc, nc = W.get(("c", R["track"][gi], s, b, g, z), (0.0, 0))
        sz, nz = W.get(("z", s, g, z), (0.0, 0))
        mz = sz / (nz + K["z"])
        draw = (sc + K["c"] * mz) / (nc + K["c"])
    return [ped("s", runs["sire"][i], K["sire"]), ped("d", runs["dam"][i], K["dam"]), eb_diff(og, ong, oa, ona, K["own"]),
            math.log1p(ong), draw]


def values_for(idx: np.ndarray, R: dict, runs: dict, T: YearTables, own: dict, K: dict) -> np.ndarray:
    """走の一覧の 5 列(計算できない行は nan)。"""
    X = np.full((len(idx), len(COMPS)), np.nan)
    for j, i in enumerate(idx):
        v = row_values(int(i), R, runs, T, own, K)
        if v is not None:
            X[j] = v
    return X


# ---- 縮める数と再現の数(設計 1.1・1.2。学びの行だけ) ----------------------------------------------------------
def k_from(vals: list[float], sigma2: float) -> dict:
    tau2 = float(np.mean(vals)) if vals else 0.0
    k = K_CAP if tau2 <= 0 else float(np.clip(sigma2 / tau2, K_MIN, K_CAP))
    return {"k": k, "tau2": tau2, "cells": len(vals)}


def diff_terms(cells: dict, sigma2: float, min_n: int) -> list[float]:
    """単位(父 × 芝ダ など)ごとの {群: [和, 数], "*": [和, 数]} から、(差² − 誤差の分散) の並び(本当のばらつきの推定の材料)。"""
    out = []
    for c in cells.values():
        sa, na = c.get("*", (0.0, 0))
        for g in GROUPS3:
            sg, ng = c.get(g, (0.0, 0))
            if ng >= min_n and na - ng >= min_n:
                dlt = sg / ng - sa / na
                out.append(dlt * dlt - sigma2 * (1.0 / ng - 1.0 / na))
    return out


def learn_cells(R: dict, runs: dict, r: np.ndarray, mask: np.ndarray) -> dict:
    """学びの行の走(r のある走)から、縮める数の推定に使うマス。"""
    cells = {"sire": defaultdict(dict), "dam": defaultdict(dict), "own": defaultdict(dict), "z": {}, "c": {}}

    def add(tbl: dict, unit, g, v):
        c = tbl[unit].setdefault(g, [0.0, 0])
        c[0] += v
        c[1] += 1

    for i in np.flatnonzero(mask & np.isfinite(r)):
        gi = int(runs["race"][i])
        s, g, v = R["surface"][gi], R["g3"][gi], float(r[i])
        for name, par in (("sire", runs["sire"][i]), ("dam", runs["dam"][i]), ("own", runs["hid"][i])):
            if par:
                add(cells[name], (par, s), "*", v)
                if g:
                    add(cells[name], (par, s), g, v)
        z, b = runs["zone"][i], R["band"][gi]
        if g and z and b is not None:
            for tbl, key in ((cells["z"], (s, g, z)), (cells["c"], (R["track"][gi], s, b, g, z))):
                c = tbl.setdefault(key, [0.0, 0])
                c[0] += v
                c[1] += 1
    return cells


def estimate_k(cells: dict, sigma2: float) -> dict:
    """部品ごとの縮める数(本当のばらつき τ² = 平均(差² − 誤差の分散)、k = σ² ÷ τ²。確認できなければ 1,000)。"""
    out = {"sire": k_from(diff_terms(cells["sire"], sigma2, MIN_CELL), sigma2),
           "dam": k_from(diff_terms(cells["dam"], sigma2, MIN_CELL), sigma2),
           "own": k_from(diff_terms(cells["own"], sigma2, MIN_CELL_OWN), sigma2)}
    vz = [(s / n) ** 2 - sigma2 / n for s, n in cells["z"].values() if n >= MIN_CELL]
    out["z"] = k_from(vz, sigma2)
    vc = []
    for (tr, s, b, g, z), (sc, nc) in cells["c"].items():
        sz, nz = cells["z"].get((s, g, z), (0.0, 0))
        if nc >= MIN_CELL and nz > 0:
            dev = sc / nc - sz / nz
            vc.append(dev * dev - sigma2 / nc)
    out["c"] = k_from(vc, sigma2)
    return out


def reliability(R: dict, runs: dict, r: np.ndarray, mask: np.ndarray) -> dict:
    """奇数日・偶数日の走で作った値どうしの相関(記述だけ。部品の出し入れには使わない)。血統・成績は道悪(稍重 + 重不良)− 全部の差。"""
    halves = []
    parity = np.array([_date.fromisoformat(R["date"][int(g)]).toordinal() % 2 for g in runs["race"]])
    for h in (0, 1):
        tb = {"sire": defaultdict(lambda: [0.0, 0, 0.0, 0]), "dam": defaultdict(lambda: [0.0, 0, 0.0, 0]),
              "own": defaultdict(lambda: [0.0, 0, 0.0, 0]), "c": defaultdict(lambda: [0.0, 0])}
        for i in np.flatnonzero(mask & np.isfinite(r) & (parity == h)):
            gi = int(runs["race"][i])
            s, g, v = R["surface"][gi], R["g3"][gi], float(r[i])
            for name, par in (("sire", runs["sire"][i]), ("dam", runs["dam"][i]), ("own", runs["hid"][i])):
                if par:
                    c = tb[name][(par, s)]
                    c[2] += v
                    c[3] += 1
                    if g in WET3:
                        c[0] += v
                        c[1] += 1
            z, b = runs["zone"][i], R["band"][gi]
            if g and z and b is not None:
                c = tb["c"][(R["track"][gi], s, b, g, z)]
                c[0] += v
                c[1] += 1
        halves.append(tb)
    out = {}
    for name, mn in (("sire", MIN_CELL), ("dam", MIN_CELL), ("own", MIN_CELL_OWN)):
        a, b = [], []
        for unit in set(halves[0][name]) & set(halves[1][name]):
            u, w = halves[0][name][unit], halves[1][name][unit]
            if all(x[1] >= mn and x[3] - x[1] >= mn for x in (u, w)):
                a.append(u[0] / u[1] - u[2] / u[3])
                b.append(w[0] / w[1] - w[2] / w[3])
        out[name] = {"pearson": round(float(np.corrcoef(a, b)[0, 1]), 4) if len(a) > 2 else None, "units": len(a)}
    a, b = [], []
    for key in set(halves[0]["c"]) & set(halves[1]["c"]):
        u, w = halves[0]["c"][key], halves[1]["c"][key]
        if u[1] >= MIN_CELL and w[1] >= MIN_CELL:
            a.append(u[0] / u[1])
            b.append(w[0] / w[1])
    out["draw"] = {"pearson": round(float(np.corrcoef(a, b)[0, 1]), 4) if len(a) > 2 else None, "units": len(a)}
    out["note"] = "記述だけ(FG-008・FG-009 の線 0.2 と並べて読む。部品の出し入れには使わない)"
    return out


# ---- 重み(設計 1.3) ------------------------------------------------------------------------------------------
def group6(surface: str, g3: str) -> int:
    return SURFACES.index(surface) * len(GROUPS3) + GROUPS3.index(g3)


def fit_weights(X: np.ndarray, grp: np.ndarray, off: np.ndarray, y: np.ndarray, C: float = C_REG) -> dict:
    """3着内のロジスティック。市場のロジットはずらしの項(係数 1)、列 = 部品の標準化 × 6 群(群ごとの重み)+ 群ごとの切片(罰なし)。
    損失 = Σ 対数損失 + ||重み||² ÷ (2C)(sklearn の C と同じ)。"""
    from scipy.optimize import minimize

    mu, sd = X.mean(axis=0), X.std(axis=0)
    sd[sd < 1e-12] = 1.0
    Z = (X - mu) / sd
    G6, K5, N = len(GROUPS6), X.shape[1], len(y)
    masks = [grp == g for g in range(G6)]

    def f(th):
        W, b = th[:G6 * K5].reshape(G6, K5), th[G6 * K5:]
        eta = off + np.einsum("ij,ij->i", Z, W[grp]) + b[grp]
        res = sigmoid(eta) - y
        loss = (np.sum(np.logaddexp(0.0, eta) - y * eta) + 0.5 / C * np.sum(W * W)) / N
        gW = np.vstack([(res[m, None] * Z[m]).sum(axis=0) for m in masks]) + W / C
        gb = np.bincount(grp, weights=res, minlength=G6)
        return loss, np.r_[gW.ravel(), gb] / N

    out = minimize(f, np.zeros(G6 * K5 + G6), jac=True, method="L-BFGS-B", options={"maxiter": 20000, "gtol": 1e-10, "ftol": 1e-14})
    gmax = float(np.max(np.abs(out.jac)))
    if gmax > 1e-6:
        raise SystemExit(f"重みの当てはめが収束しない(勾配の最大 {gmax:.2e}・{out.message})")
    W, b = out.x[:G6 * K5].reshape(G6, K5), out.x[G6 * K5:]
    return {"mu": mu.tolist(), "sd": sd.tolist(), "W": W.tolist(), "b": b.tolist(), "n_iter": int(out.nit), "grad_max": gmax,
            "loss_per_row": float(out.fun), "rows": int(N), "rows_by_group": {GROUPS6[g]: int(m.sum()) for g, m in enumerate(masks)}}


def g_values(X: np.ndarray, grp: np.ndarray, wfit: dict) -> np.ndarray:
    """AI の出力 G(ロジットのずれ。切片は入れない)。計算できない行(X が nan)は nan。"""
    mu, sd, W = np.array(wfit["mu"]), np.array(wfit["sd"]), np.array(wfit["W"])
    Z = (X - mu) / sd
    g = np.full(len(X), np.nan)
    ok = np.isfinite(Z).all(axis=1) & (grp >= 0)
    g[ok] = np.einsum("ij,ij->i", Z[ok], W[grp[ok]])
    return g


def groups_of(idx: np.ndarray, R: dict, runs: dict) -> np.ndarray:
    out = np.full(len(idx), -1, dtype=int)
    for j, i in enumerate(idx):
        gi = int(runs["race"][int(i)])
        s, g = R["surface"][gi], R["g3"][gi]
        if s in SURFACES and g in GROUPS3:
            out[j] = group6(s, g)
    return out


def run_dates(R: dict, runs: dict) -> np.ndarray:
    return np.array([R["date"][int(g)] for g in runs["race"]])


def fit_core(R: dict, runs: dict) -> dict:
    """学びの行だけで物差し・縮める数・重みを当てる(テスト 2: 評価の行の結果を変えても同じ物になる)。"""
    mraces = market_races(R, runs)
    p3, minfo = fit_market(mraces, len(runs["y"]))
    r = runs["y"] - p3
    dates = run_dates(R, runs)
    learn = (dates >= LEARN[0]) & (dates <= LEARN[1])
    sigma2 = float(np.mean(r[learn & np.isfinite(r)] ** 2))
    kinfo = estimate_k(learn_cells(R, runs, r, learn), sigma2)
    K = {k: v["k"] for k, v in kinfo.items()}
    T, own = build_tables(R, runs, r)
    rows = np.flatnonzero(learn & np.isfinite(r))
    grp = groups_of(rows, R, runs)
    X = values_for(rows, R, runs, T, own, K)
    ok = (grp >= 0) & np.isfinite(X).all(axis=1)
    rows, grp, X = rows[ok], grp[ok], X[ok]
    wfit = fit_weights(X, grp, ym.logit(np.clip(p3[rows], 1e-6, 1 - 1e-6)), runs["y"][rows])
    return {"p3": p3, "r": r, "market": minfo, "sigma2": sigma2, "k": kinfo, "K": K, "weights": wfit, "T": T, "own": own,
            "learn_rows": rows, "learn_mask": learn}


CORE_FUNCS = (load_db, join_years, load_parents, build_runs, race_spans, market_races, fit_market, years_back, YearTables, build_tables,
              eb_diff, own_sums, row_values, values_for, k_from, diff_terms, learn_cells, estimate_k, fit_weights, g_values, groups_of,
              fit_core)


def core_sha() -> str:
    """AI の中身(読み込み・物差し・部品・縮める数・重み)のコードと数の sha256。counts・dev の後で変えたら止まる。"""
    h = hashlib.sha256()
    for f in CORE_FUNCS:
        h.update(inspect.getsource(f).encode("utf-8"))
    h.update(repr(CORE_CONSTS).encode("utf-8"))
    return h.hexdigest()


# ---- 決め(テスト 5) -------------------------------------------------------------------------------------------
def reading_main(pt: float, hi: float) -> str:
    """① 新しい情報の読み(対数損失の差。負 = 良い側)。"""
    if hi < 0:
        return "甲"
    return "乙" if pt < 0 else "丙"


def decide(reading: str, beta: float, tag_pt: float | None, tag_lo: float | None) -> tuple[str, str]:
    """設計 2 章の決め(先に固定)。→ (印, 文)。"""
    if reading == "丙" or not beta > 0 or tag_pt is None or not tag_pt > 0:
        return "no_display", "出さない(2027 年春の材料)"
    if reading == "甲" and tag_lo is not None and tag_lo > 0:
        return "design", "表示と前向きの記録の設計へ(おすすめ)"
    return "ask", "表示するかをユーザーに聞く(表示だけなら出してよい。「予想2 に足す情報は確認できない」と書く)"


def dev_go(detect_share: float, tag_share: float) -> tuple[bool, str]:
    """dev へ進む線(counts の前に固定): 見つかる割合 20% 未満、または ±1pt に届く馬が道悪の馬の 3% 未満なら回さない。"""
    why = []
    if detect_share < DETECT_MIN:
        why.append(f"見つかる割合 {detect_share:.1%} < {DETECT_MIN:.0%}")
    if tag_share < TAG_SHARE_MIN:
        why.append(f"±1pt に届く馬 {tag_share:.1%} < {TAG_SHARE_MIN:.0%}")
    return (not why), ("dev へ進む" if not why else "dev は回さない(" + "・".join(why) + ")。前向きの記録だけにするか、止めるかをユーザーに聞く")


# ---- 守り(テスト 6) -------------------------------------------------------------------------------------------
def ledger_guard(text: str) -> None:
    at6 = text.find(LEDGER_CH6)
    n_all, n6 = text.count(LEDGER_MARK), (text[at6:].count(LEDGER_MARK) if at6 >= 0 else 0)
    if not (n_all == 1 and n6 == 1):
        raise SystemExit(f"台帳 6 章に「{LEDGER_MARK}」がちょうど 1 つでない(6 章 {n6}・全体 {n_all})")


def once_guard(path: Path) -> None:
    if Path(path).exists():
        raise SystemExit(f"{Path(path).name} がある。この段は 1 回だけ")


def git_clean() -> None:
    rel = THIS.relative_to(ROOT).as_posix()
    tracked = subprocess.run(["git", "ls-files", "--error-unmatch", "--", rel], cwd=ROOT, capture_output=True, text=True).returncode == 0
    dirty = subprocess.run(["git", "status", "--porcelain", "--", *DEPS, "src", "config"], cwd=ROOT, capture_output=True,
                           text=True).stdout.strip()
    if not tracked or dirty:
        raise SystemExit(f"道具か使うコードにコミットしていない変更がある:\n{dirty or rel + ' が git に無い'}")


def guards(off_hours: bool) -> dict:
    import phase286_going as g286

    git_clean()
    bad = mg.freeze_mismatches()
    if bad:
        raise SystemExit(f"凍結のハッシュが違う: {bad}")
    if JV_LOCK.exists():
        raise SystemExit(f"JV-Link の lock がある({JV_LOCK.name})。取得中なので DB を開かない")
    return g286.resource_guard(off_hours)


def deps_sha() -> dict:
    return {d: sha_file(ROOT / d) for d in DEPS}


def write_json(path: Path, obj) -> str:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tmp = Path(path).with_suffix(".json.tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=p._json_default), encoding="utf-8")
    tmp.replace(path)
    return sha_file(path)


# ---- 実データの準備 -------------------------------------------------------------------------------------------
def load_ai_inputs() -> tuple[dict, dict, dict]:
    t0 = time.time()
    races, entries = join_years(load_db(OLD_DB, *OLD_LOAD), load_db(JV_DB, *NEW_LOAD))
    parents = load_parents()
    R, runs = build_runs(races, entries, parents)
    dates = run_dates(R, runs)
    info = {"races": len(R["rids"]), "runs": int(len(runs["y"])),
            "first_date": min(R["date"]), "last_date": max(R["date"]),
            "races_sha256": p.sha_lines(R["rids"]), "runs_sha256": p.sha_lines(f"{R['rids'][g]}:{n}" for g, n in zip(runs["race"], runs["num"])),
            "sire_known_learn": round(float(np.mean([s is not None for s, d in zip(runs["sire"], dates) if LEARN[0] <= d <= LEARN[1]])), 4),
            "dam_known_learn": round(float(np.mean([s is not None for s, d in zip(runs["dam"], dates) if LEARN[0] <= d <= LEARN[1]])), 4),
            "load_sec": round(time.time() - t0, 1)}
    log(f"AI の材料: レース {info['races']}・走 {info['runs']}({info['first_date']}〜{info['last_date']})")
    return R, runs, info


def prepare(fit_rec: dict | None = None) -> dict:
    """読み込み → 物差し → 縮める数 → 表 → 重み。fit_rec があれば、学びの数(物差しの見込み・縮める数・重み)が fit.json と同じかを確かめる。"""
    R, runs, info = load_ai_inputs()
    core = fit_core(R, runs)
    if fit_rec is not None:
        if fit_rec["inputs"]["runs_sha256"] != info["runs_sha256"]:
            raise SystemExit("AI の材料の走が fit.json の時と違う")
        if fit_rec["p3_sha256"] != sha_arr(core["p3"]):
            raise SystemExit("物差しの見込みが fit.json の時と違う")
        if fit_rec["K"] != core["K"] or fit_rec["weights"]["W"] != core["weights"]["W"]:
            raise SystemExit("縮める数か重みが fit.json の時と違う")
    return {"R": R, "runs": runs, "info": info, **core}


def eval_g(A: dict) -> tuple[dict, np.ndarray]:
    """評価の窓の走(2022-01-01〜2024-03-29)の G。→ ((race_id, 馬番) → G, 計算できない理由の数)。"""
    R, runs = A["R"], A["runs"]
    dates = run_dates(R, runs)
    idx = np.flatnonzero((dates >= EVAL[0]) & (dates <= EVAL[1]))
    grp = groups_of(idx, R, runs)
    X = values_for(idx, R, runs, A["T"], A["own"], A["K"])
    G = g_values(X, grp, A["weights"])
    gmap = {(R["rids"][int(runs["race"][i])], int(runs["num"][i])): float(v) for i, v in zip(idx, G)}
    why = Counter("going_unknown" if gg < 0 else ("ok" if np.isfinite(v) else "nan") for gg, v in zip(grp, G))
    return gmap, why


# ---- 評価の土台(phase275・275b を import して呼ぶ) ------------------------------------------------------------
def base_eval(payouts: bool) -> dict:
    import phase275b_place_yardstick as pb

    D, rec = pb.load_with_place(payouts=payouts)
    PL = pb.place_cols(D["P"], rec)
    del rec
    P, E = D["P"], D["E"]
    S = {"A": p.fixed_scores(p.logit(E["a"]))}
    S["mkt"] = pb.stage1_mkt2(P, PL, E, P["y"])
    return {"D": D, "PL": PL, "S": S, "y": P["y"][E["pidx"]], "pb": pb}


def attach_g(B: dict, gmap: dict, R: dict) -> dict:
    """評価の行に G をつなぎ、道悪・良の行の印を作る(レースの全馬に G がそろうレースだけ)。"""
    E = B["D"]["E"]
    keys = [(E["rids"][g], int(n)) for g, n in zip(E["gid"], E["num"])]
    G = np.array([gmap.get(k, np.nan) for k in keys])
    g3 = dict(zip(R["rids"], R["g3"]))
    race_g = [g3.get(rid) for rid in E["rids"]]
    complete = np.ones(len(E["rids"]), dtype=bool)
    complete[np.unique(E["gid"][~np.isfinite(G)])] = False
    wet = np.array([x in WET3 for x in race_g])[E["gid"]] & complete[E["gid"]]
    good = np.array([x == "良" for x in race_g])[E["gid"]] & complete[E["gid"]]
    B["S"]["G"] = p.fixed_scores(np.where(np.isfinite(G), G, 0.0))   # そろわないレースの行は wet・good に入らないので使われない
    Gc = np.full(len(G), np.nan)
    for m in (wet, good):
        rows = np.flatnonzero(m)
        Gc[rows] = p.center(G[rows], E["gid"][rows])
    B.update({"G": G, "Gc": Gc, "wet": wet, "good": good,
              "attach": {"eval_horses": int(len(G)), "eval_races": int(len(E["rids"])), "no_g_horses": int((~np.isfinite(G)).sum()),
                         "incomplete_races": int((~complete).sum()), "wet_races": int(len(np.unique(E["gid"][wet]))),
                         "wet_horses": int(wet.sum()), "good_races": int(len(np.unique(E["gid"][good]))), "good_horses": int(good.sum()),
                         "going_unknown_races": int(sum(1 for x in race_g if x is None))}})
    return B


def stage2_rows(S: dict, E: dict, y: np.ndarray, models: tuple[str, ...], mask: np.ndarray) -> dict:
    """phase275 1.4 の年を外した塊の 2 段目を、mask の行だけで当てて評価する(比べる型どうし同じ行・同じ塊)。"""
    N = len(y)
    ll = {m: np.full(N, np.nan) for m in models}
    for Y in p.FOLDS:
        tr, ev = np.flatnonzero((E["fold"] != Y) & mask), np.flatnonzero((E["fold"] == Y) & mask)
        if not len(tr) or not len(ev):
            raise SystemExit(f"塊 {Y} の行が無い(当てはめ {len(tr)}・評価 {len(ev)})")
        for m in models:
            f = p.fit2(p.design2(S, WMODELS[m], tr, "train", Y, E["gid"]), y[tr])
            ll[m][ev] = ym.binary_ll(p.prob2(f, p.design2(S, WMODELS[m], ev, "eval", Y, E["gid"])), y[ev])
    return ll


def sub_day(E: dict, mask: np.ndarray):
    rows = np.flatnonzero(mask)
    races = np.unique(E["gid"][rows])
    _, sub_gid = np.unique(E["gid"][rows], return_inverse=True)
    return rows, p.DayCI([E["race_dates"][g] for g in races], sub_gid), sub_gid


def amounts(m_logit: np.ndarray, gc: np.ndarray, beta: float) -> np.ndarray:
    """画面の量 = 市場の見込みに β·G を足した 3着内 − 市場の見込み。"""
    return sigmoid(m_logit + beta * gc) - sigmoid(m_logit)


# ---- --fit ----------------------------------------------------------------------------------------------------
def cmd_fit(off_hours: bool) -> None:
    t0 = time.time()
    once_guard(FIT_JSON)
    res = guards(off_hours)
    A = prepare()
    R, runs = A["R"], A["runs"]
    rel = reliability(R, runs, A["r"], A["learn_mask"])
    w = A["weights"]
    out = {"made_at": datetime.now().astimezone().isoformat(timespec="seconds"), "tool_sha256": sha_file(THIS), "core_sha256": core_sha(),
           "deps_sha256": deps_sha(), "resources": res, "windows": {"old_load": OLD_LOAD, "new_load": NEW_LOAD, "learn": LEARN, "eval": EVAL,
                                                                     "depth_years": DEPTH},
           "inputs": A["info"], "market": A["market"], "p3_sha256": sha_arr(A["p3"]),
           "market_races_share": round(A["market"]["races"] / A["info"]["races"], 4),
           "sigma2": A["sigma2"], "k_estimates": A["k"], "K": A["K"], "reliability": rel, "weights": w,
           "comps": COMPS, "groups6": GROUPS6,
           "note": "学びの行(2016-01-01〜2019-12-28)の結果だけで当てた。評価の窓の結果は物差し・縮める数・重みに入らない(テスト 2)。",
           "runtime_sec": round(time.time() - t0, 1)}
    sha = write_json(FIT_JSON, out)
    log(f"fit.json を書いた(sha256 {sha[:12]})。縮める数 {A['K']}・学びの行 {w['rows']}")


# ---- --counts -------------------------------------------------------------------------------------------------
def cmd_counts(off_hours: bool) -> None:
    t0 = time.time()
    once_guard(COUNTS_JSON)
    if not FIT_JSON.exists():
        raise SystemExit("fit.json が無い(先に --fit)")
    fit_rec = json.loads(FIT_JSON.read_text(encoding="utf-8"))
    if fit_rec["core_sha256"] != core_sha():
        raise SystemExit("AI の中身のコードが fit の時と違う(fit からやり直す)")
    res = guards(off_hours)
    A = prepare(fit_rec)
    gmap, gwhy = eval_g(A)
    R = A["R"]
    del A
    B = attach_g(base_eval(payouts=False), gmap, R)
    D, S, y = B["D"], B["S"], B["y"]
    P, BP, E = D["P"], D["BP"], D["E"]
    wet, good = B["wet"], B["good"]
    m = S["mkt"]["outer"]
    amt_wet, amt_good = amounts(m[wet], B["Gc"][wet], 1.0), amounts(m[good], B["Gc"][good], 1.0)
    tag_share = float(np.mean(np.abs(amt_wet) >= TAG_PT))
    # 見分けられる差(phase275 1.6 の作り。結果は使わない: 10 分前の単勝から引いた乱数の結果で市場を当て直し、2 段目を道悪の行で)
    rows, day_w, _ = sub_day(E, wet)
    n = len(P["y"])
    gp = np.full(n, np.nan)
    gp[E["pidx"][rows]] = B["Gc"][rows]
    up, dn = p.tails(gp, E["pidx"][rows], n)
    delta = p.find_delta(P["logq"], P["gid"], up, dn)
    plant = delta * (up.astype(float) - dn.astype(float))
    sims = {"null": [], "plant": []}
    for kind, n_sim, add in (("null", N_NULL, np.zeros(n)), ("plant", N_PLANT, plant)):
        for i in range(n_sim):
            rng = np.random.default_rng([p.SEED, SIM_TAG, 0 if kind == "null" else 1, i])
            y_pool = p.draw_top3(P["logq"] + add, P["gid"], rng)
            Ss = p.stage1_all(P, BP, E, y_pool, D["bpar"], ("mkt",), base={"A": S["A"], "G": S["G"]})
            ll = stage2_rows(Ss, E, y_pool[E["pidx"]], ("M+A", "M+A+G"), wet)
            pt, lo, hi = day_w.ci((ll["M+A+G"] - ll["M+A"])[rows])
            sims[kind].append({"point": pt, "lo": lo, "hi": hi, "found": hi < 0})
            if (i + 1) % 25 == 0:
                log(f"乱数の結果 {kind} {i + 1}/{n_sim}")
    detect = float(np.mean([s["found"] for s in sims["plant"]]))
    go, go_text = dev_go(detect, tag_share)
    q = lambda v: [round(float(x), 6) for x in np.quantile(v, [0.025, 0.5, 0.975])]  # noqa: E731
    out = {"made_at": datetime.now().astimezone().isoformat(timespec="seconds"), "tool_sha256": sha_file(THIS), "core_sha256": core_sha(),
           "fit_sha256": sha_file(FIT_JSON), "deps_sha256": deps_sha(), "resources": res,
           "eval_input_sha256": p.input_hashes(D), "g_sha256": sha_arr(B["G"]), "eval_g_why": dict(gwhy), "attach": B["attach"],
           "wet_by_fold": {Y: {"races": int(len(np.unique(E["gid"][wet & (E["fold"] == Y)]))), "horses": int((wet & (E["fold"] == Y)).sum())}
                           for Y in p.FOLDS},
           "tag_share_wet": round(tag_share, 4), "tag_share_good": round(float(np.mean(np.abs(amt_good) >= TAG_PT)), 4),
           "tag_counts_wet": {"up": int((amt_wet >= TAG_PT).sum()), "down": int((amt_wet <= -TAG_PT).sum())},
           "amount_wet_quantiles_pt": [round(100 * float(x), 3) for x in np.quantile(amt_wet, [0.01, 0.1, 0.5, 0.9, 0.99])],
           "gc_sd_wet": round(float(np.std(B["Gc"][wet])), 5),
           "detect": {"delta": delta, "up": int(up.sum()), "down": int(dn.sum()), "found_share": round(detect, 4),
                      "null_point_q": q([s["point"] for s in sims["null"]]), "null_found_share": round(float(np.mean([s["found"] for s in sims["null"]])), 4),
                      "plant_point_q": q([s["point"] for s in sims["plant"]]),
                      "note": "乱数の結果は 10 分前の単勝から引くので、乱数の世界では複勝の列は情報を足さない。市場は元の作り(phase275 の fit_mkt)で当て直す"},
           "reliability": fit_rec["reliability"], "K": fit_rec["K"],
           "dev_go": go, "dev_go_text": go_text, "runtime_sec": round(time.time() - t0, 1)}
    sha = write_json(COUNTS_JSON, out)
    log(f"counts.json を書いた(sha256 {sha[:12]})。{go_text}")


# ---- --dev ----------------------------------------------------------------------------------------------------
def group_diff_ci(day, sub_gid: np.ndarray, v: np.ndarray, up: np.ndarray, dn: np.ndarray) -> tuple[float, float, float]:
    """「得意 − 苦手」の(実際 − 見込み)の平均の差と、開催日ブロックの 95% 区間。"""
    R = int(sub_gid.max()) + 1
    B = day.B

    def boot(sel):
        num = B.sums(np.bincount(sub_gid, weights=v * sel, minlength=R))
        den = B.sums(np.bincount(sub_gid, weights=sel.astype(float), minlength=R))
        with np.errstate(invalid="ignore", divide="ignore"):
            return (B.C @ num) / (B.C @ den)

    pt = float(v[up].mean() - v[dn].mean())
    b = boot(up) - boot(dn)
    return pt, float(np.nanpercentile(b, 2.5)), float(np.nanpercentile(b, 97.5))


def cmd_dev(off_hours: bool, dry: bool = False) -> None:
    """dry = 空回し: 道悪・良の行の 3着内を 10 分前の単勝から引いた乱数の結果に替えて最後まで通す(本物の結果と払戻は読まない。
    土台の再現だけは phase275b の数字の計算し直し)。出力は dev_dry.json で、何度でも動かせる。"""
    t0 = time.time()
    out_path = OUT_DIR / "dev_dry.json" if dry else DEV_JSON
    if not dry:
        once_guard(DEV_JSON)
    for f in (FIT_JSON, COUNTS_JSON, RUN2):
        if not f.exists():
            raise SystemExit(f"{f.name} が無い")
    fit_rec = json.loads(FIT_JSON.read_text(encoding="utf-8"))
    counts = json.loads(COUNTS_JSON.read_text(encoding="utf-8"))
    if not dry and not counts.get("dev_go"):
        raise SystemExit(f"counts の dev へ進む線を越えていない: {counts.get('dev_go_text')}")
    if fit_rec["core_sha256"] != core_sha() or counts["fit_sha256"] != sha_file(FIT_JSON):
        raise SystemExit("AI の中身か fit.json が counts の時と違う")
    if not dry:
        ledger_guard(LEDGER.read_text(encoding="utf-8"))
    res = guards(off_hours)
    A = prepare(fit_rec)
    gmap, _ = eval_g(A)
    R = A["R"]
    del A
    B = attach_g(base_eval(payouts=not dry), gmap, R)
    D, S, y = B["D"], B["S"], B["y"]
    E = D["E"]
    if p.input_hashes(D) != counts["eval_input_sha256"] or sha_arr(B["G"]) != counts["g_sha256"]:
        raise SystemExit("評価の行か G が counts の時と違う")
    # 土台の再現: phase275b の「市場2 + 予想2 対 市場2」を小数 6 桁まで
    run2 = json.loads(RUN2.read_text(encoding="utf-8"))
    st = p.stage2(S, E, y, ("M", "M+A"), best=False)
    chk = p.compare(p.DayCI(E["race_dates"], E["gid"]), st["ll"]["M+A"] - st["ll"]["M"], "市場2 + A 対 市場2")
    want = run2["compare"]["M2+A_vs_M2"]
    gap = max(abs(float(a) - float(b)) for a, b in zip([chk["diff_per_horse"], *chk["ci95"]], [want["diff_per_horse"], *want["ci95"]]))
    if gap >= TOL:
        raise SystemExit(f"土台(市場2 + 予想2)が phase275b の run2.json と合わない(ずれ {gap:.2e})。新しい数字は出さない")
    log("土台の再現: phase275b の run2.json と一致")
    if dry:   # ここから先の 3着内は乱数の結果(10 分前の単勝の強さから 3 頭を引く)。本物の結果は使わない
        y = p.draw_top3(D["P"]["logq"], D["P"]["gid"], np.random.default_rng([p.SEED, SIM_TAG, 9]))[E["pidx"]]
    wet, good = B["wet"], B["good"]
    rows_w, day_w, gid_w = sub_day(E, wet)
    rows_g, day_g, _ = sub_day(E, good)
    # ① 新しい情報
    llw = stage2_rows(S, E, y, ("M", "M+A", "M+G", "M+A+G"), wet)
    main = day_w.ci((llw["M+A+G"] - llw["M+A"])[rows_w])
    reading = reading_main(main[0], main[2])
    side_mg = day_w.ci((llw["M+G"] - llw["M"])[rows_w])
    llg = stage2_rows(S, E, y, ("M+A", "M+A+G"), good)
    side_good = day_g.ci((llg["M+A+G"] - llg["M+A"])[rows_g])
    # ② 量の物差し β(道悪の全部の行で「市場2 + β·G」)
    m = S["mkt"]["outer"]
    mu, sd, lr = p.fit2(np.column_stack([m[rows_w], B["Gc"][rows_w]]), y[rows_w])
    beta = float(lr.coef_[0][1] / sd[1])
    # ③ 札の群(β を掛けた画面の量が ±1pt 以上)
    amt = amounts(m[rows_w], B["Gc"][rows_w], beta)
    resid = y[rows_w] - sigmoid(m[rows_w])
    up, dn = amt >= TAG_PT, amt <= -TAG_PT
    tag = {"up": {"horses": int(up.sum()), "amount_pt": round(100 * float(amt[up].mean()), 3) if up.any() else None,
                  "actual_minus_market_pt": round(100 * float(resid[up].mean()), 3) if up.any() else None},
           "down": {"horses": int(dn.sum()), "amount_pt": round(100 * float(amt[dn].mean()), 3) if dn.any() else None,
                    "actual_minus_market_pt": round(100 * float(resid[dn].mean()), 3) if dn.any() else None}}
    tag_ci = group_diff_ci(day_w, gid_w, resid, up, dn) if (up.any() and dn.any()) else (None, None, None)
    tag["diff_pt"] = None if tag_ci[0] is None else [round(100 * x, 3) for x in tag_ci]
    verdict, text = decide(reading, beta, tag_ci[0], tag_ci[1])
    # 副: G の 5 分位 × 道悪・良 の 10 マス
    pay = np.zeros(len(y)) if dry else B["pb"].place_rows(D)
    cells = {}
    for name, rows in (("道悪", rows_w), ("良", rows_g)):
        gc = B["Gc"][rows]
        edges = np.quantile(gc, [0.2, 0.4, 0.6, 0.8])
        band = np.searchsorted(edges, gc, side="right")
        a1, ab = amounts(m[rows], gc, 1.0), amounts(m[rows], gc, beta)
        rr = y[rows] - sigmoid(m[rows])
        for q in range(5):
            s_ = band == q
            cells[f"{name}・第{q + 1}分位"] = {"horses": int(s_.sum()), "amount_pt_learn": round(100 * float(a1[s_].mean()), 3),
                                              "amount_pt_beta": round(100 * float(ab[s_].mean()), 3),
                                              "actual_minus_market_pt": round(100 * float(rr[s_].mean()), 3),
                                              "place_roi": round(float(pay[rows][s_].sum() / (100 * s_.sum())), 4)}
    fmt = lambda c: {"diff_per_horse": round(c[0], 7), "ci95": [round(c[1], 7), round(c[2], 7)]}  # noqa: E731
    out = {"made_at": datetime.now().astimezone().isoformat(timespec="seconds"), "tool_sha256": sha_file(THIS), "core_sha256": core_sha(),
           "fit_sha256": sha_file(FIT_JSON), "counts_sha256": sha_file(COUNTS_JSON), "run2_sha256": sha_file(RUN2), "resources": res,
           "base_check": {"M2+A_vs_M2": chk, "max_gap": gap}, "attach": B["attach"],
           "main": {**fmt(main), "reading": reading, "horses": int(len(rows_w)),
                    "label": "① 新しい情報 = 道悪のレースの (市場2 + 予想2 + G) − (市場2 + 予想2) の 3着内の対数損失/頭"},
           "beta": beta, "tag_groups": tag, "decision": verdict, "decision_text": text,
           "side": {"M2+G_vs_M2_wet": fmt(side_mg), "main_on_good": {**fmt(side_good), "horses": int(len(rows_g))}},
           "cells": cells, "n_looked": "① 1 + ② 1 + ③ 1 + 副 2 + 10 マス(設計 2 章)",
           "note": ("空回し(3着内は乱数の結果、払戻は読まない。数字に意味は無い)" if dry else
                    "開発の窓(2022〜24、何度も読んだ窓)の読み直し。どの結果でも「確認」と書かない。回収率は読みに使わない。"),
           "dry": dry, "runtime_sec": round(time.time() - t0, 1)}
    sha = write_json(out_path, out)
    log(f"{out_path.name} を書いた(sha256 {sha[:12]})。" + ("空回し(数字に意味は無い)" if dry else f"① {reading}・β {beta:.3f}・決め: {text}"))


def main(argv: list[str]) -> int:
    off = "--off-hours" in argv
    if "--fit" in argv:
        cmd_fit(off)
    elif "--counts" in argv:
        cmd_counts(off)
    elif "--dev-dry" in argv:
        cmd_dev(off, dry=True)
    elif "--dev" in argv:
        cmd_dev(off)
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
