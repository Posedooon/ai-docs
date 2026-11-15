"""phase291 雨の得意・不得意を予想2 が拾えているか/馬場で見込みを直せるか(中央、記述と探索・別の窓での読み直し)。
設計 reports/phase291_wet_aptitude_design.md(v1.3)。測るだけで、cli.py・model.py・model_v2.py・model_v2.json・v3_features・
jvdata・phase197 の道具・画面は変えない(import して呼ぶだけ)。外部アクセスなし。

- 窓: W = 2014-06-07〜2019-12-28 の平地(全馬に確定単勝オッズ)。2012-01-01〜2014-06-06 は過去走の材料としてだけ読む。
  A = 2021-01-01〜2024-03-29(読み込みは 2020-01-01〜2024-03-29 で止める)。2025 以降と取り置きの 2026-01〜09 は読まない。
- 古い年: phase163 の写し data/raw/jravan/target_snapshot から keiba_jv_old.db を作る(sha256 を registration.json と照らす)。
  keiba_jv_hist.db・scripts/jvhist・TARGET の年のフォルダは開かない。
- 問い 1: x = その芝ダでの「道悪の平均 − 良の平均」(going_features の wet_diff_today に今日の向きを掛けて戻す。血統は空)。
  帯 = 道悪と良の両方の走がある馬の x の 5 分位(境は W の全部の馬から)+ 経験なし。
  Q1 = s(道悪のレース) − s(良のレース)、s = 第 5 分位の残差 − 第 1 分位の残差、残差 = 3着内の実際 − 見込みの平均。
  Q1m(市場の見込み M-c)・Q1c(6 群の温度で直した見込み)も同じ開催日ブロックの引き直しで同時に。
- 問い 2: Q2 = W の全馬の 3着内の対数損失 ×1000/頭 の(芝ダごとの温度 − 芝ダ × 3 群の温度)。温度は A で格子から当てる。

  uv run python scripts/phase291_wet_aptitude.py --convert      写しから keiba_jv_old.db を作る(形の門 G1。1 回だけ)
  uv run python scripts/phase291_wet_aptitude.py --counts       突き合わせ G2・欠けの率・古い年の値の門 G3・件数(成績は出さない。1 回だけ)
  uv run python scripts/phase291_wet_aptitude.py --accept-gates "<ユーザーの判断>"  counts の止まり(古い年の値の門・欠けの率だけ)を
                                                                ユーザーの判断で越えた記録 accept.json(1 回だけ。set-m1 の前)
  uv run python scripts/phase291_wet_aptitude.py --set-m1 <pt>  線 M1(pt)を固定(counts の後・台帳の開始の行の前。1 回だけ)
  uv run python scripts/phase291_wet_aptitude.py --dev          問い 1・2 を 1 回だけ(counts.json と m1.json が要る)
  --convert・--counts・--dev の後ろに --off-hours を付けると、土日・21:30〜07:30 でも動かす(ユーザーの指示のときだけ。
  夜はパドックの夜の処理を先に data/paddock/STOP で止めておく。確約の残り 6GB は同じく見る)。
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import subprocess
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import db_window as dw  # noqa: E402
import hist_recheck as hrc  # noqa: E402
import m003_group_compare as mg  # noqa: E402
import phase197_build_jv_db as p197  # noqa: E402
import phase283_web_ideas as g283  # noqa: E402
import phase286_going as g286  # noqa: E402
import v3_features as v3f  # noqa: E402
from keiba_ai import jvdata as J  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402
from keiba_ai import storage  # noqa: E402
from keiba_ai.model import HorseRaceAdvisor  # noqa: E402
from keiba_ai.probabilities import apply_temperature, compute_finish_probabilities  # noqa: E402

THIS = Path(__file__).resolve()
OUT_DIR = ROOT / "reports" / "phase291_logs"
OLD_DB = ROOT / "keiba_jv_old.db"
JV_DB = ROOT / "keiba_jv.db"
HIST_DB, MAIN_DB = hrc.HIST_DB, hrc.MAIN_DB
SNAPSHOT = ROOT / "data" / "raw" / "jravan" / "target_snapshot"
REGISTRATION = ROOT / "reports" / "phase163_logs" / "registration.json"
CODE_FILES = (THIS, ROOT / "scripts" / "phase286_going.py", ROOT / "scripts" / "m003_group_compare.py",
              ROOT / "scripts" / "db_window.py", ROOT / "scripts" / "hist_recheck.py", ROOT / "scripts" / "phase283_web_ideas.py",
              ROOT / "scripts" / "v3_features.py", ROOT / "scripts" / "phase197_build_jv_db.py")

OLD_YEARS = tuple(range(2012, 2020))
W_LOAD = ("2012-01-01", "2019-12-28")
W_EVAL = ("2014-06-07", "2019-12-28")
PAST_ONLY = ("2012-01-01", "2014-06-06")
A_LOAD = ("2020-01-01", "2024-03-29")
A_EVAL = ("2021-01-01", "2024-03-29")
MKT_TRAIN = ("2021-01-01", "2023-12-31")  # fit_version の作り: 最後の年 2023 で τ・λ、2021〜2023 で学び直す
V2_FIT_FROM = "2024-03-30"  # 予想2 の重み・τ・λ の当てはめの始め(この日からの行はどこにも入れない)

SURFACES = ("芝", "ダート")
GOOD = "良"
WET = v3f.WET
GROUPS3 = ("良", "稍重", "重不良")
GROUPS6 = tuple(f"{s}・{g}" for s in SURFACES for g in GROUPS3)
BANDS = ("経験なし", "第1分位", "第2分位", "第3分位", "第4分位", "第5分位")
Q_LO, Q_HI = 1, 5
WDT = v3f.GOING_FEATURES.index("wet_diff_today")
TEMP_GRID = tuple(round(0.70 + 0.005 * i, 3) for i in range(181))  # 0.70〜1.60、0.005 刻み
N_BOOT, SEED = mg.N_BOOT, mg.SEED
SIM_SEEDS = (0, 1, 2)
EPS = 1e-9
A_DIRECTION_PT = {"芝": -3.7, "ダート": 3.2}  # A で見た ◎ の(実際 − 見込み)の 道悪 − 良(run の前に固定した向き)

# 門の線(設計 2 章、run の前に固定)
G2A_MIN, G2B_MIN = 0.999, 0.99
G2C_Q1_MAX_PT, G2C_HON_MAX_PT = 0.25, 0.5
HON_SAME_NAME1, HON_SAME_STOP = 0.95, 0.85
NAME1 = "凍結の予想2"
NAME2 = "予想2 の重みを JRA-VAN のデータに当てた予想"
MISS_GAP_PT = 2.0  # W のどれかの年が A の年の最大より 2pt 以上高い列で止める
G3_Z_MAX, G3_OVERROUND_MAX, G3_HON_MAX_PT = 0.5, 0.02, 3.0  # これより離れたら止める

# 予想2 の 41 の「既定の値」(model_v2.features_for_race・features.get_features の作り)。止めに使うのは FALLBACK だけで、
# REPORT_ONLY(既定の値が普通の値と重なる)・SAME_AS(別の列の値に落ちる)は数えて出すだけ、NO_FALLBACK は既定の値が無い。
FALLBACK = {"mkt_log_mean3": 0.0, "pop_norm_mean3": 0.5, "mkt_missing": 1.0, "margin_mean3": 1.0, "margin_missing": 1.0,
            "l3f_rank_mean3": 0.5, "finish_mean5": 0.5, "finish_best5": 0.5, "prize_log": 0.0, "umaban_missing": 1.0,
            "no_history": 1.0, "no_history_outside_db": 1.0, "recent_form": 0.5, "jockey_score": 0.5, "time_index": 0.5,
            "fig_last": 0.0, "fig_best3": 0.0, "fig_mean3": 0.0, "fig_missing": 1.0}
REPORT_ONLY = {"prize_diff": 0.0, "runs_365_log": 0.0, "days_since_log": math.log1p(365), "dist_change_km": 0.0,
               "weight_dev": 0.0, "age": 4.0, "umaban_rel": 0.5, "dnf_rate5": 0.0, "pace_style": 0.5, "weight_burden": 0.5,
               "style_fit": 0.0, "lone_speed": 0.0}
SAME_AS = {"track_score": "recent_form", "course_aptitude": "recent_form", "track_condition_aptitude": "recent_form"}
NO_FALLBACK = ("jockey_top3", "trainer_top3", "is_female", "pos3_pred", "pos4_pred", "pace_x_pos", "course_style_adv")
# 元の列(設計の 9 列 + 実装で足した 9 列。足した列は 41 の値のうち止めに使わない列の元)。どれも止めに使う
RAW_RACE_COLS = {"馬場": "track_condition", "芝ダ": "surface", "距離": "distance_m", "場": "track_code", "回り": "direction"}
RAW_ENTRY_COLS = {"着順": "finish_position", "タイム": "time", "着差": "margin", "通過": "passing_order", "上がり3F": "final_3f",
                  "馬体重": "body_weight", "単勝": "win_odds", "斤量": "weight_carried", "性齢": "sex_age",
                  "騎手名": "jockey_name", "調教師名": "trainer_name", "馬番": "horse_number"}
RAW_PRIZE = "本賞金"
RAW_COLS = tuple(RAW_RACE_COLS) + tuple(RAW_ENTRY_COLS) + (RAW_PRIZE,)

Q1_UNDER, Q1_OVER, Q1_NONE, Q1_UNSURE = "拾いきれていない(得意な馬を低く見る)", "拾いすぎ", "大きな取りこぼしは無い", "判定できない"
Q2_YES, Q2_SMALL, Q2_UNSURE = "馬場で直せる", "馬場で直す分は小さい", "判定できない"
NEXT_Q1 = {  # 設計 5 章(run の前に固定)。値の 2 つ目は「市場も拾いきれていない」か
    (Q1_UNDER, False): "予想2 の欠け → 表示用の版(予想2 + 馬の道悪の記録)の設計を相談。お金の判断は R4",
    (Q1_UNDER, True): "予想2 にも市場にも入りきっていない → 表示の札(雨が得意・苦手な馬)の設計を相談",
    (Q1_NONE, False): "今回のデータからは、予想2 が雨の得意・不得意を大きく取りこぼしているとは言えない"
                      " → 画面に馬場別の成績を出すか(表示だけ)を聞く",
    (Q1_OVER, False): "区間の幅と並べて相談", (Q1_UNSURE, False): "区間の幅と並べて相談",
}
for _k in (Q1_NONE, Q1_OVER, Q1_UNSURE):
    NEXT_Q1[(_k, True)] = NEXT_Q1[(_k, False)]
NEXT_Q2 = {Q2_YES: "表示の見込みを馬場で直す版の設計(替えるかはユーザー。当日の馬場は phase288 の記録。"
                   "買い目・自動購入・買いの札に使うのは R4)",
           Q2_SMALL: "直さない", Q2_UNSURE: "相談"}
SHARPNESS_NOTE = "雨の日の見込みの鋭さのずれで、馬ごとの得意は今回のデータからは確認できない"


def _check_tables() -> None:
    names = set(FALLBACK) | set(REPORT_ONLY) | set(SAME_AS) | set(NO_FALLBACK)
    n = len(FALLBACK) + len(REPORT_ONLY) + len(SAME_AS) + len(NO_FALLBACK)
    if names != set(m2.FEATURE_NAMES) or n != len(m2.FEATURE_NAMES):
        raise RuntimeError("既定の値の表が予想2 の 41 と合わない")


# ---- 窓と群(結果は使わない)------------------------------------------------------------------------

def in_window(date: str, win: tuple[str, str]) -> bool:
    return win[0] <= date <= win[1]


def w_rows(races: list[dict]) -> list[dict]:
    return [r for r in races if in_window(r["date"], W_EVAL)]


def a_rows(races: list[dict]) -> list[dict]:
    return [r for r in races if in_window(r["date"], A_EVAL)]


def mkt_train_rows(races: list[dict]) -> list[dict]:
    return [r for r in races if in_window(r["date"], MKT_TRAIN)]


def going_class(going: str | None) -> int:
    """0 = 道悪(稍重・重・不良)、1 = 良、-1 = 欠け・想定外。"""
    return 0 if going in WET else 1 if going == GOOD else -1


def group6(surface: str | None, going: str | None) -> str | None:
    g = g286.going_group(going)
    return f"{surface}・{g}" if (g is not None and surface in SURFACES) else None


def temp_fit_rows(races: list[dict]) -> list[dict]:
    """温度を当てる行: A の行で、芝ダ × 3 群が分かるレースだけ(W の行は渡されても使わない)。"""
    return [r for r in a_rows(races) if group6(r["surface"], r["going"]) is not None]


# ---- 馬の記録 x と帯 ---------------------------------------------------------------------------------

def own_run_counts(conn: sqlite3.Connection, end: str) -> dict[tuple[str, str], tuple[int, int]]:
    """(race_id, 馬) → (その芝ダの道悪の走の数, 良の走の数)。v3_features.going_features と同じ順・同じ走
    (障害と芝ダの欠けは飛ばす、着順が付いて頭数 2 以上の走だけ)で、前日までの結果だけを数える。"""
    races = conn.execute("SELECT race_id, date, track_code, surface, track_condition, conditions FROM races "
                         "WHERE date IS NOT NULL AND date <= ? ORDER BY date, race_id", (end,)).fetchall()
    cnt: dict[tuple, int] = defaultdict(int)
    out: dict[tuple[str, str], tuple[int, int]] = {}
    pending: list[tuple] = []
    cur = None
    for rid, d, _tc, surf, cond, conditions in races:
        if d != cur:
            for key in pending:  # 前日までの結果だけを使う
                cnt[key] += 1
            pending, cur = [], d
        if surf is None or m2.is_jump_race(conditions, surf):
            continue
        runners, _ = m2.split_runners(storage.get_entries_for_race(conn, rid))
        n = len(runners)
        for e in runners:
            hid = e.get("horse_id") or str(e.get("horse_number"))
            out[(rid, hid)] = (sum(cnt[(hid, surf, c)] for c in WET), cnt[(hid, surf, GOOD)])
            if e.get("finish_position") is not None and n > 1:
                pending.append((hid, surf, cond))
    return out


def x_from(wet_diff_today: float, going: str | None) -> float | None:
    """wet_diff_today(道悪の日は +1・良の日は −1 を掛けた値)を「道悪の平均 − 良の平均」に戻す。道悪でも良でもなければ None。"""
    c = going_class(going)
    if c < 0:
        return None
    return float(wet_diff_today) * (1.0 if c == 0 else -1.0)


def band_bounds(xs) -> list[float]:
    return [float(v) for v in np.quantile(np.asarray(xs, dtype=float), (0.2, 0.4, 0.6, 0.8))]


def band_of(n_wet: int, n_good: int, x: float | None, bounds) -> int:
    """-1 = 道悪でも良でもないレース(帯に入れない)、0 = 経験なし(その芝ダの道悪か良の走が無い。x は見ない)、
    1〜5 = 第 1〜5 分位(境と同じ値は下の帯)。"""
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return -1
    if n_wet <= 0 or n_good <= 0:
        return 0
    return 1 + int(np.searchsorted(np.asarray(bounds, dtype=float), x, side="left"))


def assign_bands(races: list[dict], bounds) -> None:
    for r in races:
        r["band"] = np.array([band_of(int(a), int(b), float(x), bounds) for a, b, x in zip(r["nw"], r["ng"], r["x"])], dtype=int)


def bound_xs(races: list[dict]) -> np.ndarray:
    """境を作る x: 道悪か良のレースで、その芝ダの道悪と良の両方の走がある馬(馬 × レースの単位)。"""
    out = [r["x"][(r["nw"] > 0) & (r["ng"] > 0)] for r in races if r["cls"] >= 0]
    return np.concatenate(out) if out else np.zeros(0)


# ---- 問い 1 の量 ---------------------------------------------------------------------------------------

def q1_from_sums(s: np.ndarray, n: np.ndarray):
    """s・n の最後の 2 軸は [道悪, 良] × 帯(0〜5)。Q1 = s(道悪) − s(良)、s = 第 5 分位の平均 − 第 1 分位の平均。"""
    with np.errstate(divide="ignore", invalid="ignore"):
        m = s / n
    slope = m[..., Q_HI] - m[..., Q_LO]
    return slope[..., 0] - slope[..., 1]


def q1_point(cls: np.ndarray, band: np.ndarray, r: np.ndarray) -> float:
    """馬ごとの値 r(残差、または見込み)から Q1(割合。pt は ×100)。"""
    s, n = np.zeros((2, 6)), np.zeros((2, 6))
    ok = (cls >= 0) & (band >= 0)
    np.add.at(s, (cls[ok], band[ok]), r[ok])
    np.add.at(n, (cls[ok], band[ok]), 1.0)
    return float(q1_from_sums(s, n))


def read_q1(est_pt: float, ci_pt, m1_pt: float) -> str:
    lo, hi = ci_pt
    if lo > 0 and est_pt >= m1_pt:
        return Q1_UNDER
    if hi < 0 and est_pt <= -m1_pt:
        return Q1_OVER
    if -m1_pt < lo and hi < m1_pt:
        return Q1_NONE
    return Q1_UNSURE


def read_q2(est: float, ci, m2_: float) -> str:
    lo, hi = ci
    if lo > 0 and est >= m2_:
        return Q2_YES
    if hi < m2_:
        return Q2_SMALL
    return Q2_UNSURE


def next_steps(q1: str, q1m: str, q1c: str, q2: str) -> dict:
    """設計 5 章。問い 1 が「拾いきれていない」で問い 2 が「馬場で直せる」なら、得意・不得意の読みは Q1c で行う。"""
    by_c = q1 == Q1_UNDER and q2 == Q2_YES
    used = q1c if by_c else q1
    out = {"q1_used": "Q1c" if by_c else "Q1", "q1_reading_used": used, "market_also_misses": q1m == Q1_UNDER,
           "q2": NEXT_Q2[q2]}
    out["q1"] = SHARPNESS_NOTE if (by_c and used != Q1_UNDER) else NEXT_Q1[(used, q1m == Q1_UNDER)]
    return out


# ---- 開催日ブロックの引き直し(全部の量に同じ重み)------------------------------------------------------

class Cells:
    """開催日ブロックごとの和の表。列を足し、引き直しは全部の列に同じ多項の重みを掛ける(その日の全部の場をまとめて引く)。"""

    def __init__(self, nb: int) -> None:
        self.nb, self.cols, self.col = nb, [], {}

    def add(self, name: str, values, blocks: np.ndarray) -> None:
        self.col[name] = len(self.cols)
        self.cols.append(np.bincount(blocks, weights=np.asarray(values, dtype=float), minlength=self.nb))

    def matrix(self) -> np.ndarray:
        return np.column_stack(self.cols)


def add_q1_cells(cells: Cells, tag: str, cls, band, r, blocks, mask=None) -> None:
    for c in (0, 1):
        for b in (Q_LO, Q_HI):
            sel = (cls == c) & (band == b) & (np.ones(len(cls), dtype=bool) if mask is None else mask)
            cells.add(f"{tag}:s{c}{b}", np.where(sel, r, 0.0), blocks)
            cells.add(f"{tag}:n{c}{b}", sel.astype(float), blocks)


def q1_stat(tag: str):
    def f(T, col):
        with np.errstate(divide="ignore", invalid="ignore"):
            m = {(c, b): T[:, col[f"{tag}:s{c}{b}"]] / T[:, col[f"{tag}:n{c}{b}"]] for c in (0, 1) for b in (Q_LO, Q_HI)}
        return (m[0, Q_HI] - m[0, Q_LO]) - (m[1, Q_HI] - m[1, Q_LO])
    return f


def ratio_stat(num: str, den: str):
    def f(T, col):
        with np.errstate(divide="ignore", invalid="ignore"):
            return T[:, col[num]] / T[:, col[den]]
    return f


def diff_stat(a_num: str, a_den: str, b_num: str, b_den: str):
    def f(T, col):
        with np.errstate(divide="ignore", invalid="ignore"):
            return T[:, col[a_num]] / T[:, col[a_den]] - T[:, col[b_num]] / T[:, col[b_den]]
    return f


def boot_stats(cells: Cells, stats: dict, n_boot: int = N_BOOT, seed: int = SEED) -> dict:
    """点推定と 95% の区間(分位点)。全部の量が同じ引き直しを使う。"""
    B = cells.matrix()
    tot = B.sum(axis=0)[None, :]
    rng = np.random.default_rng(seed)
    draws = {k: np.empty(n_boot) for k in stats}
    done = 0
    while done < n_boot:
        k = min(1000, n_boot - done)
        w = rng.multinomial(cells.nb, np.full(cells.nb, 1.0 / cells.nb), size=k).astype(float)
        T = w @ B
        for name, f in stats.items():
            draws[name][done:done + k] = f(T, cells.col)
        done += k
    out = {}
    for name, f in stats.items():
        d = draws[name]
        fin = d[np.isfinite(d)]
        ci = [float(np.quantile(fin, 0.025)), float(np.quantile(fin, 0.975))] if fin.size else [math.nan, math.nan]
        out[name] = {"est": float(f(tot, cells.col)[0]), "ci95": ci, "boot_nan": int((~np.isfinite(d)).sum())}
    return out


def scaled(b: dict, k: float) -> dict:
    return {"est": b["est"] * k, "ci95": [c * k for c in b["ci95"]], "boot_nan": b["boot_nan"]}


def day_blocks(races: list[dict]) -> tuple[np.ndarray, np.ndarray, int]:
    """(馬ごとのブロック, レースごとのブロック, ブロックの数)。ブロック = 開催日(その日の全部の場)。"""
    days = sorted({r["date"] for r in races})
    pos = {d: i for i, d in enumerate(days)}
    br = np.array([pos[r["date"]] for r in races], dtype=int)
    bh = np.concatenate([np.full(r["n"], pos[r["date"]], dtype=int) for r in races]) if races else np.zeros(0, dtype=int)
    return bh, br, len(days)


# ---- 温度の直し(問い 2)----------------------------------------------------------------------------------

def top3_at(raw: np.ndarray, keys: list[str], tau: float, lam2: float, lam3: float) -> np.ndarray:
    """画面と同じ計算: 勝つ見込み(重みの後・温度の前)→ 温度 → λ2・λ3(凍結のまま)で 1〜3着。"""
    fp = compute_finish_probabilities(apply_temperature(dict(zip(keys, raw.tolist())), tau), lam2, lam3)
    return np.array([fp.top3[k] for k in keys])


def fit_temps(races: list[dict], cal: dict, grid=TEMP_GRID) -> dict:
    """群ごと(芝ダ × 3 群)と芝ダごとに、3着内の二値の対数損失の合計が最小の温度を格子から。行は temp_fit_rows で A だけ。"""
    rows = temp_fit_rows(races)
    ll_g = {g: np.zeros(len(grid)) for g in GROUPS6}
    ll_s = {s: np.zeros(len(grid)) for s in SURFACES}
    n_g: Counter = Counter()
    for r in rows:
        g = group6(r["surface"], r["going"])
        n_g[g] += 1
        for i, t in enumerate(grid):
            v = float(mg.binary_ll(top3_at(r["raw"], r["row"].keys, t, cal["lam2"], cal["lam3"]), r["y"]).sum())
            ll_g[g][i] += v
            ll_s[r["surface"]][i] += v

    def pick(a):
        return float(grid[int(np.argmin(a))])
    groups = {g: pick(ll_g[g]) for g in GROUPS6 if n_g[g]}
    surf = {s: pick(ll_s[s]) for s in SURFACES if any(n_g[f"{s}・{x}"] for x in GROUPS3)}
    edge = sorted(k for k, v in {**groups, **surf}.items() if v in (grid[0], grid[-1]))
    return {"groups": groups, "surfaces": surf, "races": {g: n_g[g] for g in GROUPS6}, "at_grid_edge": edge,
            "grid": [grid[0], grid[-1], len(grid)], "rows_dates": [min((r["date"] for r in rows), default=None),
                                                                   max((r["date"] for r in rows), default=None)]}


def attach_corrected(races: list[dict], temps: dict, cal: dict) -> None:
    """r["p3g"] = 6 群の温度で直した 3着内、r["p3s"] = 芝ダの温度で直した 3着内(群が分からないレースは nan)。"""
    for r in races:
        g, s = group6(r["surface"], r["going"]), r["surface"]
        tg, ts = temps["groups"].get(g), temps["surfaces"].get(s)
        nan = np.full(r["n"], np.nan)
        r["p3g"] = top3_at(r["raw"], r["row"].keys, tg, cal["lam2"], cal["lam3"]) if (g and tg) else nan
        r["p3s"] = top3_at(r["raw"], r["row"].keys, ts, cal["lam2"], cal["lam3"]) if (g and ts) else nan


def market_p3(a_races: list[dict], targets: list[dict]) -> tuple[list[np.ndarray], dict]:
    """M-c = M003 の market_cols を fit_version の作りで 2021-01〜2023-12 に当てる(τ・λ は 2023)。"""
    train = mkt_train_rows(a_races)
    if not train or max(r["date"] for r in train) >= V2_FIT_FROM:
        raise RuntimeError("市場の当てはめの行が 2021-01〜2023-12 でない")
    res = mg.fit_version(train, targets, (True, ()))
    return res["p3"], {"calib": res["calib"], "inner_years": res["inner_years"], "hold_year": res["hold_year"],
                       "knots": res["knots"], "train_races": len(train),
                       "train_dates": [min(r["date"] for r in train), max(r["date"] for r in train)]}


# ---- 門 -------------------------------------------------------------------------------------------------

def g2_verdict(a_share: float, b_share: float, q1_pred_diff_pt: float, hon_diff_pt_max: float | None,
               hon_same_share: float) -> dict:
    """突き合わせの門(設計 2 章)。軸の門 G2a〜c のどれか 1 つが外れたら ◎ に関係なく止まる。
    そのうえで ◎ が同じレース ≥ 95% → 凍結の予想2 / 85% 以上 95% 未満 → 呼び替えて続ける / 85% 未満 → 止まる。"""
    fails = []
    if not a_share >= G2A_MIN - EPS:
        fails.append(f"G2a 芝ダ × 3 群が同じレース {a_share:.4%} < {G2A_MIN:.1%}")
    if not b_share >= G2B_MIN - EPS:
        fails.append(f"G2b x と帯が同じ馬 {b_share:.4%} < {G2B_MIN:.0%}")
    if not abs(q1_pred_diff_pt) <= G2C_Q1_MAX_PT + EPS:
        fails.append(f"G2c 見込みの側の Q1 の差 {q1_pred_diff_pt:.4f}pt > {G2C_Q1_MAX_PT}pt")
    if hon_diff_pt_max is None or not hon_diff_pt_max <= G2C_HON_MAX_PT + EPS:
        fails.append(f"G2c 群ごとの ◎ の見込みの差 {hon_diff_pt_max}pt > {G2C_HON_MAX_PT}pt")
    if fails:
        return {"ok": False, "name": None, "fails": fails}
    if hon_same_share >= HON_SAME_NAME1 - EPS:
        return {"ok": True, "name": NAME1, "fails": []}
    if hon_same_share >= HON_SAME_STOP - EPS:
        return {"ok": True, "name": NAME2, "fails": []}
    return {"ok": False, "name": None, "fails": [f"◎ が同じレース {hon_same_share:.4%} < {HON_SAME_STOP:.0%}"]}


def miss_gate(w_by_year: dict, a_by_year: dict, cols) -> dict:
    """列ごとの欠けの率: W のどれかの年が A の年の最大より 2pt 以上高い列があれば止まる(ちょうど 2pt も止まる。
    計算できない率も止まる)。"""
    fails, worst = [], {}
    for c in cols:
        a_vals = [a_by_year[y][c] for y in a_by_year]
        a_max = max(a_vals) if a_vals and all(math.isfinite(v) for v in a_vals) else math.nan
        gaps = {y: (row[c] - a_max) * 100 for y, row in w_by_year.items()}
        y_w = max(gaps, key=lambda y: gaps[y] if math.isfinite(gaps[y]) else math.inf)
        worst[c] = {"year": y_w, "gap_pt": gaps[y_w], "a_max": a_max}
        fails += [f"{c} {y}: A の最大より +{g:.2f}pt" for y, g in sorted(gaps.items())
                  if not math.isfinite(g) or g >= MISS_GAP_PT - EPS]
    return {"ok": not fails, "fails": fails, "worst": worst}


def gates_cleared(counts: dict, accept: dict | None, counts_sha: str | None) -> tuple[bool, str]:
    """counts の門を通ったか、通らなかった止まりをユーザーが判断で越えたか。越えられるのは古い年の値の門と欠けの率の止まりだけで、
    形・突き合わせの門の止まりは越えない。受け入れの記録は counts.json のハッシュと止まりの一覧の両方に結びつく。"""
    g = counts["gates"]
    if g["all_ok"]:
        return True, "門を通った"
    if accept is None:
        return False, "counts の門を通っていない(run しないで相談)"
    if not (g["G1"] and g["G2"]):
        return False, "形か突き合わせの門の止まりは、判断で越えられない"
    if accept.get("counts_sha256") != counts_sha:
        return False, "受け入れの記録が今の counts.json と結びついていない"
    if accept.get("accepted_fails") != g["fails"]:
        return False, "受け入れた止まりが counts.json の止まりと違う"
    return True, "止まりをユーザーの判断で越えた"


def g3_gate(z_w: dict, z_a: dict, or_w: dict, or_a: float, hon_w: dict, hon_a: float) -> dict:
    """W の値の門(設計 2 章): 41 の値の年の平均が A から 0.5 標準偏差・Σ(1÷単勝オッズ)の年の中央値が A から 0.02・
    ◎ の見込みの年の平均が A から 3pt より離れたら止まる(ちょうどの値は止まらない)。"""
    fails, worst = [], {"z": (None, None, 0.0), "overround": (None, 0.0), "hon_pt": (None, 0.0)}

    def far(d: float, line: float) -> bool:  # 計算できない差も止まる
        return not math.isfinite(d) or d > line + EPS
    for y, row in sorted(z_w.items()):
        for f, v in row.items():
            d = abs(v - z_a[f])
            if not math.isfinite(d) or d > worst["z"][2]:
                worst["z"] = (y, f, d)
            if far(d, G3_Z_MAX):
                fails.append(f"41 の値 {f} {y}: A から {d:.3f} 標準偏差")
    for y, v in sorted(or_w.items()):
        d = abs(v - or_a)
        worst["overround"] = max(worst["overround"], (y, d), key=lambda t: t[1] if math.isfinite(t[1]) else math.inf)
        if far(d, G3_OVERROUND_MAX):
            fails.append(f"Σ(1÷単勝オッズ)の中央値 {y}: A から {d:.4f}")
    for y, v in sorted(hon_w.items()):
        d = abs(v - hon_a)
        worst["hon_pt"] = max(worst["hon_pt"], (y, d), key=lambda t: t[1] if math.isfinite(t[1]) else math.inf)
        if far(d, G3_HON_MAX_PT):
            fails.append(f"◎ の見込みの平均 {y}: A から {d:.2f}pt")
    return {"ok": not fails, "fails": fails, "worst": {k: list(v) for k, v in worst.items()}}


# ---- 写しと変換(--convert)--------------------------------------------------------------------------------

def registered_snapshot(reg: dict) -> dict[tuple[str, str, str], str]:
    ts = reg["target_snapshot"]
    want = {(part, str(y), name): meta["sha256"]
            for part, by_year in ts["parts"].items() for y, files in by_year.items() for name, meta in files.items()}
    if len(want) != int(ts["n_files"]):
        raise RuntimeError(f"registration.json の写しのファイルの数が合わない: {len(want)} と {ts['n_files']}")
    return want


def snapshot_files(base: Path | None = None) -> list[tuple[str, Path]]:
    base = base or SNAPSHOT
    files = p197.files_for(OLD_YEARS, {"se": base / "se", "es": base / "es"})
    for _part, p in files:
        if base.resolve() not in p.resolve().parents:
            raise RuntimeError(f"写しの外のファイル: {p}")
    return files


def _sha_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def compare_snapshot(have: dict[tuple[str, str, str], str], want: dict[tuple[str, str, str], str]) -> dict:
    missing, extra = sorted(set(want) - set(have)), sorted(set(have) - set(want))
    bad = sorted(k for k in set(want) & set(have) if want[k] != have[k])
    return {"ok": not (missing or extra or bad), "n_registered": len(want), "n_files": len(have),
            "missing": ["/".join(k) for k in missing[:20]], "extra": ["/".join(k) for k in extra[:20]],
            "sha_mismatch": ["/".join(k) for k in bad[:20]], "n_missing": len(missing), "n_extra": len(extra),
            "n_sha_mismatch": len(bad)}


def g1_shape(db: Path) -> dict:
    """形の門 G1 の材料: 年ごとのレース数・頭数・データ区分(結果の列は読まない)。"""
    c = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        q = lambda sql: c.execute(sql).fetchall()  # noqa: E731
        kinds: dict = defaultdict(dict)
        for y, k, n in q("SELECT substr(date,1,4), kind, COUNT(*) FROM races_jv GROUP BY 1, 2"):
            kinds[y][k] = n
        ekinds: dict = defaultdict(dict)
        for y, k, n in q("SELECT substr(date,1,4), kind, COUNT(*) FROM entries_jv GROUP BY 1, 2"):
            ekinds[y][k] = n
        lo, hi = c.execute("SELECT MIN(date), MAX(date) FROM races").fetchone()
        return {"races_by_year": dict(q("SELECT substr(date,1,4), COUNT(*) FROM races GROUP BY 1")),
                "entries_by_year": dict(q("SELECT substr(r.date,1,4), COUNT(*) FROM entries e JOIN races r USING (race_id) GROUP BY 1")),
                "jump_races_by_year": dict(q("SELECT substr(date,1,4), COUNT(*) FROM races WHERE conditions LIKE '%障害%' GROUP BY 1")),
                "races_jv_kind_by_year": dict(kinds), "entries_jv_kind_by_year": dict(ekinds),
                "cancelled_by_year": dict(q("SELECT substr(date,1,4), COUNT(*) FROM races_jv WHERE cancelled = 1 GROUP BY 1")),
                "races_ext_by_year": dict(q("SELECT substr(date,1,4), COUNT(*) FROM races_ext GROUP BY 1")),
                "entries_without_race": c.execute("SELECT COUNT(*) FROM entries WHERE race_id NOT IN (SELECT race_id FROM races)").fetchone()[0],
                "holdout": c.execute("SELECT (SELECT COUNT(*) FROM races_jv WHERE holdout = 1) + "
                                     "(SELECT COUNT(*) FROM runs_ext WHERE holdout = 1)").fetchone()[0],
                "min_date": lo, "max_date": hi}
    finally:
        c.close()


def g1_verdict(shape: dict) -> dict:
    """読めない行 0(読めない行があれば build が止まる)に加え、2012〜2019 の各年にレースと馬があり、日付がその中で、取り置きの印が無いこと。"""
    fails = [f"{y} 年のレースか馬が無い" for y in map(str, OLD_YEARS)
             if not shape["races_by_year"].get(y) or not shape["entries_by_year"].get(y)]
    if not (shape["min_date"] and shape["min_date"] >= f"{OLD_YEARS[0]}-01-01" and shape["max_date"] <= f"{OLD_YEARS[-1]}-12-31"):
        fails.append(f"日付が 2012〜2019 の外: {shape['min_date']} 〜 {shape['max_date']}")
    extra = sorted(set(shape["races_by_year"]) - set(map(str, OLD_YEARS)))
    if extra:
        fails.append(f"2012〜2019 の外の年: {extra}")
    if shape["holdout"]:
        fails.append(f"取り置きの印の行 {shape['holdout']}")
    return {"ok": not fails, "fails": fails, "unreadable_lines": 0}


# ---- 読み込み ---------------------------------------------------------------------------------------------

def load_one(db: Path, start: str, end: str, tables: dict[str, str] = hrc.TABLES) -> sqlite3.Connection:
    """1 つの DB から start〜end のレースの races・entries・payouts だけをメモリに写す(db_window と同じ絞り方。読み取り専用)。"""
    if not Path(db).exists():
        raise RuntimeError(f"{Path(db).name} が無い")
    y0, y1 = dw._year_bounds(start, end)
    conn = sqlite3.connect(":memory:", uri=True)
    conn.execute(f"ATTACH DATABASE 'file:{Path(db).as_posix()}?mode=ro' AS h")
    conn.execute("CREATE TEMP TABLE _win (race_id TEXT PRIMARY KEY)")
    conn.execute(f"INSERT INTO _win SELECT race_id FROM h.races WHERE {dw._COND}", {"y0": y0, "y1": y1, "s": start, "e": end})
    for t, cols in tables.items():
        conn.execute(f"CREATE TABLE {t} AS SELECT {cols} FROM h.{t} WHERE race_id IN (SELECT race_id FROM _win) ORDER BY rowid")
        conn.execute(f"CREATE INDEX idx_{t} ON {t}(race_id)")
    conn.commit()
    conn.execute("DETACH DATABASE h")
    conn.execute("DROP TABLE _win")
    dw.check_window(conn, start, end, tables)
    return conn


def load_a() -> sqlite3.Connection:
    """今の道(keiba_hist.db + keiba.db、db_window)。2020-01-01〜2024-03-29 で止める。"""
    return dw.load_window(*A_LOAD, hist_db=HIST_DB, main_db=MAIN_DB)


def db_race_sha(db: Path, win: tuple[str, str]) -> str:
    """DB の races の、窓の中の race_id の集合の sha256(dw.describe と同じ作り)。"""
    c = sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True)
    try:
        ids = [r[0] for r in c.execute("SELECT race_id FROM races WHERE date BETWEEN ? AND ? ORDER BY race_id", win)]
    finally:
        c.close()
    return hashlib.sha256("\n".join(ids).encode()).hexdigest()


def jv_writer_check() -> None:
    if J.DB_LOCK.exists():
        raise RuntimeError(f"keiba_jv.db の書き手の lock がある({J.DB_LOCK.name})。週次の更新などが終わってから")


def frozen_v2():
    """凍結の予想2(phase286 と同じ確かめ: A の終わりが重みの当てはめの始めより前・特徴量の名前が 41 と合う)。"""
    model, idx, cal, art = g286.frozen_v2()
    if not A_EVAL[1] < art["train_period"][0] or art["train_period"][0] != V2_FIT_FROM:
        raise RuntimeError(f"予想2 の当てはめの始め {art['train_period'][0]} が {V2_FIT_FROM} でない")
    return model, idx, cal, art


def prepare_path(conn: sqlite3.Connection, eval_win: tuple[str, str], end: str, frozen) -> tuple[list[dict], dict]:
    """1 つの道の評価の行(全馬に確定単勝オッズがあるレース)に、予想2 の見込み・◎・x・走の数を付ける。"""
    model, idx, cal, _art = frozen
    t0 = time.monotonic()
    meta = {rid: (s, d, tc, tn, cond) for rid, s, d, tc, tn, cond in conn.execute(
        "SELECT race_id, surface, distance_m, track_code, track_name, track_condition FROM races")}
    rows = m2.build_dataset(conn, HorseRaceAdvisor().score)
    t_rows = round(time.monotonic() - t0, 1)
    going = v3f.going_features(conn, end, {}, {})  # 血統・fig は空で渡す(x は血統を使わない)
    counts = own_run_counts(conn, end)
    t_going = round(time.monotonic() - t0 - t_rows, 1)
    races, excluded, chk = [], Counter(), Counter()
    n_default = 0
    for row in rows:
        if not in_window(row.date, eval_win):
            continue
        y = row.date[:4]
        odds = np.array([row.win_odds.get(k) or 0.0 for k in row.keys], dtype=float)
        if not (odds > 0).all():
            excluded[y] += 1
            continue
        surface, dist, tc, tn, cond = meta.get(row.race_id, (None,) * 5)
        inv = 1.0 / odds
        r = {"row": row, "year": y, "date": row.date, "odds": odds, "logq": np.log(inv / inv.sum()), "n": len(row.keys),
             "dirt": int(surface == "ダート"), "surface": surface, "distance": dist, "going": cond,
             "track": tn or tc or row.race_id[4:6], "overround": float(inv.sum()),
             "y": np.array([1.0 if row.finish[k] <= 3 else 0.0 for k in row.keys]),
             "y_win": np.array([1.0 if row.finish[k] == 1 else 0.0 for k in row.keys])}
        G = [going.get((row.race_id, k)) for k in row.keys]
        n_default += sum(1 for g in G if g is None)
        cn = [counts.get((row.race_id, k), (0, 0)) for k in row.keys]
        for g, (nw, ng) in zip(G, cn):  # 走の数が going_features と同じ順・同じ走で数えられているか
            if g is not None and int(round(math.expm1(g[2]))) != nw:
                chk["wet_runs"] += 1
            if g is not None and cond == GOOD and int(round(math.expm1(g[1]))) != ng:
                chk["good_runs"] += 1
        r["cls"] = going_class(cond) if surface in SURFACES else -1
        wdt = [(g if g is not None else v3f.GOING_DEFAULT)[WDT] for g in G]
        r["x"] = np.array([math.nan if r["cls"] < 0 else x_from(v, cond) for v in wdt], dtype=float)
        r["nw"] = np.array([c[0] for c in cn], dtype=int)
        r["ng"] = np.array([c[1] for c in cn], dtype=int)
        r["raw"] = model.win_probabilities(row.X[:, idx])
        r["pw"], r["p3"] = g286.v2_probs(r, model, idx, cal)
        r["nums"] = [int(row.horse_numbers[k]) for k in row.keys]
        r["hon"] = g286.pick_honmei(r["p3"], r["pw"], r["nums"])
        races.append(r)
    del going, counts
    if chk:
        raise RuntimeError(f"走の数が going_features と合わない: {dict(chk)}")
    return races, {"rows_all": len(rows), "eval_rows": len(races), "excluded_no_full_odds": dict(sorted(excluded.items())),
                   "going_default_horses": n_default, "first_eval_date": races[0]["date"] if races else None,
                   "last_eval_date": races[-1]["date"] if races else None, "rows_sec": t_rows, "going_sec": t_going}


def rows_sha(races: list[dict], with_y: bool) -> str:
    """行・◎・見込み・x・帯・走の数の sha256(W は結果を入れない)。"""
    h = hashlib.sha256()
    for r in races:
        h.update(f'{r["row"].race_id}:{r["hon"]};'.encode())
        for k in ("p3", "x", "band", "nw", "ng") + (("y",) if with_y else ()):
            h.update(np.ascontiguousarray(r[k], dtype=np.float64).tobytes())
    return h.hexdigest()


def arrays_sha(arrs: list[np.ndarray]) -> str:
    h = hashlib.sha256()
    for a in arrs:
        h.update(np.ascontiguousarray(a, dtype=np.float64).tobytes())
    return h.hexdigest()


# ---- counts の集計(成績は出さない)----------------------------------------------------------------------

def _empty(v) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def raw_missing(conn: sqlite3.Connection, win: tuple[str, str], label=lambda d: d[:4]) -> dict:
    """年ごとの元の列の空の割合(障害を除くレース。馬の列は出走した馬だけ = split_runners の出走馬)。"""
    acc: dict = defaultdict(Counter)
    for rid, d, surf, cond, conds in conn.execute("SELECT race_id, date, surface, track_condition, conditions FROM races "
                                                  "WHERE date BETWEEN ? AND ? ORDER BY date, race_id", win):
        if m2.is_jump_race(conds, surf):
            continue
        c = acc[label(d)]
        c["races"] += 1
        for name, col in (("馬場", cond), ("芝ダ", surf)):
            c[name] += _empty(col)
        c[RAW_PRIZE] += RAW_PRIZE not in m2.normalize_text(conds)
        runners, _ = m2.split_runners(storage.get_entries_for_race(conn, rid))
        for e in runners:
            c["horses"] += 1
            for name, col in RAW_ENTRY_COLS.items():
                c[name] += _empty(e.get(col))
    out = {}
    for y, c in sorted(acc.items()):
        out[y] = {name: c[name] / max(c["races" if name in RAW_RACE_COLS or name == RAW_PRIZE else "horses"], 1) for name in RAW_COLS}
        out[y]["races"], out[y]["horses"] = c["races"], c["horses"]
    return out


NAN_COLS = tuple(f"nan:{f}" for f in m2.FEATURE_NAMES) + ("nan:予想2の見込み",)  # 計算できない値の割合(止めに使う)


def default_shares(races: list[dict], key=lambda r: r["year"]) -> dict:
    """年ごとの、予想2 の 41 の値が既定の値に落ちた割合(SAME_AS は元にした列と同じ値の割合)と、41 の値・予想2 の
    3着内の見込みが計算できない値(nan・inf)の割合。"""
    names = list(m2.FEATURE_NAMES)
    by_key: dict = defaultdict(list)
    for r in races:
        by_key[key(r)].append(r)
    out = {}
    for k, rr in sorted(by_key.items()):
        X = np.vstack([r["row"].X for r in rr])
        P = np.concatenate([r["p3"] for r in rr])
        row = {f: float(np.mean(X[:, names.index(f)] == v)) for f, v in {**FALLBACK, **REPORT_ONLY}.items()}
        row.update({f: float(np.mean(X[:, names.index(f)] == X[:, names.index(g)])) for f, g in SAME_AS.items()})
        row.update({f"nan:{f}": float(np.mean(~np.isfinite(X[:, i]))) for i, f in enumerate(names)})
        row["nan:予想2の見込み"] = float(np.mean(~np.isfinite(P)))
        row["horses"] = int(len(X))
        out[k] = row
    return out


def _by_year(races: list[dict]) -> dict[str, list[dict]]:
    out: dict = defaultdict(list)
    for r in races:
        out[r["year"]].append(r)
    return dict(sorted(out.items()))


def g3_stats(w: list[dict], a: list[dict], model, idx: list[int]) -> dict:
    """W の値を発走前の値だけで A と比べる(41 の値の標準化した平均・Σ(1÷単勝オッズ)の中央値・◎ の見込みの平均)。"""
    mean, std, fnames = np.asarray(model.mean), np.asarray(model.std), list(model.feature_names)

    def zmean(rr):
        return ((np.vstack([r["row"].X[:, idx] for r in rr]) - mean) / std).mean(axis=0)
    za = dict(zip(fnames, zmean(a).tolist()))
    zw = {y: dict(zip(fnames, zmean(rr).tolist())) for y, rr in _by_year(w).items()}
    ora = float(np.median([r["overround"] for r in a]))
    orw = {y: float(np.median([r["overround"] for r in rr])) for y, rr in _by_year(w).items()}
    ha = float(np.mean([r["p3"][r["hon"]] for r in a]) * 100)
    hw = {y: float(np.mean([r["p3"][r["hon"]] for r in rr]) * 100) for y, rr in _by_year(w).items()}
    names = list(m2.FEATURE_NAMES)

    def quant(rr):
        X = np.vstack([r["row"].X for r in rr])
        return {f: [float(v) for v in np.quantile(X[:, i], (0.1, 0.5, 0.9))] for i, f in enumerate(names)}
    return {"z_mean_a": za, "z_mean_w": zw, "overround_median_a": ora, "overround_median_w": orw,
            "hon_p3_mean_pt_a": ha, "hon_p3_mean_pt_w": hw,
            "quantiles_10_50_90": {"W": {y: quant(rr) for y, rr in _by_year(w).items()},
                                   "A": {y: quant(rr) for y, rr in _by_year(a).items()}},
            "gate": g3_gate(zw, za, orw, ora, hw, ha)}


def q1_pred_pt(races: list[dict]) -> float:
    """見込みの側だけで作った Q1(帯ごとの予想2 の見込みの平均で 3 章の式、結果なし)。pt。"""
    cls = np.concatenate([np.full(r["n"], r["cls"]) for r in races])
    band = np.concatenate([r["band"] for r in races])
    return q1_point(cls, band, np.concatenate([r["p3"] for r in races])) * 100


def hon_means_pt(races: list[dict], key: str = "p3") -> dict:
    acc: dict = defaultdict(list)
    for r in races:
        g = group6(r["surface"], r["going"])
        if g is not None:
            acc[g].append(r[key][r["hon"]])
    return {g: (float(np.mean(acc[g]) * 100) if acc[g] else None) for g in GROUPS6}


def g2_compare(cur: list[dict], jv: list[dict]) -> dict:
    """A で、keiba_jv.db から作った予想2 と今の道を比べる(結果は使わない)。分母は両方の道の行を合わせた物で、
    片方の道にしか無いレース・馬は「違う」に数える。"""
    if not cur:
        raise RuntimeError("今の道の行が無い")
    names = list(m2.FEATURE_NAMES)
    by_id = {r["row"].race_id: r for r in jv}
    cur_ids = {r["row"].race_id for r in cur}
    only_jv = [r for r in jv if r["row"].race_id not in cur_ids]
    n_h = sum(r["n"] for r in only_jv)
    grp_same = hon_same = xb_same = missing = matched_h = x41_bad = horses_only_jv = 0
    bad_cols: Counter = Counter()
    for r in cur:
        n_h += r["n"]
        o = by_id.get(r["row"].race_id)
        if o is None:
            missing += 1
            continue
        grp_same += int((r["surface"], g286.going_group(r["going"])) == (o["surface"], g286.going_group(o["going"])))
        hon_same += int(r["nums"][r["hon"]] == o["nums"][o["hon"]])
        pos = {num: k for k, num in enumerate(o["nums"])}
        extra = len(set(o["nums"]) - set(r["nums"]))
        horses_only_jv += extra
        n_h += extra
        for j, num in enumerate(r["nums"]):
            k = pos.get(num)
            if k is None:
                continue
            matched_h += 1
            xr, xo = float(r["x"][j]), float(o["x"][k])
            same_x = (math.isnan(xr) and math.isnan(xo)) or (not math.isnan(xr) and not math.isnan(xo)
                                                            and math.isclose(xr, xo, rel_tol=1e-9, abs_tol=1e-12))
            xb_same += int(same_x and int(r["band"][j]) == int(o["band"][k]))
            d = ~np.isclose(r["row"].X[j], o["row"].X[k], rtol=1e-9, atol=1e-12, equal_nan=True)
            if d.any():
                x41_bad += 1
                bad_cols.update(names[i] for i in np.flatnonzero(d))
    q_cur, q_jv = q1_pred_pt(cur), q1_pred_pt(jv)
    h_cur, h_jv = hon_means_pt(cur), hon_means_pt(jv)
    h_diff = {g: (abs(h_cur[g] - h_jv[g]) if h_cur[g] is not None and h_jv[g] is not None else None) for g in GROUPS6}
    h_max = None if any(v is None for v in h_diff.values()) else max(h_diff.values())
    n_r = len(cur) + len(only_jv)
    out = {"races_cur": len(cur), "races_jv": len(jv), "races_union": n_r, "races_missing_in_jv": missing,
           "races_only_in_jv": len(only_jv), "horses_union": n_h, "horses_matched": matched_h,
           "horses_only_in_jv_in_shared_races": horses_only_jv,
           "g2a_group_same_share": grp_same / n_r, "g2b_x_band_same_share": xb_same / n_h,
           "g2c_q1_pred_pt": {"cur": q_cur, "jv": q_jv, "abs_diff": abs(q_cur - q_jv)},
           "g2c_hon_p3_mean_pt": {"cur": h_cur, "jv": h_jv, "abs_diff": h_diff, "max_abs_diff": h_max},
           "hon_same_share": hon_same / n_r,
           "x41_mismatch": {"horses": x41_bad, "share_of_union": x41_bad / n_h, "by_feature": bad_cols.most_common(41)}}
    out["verdict"] = g2_verdict(out["g2a_group_same_share"], out["g2b_x_band_same_share"], out["g2c_q1_pred_pt"]["abs_diff"],
                                h_max, out["hon_same_share"])
    return out


def band_table(races: list[dict], preds: tuple[str, ...], with_actual: bool) -> dict:
    """6 帯 × 道悪・良 の頭数・見込みの平均(with_actual のときだけ実際も)。pt。"""
    cls = np.concatenate([np.full(r["n"], r["cls"]) for r in races])
    band = np.concatenate([r["band"] for r in races])
    x = np.concatenate([r["x"] for r in races])
    P = {k: np.concatenate([r[k] for r in races]) for k in preds}
    y = np.concatenate([r["y"] for r in races]) if with_actual else None
    out = {}
    for c, cname in ((0, "道悪"), (1, "良")):
        for b, bname in enumerate(BANDS):
            sel = (cls == c) & (band == b)
            row: dict = {"horses": int(sel.sum())}
            if sel.any():
                row.update({f"{k}_pt": float(np.nanmean(P[k][sel]) * 100) for k in preds})
                row["x_mean"] = float(np.mean(x[sel])) if b > 0 else None
                if with_actual:
                    row["actual_pt"] = float(y[sel].mean() * 100)
            out[f"{cname}・{bname}"] = row
    return out


def sim_top3(pw: np.ndarray, rng) -> np.ndarray:
    top = np.argsort(-(np.log(np.clip(pw, 1e-300, None)) + rng.gumbel(size=len(pw))))[:3]
    y = np.zeros(len(pw))
    y[top] = 1.0
    return y


def _q2_horse(races: list[dict], y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """馬ごとの(芝ダの温度の対数損失 − 6 群の温度の対数損失)と、群が分かる馬の印。"""
    p3s = np.concatenate([r["p3s"] for r in races])
    p3g = np.concatenate([r["p3g"] for r in races])
    ok = np.isfinite(p3s) & np.isfinite(p3g)
    with np.errstate(invalid="ignore"):
        d = np.where(ok, mg.binary_ll(np.where(ok, p3s, 0.5), y) - mg.binary_ll(np.where(ok, p3g, 0.5), y), 0.0)
    return d, ok


def width_sims(w: list[dict], seeds=SIM_SEEDS, n_boot: int = N_BOOT) -> dict:
    """主 1・主 2 の区間の幅の見込み。予想2 の勝つ見込み(温度の後)で 1〜3 着を引き直した結果に、本番と同じ量と開催日ブロックの
    区間を当てる(実際の着順は使わない)。同じ日のレースの相関を入れていないので幅は小さめ(目安の下限)。"""
    bh, _br, nb = day_blocks(w)
    cls = np.concatenate([np.full(r["n"], r["cls"]) for r in w])
    band = np.concatenate([r["band"] for r in w])
    p3 = np.concatenate([r["p3"] for r in w])
    q1w, q2w = [], []
    for s in seeds:
        rng = np.random.default_rng(s)
        ys = np.concatenate([sim_top3(r["pw"], rng) for r in w])
        cells = Cells(nb)
        add_q1_cells(cells, "v2", cls, band, ys - p3, bh)
        d, ok = _q2_horse(w, ys)
        cells.add("q2:s", d, bh)
        cells.add("q2:n", ok.astype(float), bh)
        b = boot_stats(cells, {"Q1": q1_stat("v2"), "Q2": ratio_stat("q2:s", "q2:n")}, n_boot=n_boot)
        q1w.append((b["Q1"]["ci95"][1] - b["Q1"]["ci95"][0]) * 100)
        q2w.append((b["Q2"]["ci95"][1] - b["Q2"]["ci95"][0]) * 1000)
    return {"seeds": list(seeds), "Q1_width_pt": q1w, "Q1_mean_half_width_pt": float(np.mean(q1w)) / 2,
            "Q2_width_x1000": q2w, "Q2_mean_half_width_x1000": float(np.mean(q2w)) / 2}


# ---- 守り -------------------------------------------------------------------------------------------------

def code_hashes() -> dict:
    return {p.name: mg._sha(p) for p in CODE_FILES}


def git_dirty() -> bool:
    try:
        paths = ["src", "config"] + [str(p.relative_to(ROOT)) for p in CODE_FILES]
        out = subprocess.run(["git", "status", "--porcelain", "--", *paths], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        return bool(out.strip())
    except (OSError, subprocess.CalledProcessError):
        return True


def _guards(off_hours: bool = False) -> dict:
    if git_dirty():
        raise RuntimeError("使うコード(src・config・この道具・phase286・M003・db_window・hist_recheck・phase283・v3_features・"
                           "phase197)に未コミットの変更があります")
    bad = mg.freeze_mismatches()
    if bad:
        raise RuntimeError(f"凍結のハッシュが違う: {bad}")
    return g286.resource_guard(off_hours)


def _write(name: str, obj) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")


def _read(name: str) -> dict:
    return json.loads((OUT_DIR / name).read_text(encoding="utf-8"))


# ---- --convert --------------------------------------------------------------------------------------------

def run_convert(off_hours: bool = False) -> dict:
    if OLD_DB.exists():
        raise RuntimeError(f"{OLD_DB.name} が既にある(変換は 1 回だけ)")
    if (OUT_DIR / "convert.json").exists():
        raise RuntimeError("convert.json が既にある(変換は 1 回だけ)")
    guard = _guards(off_hours)
    started, t0 = mg.now_iso(), time.monotonic()
    want = registered_snapshot(json.loads(REGISTRATION.read_text(encoding="utf-8")))
    files = snapshot_files()
    pre = compare_snapshot({(part, p.parent.name, p.name): _sha_file(p) for part, p in files}, want)
    if not pre["ok"]:
        _write("convert_stop.json", {"at": mg.now_iso(), "why": "写しの sha256 が登録と違う", "snapshot": pre})
        raise RuntimeError(f"写しが登録と違う(変換しない): {pre['n_missing']} 無い・{pre['n_extra']} 余分・{pre['n_sha_mismatch']} 中身が違う")
    try:
        summary = p197.build(OLD_DB, files)
    except SystemExit as exc:  # 読めない行・読んでいる間の変化(build が作りかけを捨てて止まる)
        _write("convert_stop.json", {"at": mg.now_iso(), "why": str(exc)})
        raise
    sources = summary.pop("sources")
    post = compare_snapshot({(s["part"], Path(s["path"]).parent.name, Path(s["path"]).name): s["sha256"] for s in sources}, want)
    if not post["ok"]:  # build が実際に読んだバイト列で照らし直す
        OLD_DB.unlink(missing_ok=True)
        _write("convert_stop.json", {"at": mg.now_iso(), "why": "build が読んだ写しが登録と違う", "snapshot": post})
        raise RuntimeError("build が読んだ写しが登録と違う(作った DB は消した)")
    shape = g1_shape(OLD_DB)
    out = {"started_at": started, "commit": mg.git_head(), "code_sha256": code_hashes(), "guard": guard,
           "snapshot_before": pre, "snapshot_read": post,
           "sources_sha256": hashlib.sha256(json.dumps(sources, ensure_ascii=False, sort_keys=True).encode()).hexdigest(),
           "build": summary, "shape": shape, "G1": g1_verdict(shape), "old_db_bytes": OLD_DB.stat().st_size,
           "old_db_race_sha256_w_load": db_race_sha(OLD_DB, W_LOAD), "elapsed_sec": round(time.monotonic() - t0, 1),
           "memory": g283.peak_mb(), "finished_at": mg.now_iso()}
    _write("convert.json", out)
    return out


# ---- --counts ---------------------------------------------------------------------------------------------

def run_counts(off_hours: bool = False) -> dict:
    _check_tables()
    if (OUT_DIR / "counts.json").exists():
        raise RuntimeError("counts.json が既にあります(門と境を変えないため 1 回だけ)")
    if not (OUT_DIR / "convert.json").exists():
        raise RuntimeError("convert.json がありません(先に --convert)")
    conv = _read("convert.json")
    if not conv["G1"]["ok"]:
        raise RuntimeError(f"形の門 G1 を通っていない: {conv['G1']['fails']}")
    guard = _guards(off_hours)
    jv_writer_check()
    t0 = time.monotonic()
    frozen = frozen_v2()
    model, idx, cal, art = frozen
    out: dict = {"started_at": mg.now_iso(), "commit": mg.git_head(), "code_sha256": code_hashes(), "guard": guard,
                 "v2": {**art, "calibration": cal}, "convert_sha256": mg._sha(OUT_DIR / "convert.json"),
                 "windows": {"W_eval": W_EVAL, "W_load": W_LOAD, "past_only": PAST_ONLY, "A_eval": A_EVAL, "A_load": A_LOAD,
                             "market_train": MKT_TRAIN}}
    # W(古い年の写しから作った DB)
    if db_race_sha(OLD_DB, W_LOAD) != conv["old_db_race_sha256_w_load"]:
        raise RuntimeError("keiba_jv_old.db のレースの集合が変換の時点と違う")
    conn = load_one(OLD_DB, *W_LOAD)
    try:
        load_w = dw.describe(conn, *W_LOAD)
        w, info_w = prepare_path(conn, W_EVAL, W_LOAD[1], frozen)
        raw_w = raw_missing(conn, W_EVAL)
        raw_past = raw_missing(conn, PAST_ONLY, label=lambda d: d[:4] if d[:4] < "2014" else "2014(〜06-06)")
    finally:
        conn.close()
    xs = bound_xs(w)
    bounds = band_bounds(xs)
    assign_bands(w, bounds)
    out["bands"] = {"bounds": bounds, "n_for_bounds": int(len(xs)), "rule": "x ≤ 境 は下の帯。経験なし = その芝ダの道悪か良の走が無い"}
    # A(今の道)
    conn = load_a()
    try:
        load_a_ = dw.describe(conn, *A_LOAD)
        a, info_a = prepare_path(conn, A_EVAL, A_LOAD[1], frozen)
        raw_a = raw_missing(conn, A_EVAL)
        raw_a_half = raw_missing(conn, A_EVAL, label=lambda d: d[:4] + ("後半" if d[5:7] >= "06" else "前半"))
    finally:
        conn.close()
    assign_bands(a, bounds)
    # 突き合わせの道(keiba_jv.db、A の期間。結果は使わない)
    jv_writer_check()
    conn = load_one(JV_DB, *A_LOAD)
    try:
        load_jv = dw.describe(conn, *A_LOAD)
        jv, info_jv = prepare_path(conn, A_EVAL, A_LOAD[1], frozen)
        raw_jv = raw_missing(conn, A_EVAL)
    finally:
        conn.close()
    assign_bands(jv, bounds)
    out["G2"] = g2_compare(a, jv)
    dsh_jv = default_shares(jv)
    del jv
    out["load"] = {"W": {**load_w, **info_w}, "A": {**load_a_, **info_a}, "JV": {**load_jv, **info_jv}}
    out["race_sha256"] = {"old_db_w_load": db_race_sha(OLD_DB, W_LOAD), "jv_db_a_load": db_race_sha(JV_DB, A_LOAD),
                          "a_window": load_a_["race_id_sha256"]}
    # 欠けの率と W の値の門
    dsh_w, dsh_a = default_shares(w), default_shares(a)
    out["missing"] = {"defaults": {"W": dsh_w, "A": dsh_a}, "raw": {"W": raw_w, "A": raw_a, "past_only_report": raw_past},
                      "gated_defaults": sorted(FALLBACK) + list(NAN_COLS), "gated_raw": list(RAW_COLS),
                      "report_only": sorted(REPORT_ONLY) + sorted(SAME_AS), "no_fallback": list(NO_FALLBACK)}
    md, mr = miss_gate(dsh_w, dsh_a, sorted(FALLBACK) + list(NAN_COLS)), miss_gate(raw_w, raw_a, RAW_COLS)
    out["missing"]["gate"] = {"ok": md["ok"] and mr["ok"], "fails": md["fails"] + mr["fails"],
                              "worst_defaults": md["worst"], "worst_raw": mr["worst"]}
    # 出すだけ: 同じ出どころ(keiba_jv.db の 2021〜24)との比べ。止まったときに「古い年の欠け」と「出どころの書き方の違い」を分けて読む
    out["missing"]["same_source_report"] = {
        "defaults_A_jv": dsh_jv, "raw_A_jv": raw_jv,
        "worst_defaults_vs_A_jv": miss_gate(dsh_w, dsh_jv, sorted(FALLBACK) + list(NAN_COLS))["worst"],
        "worst_raw_vs_A_jv": miss_gate(raw_w, raw_jv, RAW_COLS)["worst"]}
    # 出すだけ: 季節の読み分け(W の 2014 は 6 月からの半年。A の 6〜12 月だけの率と並べる)
    out["missing"]["season_report"] = {
        "defaults_A_by_half": default_shares(a, key=lambda r: r["year"] + ("後半" if r["date"][5:7] >= "06" else "前半")),
        "raw_A_by_half": raw_a_half}
    out["G3"] = g3_stats(w, a, model, idx)
    # 市場の見込み・温度(A で当てる)
    mk, out["market"] = market_p3(a, w + a)
    for r, p in zip(w + a, mk):
        r["mkt"] = p
    out["temps"] = fit_temps(a, cal)
    attach_corrected(w + a, out["temps"], cal)
    out["band_means_no_results"] = {"W": band_table(w, ("p3", "mkt", "p3g"), False), "A": band_table(a, ("p3", "mkt", "p3g"), False)}
    out["races_by_year_group"] = {"W": g286.year_group(w), "A": g286.year_group(a)}
    out["composition"] = {"W": g286.composition(w), "A": g286.composition(a)}
    out["groups_unknown_races"] = {"W": sum(1 for r in w if group6(r["surface"], r["going"]) is None),
                                   "A": sum(1 for r in a if group6(r["surface"], r["going"]) is None)}
    out["M2"] = mg.m_threshold(np.concatenate([r["p3"] for r in w]))
    out["M2"]["M_x1000"] = out["M2"]["M"] * 1000
    out["width_sim"] = width_sims(w)
    out["hashes"] = {"W_rows": rows_sha(w, with_y=False), "A_rows": rows_sha(a, with_y=True),
                     "W_mkt": arrays_sha([r["mkt"] for r in w]), "A_mkt": arrays_sha([r["mkt"] for r in a])}
    g2v = out["G2"]["verdict"]
    out["gates"] = {"G1": conv["G1"]["ok"], "G2": g2v["ok"], "missing": out["missing"]["gate"]["ok"], "G3": out["G3"]["gate"]["ok"],
                    "fails": conv["G1"]["fails"] + g2v["fails"] + out["missing"]["gate"]["fails"] + out["G3"]["gate"]["fails"],
                    "name": g2v["name"]}
    out["gates"]["all_ok"] = all(out["gates"][k] for k in ("G1", "G2", "missing", "G3"))
    out["elapsed_sec"] = round(time.monotonic() - t0, 1)
    out["memory"] = g283.peak_mb()
    out["freeze_mismatch_after"] = mg.freeze_mismatches()
    out["finished_at"] = mg.now_iso()
    _write("counts.json", out)
    return out


def _accept() -> dict | None:
    return _read("accept.json") if (OUT_DIR / "accept.json").exists() else None


def run_accept_gates(reason: str) -> dict:
    """counts の止まりを、ユーザーの判断で越えた記録(止まりの一覧・counts.json のハッシュ・前後のコードのハッシュ)。"""
    cpath = OUT_DIR / "counts.json"
    if not cpath.exists():
        raise RuntimeError("counts.json がありません(先に --counts)")
    if (OUT_DIR / "accept.json").exists():
        raise RuntimeError("accept.json が既にあります(1 回だけ)")
    if any((OUT_DIR / n).exists() for n in ("m1.json", "dev_started.json", "dev.json")):
        raise RuntimeError("M1 を決めた後・dev を始めた後には受け入れられない")
    if not reason.strip():
        raise RuntimeError("ユーザーの判断の言葉を書く")
    counts = _read("counts.json")
    g = counts["gates"]
    if g["all_ok"]:
        raise RuntimeError("門は通っている(受け入れは要らない)")
    if not (g["G1"] and g["G2"]):
        raise RuntimeError("形か突き合わせの門の止まりは、判断で越えられない")
    if git_dirty():
        raise RuntimeError("使うコードに未コミットの変更があります(道具を直したらコミットしてから)")
    now, before = code_hashes(), counts["code_sha256"]
    changed = sorted(k for k in set(now) | set(before) if now.get(k) != before.get(k))
    if any(k != THIS.name for k in changed):
        raise RuntimeError(f"counts の後に、この道具の外のコードが変わった: {changed}")
    out = {"decided_by": "ユーザー", "decision": reason, "accepted_fails": g["fails"], "counts_sha256": mg._sha(cpath),
           "code_sha256_before": before, "code_sha256_after": now, "changed_code": changed, "fixed_at": mg.now_iso(),
           "commit": mg.git_head()}
    _write("accept.json", out)
    return out


def run_set_m1(value: str) -> dict:
    cpath = OUT_DIR / "counts.json"
    if not cpath.exists():
        raise RuntimeError("counts.json がありません(先に --counts)")
    if (OUT_DIR / "m1.json").exists():
        raise RuntimeError("m1.json が既にあります(1 回だけ)")
    if (OUT_DIR / "dev_started.json").exists() or (OUT_DIR / "dev.json").exists():
        raise RuntimeError("dev を始めた後には M1 を決められない")
    accept = _accept()
    ok, why = gates_cleared(_read("counts.json"), accept, mg._sha(cpath))
    if not ok:
        raise RuntimeError(why)
    m1 = float(value)
    if not 0 < m1 < 100:
        raise RuntimeError(f"M1 は 0 より大きく 100 より小さい pt で: {value}")
    out = {"M1_pt": m1, "fixed_at": mg.now_iso(), "commit": mg.git_head(), "counts_sha256": mg._sha(cpath),
           "gates": why, "accept_sha256": mg._sha(OUT_DIR / "accept.json") if accept else None}
    _write("m1.json", out)
    return out


# ---- --dev ------------------------------------------------------------------------------------------------

def analyse_w(w: list[dict], m1_pt: float, m2_x1000: float) -> dict:
    """W の問い 1・2・向き(同じ開催日ブロックの引き直しで全部の量を同時に)。"""
    bh, br, nb = day_blocks(w)
    cls = np.concatenate([np.full(r["n"], r["cls"]) for r in w])
    band = np.concatenate([r["band"] for r in w])
    surf = np.concatenate([np.full(r["n"], r["surface"] or "") for r in w])
    y = np.concatenate([r["y"] for r in w])
    res = {"v2": y - np.concatenate([r["p3"] for r in w]), "mkt": y - np.concatenate([r["mkt"] for r in w]),
           "corr": y - np.concatenate([r["p3g"] for r in w])}
    cells, stats = Cells(nb), {}
    for tag, rr in res.items():
        ok = np.isfinite(rr)
        add_q1_cells(cells, tag, cls, band, np.where(ok, rr, 0.0), bh, mask=ok)
        stats[f"Q1_{tag}"] = q1_stat(tag)
        for s in SURFACES:
            add_q1_cells(cells, f"{tag}@{s}", cls, band, np.where(ok, rr, 0.0), bh, mask=ok & (surf == s))
            stats[f"Q1_{tag}@{s}"] = q1_stat(f"{tag}@{s}")
    d, okg = _q2_horse(w, y)
    for name, m in (("q2", okg), ("q2w", okg & (cls == 0))):
        cells.add(f"{name}:s", np.where(m, d, 0.0), bh)
        cells.add(f"{name}:n", m.astype(float), bh)
    stats["Q2"], stats["Q2_wet"] = ratio_stat("q2:s", "q2:n"), ratio_stat("q2w:s", "q2w:n")
    e = np.array([r["y"][r["hon"]] - r["p3"][r["hon"]] for r in w])
    for s in SURFACES:
        for c in (0, 1):
            sel = np.array([r["surface"] == s and r["cls"] == c for r in w])
            cells.add(f"dir:{s}:s{c}", np.where(sel, e, 0.0), br)
            cells.add(f"dir:{s}:n{c}", sel.astype(float), br)
        stats[f"dir_{s}"] = diff_stat(f"dir:{s}:s0", f"dir:{s}:n0", f"dir:{s}:s1", f"dir:{s}:n1")
    b = boot_stats(cells, stats)
    q1 = {tag: {**scaled(b[f"Q1_{tag}"], 100), "reading": None} for tag in res}
    for tag in res:
        q1[tag]["reading"] = read_q1(q1[tag]["est"], q1[tag]["ci95"], m1_pt)
    q2 = scaled(b["Q2"], 1000)
    q2["reading"] = read_q2(q2["est"], q2["ci95"], m2_x1000)
    years = np.concatenate([np.full(r["n"], r["year"]) for r in w])
    q2_year = {yy: float(d[okg & (years == yy)].mean() * 1000) for yy in sorted(set(years.tolist())) if (okg & (years == yy)).any()}
    direction = {}
    for s in SURFACES:
        v = scaled(b[f"dir_{s}"], 100)
        same = v["est"] < 0 if A_DIRECTION_PT[s] < 0 else v["est"] >= 0
        direction[s] = {**v, "a_pt": A_DIRECTION_PT[s], "same_direction_as_a": bool(same)}
    return {"n_races": len(w), "n_horses": int(len(y)), "n_days": nb, "Q1": q1,
            "Q1_by_surface": {f"{tag}@{s}": scaled(b[f"Q1_{tag}@{s}"], 100) for tag in res for s in SURFACES},
            "Q2": q2, "Q2_wet": scaled(b["Q2_wet"], 1000), "Q2_by_year_x1000": q2_year,
            "Q2_horses_without_group": int((~okg).sum()), "direction_hon": direction,
            "band_table": band_table(w, ("p3", "mkt", "p3g"), True), "hon_by_group": hon_table(w)}


def hon_table(races: list[dict]) -> dict:
    """群ごとの ◎ の 3着内の実際と見込み(凍結・芝ダの温度の直し・6 群の温度の直し)。pt。"""
    out = {}
    for g in GROUPS6:
        rr = [r for r in races if group6(r["surface"], r["going"]) == g]
        if not rr:
            out[g] = {"races": 0}
            continue
        out[g] = {"races": len(rr), "actual_pt": float(np.mean([r["y"][r["hon"]] for r in rr]) * 100),
                  **{f"{k}_pt": float(np.mean([r[k][r["hon"]] for r in rr]) * 100) for k in ("p3", "p3s", "p3g")}}
    return out


def analyse_a(a: list[dict], m1_pt: float) -> dict:
    """A での参考(何度も読んだ窓での切り直し。A の 2021〜2023 の市場は当てはめの中)。"""
    bh, _br, nb = day_blocks(a)
    cls = np.concatenate([np.full(r["n"], r["cls"]) for r in a])
    band = np.concatenate([r["band"] for r in a])
    y = np.concatenate([r["y"] for r in a])
    cells, stats = Cells(nb), {}
    for tag, k in (("v2", "p3"), ("mkt", "mkt")):
        add_q1_cells(cells, tag, cls, band, y - np.concatenate([r[k] for r in a]), bh)
        stats[f"Q1_{tag}"] = q1_stat(tag)
    b = boot_stats(cells, stats)
    q1 = {tag: scaled(b[f"Q1_{tag}"], 100) for tag in ("v2", "mkt")}
    for tag in q1:
        q1[tag]["reading_ref"] = read_q1(q1[tag]["est"], q1[tag]["ci95"], m1_pt)
    return {"n_races": len(a), "n_days": nb, "Q1": q1, "band_table": band_table(a, ("p3", "mkt"), True),
            "hon_by_group": hon_table(a)}


def run_dev(off_hours: bool = False) -> dict:
    _check_tables()
    cpath, mpath = OUT_DIR / "counts.json", OUT_DIR / "m1.json"
    started, result = OUT_DIR / "dev_started.json", OUT_DIR / "dev.json"
    if not cpath.exists():
        raise RuntimeError("counts.json がありません(先に --counts)")
    if not mpath.exists():
        raise RuntimeError("m1.json がありません(counts の後にユーザーと決めた M1 を --set-m1 で)")
    if started.exists() or result.exists():
        raise RuntimeError("dev_started.json か dev.json が既にあります(1 回だけ)")
    counts, m1, accept = _read("counts.json"), _read("m1.json"), _accept()
    ok, why = gates_cleared(counts, accept, mg._sha(cpath))
    if not ok:
        raise RuntimeError(f"{why}: {counts['gates']['fails']}")
    now = code_hashes()
    if counts.get("code_sha256") != now and not (accept is not None and accept.get("code_sha256_before") == counts.get("code_sha256")
                                                and accept.get("code_sha256_after") == now):
        raise RuntimeError("コードが counts.json(と受け入れの記録)の時点と違う")
    if m1.get("counts_sha256") != mg._sha(cpath):
        raise RuntimeError("m1.json が今の counts.json と結びついていない")
    if m1.get("accept_sha256") != (mg._sha(OUT_DIR / "accept.json") if accept else None):
        raise RuntimeError("m1.json が今の accept.json と結びついていない")
    guard = _guards(off_hours)
    jv_writer_check()
    t0 = time.monotonic()
    shas = {"old_db_w_load": db_race_sha(OLD_DB, W_LOAD), "jv_db_a_load": db_race_sha(JV_DB, A_LOAD)}
    for k, v in shas.items():
        if v != counts["race_sha256"][k]:
            raise RuntimeError(f"レースの集合が counts.json と違う: {k}")
    frozen = frozen_v2()
    model, idx, cal, _art = frozen
    conn = load_one(OLD_DB, *W_LOAD)
    try:
        w, _ = prepare_path(conn, W_EVAL, W_LOAD[1], frozen)
    finally:
        conn.close()
    bounds = counts["bands"]["bounds"]
    if band_bounds(bound_xs(w)) != bounds:
        raise RuntimeError("帯の境が counts.json と違う")
    assign_bands(w, bounds)
    conn = load_a()
    try:
        if dw.describe(conn, *A_LOAD)["race_id_sha256"] != counts["race_sha256"]["a_window"]:
            raise RuntimeError("A の race_id の集合が counts.json と違う")
        a, _ = prepare_path(conn, A_EVAL, A_LOAD[1], frozen)
    finally:
        conn.close()
    assign_bands(a, bounds)
    if rows_sha(w, with_y=False) != counts["hashes"]["W_rows"] or rows_sha(a, with_y=True) != counts["hashes"]["A_rows"]:
        raise RuntimeError("行・◎・見込み・帯が counts.json と違う")
    mk, _ = market_p3(a, w + a)
    for r, p in zip(w + a, mk):
        r["mkt"] = p
    if arrays_sha([r["mkt"] for r in w]) != counts["hashes"]["W_mkt"] or arrays_sha([r["mkt"] for r in a]) != counts["hashes"]["A_mkt"]:
        raise RuntimeError("市場の見込みが counts.json と違う")
    temps = fit_temps(a, cal)
    if temps["groups"] != counts["temps"]["groups"] or temps["surfaces"] != counts["temps"]["surfaces"]:
        raise RuntimeError("温度が counts.json と違う")
    attach_corrected(w + a, temps, cal)
    _write("dev_started.json", {"started_at": mg.now_iso(), "commit": mg.git_head(), "guard": guard, "M1": m1, "gates": why,
                                "accept": accept, "prepare_sec": round(time.monotonic() - t0, 1)})  # W の結果を使う計算の前
    m2_x1000 = float(counts["M2"]["M_x1000"])
    res_w = analyse_w(w, float(m1["M1_pt"]), m2_x1000)
    res_a = analyse_a(a, float(m1["M1_pt"]))
    q1 = res_w["Q1"]
    reading = {"name": counts["gates"]["name"], "Q1": q1["v2"]["reading"], "Q1m": q1["mkt"]["reading"],
               "Q1c": q1["corr"]["reading"], "Q2": res_w["Q2"]["reading"]}
    reading["next"] = next_steps(reading["Q1"], reading["Q1m"], reading["Q1c"], reading["Q2"])
    out = {"started_at": _read("dev_started.json")["started_at"], "commit": mg.git_head(), "M1_pt": float(m1["M1_pt"]),
           "M2_x1000": m2_x1000, "gates": why, "accepted_fails": (accept or {}).get("accepted_fails", []),
           "temps": temps, "W": res_w, "A_ref": res_a, "reading": reading,
           "elapsed_sec": round(time.monotonic() - t0, 1), "memory": g283.peak_mb(),
           "freeze_mismatch_after": mg.freeze_mismatches(), "finished_at": mg.now_iso()}
    _write("dev.json", out)
    return out


def main(argv: list[str]) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    off = "--off-hours" in argv[2:]
    if argv[1:] in (["--convert"], ["--convert", "--off-hours"]):
        out = run_convert(off)
        print(json.dumps({"G1": out["G1"], "races_by_year": out["shape"]["races_by_year"], "files": out["build"]["files"],
                          "lines": out["build"]["lines"], "elapsed_sec": out["elapsed_sec"]}, ensure_ascii=False, indent=1))
        return 0
    if argv[1:] in (["--counts"], ["--counts", "--off-hours"]):
        out = run_counts(off)
        g2 = out["G2"]
        print(json.dumps({"gates": out["gates"],
                          "G2": {k: g2[k] for k in ("g2a_group_same_share", "g2b_x_band_same_share", "hon_same_share")},
                          "G2c": {"q1_pred_abs_diff_pt": g2["g2c_q1_pred_pt"]["abs_diff"],
                                  "hon_max_abs_diff_pt": g2["g2c_hon_p3_mean_pt"]["max_abs_diff"]},
                          "missing_worst": {**{k: v["gap_pt"] for k, v in out["missing"]["gate"]["worst_defaults"].items()},
                                            **{k: v["gap_pt"] for k, v in out["missing"]["gate"]["worst_raw"].items()}},
                          "G3_worst": out["G3"]["gate"]["worst"], "bounds": out["bands"]["bounds"], "temps": out["temps"]["groups"],
                          "M2_x1000": out["M2"]["M_x1000"], "width_sim": out["width_sim"], "elapsed_sec": out["elapsed_sec"],
                          "memory": out["memory"]}, ensure_ascii=False, indent=1, default=float))
        return 0
    if len(argv) == 3 and argv[1] == "--accept-gates":
        out = run_accept_gates(argv[2])
        print(json.dumps({k: out[k] for k in ("decision", "accepted_fails", "changed_code", "fixed_at")}, ensure_ascii=False, indent=1))
        return 0
    if len(argv) == 3 and argv[1] == "--set-m1":
        print(json.dumps(run_set_m1(argv[2]), ensure_ascii=False))
        return 0
    if argv[1:] in (["--dev"], ["--dev", "--off-hours"]):
        out = run_dev(off)
        q = out["W"]["Q1"]
        print(json.dumps({"reading": out["reading"], "Q1_pt": {k: {"est": v["est"], "ci95": v["ci95"]} for k, v in q.items()},
                          "Q2_x1000": {"est": out["W"]["Q2"]["est"], "ci95": out["W"]["Q2"]["ci95"]},
                          "M1_pt": out["M1_pt"], "M2_x1000": out["M2_x1000"]}, ensure_ascii=False, indent=1))
        print(f"dev.json を書いた({out['elapsed_sec']} 秒)")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
