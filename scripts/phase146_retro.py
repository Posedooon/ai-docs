"""phase146 0B41 のさかのぼり(中央 2021-01〜2023-09、Stage 1 の探索)。設計 reports/phase146_retro_design.md v1.1。

使い方(各段 1 回。出力が既にあれば止まる):
    uv run python scripts/phase146_retro.py post-times  # 予定の発走時刻の表(書き手の無い時間に 1 回。phase131 と共用)
    uv run python scripts/phase146_retro.py counts      # S0: 結果を読まない。下調べ 2020 の件数の一致・R1・段 1 を確かめ、candidates.json を作る
    uv run python scripts/phase146_retro.py dry-run     # 着順を T−10 の市場から引いた乱数に置き換えて S3 の通しを点検(帰無 10 種 + 陽性の対照)
    uv run python scripts/phase146_retro.py repro       # S1: 既知の値の再現(結果を読む)
    uv run python scripts/phase146_retro.py base        # S2: 確定の人気と T−10 の人気の土台
    uv run python scripts/phase146_retro.py cands       # S3・S4: 候補と 14.6 の記述
repro・base・cands は、このファイル・candidates.json・post_times.json がコミット済み・未変更で、oos_ledger に candidates の
sha256 の先頭 16 桁を書いた開始の行があるときだけ動く。cands は dry_run.json の合否が通ったときだけ動く。
読む物は keiba_jv_odds.db の odds_ts(区分 1)・keiba_hist.db・post_times.json だけ。日付の上限は 2023-09-30。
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
from statistics import median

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
POST_TABLE = LOGS / "post_times.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
R1_JSON = ROOT / "reports" / "phase130_logs" / "r1.json"
PREP_COUNTS = ROOT / "reports" / "phase146_prep_logs" / "count_2020.json"
PLACE_INVERT = ROOT / "reports" / "phase146_prep_logs" / "place_invert.py"
THIS = Path(__file__).resolve()

WINDOW = ("2021-01-01", "2023-09-30")
REPRO = ("2020-01-01", "2023-09-30")
DATE_CAP = "2023-09-30"
JST = timezone(timedelta(hours=9))
JRA_TRACKS = {f"{i:02d}" for i in range(1, 11)}
POST_RE = re.compile(r"(\d{1,2}):(\d{2})発走")
CHANGE_WORDS = ("発走時刻変更", "時刻変更")
ALIVE_FLAGS = ("ok", "cap")
SEED = 146
N_BOOT = 2000
MIN_ALIVE = 8
Z975 = 1.959964
LATE_MARGIN_MIN = 3.0
BANDS3 = ((0.0, 5.0), (5.0, 10.0), (10.0, 20.0), (20.0, 50.0), (50.0, math.inf))
C2_VARIANTS = ((1.5, 5), (1.3, 5), (1.5, 10), (1.3, 10))
# 回収率 100% に要る比の元: 確定の人気帯の複勝の回収率(roi_issues_2026-10-28_logs/roi_out2.txt、中央 2020-01〜2023-09)
ROI_PLACE_BAND = {"lt20": 0.811, "ge20": 0.674}
C4_K0 = 10  # 相手の走 10 回分を基準の率へ縮める
C4_GAP_STRATA = (35, 85)  # 前走からの日数の層: <35・35〜84・≥85
DRY_SEEDS = tuple(range(1, 11))
POSITIVE_BOOST = 1.5  # 陽性の対照: #2 の主の印の馬の勝率を 1.5 倍にして着順を引く
DRY_CRITERIA = {"null_seeds_with_any_keep_max": 1, "null_cover_min": 25, "positive_keep": True}
SELECT_ORDER = ["C2", "C4", "C3"]  # 2 本以上残ったときに Stage 3 の 1 枠へ上げる順(catalog 6 章)。主の版だけ

CANDIDATES = {
    "version": "phase146 v1.1",
    "window": list(WINDOW), "date_cap": DATE_CAP,
    "time": {"post": "post_times.json(page_cache の結果ページの「HH:MM発走」。無ければ欠け、T* で埋めない)",
             "t10": "as_of(発走予定 − 10 分)、片側の窓 5 分", "t30_main": "as_of(発走予定 − 30 分)、窓 5 分", "t30_sub": "窓 10 分",
             "late": f"(最後の中間の発表 − 予定)がその月の中央値より {LATE_MARGIN_MIN} 分を超えて大きい → 主は含め、感度で除く",
             "sensitivity": "T* − 10(最後の中間 + 1 分 − 10 分)は S2 の人気だけ"},
    "population": "中央・平地(芝・ダート)・予定の時刻が 1 つに読める・T−10 で生きている馬 ≥ 8",
    "market": "M-a(1÷オッズの正規化 → Harville の λ2・λ3 → 3着内と勝ちのロジスティックの校正 → 合計 3)を窓の T−10 で当てはめ",
    "metric": f"R = Σ3着内 ÷ Σ見込み。主の比べ = 印の R ÷ 同じ帯の対照の R(開催日で組にしたブートストラップ 95%、{N_BOOT} 回、seed {SEED})",
    "keep_rule": "残す = 「印の R ÷ 対照の R」の 95% 区間の下限 > 1 かつ 印の R の 95% 区間の下限 > 1。他は切る",
    "list_rule": "残った物でも、印の R の 95% 区間の上限 < 要る R(回収率 100% に要る比)なら「回収率の筋なし」で名簿に載せない。"
                 "#2 は「勝ちの実際 ÷ 確定の値段の見込み」≤ 1 でも筋なし(catalog 3-2)",
    "needed_R": "印の馬ごとの 1 ÷ 複勝の回収率の帯(T−10 で 20 倍未満 0.811・以上 0.674)を見込み e で重み付けた値",
    "power_gate": "λ=1 の Harville の見込み e で、要る R を片側 2.5% で見る検出力 Φ((要る R−1)·Σe/√Σe(1−e) − 1.96) < 0.5 なら S3 を回さずに切る",
    "select_order": SELECT_ORDER,
    "dry_run": {"null_seeds": list(DRY_SEEDS), "positive": f"C2 の主の印の勝率 ×{POSITIVE_BOOST}", "criteria": DRY_CRITERIA},
    "candidates": {
        "C2": {"ledger": "H015 の改訂", "band": [10.0, 50.0], "r": "p(T−10) ÷ p(T−30)、各時点で生きている馬で正規化、両時点で生きている馬だけ",
               "main": {"r_min": 1.5, "t30_window": 5}, "subs": [{"r_min": t, "t30_window": w} for t, w in C2_VARIANTS[1:]],
               "control": "同じ帯で r < 1.3", "extra": "勝ちの実際 ÷ 確定の値段の見込み", "sensitivity": "遅れの印のレースを除いた主"},
        "C3": {"ledger": "H107(今夜の指示で足した)", "race": "未勝利戦(新馬戦を除く)",
               "mark": "keiba_hist の entries に、レースの前日までの出走(取消・除外を除く)が 0",
               "bands": [[lo, hi if hi != math.inf else None] for lo, hi in BANDS3], "control": "同じレースで T−10 の帯が同じ既走馬",
               "limit": "地方の歴は 2023-10 より前は照合できない"},
        "C4": {"ledger": "H108(今夜の指示で足した)", "eligible": "前走(中央、取消・除外を除く直前の出走)4〜9 着・T−10 の単勝 10.0〜30.0 倍",
               "s": f"前走の相手(自分以外)の、前走の翌日〜今回の前日の次の 1〜3 走の 1 着の数 W と走った数 K から (W + b·{C4_K0}) ÷ (K + {C4_K0})。"
                    "b は対象の全体の W ÷ K(S0 で固定)",
               "main": f"前走からの日数の層(<{C4_GAP_STRATA[0]}・{C4_GAP_STRATA[0]}〜{C4_GAP_STRATA[1] - 1}・≥{C4_GAP_STRATA[1]})の中の s の上位 1/3 対 下位 1/3",
               "subs": ["勝ち馬を除いた相手の s(catalog の主「相手全体 − 勝ち馬だけ」の代わり)", "前走の勝ち馬だけ: 次の 1〜3 走で 1 着あり 対 なし"],
               "describe": "2 歳とそれ以外に分けた R(catalog)", "dropped": "相手の次走を同じクラス以下に限る(longshot 案2)は入れていない"},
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


def roi_band(o: float) -> float:
    return ROI_PLACE_BAND["lt20"] if o < 20.0 else ROI_PLACE_BAND["ge20"]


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
    t30_at: dict[int, str | None] = field(default_factory=dict)
    ts10: dict[int, float] | None = None
    last_mid: str | None = None
    late_start: bool = False
    runners: dict[int, Runner] = field(default_factory=dict)
    pay: dict[str, dict[str, int]] = field(default_factory=dict)

    @property
    def year(self) -> str:
        return self.date[:4]

    @property
    def two_yo(self) -> bool:
        return "２歳" in self.conditions or "2歳" in self.conditions or "２歳" in self.race_name or "2歳" in self.race_name

    def main_pop(self) -> bool:
        return (self.surface in ("芝", "ダート") and self.post is not None and self.post_n == 1 and self.t10 is not None
                and len(self.t10) >= MIN_ALIVE)

    def strict_pop(self) -> bool:
        return self.main_pop() and not self.late_start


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


def attach_post(races: dict[str, Race]) -> None:
    """予定の時刻はコミットした表(post_times.json)だけから読む。表に無い・読めないレースは欠け(T* で埋めない)。"""
    table = json.loads(POST_TABLE.read_text(encoding="utf-8"))["races"]
    for rid, r in races.items():
        e = table.get(rid)
        if e and e["post"]:
            r.post, r.post_n, r.time_changed = e["post"], e["n"], bool(e["changed"])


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
            r.t30_at[w] = s30[0] if s30 else None
        row = jv.execute("SELECT max(announced_at) FROM odds_ts WHERE race_id=? AND data_kind='1'", (r.rid,)).fetchone()
        r.last_mid = row[0] if row else None
        if r.last_mid and with_tstar:
            last = datetime.fromisoformat(r.last_mid)
            ts = snapshot(jv, r.rid, last + timedelta(minutes=1) - timedelta(minutes=10), 5)
            r.ts10 = alive_odds(ts[1]) if ts else None
    flag_late(races)


def flag_late(races: dict[str, Race]) -> dict[str, float]:
    """遅れの印: (最後の中間の発表 − 予定、分)がその月の中央値より LATE_MARGIN_MIN を超えて大きい。月の中央値を返す。"""
    gaps: dict[str, list[float]] = defaultdict(list)
    vals = {}
    for r in races.values():
        if r.last_mid and r.post and r.post_n == 1:
            g = (datetime.fromisoformat(r.last_mid) - post_dt(r.date, r.post)).total_seconds() / 60
            vals[r.rid] = g
            gaps[r.date[:7]].append(g)
    med = {m: median(v) for m, v in gaps.items()}
    for rid, g in vals.items():
        races[rid].late_start = g > med[races[rid].date[:7]] + LATE_MARGIN_MIN
    return med


def input_fingerprint(races: dict[str, Race]) -> str:
    """読んだ 0B41 の値そのもののハッシュ(主の母集団の T−10・T−30 の発表時刻とオッズ)。段ごとに一致を確かめる。"""
    rows = []
    for rid in sorted(races):
        r = races[rid]
        if not r.main_pop():
            continue
        rows.append([rid, r.post, r.t10_at, sorted(r.t10.items()), r.t30_at.get(5), sorted((r.t30.get(5) or {}).items()),
                     r.t30_at.get(10), sorted((r.t30.get(10) or {}).items())])
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()


def attach_results(conn: sqlite3.Connection, races: dict[str, Race]) -> None:
    """着順・確定の単勝・人気・通過順(結果)。counts・dry-run では呼ばない。"""
    for rid, hid, num, fin, odds, pop, passing in conn.execute(
            "SELECT race_id, horse_id, horse_number, finish_position, win_odds, popularity, passing_order FROM entries"):
        r = races.get(rid)
        if r is not None and num:
            r.runners[int(num)] = Runner(int(num), hid, fin, odds, pop, passing)
    for rid, bt, comb, yen in conn.execute("SELECT race_id, bet_type, combination, payout_yen FROM payouts"):
        r = races.get(rid)
        if r is not None:
            r.pay.setdefault(bt, {})[str(comb)] = yen or 0


def attach_ids(conn: sqlite3.Connection, races: dict[str, Race]) -> None:
    """出走表の horse_id だけ(着順・オッズは読まない)。"""
    for rid, hid, num in conn.execute("SELECT race_id, horse_id, horse_number FROM entries"):
        r = races.get(rid)
        if r is not None and num:
            r.runners[int(num)] = Runner(int(num), hid, None, None, None, None)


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


def opponent_runs(prev: Start, me: str, by_race, by_horse, date: str, exclude_winner: bool = False) -> tuple[int, int]:
    """前走の相手(自分以外)の、前走の翌日〜今回の前日の次の 1〜3 走の (1 着の数 W, 走った数 K)。"""
    W = K = 0
    for hid, fin in by_race.get(prev.rid, []):
        if hid == me or (exclude_winner and fin == 1):
            continue
        nxt = [s for s in by_horse.get(hid, []) if prev.date < s.date < date][:3]
        K += len(nxt)
        W += sum(1 for s in nxt if s.finish == 1)
    return W, K


def shrunk(W: int, K: int, base: float, k0: int = C4_K0) -> float:
    return (W + base * k0) / (K + k0)


def winner_again(prev: Start, by_race, by_horse, date: str) -> int | None:
    win = [hid for hid, fin in by_race.get(prev.rid, []) if fin == 1]
    if len(win) != 1:
        return None
    nxt = [s for s in by_horse.get(win[0], []) if prev.date < s.date < date][:3]
    if not nxt:
        return None
    return int(any(s.finish == 1 for s in nxt))


def gap_stratum(prev_date: str, date: str) -> int:
    d = (datetime.fromisoformat(date) - datetime.fromisoformat(prev_date)).days
    return 0 if d < C4_GAP_STRATA[0] else (1 if d < C4_GAP_STRATA[1] else 2)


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
def _day_sums(rows: list[tuple[str, float, float]], days: list[str]) -> tuple[np.ndarray, np.ndarray]:
    ix = {d: i for i, d in enumerate(days)}
    A = np.zeros(len(days)); E = np.zeros(len(days))
    for b, a, e in rows:
        A[ix[b]] += a; E[ix[b]] += e
    return A, E


def _boot_counts(n_days: int, rng: np.random.Generator, n_boot: int) -> np.ndarray:
    return rng.multinomial(n_days, np.full(n_days, 1.0 / n_days), size=n_boot).astype(float)


def _q(x: np.ndarray) -> list[float]:
    x = x[np.isfinite(x)]
    return [round(float(v), 4) for v in np.quantile(x, [0.025, 0.975])] if len(x) else [float("nan"), float("nan")]


def ratio_ci(rows: list[tuple[str, float, float]], rng: np.random.Generator, n_boot: int = N_BOOT) -> dict:
    """rows: (開催日, 実際, 見込み)。比 Σ実際 ÷ Σ見込み と開催日ブロックのブートストラップ 95%。"""
    if not rows:
        return {"n": 0}
    days = sorted({b for b, _a, _e in rows})
    A, E = _day_sums(rows, days)
    cnt = _boot_counts(len(days), rng, n_boot)
    with np.errstate(divide="ignore", invalid="ignore"):
        rb = (cnt @ A) / (cnt @ E)
    return {"n": len(rows), "days": len(days), "actual": float(A.sum()), "expected": round(float(E.sum()), 3),
            "R": round(float(A.sum() / E.sum()), 4) if E.sum() > 0 else None, "ci95": _q(rb)}


def paired_ratio_ci(mark: list[tuple[str, float, float]], ctrl: list[tuple[str, float, float]], rng: np.random.Generator,
                    n_boot: int = N_BOOT) -> dict:
    """印の R ÷ 対照の R。同じ開催日を組にしてブロックのブートストラップ(同じ抽出を両方に当てる)。"""
    if not mark or not ctrl:
        return {"n_mark": len(mark), "n_ctrl": len(ctrl)}
    days = sorted({b for b, _a, _e in mark} | {b for b, _a, _e in ctrl})
    Am, Em = _day_sums(mark, days)
    Ac, Ec = _day_sums(ctrl, days)
    cnt = _boot_counts(len(days), rng, n_boot)
    with np.errstate(divide="ignore", invalid="ignore"):
        rr = ((cnt @ Am) / (cnt @ Em)) / ((cnt @ Ac) / (cnt @ Ec))
    point = (Am.sum() / Em.sum()) / (Ac.sum() / Ec.sum()) if Em.sum() > 0 and Ec.sum() > 0 and Ac.sum() > 0 else None
    return {"n_mark": len(mark), "n_ctrl": len(ctrl), "ratio": round(float(point), 4) if point else None, "ci95": _q(rr)}


def power_gate(items: list[tuple[float, float]], years: float = 2.75) -> dict:
    """items: (λ=1 の見込み e, T−10 の単勝オッズ)。要る R = Σe ÷ Σ(e·複勝の帯の回収率)。検出力は片側 2.5%。"""
    es = [e for e, _o in items]
    s = sum(es); v = sum(e * (1 - e) for e in es)
    if s <= 0 or v <= 0:
        return {"n": len(es), "sum_e": 0.0, "needed_R": None, "power": 0.0, "pass": False}
    need = s / sum(e * roi_band(o) for e, o in items)
    z = (need - 1.0) * s / math.sqrt(v) - Z975
    pw = 0.5 * (1 + math.erf(z / math.sqrt(2)))
    a, vv = s / years, v / years  # 1 年あたり
    yrs = lambda r1: round((Z975 / (r1 - 1.0)) ** 2 * vv / a ** 2, 2)  # noqa: E731  検出力 50% に要る Forward の年数
    return {"n": len(es), "sum_e": round(s, 2), "needed_R": round(need, 4), "power": round(pw, 4), "pass": pw >= 0.5,
            "forward_years_at_needed_R": yrs(need), "forward_years_at_half_effect": yrs(1 + (need - 1) / 2)}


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
    for k, p in (("candidates_sha256", CANDS_PATH), ("post_times_sha256", POST_TABLE)):
        if p.exists():
            m[k] = sha256_file(p)
    m.update(extra or {})
    return m


def fingerprints(jv: sqlite3.Connection, hist: sqlite3.Connection, races: dict[str, Race]) -> dict:
    ids = sorted(races)
    return {"jv_fetch_log_ok": jv.execute("SELECT count(*) FROM fetch_log WHERE ok=1").fetchone()[0],
            "hist_races": len(ids), "hist_race_ids_sha256": hashlib.sha256("\n".join(ids).encode()).hexdigest(),
            "input_sha256": input_fingerprint(races), "max_date_read": max((r.date for r in races.values()), default=None)}


def committed_clean(p: Path) -> bool:
    rel = p.relative_to(ROOT).as_posix()
    return p.exists() and git("ls-files", rel) != "" and not git("status", "--porcelain", "--", rel)


def guard_one_shot(out: Path, need_dry_pass: bool = False) -> None:
    if out.exists():
        raise SystemExit(f"{out.name} が既にある(1 回だけ)。やり直すなら台帳に行を足して別の版で")
    for p in (THIS, CANDS_PATH, POST_TABLE):
        if not committed_clean(p):
            raise SystemExit(f"{p.relative_to(ROOT).as_posix()} がコミットされていないか変更がある")
    prefix = sha256_file(CANDS_PATH)[:16]
    if prefix not in LEDGER.read_text(encoding="utf-8"):
        raise SystemExit(f"oos_ledger に candidates の sha256 の先頭 {prefix} を書いた開始の行が無い")
    if need_dry_pass:
        dry = LOGS / "dry_run.json"
        if not dry.exists() or not json.loads(dry.read_text(encoding="utf-8"))["verdict"]["pass"]:
            raise SystemExit("dry_run.json の合否が通っていない")


def check_input_same(races: dict[str, Race]) -> str:
    fp = input_fingerprint(races)
    ref = json.loads((LOGS / "counts.json").read_text(encoding="utf-8"))["meta"]["fingerprints"]["input_sha256"]
    if fp != ref:
        raise SystemExit(f"0B41 の入力が S0 と違う({fp[:16]} ≠ {ref[:16]})。止める")
    return fp


def check_jv_free() -> None:
    if (ROOT / "data" / "raw" / "jravan" / "jvlink.lock").exists():
        raise SystemExit("JV-Link の lock がある(取得中)。keiba_jv_odds.db は開かない")


def write(out: Path, obj: dict) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    print(json.dumps({k: v for k, v in obj.items() if k not in ("detail", "races")}, ensure_ascii=False, indent=1, default=float)[:8000])


# ---- 印(結果を読まない) -------------------------------------------------------------------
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


def horse_id_of(r: Race, n: int) -> str | None:
    return r.runners[n].horse_id if n in r.runners else None


def c3_marks(r: Race, by_horse) -> tuple[list[int], list[int]]:
    """(初出走, 同じレース・同じ帯の既走)。出走の有無は過去走だけで決める。"""
    if not is_maiden(r) or not r.t10:
        return [], []
    first, seen = [], []
    for n in r.t10:
        hid = horse_id_of(r, n)
        if not hid:
            continue
        (seen if prior_starts(by_horse.get(hid, []), r.date) else first).append(n)
    bands = {band_of(r.t10[n]) for n in first}
    return first, [n for n in seen if band_of(r.t10[n]) in bands]


@dataclass
class C4Row:
    race: Race
    num: int
    W: int
    K: int
    W_ex: int
    K_ex: int
    stratum: int
    winner_again: int | None


def c4_rows(r: Race, by_horse, by_race) -> list[C4Row]:
    """前走 4〜9 着・T−10 の 10.0〜30.0 倍の馬の、前走の相手のその後(結果を読まない。過去走だけ)。"""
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
        prev = prior[-1]
        W, K = opponent_runs(prev, hid, by_race, by_horse, r.date)
        We, Ke = opponent_runs(prev, hid, by_race, by_horse, r.date, exclude_winner=True)
        out.append(C4Row(r, n, W, K, We, Ke, gap_stratum(prev.date, r.date), winner_again(prev, by_race, by_horse, r.date)))
    return out


def c4_cuts(rows: list[C4Row], base: float, base_ex: float) -> dict:
    """層ごとの s・s_ex の 1/3・2/3 分位点(S0 で固定して candidates.json に書く)。"""
    cuts = {}
    for k in range(3):
        ss = [shrunk(x.W, x.K, base) for x in rows if x.stratum == k]
        se = [shrunk(x.W_ex, x.K_ex, base_ex) for x in rows if x.stratum == k]
        cuts[str(k)] = {"s": [float(v) for v in np.quantile(ss, [1 / 3, 2 / 3])] if ss else [0.0, 0.0],
                        "s_ex": [float(v) for v in np.quantile(se, [1 / 3, 2 / 3])] if se else [0.0, 0.0], "n": len(ss)}
    return cuts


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


Pairs = list[tuple["Race", int]]


def compute_marks(pop: list[Race], by_horse, by_race, c4p: dict | None) -> tuple[dict[str, tuple[Pairs, Pairs]], dict]:
    """集合の名前 → (印, 対照)。結果を読まない(過去走だけ)。c4p(基準の率と層の分位点)が無ければここで作る(S0)。"""
    m: dict[str, tuple[Pairs, Pairs]] = {}
    for thr, w in C2_VARIANTS:
        mk, ct = [], []
        for r in pop:
            a, b = c2_marks(r, thr, w)
            mk += [(r, n) for n in a]
            ct += [(r, n) for n in b]
        m[f"C2 r>={thr} w{w}"] = (mk, ct)
    mk, ct = m["C2 r>=1.5 w5"]
    m["C2 r>=1.5 w5 strict"] = ([x for x in mk if x[0].strict_pop()], [x for x in ct if x[0].strict_pop()])
    f3, c3 = [], []
    for r in pop:
        a, b = c3_marks(r, by_horse)
        f3 += [(r, n) for n in a]
        c3 += [(r, n) for n in b]
    m["C3"] = (f3, c3)
    rows4 = [x for r in pop for x in c4_rows(r, by_horse, by_race)]
    if c4p is None:
        W = sum(x.W for x in rows4); K = sum(x.K for x in rows4)
        We = sum(x.W_ex for x in rows4); Ke = sum(x.K_ex for x in rows4)
        base, base_ex = (W / K if K else 0.0), (We / Ke if Ke else 0.0)
        c4p = {"base": base, "base_ex": base_ex, "k0": C4_K0, "strata_days": list(C4_GAP_STRATA), "cuts": c4_cuts(rows4, base, base_ex),
               "eligible": len(rows4)}
    top, bot, tex, bex = [], [], [], []
    for x in rows4:
        cut = c4p["cuts"][str(x.stratum)]
        s, se = shrunk(x.W, x.K, c4p["base"]), shrunk(x.W_ex, x.K_ex, c4p["base_ex"])
        if s > cut["s"][1]:
            top.append((x.race, x.num))
        elif s <= cut["s"][0]:
            bot.append((x.race, x.num))
        if se > cut["s_ex"][1]:
            tex.append((x.race, x.num))
        elif se <= cut["s_ex"][0]:
            bex.append((x.race, x.num))
    m["C4"] = (top, bot)
    m["C4 2yo"] = ([p for p in top if p[0].two_yo], [p for p in bot if p[0].two_yo])
    m["C4 3yo+"] = ([p for p in top if not p[0].two_yo], [p for p in bot if not p[0].two_yo])
    m["C4 excl_winner"] = (tex, bex)
    m["C4 winner_only"] = ([(x.race, x.num) for x in rows4 if x.winner_again == 1], [(x.race, x.num) for x in rows4 if x.winner_again == 0])
    m["S4"] = ([(r, n) for r in pop for n in s4_marks(r, by_horse)], [])
    return m, c4p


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


def prep2020_counts(jv: sqlite3.Connection, races: dict[str, Race]) -> dict:
    """下調べ(count_2020.py)の #2 の定義を DB で数え直す(結果を読まない)。T* = 最後の中間 + 1 分、as_of(T*−k) の窓 5 分、
    遅れ = 最後の間隔 ≥ 8 分 または 最後の 3 つの間隔のどれかが T* 前 60 分の間隔の中央値の 2 倍超。"""
    res = {"incl_late_flat": Counter(), "main_flat": Counter()}
    for r in races.values():
        if r.year != "2020" or r.surface not in ("芝", "ダート"):
            continue
        ats = [datetime.fromisoformat(a) for (a,) in jv.execute(
            "SELECT DISTINCT announced_at FROM odds_ts WHERE race_id=? AND data_kind='1' ORDER BY announced_at", (r.rid,))]
        if len(ats) < 5:
            continue
        T = ats[-1] + timedelta(minutes=1)
        ivs = [(b - a).total_seconds() / 60 for a, b in zip(ats, ats[1:])]
        iv60 = [(b - a).total_seconds() / 60 for a, b in zip(ats, ats[1:]) if (T - b).total_seconds() <= 3600]
        med = median(iv60) if iv60 else None
        last3 = ivs[-3:]
        late = bool(last3 and last3[-1] >= 8) or bool(med and any(x > 2 * med for x in last3))
        s10 = snapshot(jv, r.rid, T - timedelta(minutes=10), 5)
        if s10 is None:
            continue
        s30 = snapshot(jv, r.rid, T - timedelta(minutes=30), 5)
        w10 = alive_odds(s10[1])
        labels = ["incl_late_flat"] + ([] if late else ["main_flat"])
        for lab in labels:
            res[lab]["races_flat_T10"] += 1
            res[lab]["races_T30_missing_strict"] += s30 is None
        if s30 is None:
            continue
        w30 = alive_odds(s30[1])
        p10, p30 = normalize(w10), normalize(w30)
        rs = [p10[n] / p30[n] for n, o in w10.items() if 10.0 <= o <= 50.0 and n in w30]
        for lab in labels:
            c = res[lab]
            c["races_both"] += 1
            c["horses_10to50"] += len(rs)
            c["r13_horses"] += sum(1 for x in rs if x >= 1.3)
            c["r13_races"] += any(x >= 1.3 for x in rs)
            c["r15_horses"] += sum(1 for x in rs if x >= 1.5)
            c["r15_races"] += any(x >= 1.5 for x in rs)
    prep = json.loads(PREP_COUNTS.read_text(encoding="utf-8"))["h2"]
    out = {}
    for lab, c in res.items():
        p = prep[lab]
        ref = {"races_flat_T10": p["races_flat_T10"], "races_T30_missing_strict": p["races_T30_missing_strict"],
               "races_both": p["races_both"], "horses_10to50": p["horses_10to50"],
               "r13_horses": p["r_ge1.3"]["horses"], "r13_races": p["r_ge1.3"]["races_ge1"],
               "r15_horses": p["r_ge1.5"]["horses"], "r15_races": p["r_ge1.5"]["races_ge1"]}
        ok = {k: abs(c[k] - v) <= max(2, 0.01 * v) for k, v in ref.items()}
        out[lab] = {"db": dict(c), "prep": ref, "ok": ok, "all_ok": all(ok.values())}
    return out


def prerequisites() -> dict:
    r1 = json.loads(R1_JSON.read_text(encoding="utf-8")) if R1_JSON.exists() else {}
    led = LEDGER.read_text(encoding="utf-8")
    req = {"stage1_counts_row": "phase130 段 1(過去分)の件数の行" in led,
           "r1_final_vs_entries_ge_0.999": bool(r1.get("final_vs_entries", {}).get("rate", 0) >= 0.999),
           "r1_races_ge_23600": bool(r1.get("races", 0) >= 23600), "jvlink_lock_absent": not (ROOT / "data/raw/jravan/jvlink.lock").exists()}
    req["all_ok"] = all(req.values())
    return req


def cmd_counts(a) -> int:
    out = LOGS / "counts.json"
    if out.exists():
        raise SystemExit("counts.json が既にある")
    if not committed_clean(POST_TABLE):
        raise SystemExit("post_times.json がコミットされていない")
    pre = prerequisites()
    if not pre["all_ok"]:
        raise SystemExit(f"前提(段 1・R1・取得なし)が満たされていない: {pre}")
    check_jv_free()
    hist, jv = ro(HIST_DB), jdb.connect_ro()
    races = load_races(hist, "2020-01-01", WINDOW[1])
    attach_post(races)
    attach_odds(jv, races)
    attach_ids(hist, races)
    by_horse, by_race = load_history(hist, WINDOW[1])
    pi = load_place_invert()
    yc: dict[str, Counter] = defaultdict(Counter)
    flags: dict[str, Counter] = defaultdict(Counter)
    f_counts: dict[str, Counter] = defaultdict(Counter)
    for r in races.values():
        y = r.year
        c = yc[y]
        c["races"] += 1
        c["flat"] += r.surface in ("芝", "ダート")
        c["post_found"] += r.post is not None
        c["post_ambiguous"] += r.post_n > 1
        c["t10_ok"] += r.t10 is not None
        c["t30_w5_ok"] += r.t30.get(5) is not None
        c["t30_w10_ok"] += r.t30.get(10) is not None
        c["tstar10_ok"] += r.ts10 is not None
        c["late"] += r.late_start
        c["alive_lt8"] += (r.t10 is not None and len(r.t10) < MIN_ALIVE)
        c["main_pop"] += r.main_pop()
        c["strict_pop"] += r.strict_pop()
        if r.t10_raw:
            for x in r.t10_raw.values():
                flags[y][x.get("win_flag") or "none"] += 1
        if r.main_pop() and y >= WINDOW[0][:4]:
            f = fav_share(r, pi)
            if f is not None:
                for thr in (0.70, 0.80, 0.85):
                    f_counts[y][f"f>={thr}"] += f >= thr
    prep = prep2020_counts(jv, races)
    win_races = {rid: r for rid, r in races.items() if r.date >= WINDOW[0]}
    pop = [r for r in win_races.values() if r.main_pop()]
    marks, c4p = compute_marks(pop, by_horse, by_race, None)
    e1 = {r.rid: harville_top3(normalize(r.t10)) for r in pop}
    mcount = {}
    for name, (mk, ct) in marks.items():
        mcount[name] = {"mark": len(mk), "control": len(ct), "mark_by_year": dict(sorted(Counter(r.year for r, _n in mk).items()))}
    gates = {k: power_gate([(e1[r.rid][n], r.t10[n]) for r, n in marks[s][0]]) for k, s in MAIN_SETS.items()}
    if not CANDS_PATH.exists():
        cand = dict(CANDIDATES)
        cand["c4_params"] = c4p
        LOGS.mkdir(parents=True, exist_ok=True)
        CANDS_PATH.write_text(json.dumps(cand, ensure_ascii=False, indent=1), encoding="utf-8")
    write(out, {"meta": meta({"place_invert_sha256": sha256_file(PLACE_INVERT), "fingerprints": fingerprints(jv, hist, win_races)}),
                "prerequisites": pre, "prep2020_check": prep,
                "by_year": {y: dict(c) for y, c in sorted(yc.items())}, "t10_win_flags": {y: dict(c) for y, c in sorted(flags.items())},
                "marks": mcount, "c4_params": c4p, "power_gate": gates,
                "c1_fav_place_share": {y: dict(c) for y, c in sorted(f_counts.items())}})
    return 0 if all(v["all_ok"] for v in prep.values()) else 4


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
    attach_post(races)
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
    check_input_same(races)
    attach_results(hist, races)
    rng = np.random.default_rng(SEED)
    vers_names = ("final", "t10", "tstar10", "t10_strict")
    per: dict[str, dict[str, dict[str, list[float]]]] = {v: defaultdict(lambda: defaultdict(lambda: [0.0, 0.0])) for v in vers_names}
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
        if r.strict_pop():
            bets["t10_strict"] = bets["t10"]
            n_used["strict_races"] += 1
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
        S = _boot_counts(len(ds), rng, N_BOOT) @ M
        with np.errstate(divide="ignore", invalid="ignore"):
            dd = S[:, 3] / S[:, 2] - S[:, 1] / S[:, 0]
        tot = M.sum(axis=0)
        diffs[name] = {"t10_minus_final_pt": round(float((tot[3] / tot[2] - tot[1] / tot[0]) * 100), 2),
                       "ci95_pt": [round(v * 100, 2) for v in _q(dd)]}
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


def simulate(r: Race, rng: np.random.Generator, boost: set[int] | None = None) -> dict:
    """dry-run: T−10 の市場(λ=1 の Harville)から上位 3 頭を引く。boost の馬は勝率を POSITIVE_BOOST 倍(陽性の対照)。
    本物の着順・取消は読まない。"""
    q = normalize(r.t10)
    nums = list(q)
    p = np.array([q[n] * (POSITIVE_BOOST if boost and n in boost else 1.0) for n in nums])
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
    raws = par.pop("_raws")
    exp = {r.rid: apply_ma(q, raw, par) for (q, _o, _ord), r, raw in zip(items, keep, raws)}
    return par, exp


def ratio_rows(pairs: Pairs, outcomes, exp, which: str = "e3") -> list[tuple[str, float, float]]:
    out = []
    for r, n in pairs:
        fl = outcomes.get(r.rid, {}).get("flags", {})
        if r.rid not in exp or n not in fl or n not in exp[r.rid][0]:
            continue
        e3, ew = exp[r.rid]
        t3, w = fl[n]
        out.append((r.date, float(t3 if which == "e3" else w), e3[n] if which == "e3" else ew[n]))
    return out


def set_stats(mark: Pairs, ctrl: Pairs, outcomes, exp, rng, which: str = "e3") -> dict:
    rm, rc = ratio_rows(mark, outcomes, exp, which), ratio_rows(ctrl, outcomes, exp, which)
    a = ratio_ci(rm, rng)
    c = ratio_ci(rc, rng) if rc else {"n": 0}
    rel = paired_ratio_ci(rm, rc, rng) if rc else {}
    keep = bool(a.get("R") is not None and a["ci95"][0] > 1.0 and rel.get("ci95") and rel["ci95"][0] > 1.0)
    return {"mark": a, "control": c, "mark_over_control": rel, "keep": keep}


def roi_summary(pairs: Pairs, kind: str, rng) -> dict:
    rows = [(r.date, float(r.pay.get(kind, {}).get(str(n), 0)), 100.0) for r, n in pairs if outcome(r, n) is not None]
    if not rows:
        return {"n": 0}
    rr = ratio_ci(rows, rng)
    mx = max(p for _d, p, _s in rows)
    S = sum(s for _d, _p, s in rows); P = sum(p for _d, p, _s in rows)
    return {"n": len(rows), "roi": rr.get("R"), "ci95": rr.get("ci95"), "roi_without_max": round((P - mx) / S, 4)}


MAIN_SETS = {"C2": "C2 r>=1.5 w5", "C3": "C3", "C4": "C4"}


def evaluate(pop: list[Race], marks, outcomes, rng, real: bool) -> dict:
    par10, exp10 = expectations(pop, "t10", outcomes)
    res: dict = {"market_t10": par10, "sets": {}}
    for name, (mk, ct) in marks.items():
        if name == "S4":
            continue
        st = set_stats(mk, ct, outcomes, exp10, rng)
        if real:
            st["win"] = set_stats(mk, ct, outcomes, exp10, rng, "ew")
            st["by_year"] = {y: ratio_ci([x for x in ratio_rows(mk, outcomes, exp10) if x[0][:4] == y], rng) for y in ("2021", "2022", "2023")}
            st["roi_win"] = roi_summary(mk, "単勝", rng)
            st["roi_place"] = roi_summary(mk, "複勝", rng)
        res["sets"][name] = st
    if real:
        mk = marks.get("C2 r>=1.5 w5", ([], []))[0]
        fin_rows = []
        for r, n in mk:
            o = outcome(r, n)
            fo = {k: x.final_odds for k, x in r.runners.items() if not x.scratched and x.final_odds}
            if o is not None and n in fo:
                fin_rows.append((r.date, float(o[1]), normalize(fo)[n]))
        res["C2_win_vs_final_price"] = ratio_ci(fin_rows, rng)
        parf, expf = expectations(pop, "final", outcomes)
        s4 = marks["S4"][0]
        res["S4"] = {"t10": ratio_ci(ratio_rows(s4, outcomes, exp10), rng), "final": ratio_ci(ratio_rows(s4, outcomes, expf), rng),
                     "market_final": parf}
    return res


def prepare(dry: bool):
    races, hist, jv = load_window(with_tstar=False)
    check_input_same(races)
    if dry:
        attach_ids(hist, races)  # 着順は読まない。過去走は特徴として読む
    else:
        attach_results(hist, races)
    pop = [r for r in races.values() if r.main_pop()]
    by_horse, by_race = load_history(hist, WINDOW[1])
    cand = json.loads(CANDS_PATH.read_text(encoding="utf-8"))
    marks, _c4p = compute_marks(pop, by_horse, by_race, cand["c4_params"])
    gates = json.loads((LOGS / "counts.json").read_text(encoding="utf-8"))["power_gate"]
    return races, hist, jv, pop, marks, gates


def cmd_dry_run(a) -> int:
    out = LOGS / "dry_run.json"
    races, hist, jv, pop, marks, gates = prepare(dry=True)
    runs = {}
    null_any = null_cover = 0
    for seed in DRY_SEEDS:
        rng_sim = np.random.default_rng(SEED * 1000 + seed)
        outcomes = {r.rid: simulate(r, rng_sim) for r in pop}
        ev = evaluate(pop, marks, outcomes, np.random.default_rng(SEED + seed), real=False)
        summ, any_keep = {}, False
        for k, s in MAIN_SETS.items():
            m = ev["sets"][s]
            rel_ci = m["mark_over_control"].get("ci95")  # 主の比べ(印の R ÷ 対照の R)の区間が 1 を含むか
            cov = bool(rel_ci and rel_ci[0] <= 1.0 <= rel_ci[1])
            null_cover += cov
            any_keep |= m["keep"]
            summ[k] = {"R": m["mark"].get("R"), "ci95": m["mark"].get("ci95"), "rel": m["mark_over_control"].get("ratio"),
                       "keep": m["keep"], "covers_1": cov}
        null_any += any_keep
        runs[f"null_{seed}"] = {"lam": [round(ev["market_t10"]["lam2"], 4), round(ev["market_t10"]["lam3"], 4)], "main": summ}
    boost_by_race: dict[str, set[int]] = defaultdict(set)
    for r, n in marks["C2 r>=1.5 w5"][0]:
        boost_by_race[r.rid].add(n)
    rng_sim = np.random.default_rng(SEED * 1000 + 99)
    outcomes = {r.rid: simulate(r, rng_sim, boost_by_race.get(r.rid)) for r in pop}
    ev = evaluate(pop, marks, outcomes, np.random.default_rng(SEED + 99), real=False)
    pos = ev["sets"]["C2 r>=1.5 w5"]
    runs["positive_C2"] = {"R": pos["mark"].get("R"), "ci95": pos["mark"].get("ci95"), "rel": pos["mark_over_control"], "keep": pos["keep"]}
    verdict = {"null_seeds_with_any_keep": null_any, "null_cover": null_cover, "null_tests": 3 * len(DRY_SEEDS),
               "positive_keep": pos["keep"], "criteria": DRY_CRITERIA,
               "pass": (null_any <= DRY_CRITERIA["null_seeds_with_any_keep_max"] and null_cover >= DRY_CRITERIA["null_cover_min"]
                        and pos["keep"])}
    write(out, {"meta": meta({"fingerprints": fingerprints(jv, hist, races), "dry_run": True}), "gates": gates,
                "mark_sizes": {k: [len(v[0]), len(v[1])] for k, v in marks.items()}, "runs": runs, "verdict": verdict})
    return 0 if verdict["pass"] else 3


def cmd_cands(a) -> int:
    out = LOGS / "s3.json"
    guard_one_shot(out, need_dry_pass=True)
    races, hist, jv, pop, marks, gates = prepare(dry=False)
    for k, s in MAIN_SETS.items():  # 検出力の門を通らない候補は回さない(結果を見ずに切る)
        if not gates[k]["pass"]:
            for name in [n for n in marks if n.startswith(s)]:
                marks.pop(name)
    outcomes = {r.rid: real_outcome(r) for r in pop}
    ev = evaluate(pop, marks, outcomes, np.random.default_rng(SEED), real=True)
    summary, roster = {}, []
    for k in SELECT_ORDER:
        s = MAIN_SETS[k]
        if not gates[k]["pass"]:
            summary[k] = {"gate": gates[k], "result": "件数不足で切った(結果を見ていない)"}
            continue
        m = ev["sets"][s]
        need = gates[k]["needed_R"]
        no_path = bool(m["mark"].get("ci95") and m["mark"]["ci95"][1] < need)
        if k == "C2":
            wf = ev.get("C2_win_vs_final_price", {})
            no_path = no_path or bool(wf.get("R") is not None and wf["R"] <= 1.0)
        result = ("切る" if not m["keep"] else ("残るが回収率の筋なし(名簿に載せない)" if no_path else "P-有望の候補(名簿に載せる)"))
        if m["keep"] and not no_path:
            roster.append(k)
        summary[k] = {"gate": gates[k], "R": m["mark"].get("R"), "ci95": m["mark"].get("ci95"),
                      "mark_over_control": m["mark_over_control"], "needed_R": need, "keep": m["keep"], "result": result}
    write(out, {"meta": meta({"fingerprints": fingerprints(jv, hist, races)}), "summary": summary,
                "roster_in_select_order": roster, "S4": ev.get("S4"), "detail": ev})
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
    return {"post-times": cmd_post_times, "counts": cmd_counts, "dry-run": cmd_dry_run, "repro": cmd_repro,
            "base": cmd_base, "cands": cmd_cands}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
