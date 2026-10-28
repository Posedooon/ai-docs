"""phase146 0B41 のさかのぼり(中央 2021-01〜2023-09、Stage 1 の探索)。設計 reports/phase146_retro_design.md v1。

使い方(各段 1 回。出力が既にあれば止まる):
    uv run python scripts/phase146_retro.py counts    # S0: 結果を読まない。candidates.json を作る
    uv run python scripts/phase146_retro.py dry-run   # 着順を T−10 の市場から引いた乱数に置き換えて S3 の通しを点検(何度でも)
    uv run python scripts/phase146_retro.py repro     # S1: 既知の値の再現(結果を読む)
    uv run python scripts/phase146_retro.py base      # S2: 確定の人気と T−10 の人気の土台
    uv run python scripts/phase146_retro.py cands     # S3・S4: 候補と 14.6 の記述
repro・base・cands は、このファイルと candidates.json がコミット済み・未変更で、oos_ledger に candidates の sha256 の
先頭 16 桁を書いた開始の行があるときだけ動く。読む物は keiba_jv_odds.db の odds_ts(区分 1)と keiba_hist.db だけ。
日付の上限は 2023-09-30(2024 以降・取り置きは読まない)。
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
import re
import sqlite3
import subprocess
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from itertools import combinations, permutations
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from jvodds import db as jdb  # noqa: E402
from keiba_ai.probabilities import compute_finish_probabilities, fit_place_lambdas  # noqa: E402
from undervalued_factors import apply_logistic, fit_logistic  # noqa: E402

HIST_DB = ROOT / "keiba_hist.db"
LOGS = ROOT / "reports" / "phase146_logs"
CANDS_PATH = LOGS / "candidates.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
PLACE_INVERT = ROOT / "reports" / "phase146_prep_logs" / "place_invert.py"
THIS = Path(__file__).resolve()

WINDOW = ("2021-01-01", "2023-09-30")
REPRO = ("2020-01-01", "2023-09-30")
DATE_CAP = "2023-09-30"
JST = timezone(timedelta(hours=9))
JRA_TRACKS = {f"{i:02d}" for i in range(1, 11)}
POST_RE = re.compile(r"(\d{1,2}):(\d{2})発走")
ALIVE_FLAGS = ("ok", "cap")
SEED = 146
N_BOOT = 2000
MIN_ALIVE = 8
BANDS3 = ((0.0, 5.0), (5.0, 10.0), (10.0, 20.0), (20.0, 50.0), (50.0, math.inf))

CANDIDATES = {
    "version": "phase146 v1",
    "window": list(WINDOW), "date_cap": DATE_CAP,
    "time": {"t10": "as_of(発走予定 − 10 分)、片側の窓 5 分", "t30_main": "as_of(発走予定 − 30 分)、窓 5 分",
             "t30_sub": "窓 10 分", "sensitivity": "T* − 10(最後の中間 + 1 分 − 10 分)",
             "late_start": "最後の中間の発表 > 発走予定 + 2 分(主は除外・副は含める)"},
    "population": "中央・平地(芝・ダート)・発走予定が 1 つに読める・T−10 で生きている馬 ≥ 8",
    "market": "M-a(1÷オッズの正規化 → Harville の λ2・λ3 → 3着内と勝ちのロジスティックの校正 → 合計 3)を窓の T−10 で当てはめ",
    "metric": "R = Σ3着内 ÷ Σ見込み(開催日ブロックのブートストラップ 95%、2,000 回、seed 146)",
    "cut_rule": "R の 95% 区間の下限 ≤ 1.00、または R ≤ 対照の R なら切る。残った物は P-有望の候補と書くだけ",
    "power_gate": "λ=1 の Harville の見込み e で、R=1.10 を片側 5% で見る検出力 Φ(0.10·Σe/√Σe(1−e) − 1.645) < 0.5 なら S3 を回さずに切る",
    "candidates": {
        "C2": {"ledger": "H015 の改訂", "band": [10.0, 50.0], "r": "p(T−10) ÷ p(T−30)、各時点で生きている馬で正規化、両時点で生きている馬だけ",
               "main": {"r_min": 1.5, "t30_window": 5}, "subs": [{"r_min": 1.3, "t30_window": 5}, {"r_min": 1.5, "t30_window": 10},
                                                              {"r_min": 1.3, "t30_window": 10}],
               "control": "同じ帯で r < 1.3", "extra": "勝ちの実際 ÷ 確定の値段の見込み"},
        "C3": {"ledger": "H107", "race": "未勝利戦(新馬戦を除く)", "mark": "keiba_hist の entries に、レースの前日までの出走(取消・除外を除く)が 0",
               "bands": [[lo, hi if hi != math.inf else None] for lo, hi in BANDS3], "control": "同じレースで T−10 の帯が同じ既走馬"},
        "C4": {"ledger": "H108", "eligible": "前走(中央、取消・除外を除く直前の出走)4〜9 着・T−10 の単勝 10.0〜30.0 倍",
               "s": "前走の相手(自分以外の出走馬)のうち、前走の翌日〜今回の前日の次の 1〜3 走に 1 着がある馬の数 ÷ (その間に出走のある相手の数 + 5)",
               "main": "s の上位 1/3(s > 2/3 分位点)対 下位 1/3(s ≤ 1/3 分位点)", "sub": "前走の勝ち馬だけ: 次の 1〜3 走で 1 着あり 対 なし"},
        "C1": {"ledger": "閉じた記録", "count": "T−10 で人気馬の複勝の票の割合 f ≥ 0.85 の年ごとの件数(place_invert)。年 10 件以上の年があれば再開を相談"},
        "S4": {"policy": "research_policy 14.6", "mark": "前走逃げ勝ち(前走が中央・365 日以内・1 角先頭・1 着)", "compare": "確定オッズの M-a と T−10 の M-a の R"},
    },
    "secondary": "勝ちの R、単勝・複勝の回収率(T−10 で選び確定払戻、最高額 1 件を除いた値を併記)",
    "pre_seen": "deep_dive_2026-10-28 computations.txt 245 行(T−10 × 単勝の払戻を含む)を試した本数に数える",
}


# ---- 時刻・0B41 -------------------------------------------------------------------
def iso(dt: datetime) -> str:
    return dt.astimezone(JST).isoformat(timespec="seconds")


def post_dt(date: str, hhmm: str) -> datetime:
    return datetime.fromisoformat(f"{date}T{hhmm}:00").replace(tzinfo=JST)


def parse_post(content: str | None) -> tuple[str | None, int]:
    """結果ページから「HH:MM発走」だけを読む。(最初の時刻, 異なる時刻の数)。"""
    if not content:
        return None, 0
    vals = ["%02d:%s" % (int(h), m) for h, m in POST_RE.findall(content)]
    return (vals[0], len(set(vals))) if vals else (None, 0)


def snapshot(conn: sqlite3.Connection, rid: str, t: datetime, window_min: int) -> tuple[str, dict] | None:
    """as_of(t) の中間オッズ。発表が t − window より古ければ欠け(片側の窓)。"""
    r = jdb.as_of(conn, rid, iso(t))
    if r is None:
        return None
    at, horses = r
    if datetime.fromisoformat(at) < t - timedelta(minutes=window_min):
        return None
    return at, horses


def alive_odds(horses: dict) -> dict[int, float]:
    return {int(n): float(h["win"]) for n, h in horses.items()
            if h.get("win_flag") in ALIVE_FLAGS and h.get("win") is not None and h["win"] > 0}


def normalize(odds: dict[int, float]) -> dict[int, float]:
    s = sum(1.0 / o for o in odds.values())
    return {n: (1.0 / o) / s for n, o in odds.items()}


def band_of(o: float) -> int:
    for k, (lo, hi) in enumerate(BANDS3):
        if lo <= o < hi:
            return k
    return len(BANDS3) - 1


# ---- データ -------------------------------------------------------------------
@dataclass
class Runner:
    num: int
    horse_id: str | None
    finish: int | None
    final_odds: float | None
    pop: int | None
    passing: str | None

    @property
    def scratched(self) -> bool:  # results_rules.is_scratched と同じ
        return self.finish is None and self.final_odds is None


@dataclass
class Race:
    rid: str
    date: str
    surface: str
    conditions: str
    race_name: str
    post: str | None = None
    post_n: int = 0
    time_changed: bool = False
    t10: dict[int, float] | None = None
    t10_raw: dict | None = None
    t10_at: str | None = None
    t30: dict[int, dict[int, float] | None] = field(default_factory=dict)  # 窓 → 生きている馬のオッズ
    ts10: dict[int, float] | None = None
    last_mid: str | None = None
    late_start: bool = False
    runners: dict[int, Runner] = field(default_factory=dict)
    pay: dict[str, dict[str, int]] = field(default_factory=dict)

    @property
    def year(self) -> str:
        return self.date[:4]

    def main_pop(self, allow_late: bool = False) -> bool:
        return (self.surface in ("芝", "ダート") and self.post is not None and self.post_n == 1 and self.t10 is not None
                and len(self.t10) >= MIN_ALIVE and (allow_late or not self.late_start))


def check_cap(hi: str) -> None:
    if hi > DATE_CAP:
        raise SystemExit(f"日付の上限 {DATE_CAP} を越えて読もうとした: {hi}")


def ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)


def load_races(conn: sqlite3.Connection, lo: str, hi: str) -> dict[str, Race]:
    check_cap(hi)
    out = {}
    for rid, d, surf, name, cond in conn.execute(
            "SELECT race_id, date, surface, race_name, conditions FROM races WHERE date BETWEEN ? AND ?", (lo, hi)):
        if len(rid) == 12 and rid[4:6] in JRA_TRACKS:
            out[rid] = Race(rid, d, surf or "", cond or "", name or "")
    return out


POST_TABLE = LOGS / "post_times.json"
CHANGE_WORDS = ("発走時刻変更", "時刻変更")


def build_post_table(hi: str = "2024-12-31") -> dict:
    """page_cache の結果ページから予定の発走時刻の表を作る(書き込みの無い時間に 1 回。phase131 v6.1 と共用)。
    keiba_hist(〜2023-09)と keiba.db(2023-10〜hi)。読むのは「HH:MM発走」と変更の語の有無だけ。"""
    table = {}
    for db, src in ((HIST_DB, "hist"), (ROOT / "keiba.db", "main")):
        conn = ro(db)
        dates = {rid: d for rid, d in conn.execute("SELECT race_id, date FROM races WHERE date <= ?", (hi,))
                 if len(rid) == 12 and rid[4:6] in JRA_TRACKS}
        for key, content in conn.execute("SELECT cache_key, content FROM page_cache WHERE cache_key LIKE '%race/result.html%'"):
            m = re.search(r"race_id=(\d{12})", key or "")
            if not m or m.group(1) not in dates or m.group(1) in table:
                continue
            t, n = parse_post(content)
            table[m.group(1)] = {"date": dates[m.group(1)], "post": t, "n": n, "changed": any(w in (content or "") for w in CHANGE_WORDS), "src": src}
        conn.close()
    return dict(sorted(table.items()))


def attach_post(conn: sqlite3.Connection, races: dict[str, Race]) -> None:
    """予定の時刻はコミットした表(post_times.json)だけから読む。表に無い・読めないレースは欠け(T* で埋めない)。"""
    table = json.loads(POST_TABLE.read_text(encoding="utf-8"))["races"]
    for rid, r in races.items():
        e = table.get(rid)
        if e and e["post"]:
            r.post, r.post_n = e["post"], e["n"]
            r.time_changed = bool(e["changed"])


def attach_odds(jv: sqlite3.Connection, races: dict[str, Race], with_tstar: bool = True) -> None:
    for r in races.values():
        if r.post is None or r.post_n != 1:
            continue
        p = post_dt(r.date, r.post)
        s10 = snapshot(jv, r.rid, p - timedelta(minutes=10), 5)
        if s10:
            r.t10_at, r.t10_raw = s10
            r.t10 = alive_odds(s10[1])
        for w in (5, 10):
            s30 = snapshot(jv, r.rid, p - timedelta(minutes=30), w)
            r.t30[w] = alive_odds(s30[1]) if s30 else None
        row = jv.execute("SELECT max(announced_at) FROM odds_ts WHERE race_id=? AND data_kind='1'", (r.rid,)).fetchone()
        r.last_mid = row[0] if row else None
        if r.last_mid:
            last = datetime.fromisoformat(r.last_mid)
            r.late_start = last > p + timedelta(minutes=2)
            if with_tstar:
                ts = snapshot(jv, r.rid, last + timedelta(minutes=1) - timedelta(minutes=10), 5)
                r.ts10 = alive_odds(ts[1]) if ts else None


def attach_results(conn: sqlite3.Connection, races: dict[str, Race]) -> None:
    """着順・確定の単勝・人気・通過順(結果)。counts では呼ばない。"""
    for rid, hid, num, fin, odds, pop, passing in conn.execute(
            "SELECT race_id, horse_id, horse_number, finish_position, win_odds, popularity, passing_order FROM entries"):
        r = races.get(rid)
        if r is not None and num:
            r.runners[int(num)] = Runner(int(num), hid, fin, odds, pop, passing)
    for rid, bt, comb, yen in conn.execute("SELECT race_id, bet_type, combination, payout_yen FROM payouts"):
        r = races.get(rid)
        if r is not None:
            r.pay.setdefault(bt, {})[str(comb)] = yen or 0


@dataclass
class Start:
    date: str
    rid: str
    finish: int | None
    passing: str | None


def load_history(conn: sqlite3.Connection, hi: str) -> tuple[dict[str, list[Start]], dict[str, list[tuple[str, int | None]]]]:
    """過去走(取消・除外を除く出走)。horse_id → 日付順の出走、race_id → (horse_id, 着順)。特徴として読むだけ。"""
    check_cap(hi)
    dates = {rid: d for rid, d in conn.execute("SELECT race_id, date FROM races WHERE date <= ?", (hi,))}
    by_horse: dict[str, list[Start]] = defaultdict(list)
    by_race: dict[str, list[tuple[str, int | None]]] = defaultdict(list)
    for rid, hid, fin, odds, passing in conn.execute("SELECT race_id, horse_id, finish_position, win_odds, passing_order FROM entries"):
        d = dates.get(rid)
        if d is None or not hid or (fin is None and odds is None):
            continue
        by_horse[hid].append(Start(d, rid, fin, passing))
        by_race[rid].append((hid, fin))
    for v in by_horse.values():
        v.sort(key=lambda s: (s.date, s.rid))
    return by_horse, by_race


def prior_starts(hist: list[Start], date: str) -> list[Start]:
    return [s for s in hist if s.date < date]


def opponent_score(prev: Start, me: str, by_race, by_horse, date: str, shrink: int = 5) -> tuple[float, int, int]:
    """前走の相手のその後: (s, 勝った相手の数 W, その間に出走のある相手の数 N)。"""
    W = N = 0
    for hid, _fin in by_race.get(prev.rid, []):
        if hid == me:
            continue
        nxt = [s for s in by_horse.get(hid, []) if prev.date < s.date < date][:3]
        if not nxt:
            continue
        N += 1
        W += any(s.finish == 1 for s in nxt)
    return W / (N + shrink), W, N


def winner_again(prev: Start, by_race, by_horse, date: str) -> int | None:
    win = [hid for hid, fin in by_race.get(prev.rid, []) if fin == 1]
    if len(win) != 1:
        return None
    nxt = [s for s in by_horse.get(win[0], []) if prev.date < s.date < date][:3]
    if not nxt:
        return None
    return int(any(s.finish == 1 for s in nxt))


def front_win(prev: Start | None, date: str) -> bool:
    """H003 の定義: 前走が中央・365 日以内・1 角先頭・1 着。"""
    if prev is None or prev.finish != 1 or not prev.passing:
        return False
    if (datetime.fromisoformat(date) - datetime.fromisoformat(prev.date)).days > 365:
        return False
    return prev.passing.split("-")[0].strip() == "1"


# ---- 市場の見込み(M-a) ---------------------------------------------------------------
def harville_top3(q: dict[int, float], lam2: float = 1.0, lam3: float = 1.0) -> dict[int, float]:
    fp = compute_finish_probabilities({str(n): p for n, p in q.items()}, lam2, lam3)
    return {n: fp.top3[str(n)] for n in q} if fp.top3 else {n: 0.0 for n in q}


def fit_ma(items: list[tuple[dict[int, float], dict[int, tuple[int, int]], list[int]]]) -> dict:
    """items: (q, {馬番: (3着内, 勝ち)} 出走した馬だけ, 上位 3 頭の馬番の順)。horse_aptitude.market と同じ手順。"""
    lam_races = [({str(n): p for n, p in q.items()}, [str(n) for n in order]) for q, _o, order in items
                 if len(order) == 3 and all(n in q for n in order)]
    lam2, lam3 = fit_place_lambdas(lam_races)
    x3, y3, xw, yw = [], [], [], []
    raws = []
    for q, out, _order in items:
        raw = harville_top3(q, lam2, lam3)
        raws.append(raw)
        for n, (t3, w) in out.items():
            if n in q:
                x3.append(raw[n]); y3.append(t3); xw.append(q[n]); yw.append(w)
    c3 = fit_logistic(np.array(x3, float), np.array(y3, float))
    cw = fit_logistic(np.array(xw, float), np.array(yw, float))
    return {"lam2": lam2, "lam3": lam3, "calib_top3": list(c3), "calib_win": list(cw), "n_horses": len(x3), "_raws": raws}


def apply_ma(q: dict[int, float], raw: dict[int, float], par: dict) -> tuple[dict[int, float], dict[int, float]]:
    nums = list(q)
    e3 = apply_logistic(np.array([raw[n] for n in nums]), tuple(par["calib_top3"]))
    ew = apply_logistic(np.array([q[n] for n in nums]), tuple(par["calib_win"]))
    e3 = np.clip(e3 * 3.0 / e3.sum(), 0.0, 0.999)
    ew = ew / ew.sum()
    return dict(zip(nums, map(float, e3))), dict(zip(nums, map(float, ew)))


# ---- 集計 -------------------------------------------------------------------
def ratio_ci(rows: list[tuple[str, float, float]], rng: np.random.Generator, n_boot: int = N_BOOT) -> dict:
    """rows: (開催日, 実際, 見込み)。比 Σ実際 ÷ Σ見込み と開催日ブロックのブートストラップ 95%。"""
    if not rows:
        return {"n": 0}
    days = sorted({b for b, _a, _e in rows})
    ix = {d: i for i, d in enumerate(days)}
    A = np.zeros(len(days)); E = np.zeros(len(days))
    for b, a, e in rows:
        A[ix[b]] += a; E[ix[b]] += e
    cnt = rng.multinomial(len(days), np.full(len(days), 1.0 / len(days)), size=n_boot).astype(float)
    with np.errstate(divide="ignore", invalid="ignore"):
        rb = (cnt @ A) / (cnt @ E)
    rb = rb[np.isfinite(rb)]
    lo, hi = (np.quantile(rb, [0.025, 0.975]) if len(rb) else (float("nan"), float("nan")))
    return {"n": len(rows), "days": len(days), "actual": float(A.sum()), "expected": round(float(E.sum()), 3),
            "R": round(float(A.sum() / E.sum()), 4) if E.sum() > 0 else None, "ci95": [round(float(lo), 4), round(float(hi), 4)]}


def power_gate(es: list[float], r1: float = 1.10) -> dict:
    s = sum(es); v = sum(e * (1 - e) for e in es)
    if s <= 0 or v <= 0:
        return {"n": len(es), "sum_e": 0.0, "power": 0.0, "pass": False}
    z = (r1 - 1.0) * s / math.sqrt(v) - 1.6448536
    pw = 0.5 * (1 + math.erf(z / math.sqrt(2)))
    return {"n": len(es), "sum_e": round(s, 2), "power": round(pw, 4), "pass": pw >= 0.5}


K2 = lambda a, b: "-".join(str(x) for x in sorted((a, b)))  # noqa: E731
K3 = lambda a, b, c: "-".join(str(x) for x in sorted((a, b, c)))  # noqa: E731


def roi2_bets(m: list[int], pay: dict[str, dict[str, int]], refunded: frozenset[int] = frozenset()) -> dict[str, tuple[float, float]]:
    """roi_issues_2026-10-28_logs/roi2.py の型(m = 1〜5 番人気の馬番)。refunded を含む組は返還(買わなかった扱い)。"""
    W, F, Q, WD, T, TT = (pay.get(k, {}) for k in ("単勝", "複勝", "馬連", "ワイド", "3連複", "3連単"))
    out: dict[str, tuple[float, float]] = {}

    def add(name: str, combos: list[tuple[tuple[int, ...], str]], table: dict[str, int]) -> None:
        st = pa = 0.0
        for horses, key in combos:
            if refunded & set(horses):
                continue
            st += 100.0
            pa += table.get(key, 0)
        out[name] = (st, pa)

    add("単勝 1・2番人気 2点", [((h,), str(h)) for h in m[:2]], W)
    add("単勝 1番人気", [((m[0],), str(m[0]))], W)
    add("複勝 1番人気", [((m[0],), str(m[0]))], F)
    qs = sorted({(tuple(sorted((a, b))), K2(a, b)) for a in m[:2] for b in m[:5] if a != b})
    add("馬連 1・2番人気→1〜5番人気 7点", qs, Q)
    add("馬連 1番人気→2〜4番人気 3点", [((m[0], b), K2(m[0], b)) for b in m[1:4]], Q)
    add("馬連 1-2番人気 1点", [((m[0], m[1]), K2(m[0], m[1]))], Q)
    add("ワイド 1-2番人気 1点", [((m[0], m[1]), K2(m[0], m[1]))], WD)
    add("3連複 1番人気軸 2〜5番人気 6点", [((m[0], a, b), K3(m[0], a, b)) for a, b in combinations(m[1:5], 2)], T)
    t12 = sorted({(perm, "-".join(str(x) for x in perm)) for third in (m[2], m[3]) for perm in permutations((m[0], m[1], third))})
    add("3連単 1・2番人気2頭軸マルチ 12点", t12, TT)
    a, b, c = out["単勝 1・2番人気 2点"], out["複勝 1番人気"], out["馬連 1・2番人気→1〜5番人気 7点"]
    out["総合 中央の形(単2+複1+馬連7)"] = (a[0] + b[0] + c[0], a[1] + b[1] + c[1])
    d = out["馬連 1番人気→2〜4番人気 3点"]
    out["総合 地方の形(単2+複1+馬連3)"] = (a[0] + b[0] + d[0], a[1] + b[1] + d[1])
    return out


def roi_table(per_day: dict[str, dict[str, list[float]]], rng: np.random.Generator) -> dict:
    """per_day[name][day] = [stake, pay]。回収率と開催日ブロックのブートストラップ 95%。"""
    out = {}
    for name, days in per_day.items():
        rows = [(d, v[1], v[0]) for d, v in days.items() if v[0] > 0]
        r = ratio_ci(rows, rng)
        out[name] = {"roi": r.get("R"), "ci95": r.get("ci95"), "days": r.get("days"), "stake": r.get("expected")}
    return out


# ---- 守り・記録 -------------------------------------------------------------------
def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def meta(extra: dict | None = None) -> dict:
    m = {"made_at": datetime.now(JST).isoformat(timespec="seconds"), "head": git("rev-parse", "HEAD"),
         "script_sha256": sha256_file(THIS), "date_cap": DATE_CAP}
    if CANDS_PATH.exists():
        m["candidates_sha256"] = sha256_file(CANDS_PATH)
    m.update(extra or {})
    return m


def fingerprints(jv: sqlite3.Connection, hist: sqlite3.Connection, races: dict[str, Race]) -> dict:
    ids = sorted(races)
    return {"jv_fetch_log_ok": jv.execute("SELECT count(*) FROM fetch_log WHERE ok=1").fetchone()[0],
            "jv_fetch_log_max_seq": jv.execute("SELECT max(seq) FROM fetch_log").fetchone()[0],
            "hist_races": len(ids), "hist_race_ids_sha256": hashlib.sha256("\n".join(ids).encode()).hexdigest(),
            "max_date_read": max((r.date for r in races.values()), default=None)}


def guard_one_shot(out: Path) -> None:
    if out.exists():
        raise SystemExit(f"{out.name} が既にある(1 回だけ)。やり直すなら台帳に行を足して別の版で")
    for p in (THIS, CANDS_PATH):
        rel = p.relative_to(ROOT).as_posix()
        if not p.exists() or git("ls-files", rel) == "" or git("status", "--porcelain", "--", rel):
            raise SystemExit(f"{rel} がコミットされていないか変更がある")
    prefix = sha256_file(CANDS_PATH)[:16]
    if prefix not in LEDGER.read_text(encoding="utf-8"):
        raise SystemExit(f"oos_ledger に candidates の sha256 の先頭 {prefix} を書いた開始の行が無い")


def check_jv_free() -> None:
    if (ROOT / "data" / "raw" / "jravan" / "jvlink.lock").exists():
        raise SystemExit("JV-Link の lock がある(取得中)。keiba_jv_odds.db は開かない")


def write(out: Path, obj: dict) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    print(json.dumps({k: v for k, v in obj.items() if k not in ("detail", "races")}, ensure_ascii=False, indent=1, default=float)[:6000])


# ---- 印 -------------------------------------------------------------------
def c2_marks(r: Race, r_min: float, w: int) -> tuple[list[int], list[int]]:
    """(印, 対照)。帯は T−10 の 10.0〜50.0 倍。"""
    t30 = r.t30.get(w)
    if not t30 or not r.t10:
        return [], []
    both = [n for n in r.t10 if n in t30]
    if len(both) < 2:
        return [], []
    p10 = normalize({n: r.t10[n] for n in r.t10})
    p30 = normalize({n: t30[n] for n in t30})
    mk, ct = [], []
    for n in both:
        if not (10.0 <= r.t10[n] <= 50.0):
            continue
        ratio = p10[n] / p30[n]
        if ratio >= r_min:
            mk.append(n)
        elif ratio < 1.3:
            ct.append(n)
    return mk, ct


def is_maiden(r: Race) -> bool:
    return "未勝利" in r.conditions and "新馬" not in r.conditions and "新馬" not in r.race_name


def c3_marks(r: Race, by_horse) -> tuple[list[int], list[int]]:
    """(初出走, 同じレース・同じ帯の既走)。出走の有無は過去走だけで決める。"""
    if not is_maiden(r) or not r.t10:
        return [], []
    first, seen = [], []
    for n in r.t10:
        hid = r.runners[n].horse_id if n in r.runners else None
        if not hid:
            continue
        (seen if prior_starts(by_horse.get(hid, []), r.date) else first).append(n)
    bands = {band_of(r.t10[n]) for n in first}
    return first, [n for n in seen if band_of(r.t10[n]) in bands]


def horse_id_of(r: Race, n: int) -> str | None:
    return r.runners[n].horse_id if n in r.runners else None


def c4_rows(r: Race, by_horse, by_race) -> list[tuple[int, float, int | None]]:
    """(馬番, s, 勝ち馬だけの版)。前走 4〜9 着・T−10 の 10.0〜30.0 倍。"""
    out = []
    if not r.t10:
        return out
    for n, o in r.t10.items():
        if not (10.0 <= o <= 30.0):
            continue
        hid = horse_id_of(r, n)
        if not hid:
            continue
        prior = prior_starts(by_horse.get(hid, []), r.date)
        if not prior or prior[-1].finish is None or not (4 <= prior[-1].finish <= 9):
            continue
        s, _w, _n = opponent_score(prior[-1], hid, by_race, by_horse, r.date)
        out.append((n, s, winner_again(prior[-1], by_race, by_horse, r.date)))
    return out


def s4_marks(r: Race, by_horse) -> list[int]:
    out = []
    for n in (r.t10 or {}):
        hid = horse_id_of(r, n)
        if not hid:
            continue
        prior = prior_starts(by_horse.get(hid, []), r.date)
        if front_win(prior[-1] if prior else None, r.date):
            out.append(n)
    return out


# ---- S0 counts -------------------------------------------------------------------
def load_place_invert():
    spec = importlib.util.spec_from_file_location("place_invert", PLACE_INVERT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class OV:
    def __init__(self, value, flag):
        self.value, self.flag = value, flag


def fav_share(r: Race, pi) -> float | None:
    """T−10 の人気馬の複勝の票の割合 f(place_invert、式 T)。"""
    if not r.t10_raw or not r.t10:
        return None
    fav = min(r.t10, key=lambda n: (r.t10[n], n))
    h = r.t10_raw.get(fav) or {}
    if h.get("place_low") is None or h["place_low"] > 1.3:
        return None  # 人気馬の複勝が床の近くに無ければ f は 0.85 に届かない(下調べの境界表)
    items, sold, runners = [], None, None
    for n, x in r.t10_raw.items():
        fl = x.get("place_flag") or ("ok" if x.get("place_low") is not None else "blank")
        items.append((int(n), OV(x.get("place_low"), fl), OV(x.get("place_high"), fl), x.get("place_pop")))
        sold = x.get("place_sold") or sold
        runners = x.get("n_runners") or runners
    _v, f = pi.estimate_place_votes(items, sold, runners)
    return f


def cmd_counts(a) -> int:
    out = LOGS / "counts.json"
    if out.exists():
        raise SystemExit("counts.json が既にある")
    check_jv_free()
    hist, jv = ro(HIST_DB), jdb.connect_ro()
    races = load_races(hist, "2020-01-01", WINDOW[1])
    attach_post(hist, races)
    attach_odds(jv, races)
    # 馬の horse_id だけ(着順は読まない)。過去走は特徴として読む
    for rid, hid, num in hist.execute("SELECT race_id, horse_id, horse_number FROM entries"):
        r = races.get(rid)
        if r is not None and num:
            r.runners[int(num)] = Runner(int(num), hid, None, None, None, None)
    by_horse, by_race = load_history(hist, WINDOW[1])
    pi = load_place_invert()
    yc: dict[str, Counter] = defaultdict(Counter)
    flags: dict[str, Counter] = defaultdict(Counter)
    marks: dict[str, Counter] = defaultdict(Counter)
    es: dict[str, list[float]] = defaultdict(list)
    f_counts: dict[str, Counter] = defaultdict(Counter)
    c4_s: list[float] = []
    c4_items = []
    for r in races.values():
        y = r.year
        yc[y]["races"] += 1
        yc[y]["flat"] += r.surface in ("芝", "ダート")
        yc[y]["post_found"] += r.post is not None
        yc[y]["post_ambiguous"] += r.post_n > 1
        yc[y]["t10_ok"] += r.t10 is not None
        yc[y]["t30_w5_ok"] += r.t30.get(5) is not None
        yc[y]["t30_w10_ok"] += r.t30.get(10) is not None
        yc[y]["tstar10_ok"] += r.ts10 is not None
        yc[y]["late_start"] += r.late_start
        yc[y]["alive_lt8"] += (r.t10 is not None and len(r.t10) < MIN_ALIVE)
        yc[y]["main_pop"] += r.main_pop()
        yc[y]["sub_pop"] += r.main_pop(allow_late=True)
        if r.t10_raw:
            for x in r.t10_raw.values():
                flags[y][x.get("win_flag") or "none"] += 1
        if not r.main_pop() or y < WINDOW[0][:4]:
            continue
        q = normalize(r.t10)
        e1 = harville_top3(q)
        for (thr, w) in ((1.5, 5), (1.3, 5), (1.5, 10), (1.3, 10)):
            mk, ct = c2_marks(r, thr, w)
            marks[y][f"C2 r>={thr} w{w}"] += len(mk)
            marks[y][f"C2 control w{w}"] += len(ct) if thr == 1.5 else 0
            if (thr, w) == (1.5, 5):
                es["C2"] += [e1[n] for n in mk]
        f3, c3c = c3_marks(r, by_horse)
        marks[y]["C3 first"] += len(f3)
        marks[y]["C3 control"] += len(c3c)
        es["C3"] += [e1[n] for n in f3]
        for n, s, wa in c4_rows(r, by_horse, by_race):
            c4_s.append(s)
            c4_items.append((y, e1[n], s))
            marks[y]["C4 eligible"] += 1
            marks[y]["C4 winner_again_known"] += wa is not None
        s4 = s4_marks(r, by_horse)
        marks[y]["S4 front_win"] += len(s4)
        f = fav_share(r, pi)
        if f is not None:
            for thr in (0.70, 0.80, 0.85):
                f_counts[y][f"f>={thr}"] += f >= thr
    q1, q2 = (np.quantile(c4_s, [1 / 3, 2 / 3]) if c4_s else (0.0, 0.0))
    es["C4"] = [e for _y, e, s in c4_items if s > q2]
    for y, _e, s in c4_items:
        marks[y]["C4 top"] += s > q2
        marks[y]["C4 bottom"] += s <= q1
    gates = {k: power_gate(v) for k, v in es.items()}
    if not CANDS_PATH.exists():
        cand = dict(CANDIDATES)
        cand["c4_tertiles"] = [round(float(q1), 6), round(float(q2), 6)]
        LOGS.mkdir(parents=True, exist_ok=True)
        CANDS_PATH.write_text(json.dumps(cand, ensure_ascii=False, indent=1), encoding="utf-8")
    write(out, {"meta": meta({"place_invert_sha256": sha256_file(PLACE_INVERT), "fingerprints": fingerprints(jv, hist, races)}),
                "by_year": {y: dict(c) for y, c in sorted(yc.items())}, "t10_win_flags": {y: dict(c) for y, c in sorted(flags.items())},
                "marks": {y: dict(c) for y, c in sorted(marks.items())}, "power_gate": gates,
                "c4_tertiles": [float(q1), float(q2)], "c1_fav_place_share": {y: dict(c) for y, c in sorted(f_counts.items())}})
    return 0


# ---- S1 repro -------------------------------------------------------------------
def repro_rows(races: dict[str, Race], include_dnf: bool) -> tuple[dict, int]:
    acc: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))
    nr = 0
    for r in races.values():
        st = []
        for x in r.runners.values():
            started_fin = x.finish is not None and x.finish > 0
            dnf = include_dnf and x.finish is None and x.final_odds is not None
            if (started_fin or dnf) and x.final_odds and x.pop is not None and 0 < x.pop < 99:
                st.append(x)
        if len(st) < 5 or sum(1 / x.final_odds for x in st) < 1.05 or not r.pay:
            continue
        nr += 1
        st.sort(key=lambda x: (x.pop, x.num))
        for name, (s, p) in roi2_bets([x.num for x in st[:5]], r.pay).items():
            acc[name][r.date][0] += s
            acc[name][r.date][1] += p
    return acc, nr


def roi2_se(days: dict[str, list[float]]) -> tuple[float, float]:
    S = sum(v[0] for v in days.values()); P = sum(v[1] for v in days.values()); r = P / S; n = len(days)
    se = math.sqrt(sum((v[1] - r * v[0]) ** 2 for v in days.values()) * n / (n - 1)) / S
    return r, se


def cmd_repro(a) -> int:
    out = LOGS / "s1.json"
    guard_one_shot(out)
    hist = ro(HIST_DB)
    races = load_races(hist, *REPRO)
    attach_results(hist, races)
    res = {}
    for label, dnf in (("a_roi2", False), ("b_dnf_as_loss", True)):
        acc, nr = repro_rows(races, dnf)
        res[label] = {"races": nr, **{k: {"roi": round(roi2_se(v)[0] * 100, 2), "se": round(roi2_se(v)[1] * 100, 2)} for k, v in acc.items()}}
    checks = {"a 総合 中央の形 78.9": abs(res["a_roi2"]["総合 中央の形(単2+複1+馬連7)"]["roi"] - 78.9) <= 0.1,
              "a 複勝 1番人気 84.2": abs(res["a_roi2"]["複勝 1番人気"]["roi"] - 84.2) <= 0.1,
              "a races 12866": res["a_roi2"]["races"] == 12866,
              "b 複勝 1番人気 83.94": abs(res["b_dnf_as_loss"]["複勝 1番人気"]["roi"] - 83.94) <= 0.1}
    write(out, {"meta": meta({"period": list(REPRO)}), "checks": checks, "all_pass": all(checks.values()), "results": res})
    return 0 if all(checks.values()) else 2


# ---- S2 base -------------------------------------------------------------------
def load_window(with_tstar: bool = True) -> tuple[dict[str, Race], sqlite3.Connection, sqlite3.Connection]:
    check_jv_free()
    hist, jv = ro(HIST_DB), jdb.connect_ro()
    races = load_races(hist, *WINDOW)
    attach_post(hist, races)
    attach_odds(jv, races, with_tstar)
    return races, hist, jv


def base_versions(r: Race) -> dict[str, tuple[list[int], frozenset[int]]]:
    """版 → (1〜5 番人気の馬番, 返還の馬番)。確定は中止を入れた定義、T−10・T*−10 は後の取消を返還。"""
    out = {}
    st = [x for x in r.runners.values() if not x.scratched and x.final_odds and x.pop is not None and 0 < x.pop < 99]
    if len(st) >= 5:
        st.sort(key=lambda x: (x.pop, x.num))
        out["final"] = ([x.num for x in st[:5]], frozenset())
    scr = frozenset(n for n, x in r.runners.items() if x.scratched)
    for name, odds in (("t10", r.t10), ("tstar10", r.ts10)):
        if odds and len(odds) >= 5:
            m = sorted(odds, key=lambda n: (odds[n], n))[:5]
            out[name] = (m, scr & set(odds))
    return out


def cmd_base(a) -> int:
    out = LOGS / "s2.json"
    guard_one_shot(out)
    races, hist, jv = load_window()
    attach_results(hist, races)
    rng = np.random.default_rng(SEED)
    per: dict[str, dict[str, dict[str, list[float]]]] = {v: defaultdict(lambda: defaultdict(lambda: [0.0, 0.0])) for v in ("final", "t10", "tstar10")}
    paired: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0, 0.0, 0.0]))
    n_used = Counter()
    for r in races.values():
        if not r.main_pop() or not r.pay:
            continue
        vers = base_versions(r)
        if "final" not in vers or "t10" not in vers:
            continue
        n_used["races"] += 1
        bets = {v: roi2_bets(m, r.pay, ref) for v, (m, ref) in vers.items()}
        for v, b in bets.items():
            for name, (s, p) in b.items():
                per[v][name][r.date][0] += s
                per[v][name][r.date][1] += p
        for name in bets["final"]:
            pv = paired[name][r.date]
            pv[0] += bets["final"][name][0]; pv[1] += bets["final"][name][1]
            pv[2] += bets["t10"][name][0]; pv[3] += bets["t10"][name][1]
    tables = {v: roi_table(per[v], rng) for v in per}
    diffs = {}
    for name, days in paired.items():
        ds = sorted(days)
        M = np.array([days[d] for d in ds])
        cnt = rng.multinomial(len(ds), np.full(len(ds), 1 / len(ds)), size=N_BOOT).astype(float)
        S = cnt @ M
        with np.errstate(divide="ignore", invalid="ignore"):
            dd = S[:, 3] / S[:, 2] - S[:, 1] / S[:, 0]
        dd = dd[np.isfinite(dd)]
        tot = M.sum(axis=0)
        diffs[name] = {"t10_minus_final_pt": round(float((tot[3] / tot[2] - tot[1] / tot[0]) * 100), 2),
                       "ci95_pt": [round(float(np.quantile(dd, 0.025) * 100), 2), round(float(np.quantile(dd, 0.975) * 100), 2)]}
    write(out, {"meta": meta({"fingerprints": fingerprints(jv, hist, races)}), "races_used": dict(n_used),
                "roi": tables, "paired_t10_minus_final": diffs})
    return 0


# ---- S3 candidates / S4 -------------------------------------------------------------------
def outcome(r: Race, n: int) -> tuple[int, int] | None:
    x = r.runners.get(n)
    if x is None or x.scratched:
        return None
    return int(x.finish is not None and x.finish <= 3), int(x.finish == 1)


def real_outcome(r: Race) -> dict:
    """本物の着順から {flags: {馬番: (3着内, 勝ち)}(出走した T−10 の生きている馬), order: 上位 3 頭の馬番}。"""
    flags = {n: o for n in r.t10 if (o := outcome(r, n)) is not None}
    fin = sorted(((r.runners[n].finish, n) for n in flags if r.runners[n].finish is not None))
    return {"flags": flags, "order": [n for _f, n in fin[:3]]}


def simulate(r: Race, rng: np.random.Generator) -> dict:
    """dry-run: T−10 の市場(λ=1 の Harville)から上位 3 頭を引く。本物の着順・取消は読まない。"""
    q = normalize(r.t10)
    nums = list(q)
    p = np.array([q[n] for n in nums])
    order = []
    for _ in range(min(3, len(nums))):
        k = int(rng.choice(len(nums), p=p / p.sum()))
        order.append(nums[k])
        p[k] = 0.0
    return {"flags": {n: (int(n in order), int(n == order[0])) for n in nums}, "order": order}


def market_items(races: list[Race], odds_attr: str, outcomes: dict[str, dict]):
    items, keep = [], []
    for r in races:
        if odds_attr == "final":
            odds = {n: x.final_odds for n, x in r.runners.items() if not x.scratched and x.final_odds}
        else:
            odds = getattr(r, odds_attr)
        if not odds or len(odds) < 3 or r.rid not in outcomes:
            continue
        q = normalize(odds)
        flags = {n: o for n, o in outcomes[r.rid]["flags"].items() if n in q}
        order = [n for n in outcomes[r.rid]["order"] if n in q]
        items.append((q, flags, order))
        keep.append(r)
    return items, keep


def expectations(races: list[Race], odds_attr: str, outcomes) -> tuple[dict, dict[str, tuple[dict, dict]]]:
    items, keep = market_items(races, odds_attr, outcomes)
    par = fit_ma(items)
    exp = {}
    for (q, _o, _ord), r, raw in zip(items, keep, par.pop("_raws")):
        exp[r.rid] = apply_ma(q, raw, par)
    return par, exp


def set_stats(rows_mark, rows_ctrl, rng) -> dict:
    a = ratio_ci(rows_mark, rng)
    c = ratio_ci(rows_ctrl, rng)
    keep = bool(a.get("R") is not None and c.get("R") is not None and a["ci95"][0] > 1.0 and a["R"] > c["R"])
    return {"mark": a, "control": c, "keep": keep}


def roi_rows(r: Race, nums: list[int], kind: str) -> list[tuple[str, float, float]]:
    table = r.pay.get(kind, {})
    return [(r.date, float(table.get(str(n), 0)), 100.0) for n in nums if outcome(r, n) is not None]


def roi_summary(rows, rng) -> dict:
    if not rows:
        return {"n": 0}
    rr = ratio_ci(rows, rng)
    mx = max(p for _d, p, _s in rows)
    S = sum(s for _d, _p, s in rows); P = sum(p for _d, p, _s in rows)
    return {"n": len(rows), "roi": rr.get("R"), "ci95": rr.get("ci95"), "roi_without_max": round((P - mx) / S, 4)}


def run_candidates(races_all: dict[str, Race], hist: sqlite3.Connection, dry: bool) -> dict:
    rng = np.random.default_rng(SEED)
    pop = [r for r in races_all.values() if r.main_pop()]
    by_horse, by_race = load_history(hist, WINDOW[1])
    gates = json.loads((LOGS / "counts.json").read_text(encoding="utf-8"))["power_gate"] if (LOGS / "counts.json").exists() else {}
    cand = json.loads(CANDS_PATH.read_text(encoding="utf-8")) if CANDS_PATH.exists() else {}
    q1, q2 = cand.get("c4_tertiles", [None, None])
    sim_rng = np.random.default_rng(SEED + 1)
    outcomes = {r.rid: (simulate(r, sim_rng) if dry else real_outcome(r)) for r in pop}
    par10, exp10 = expectations(pop, "t10", outcomes)
    res: dict = {"market_t10": par10, "gates": gates}

    def rows(rset: list[tuple[Race, int]], which: str = "e3", exp=exp10) -> list[tuple[str, float, float]]:
        out = []
        for r, n in rset:
            fl = outcomes[r.rid]["flags"]
            if r.rid not in exp or n not in fl or n not in exp[r.rid][0]:
                continue
            e3, ew = exp[r.rid]
            t3, w = fl[n]
            out.append((r.date, float(t3 if which == "e3" else w), e3[n] if which == "e3" else ew[n]))
        return out

    # C2
    c2 = {}
    for thr, w in ((1.5, 5), (1.3, 5), (1.5, 10), (1.3, 10)):
        mk, ct = [], []
        for r in pop:
            m_, c_ = c2_marks(r, thr, w)
            mk += [(r, n) for n in m_]
            ct += [(r, n) for n in c_]
        key = f"r>={thr} w{w}"
        st = set_stats(rows(mk), rows(ct), rng)
        st["win"] = set_stats(rows(mk, "ew"), rows(ct, "ew"), rng)
        by_year = {y: ratio_ci([x for x in rows(mk) if x[0][:4] == y], rng) for y in ("2021", "2022", "2023")}
        st["by_year"] = by_year
        if not dry:
            st["roi_win"] = roi_summary([x for r, n in mk for x in roi_rows(r, [n], "単勝")], rng)
            st["roi_place"] = roi_summary([x for r, n in mk for x in roi_rows(r, [n], "複勝")], rng)
            fin_rows = []
            for r, n in mk:
                o = outcome(r, n)
                fo = {k: x.final_odds for k, x in r.runners.items() if not x.scratched and x.final_odds}
                if o is not None and n in fo:
                    fin_rows.append((r.date, float(o[1]), normalize(fo)[n]))
            st["win_vs_final_price"] = ratio_ci(fin_rows, rng)
        c2[key] = st
    res["C2"] = {"gate": gates.get("C2"), "variants": c2, "main": "r>=1.5 w5"}
    # C3
    f3, c3 = [], []
    for r in pop:
        a_, b_ = c3_marks(r, by_horse)
        f3 += [(r, n) for n in a_]
        c3 += [(r, n) for n in b_]
    st = set_stats(rows(f3), rows(c3), rng)
    st["win"] = set_stats(rows(f3, "ew"), rows(c3, "ew"), rng)
    st["by_year"] = {y: ratio_ci([x for x in rows(f3) if x[0][:4] == y], rng) for y in ("2021", "2022", "2023")}
    if not dry:
        st["roi_win"] = roi_summary([x for r, n in f3 for x in roi_rows(r, [n], "単勝")], rng)
        st["roi_place"] = roi_summary([x for r, n in f3 for x in roi_rows(r, [n], "複勝")], rng)
    res["C3"] = {"gate": gates.get("C3"), **st}
    # C4
    top, bot, wa1, wa0 = [], [], [], []
    for r in pop:
        for n, s, wa in c4_rows(r, by_horse, by_race):
            if q2 is not None and s > q2:
                top.append((r, n))
            elif q1 is not None and s <= q1:
                bot.append((r, n))
            if wa == 1:
                wa1.append((r, n))
            elif wa == 0:
                wa0.append((r, n))
    st = set_stats(rows(top), rows(bot), rng)
    st["win"] = set_stats(rows(top, "ew"), rows(bot, "ew"), rng)
    st["winner_only"] = set_stats(rows(wa1), rows(wa0), rng)
    st["by_year"] = {y: ratio_ci([x for x in rows(top) if x[0][:4] == y], rng) for y in ("2021", "2022", "2023")}
    if not dry:
        st["roi_win"] = roi_summary([x for r, n in top for x in roi_rows(r, [n], "単勝")], rng)
        st["roi_place"] = roi_summary([x for r, n in top for x in roi_rows(r, [n], "複勝")], rng)
    res["C4"] = {"gate": gates.get("C4"), "tertiles": [q1, q2], **st}
    # S4(14.6 の記述): T−10 の M-a と確定の M-a
    s4 = [(r, n) for r in pop for n in s4_marks(r, by_horse)]
    s4_out = {"t10": ratio_ci(rows(s4), rng)}
    if not dry:
        parf, expf = expectations(pop, "final", outcomes)
        s4_out["final"] = ratio_ci(rows(s4, exp=expf), rng)
        s4_out["market_final"] = parf
    res["S4"] = s4_out
    for k in ("C2", "C3", "C4"):
        g = res[k].get("gate") or {}
        res[k]["gate_pass"] = bool(g.get("pass"))
    return res


def cmd_cands(a, dry: bool = False) -> int:
    out = LOGS / ("dry_run.json" if dry else "s3.json")
    if not dry:
        guard_one_shot(out)
    races, hist, jv = load_window(with_tstar=False)
    if dry:
        # 着順は読まない。出走馬の horse_id だけ(過去走は特徴として読む)
        for rid, hid, num in hist.execute("SELECT race_id, horse_id, horse_number FROM entries"):
            r = races.get(rid)
            if r is not None and num:
                r.runners[int(num)] = Runner(int(num), hid, None, 1.0, None, None)
    else:
        attach_results(hist, races)
    res = run_candidates(races, hist, dry)
    if dry:
        # 帰無の点検: 候補の主の R の区間が 1 を含むか
        cover = {}
        for k in ("C2", "C3", "C4"):
            m = (res[k]["variants"]["r>=1.5 w5"]["mark"] if k == "C2" else res[k]["mark"])
            cover[k] = {"R": m.get("R"), "ci95": m.get("ci95"), "covers_1": bool(m.get("ci95") and m["ci95"][0] <= 1.0 <= m["ci95"][1])}
        res["null_check"] = cover
    write(out, {"meta": meta({"fingerprints": fingerprints(jv, hist, races), "dry_run": dry}), "detail": res,
                "summary": {k: {"gate_pass": res[k]["gate_pass"],
                                "mark": (res[k]["variants"]["r>=1.5 w5"]["mark"] if k == "C2" else res[k]["mark"]),
                                "keep": (res[k]["variants"]["r>=1.5 w5"]["keep"] if k == "C2" else res[k]["keep"])}
                            for k in ("C2", "C3", "C4")} | {"S4": res["S4"]}})
    return 0


def cmd_post_times(a) -> int:
    if POST_TABLE.exists():
        raise SystemExit("post_times.json が既にある(1 回だけ。作り直すなら台帳に行を足して別の名前で)")
    table = build_post_table()
    body = json.dumps(table, ensure_ascii=False, sort_keys=True)
    by_year: dict[str, Counter] = defaultdict(Counter)
    for e in table.values():
        c = by_year[e["date"][:4]]
        c["pages"] += 1; c["post"] += e["post"] is not None; c["multi"] += e["n"] > 1; c["changed"] += e["changed"]
    write(POST_TABLE, {"meta": meta({"races_sha256": hashlib.sha256(body.encode()).hexdigest()}),
                       "by_year": {y: dict(c) for y, c in sorted(by_year.items())}, "races": table})
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["post-times", "counts", "dry-run", "repro", "base", "cands"])
    a = ap.parse_args(argv)
    if a.cmd == "post-times":
        return cmd_post_times(a)
    if a.cmd == "counts":
        return cmd_counts(a)
    if a.cmd == "dry-run":
        return cmd_cands(a, dry=True)
    if a.cmd == "repro":
        return cmd_repro(a)
    if a.cmd == "base":
        return cmd_base(a)
    return cmd_cands(a)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
