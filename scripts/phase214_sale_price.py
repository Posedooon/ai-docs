"""phase214 セリの価格と初出走の馬の市場(記述、Stage 1。仮説の検定ではない)。設計 reports/phase214_sale_price_design.md。

中央の初出走の馬で、市場(単勝の人気)がセリの価格(JV-Data HS、TARGET の手元)に引っぱられていないかを、価格の帯ごとに記述する。
- 窓 M(主)2020-01-01〜2024-12-31: keiba_jv.db(sources.central_db("research"))。研究方針 15.3 A6。
- 窓 P(副)2014-06-07〜2019-12-28: keiba_jv_hist.db(phase163 の過去ブロック、11/02 に使い切り)。
- 発走前のオッズ: keiba_jv_odds.db の 0B41 区分 1 の as_of(発走予定 − 10 分、片側の窓 5 分)。月ごとに開いて閉じる。
- 市場の見込み: M-a(phase37 dev の固定の係数)。払戻は確定、1 点 100 円。区間は開催日のまとまりのブートストラップ。
- 読み取りだけ・ネットワークなし。どの DB にも書かない。2025 以降は読まない。

使い方:
  uv run python scripts/phase214_sale_price.py counts   件数だけ(着順・払戻・オッズの値を読まない。何度でも)→ counts.json
  uv run python scripts/phase214_sale_price.py run      1 回だけ(explore.json があれば止まる)→ explore.json
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import math
import sqlite3
import subprocess
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from jvodds import db as jdb  # noqa: E402

from keiba_ai import sources  # noqa: E402
from keiba_ai.probabilities import compute_finish_probabilities  # noqa: E402

THIS = Path(__file__).resolve()
LOGS = ROOT / "reports" / "phase214_logs"
COUNTS, OUT = LOGS / "counts.json", LOGS / "explore.json"
BS_DIR = Path(r"C:\TFJV\BS_DATA")
HIST_DB = ROOT / "keiba_jv_hist.db"
JV_LOCK = ROOT / "data" / "raw" / "jravan" / "jvlink.lock"
P37_MARKET = ROOT / "reports" / "phase37_logs" / "dev.json"
JST = timezone(timedelta(hours=9))

WINDOWS = {"M": ("2020-01-01", "2024-12-31"), "P": ("2014-06-07", "2019-12-28")}
HIST_FROM = "2012-01-01"  # keiba_jv_hist.db の最初の日
MIN_BIRTH_YEAR = 2010  # 2012 からの記録で前走の有無が決まる生年
T_MINUS, WINDOW_MIN = 10, 5  # phase146・H113・phase211 と同じ
ALIVE_FLAGS = ("ok", "cap")
MIN_RUNNERS = 5
NOT_STARTED = ("取消", "競走除外", "発走除外")
VALID_FINISH = (None, "降着", "再騎乗")  # この印の行だけ着順を使う(中止・失格は着外)
VERSIONS = ("t10", "final")
BANDS = ("Q1", "Q2", "Q3", "Q4", "Q5", "none_jp", "foreign")
TIER = {"Q1": "low", "Q2": "low", "Q3": "mid", "Q4": "high", "Q5": "high", "none_jp": "none", "foreign": "foreign"}
ODDS_BANDS = (("<5", 5.0), ("5-9.9", 10.0), ("10-29.9", 30.0), ("30+", math.inf))
JP_SUFFIX = ("町", "市", "村", "県", "道", "都", "府", "区", "郡")
N_BOOT, SEED = 2000, 0
HS_LEN = 198  # 改行(CRLF)を除いた 1 行のバイト数(仕様の 200 バイト − 2)


# ---- セリの価格(HS) --------------------------------------------------------------------------

@dataclass(frozen=True)
class Sale:
    hid: str
    birth_year: int
    end: str  # 市場の開催期間の終わり(ISO)
    age: int  # 取引のときの年齢(0 当歳・1 歳・2 歳)
    price: int  # 円
    market: str


def _iso(yyyymmdd: str) -> str:
    return f"{yyyymmdd[:4]}-{yyyymmdd[4:6]}-{yyyymmdd[6:8]}"


def parse_hs_line(b: bytes) -> Sale | None:
    """JV-Data の HS 1 行(改行を除く 198 バイト)。読めない行は None。"""
    if len(b) != HS_LEN or b[:2] != b"HS":
        return None
    try:
        hid, by, end = b[11:21].decode("ascii"), int(b[41:45]), b[179:187].decode("ascii")
        age, price = int(b[187:188]), int(b[188:198])
        market = b[91:171].decode("cp932").strip("\u3000 ")
    except (UnicodeDecodeError, ValueError):
        return None
    if not hid.isdigit() or not end.isdigit():
        return None
    return Sale(hid, by, _iso(end), age, price, market)


def load_hs(bs_dir: Path = BS_DIR) -> tuple[list[Sale], dict]:
    files = sorted(bs_dir.glob("*/BS*.DAT"))
    sales, bad, h = [], 0, hashlib.sha256()
    for f in files:
        raw = f.read_bytes()
        h.update(f"{f.parent.name}/{f.name}:{hashlib.sha256(raw).hexdigest()}\n".encode())
        for ln in raw.split(b"\r\n"):
            if not ln:
                continue
            s = parse_hs_line(ln)
            if s is None:
                bad += 1
            else:
                sales.append(s)
    return sales, {"files": len(files), "rows": len(sales), "bad": bad, "files_sha256": h.hexdigest()}


def crop_thresholds(sales: list[Sale]) -> dict[int, list[float]]:
    """生年ごとの全取引(価格 > 0)の 20・40・60・80% 点。結果は使わない。"""
    by = defaultdict(list)
    for s in sales:
        if s.price > 0:
            by[s.birth_year].append(s.price)
    return {y: [float(v) for v in np.quantile(np.array(p, dtype=float), [0.2, 0.4, 0.6, 0.8])] for y, p in by.items() if len(p) >= 50}


def quintile(price: int, th: list[float]) -> str:
    """境と同じ値は下の帯(Q1 = 20% 点以下)。"""
    return f"Q{bisect.bisect_left(th, price) + 1}"


def last_sale_before(sales: list[Sale], date: str) -> Sale | None:
    """その日より前に終わったセリの最後の取引(同じ終わりの日なら後に並んだ物)。"""
    best = None
    for s in sales:
        if s.end < date and s.price > 0 and (best is None or s.end >= best.end):
            best = s
    return best


def is_foreign(origin: str | None) -> bool:
    """産地が国名の略(米・愛・英 など)なら外国産。日本の産地は町・市・村・県などで終わる。"""
    o = (origin or "").strip()
    return bool(o) and not o.endswith(JP_SUFFIX)


def band_of(sale: Sale | None, th: dict[int, list[float]], origin: str | None) -> str | None:
    if sale is not None:
        t = th.get(sale.birth_year)
        return quintile(sale.price, t) if t else None
    return "foreign" if is_foreign(origin) else "none_jp"


def odds_band(odds: float) -> str:
    for name, hi in ODDS_BANDS:
        if odds < hi:
            return name
    return ODDS_BANDS[-1][0]


# ---- 市場の見込み(M-a、phase37 の固定の係数) -------------------------------------------------------

def _logistic(x: np.ndarray, ab) -> np.ndarray:
    z = np.log(np.clip(x, 1e-6, 1 - 1e-6) / (1 - np.clip(x, 1e-6, 1 - 1e-6)))
    return 1 / (1 + np.exp(-(ab[0] + ab[1] * z)))


def market_probs(odds: dict[int, float], fixed: dict) -> dict[int, tuple[float, float, float]]:
    """馬番 → (q, 勝ちの見込み, 3着内の見込み)。horse_aptitude.market の fixed の経路と同じ式。"""
    nums = sorted(odds)
    inv = np.array([1.0 / odds[n] for n in nums])
    q = inv / inv.sum()
    fp = compute_finish_probabilities({str(n): float(v) for n, v in zip(nums, q)}, fixed["lam2"], fixed["lam3"])
    raw3 = np.array([fp.top3[str(n)] for n in nums])
    e3 = _logistic(raw3, fixed["calib_top3"])
    e3 = np.clip(e3 * 3.0 / e3.sum(), 0.0, 0.999)
    ew = _logistic(q, fixed["calib_win"])
    ew = ew / ew.sum()
    return {n: (float(a), float(b), float(c)) for n, a, b, c in zip(nums, q, ew, e3)}


def ranks_of(odds: dict[int, float]) -> dict[int, int]:
    return {n: i + 1 for i, (n, _) in enumerate(sorted(odds.items(), key=lambda kv: (kv[1], kv[0])))}


# ---- 前走の有無 ----------------------------------------------------------------------------------

def first_started(rows, until: str, acc: dict[str, str] | None = None) -> dict[str, str]:
    """rows = [(horse_id, 日付, 異常の印)] → 馬 → 走った最初の日(取消・除外は走っていない)。until より後は数えない。"""
    acc = {} if acc is None else acc
    for hid, d, ab in rows:
        if not hid or not d or d > until or ab in NOT_STARTED:
            continue
        if hid not in acc or d < acc[hid]:
            acc[hid] = d
    return acc


def is_debut(hid: str, date: str, first: dict[str, str]) -> bool:
    return first.get(hid) == date


# ---- 読み込み(窓ごと) -----------------------------------------------------------------------------

@dataclass
class Race:
    rid: str
    date: str
    post: str | None
    newcomer: bool  # 新馬戦(条件コード 701)
    runners: dict  # 馬番 → {hid, ab, fin, odds}
    win_pay: dict
    place_pay: dict
    has_pay: bool = False


def _ro(p: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=5)


def load_window(name: str, results: bool) -> tuple[list[Race], dict]:
    """results=False は着順・単勝・払戻を読まない(counts)。"""
    d0, d1 = WINDOWS[name]
    fin_col = lambda c: c if results else "NULL"  # noqa: E731
    if name == "M":
        ch = sources.central_db("research", until=d1)
        conn = _ro(ch.path)
        src = ch.record()
        rq = ("SELECT r.race_id, r.date, j.post_time, j.cond_code FROM races r JOIN races_jv j ON j.race_id = r.race_id "
              "WHERE r.date BETWEEN ? AND ? AND r.surface IN ('芝', 'ダート')")
        eq = (f"SELECT e.race_id, e.horse_number, e.horse_id, j.abnormal, {fin_col('e.finish_position')}, {fin_col('e.win_odds')} "
              "FROM entries e JOIN entries_jv j ON j.race_id = e.race_id AND j.horse_number = e.horse_number "
              "JOIN races r ON r.race_id = e.race_id WHERE r.date BETWEEN ? AND ?")
    else:
        conn = _ro(HIST_DB)
        src = {"path": HIST_DB.name}
        rq = ("SELECT race_id, date, post_time, cond_code FROM races WHERE date BETWEEN ? AND ? AND kind NOT IN ('A', 'B') "
              "AND is_jump = 0 AND surface IN ('芝', 'ダート')")
        eq = (f"SELECT u.race_id, u.horse_number, u.horse_id, u.abnormal, {fin_col('u.finish')}, {fin_col('u.win_odds')} "
              "FROM runs u JOIN races r ON r.race_id = u.race_id WHERE r.date BETWEEN ? AND ? AND r.kind NOT IN ('A', 'B') AND r.is_jump = 0")
    races = {rid: Race(rid, d, post or None, cond == "701", {}, {}, {}) for rid, d, post, cond in conn.execute(rq, (d0, d1)).fetchall()}
    for rid, num, hid, ab, fin, odds in conn.execute(eq, (d0, d1)).fetchall():
        r = races.get(rid)
        if r is None or num is None or not hid:
            continue
        r.runners[int(num)] = {"hid": hid, "ab": ab, "fin": fin, "odds": odds}
    if results:
        pq = ("SELECT p.race_id, p.bet_type, p.combination, p.payout_yen FROM payouts p JOIN races r ON r.race_id = p.race_id "
              "WHERE r.date BETWEEN ? AND ? AND p.bet_type IN ('単勝', '複勝')")
        for rid, bt, comb, yen in conn.execute(pq, (d0, d1)).fetchall():
            r = races.get(rid)
            if r is None or not str(comb).strip().isdigit():
                continue
            book = r.win_pay if bt == "単勝" else r.place_pay
            book[int(comb)] = book.get(int(comb), 0) + int(yen or 0)
            r.has_pay = True
    conn.close()
    out = sorted(races.values(), key=lambda r: (r.date, r.rid))
    if out and (out[0].date < d0 or out[-1].date > d1):
        raise SystemExit(f"窓 {name} の外の日付を読んだ({out[0].date}〜{out[-1].date})")
    return out, {"db": src, "races": len(out), "max_date": out[-1].date if out else None}


def load_history(until: str) -> dict[str, str]:
    """馬 → 走った最初の日(2012-01-01〜until、中央・地方・海外)。"""
    first: dict[str, str] = {}
    h = _ro(HIST_DB)
    first_started(h.execute("SELECT horse_id, date, abnormal FROM runs WHERE date BETWEEN ? AND ?", (HIST_FROM, until)).fetchall(), until, first)
    h.close()
    ch = sources.central_db("research", until=WINDOWS["M"][1])
    j = _ro(ch.path)
    first_started(j.execute("SELECT horse_id, date, abnormal FROM entries_jv WHERE date <= ?", (until,)).fetchall(), until, first)
    first_started(j.execute("SELECT horse_id, date, abnormal FROM runs_ext WHERE date <= ?", (until,)).fetchall(), until, first)
    j.close()
    return first


def load_horses() -> dict[str, tuple[int | None, str | None]]:
    ch = sources.central_db("research", until=WINDOWS["M"][1])
    j = _ro(ch.path)
    out = {hid: (int(b[:4]) if b and b[:4].isdigit() else None, o) for hid, b, o in
           j.execute("SELECT horse_id, birth_date, origin FROM horses_jv").fetchall()}
    j.close()
    return out


def starters(r: Race) -> dict[int, dict]:
    return {n: x for n, x in r.runners.items() if x["ab"] not in NOT_STARTED}


def debut_info(r: Race, first: dict, horses: dict, sales_by: dict, th: dict, why: Counter) -> dict[int, dict]:
    """そのレースの初出走の馬 → {band, sale}。生年が 2010 より前・不明の馬は外して数える。"""
    out = {}
    for n, x in starters(r).items():
        if not is_debut(x["hid"], r.date, first):
            continue
        by, origin = horses.get(x["hid"], (None, None))
        if by is None:
            why["debut_no_birth"] += 1
            continue
        if by < MIN_BIRTH_YEAR:
            why["debut_born_before_2010"] += 1
            continue
        s = last_sale_before(sales_by.get(x["hid"], []), r.date)
        b = band_of(s, th, origin)
        if b is None:
            why["debut_no_threshold"] += 1
            continue
        out[n] = {"band": b, "sale": s, "by": by}
    return out


# ---- 発走 10 分前のオッズ ---------------------------------------------------------------------------

def t10_odds(jv: sqlite3.Connection, r: Race) -> tuple[dict[int, float] | None, str]:
    if not r.post or len(r.post) != 5:
        return None, "no_post"
    t = datetime.fromisoformat(f"{r.date}T{r.post}:00").replace(tzinfo=JST) - timedelta(minutes=T_MINUS)
    snap = jdb.as_of(jv, r.rid, t.isoformat(timespec="seconds"))
    if snap is None or datetime.fromisoformat(snap[0]) < t - timedelta(minutes=WINDOW_MIN):
        return None, "no_t10"
    return {int(n): float(h["win"]) for n, h in snap[1].items()
            if h.get("win_flag") in ALIVE_FLAGS and h.get("win") is not None and h["win"] > 0}, "ok"


# ---- 行を作る -------------------------------------------------------------------------------------

FIELDS = ("day", "debut", "band", "newcomer", "oband", "pop", "odds", "q", "expw", "exp3", "win", "top3", "win_ret", "place_ret",
          "year", "price", "sale_age")


def race_rows(r: Race, odds: dict[int, float], debut: dict[int, dict], fixed: dict) -> list[dict]:
    """odds = その版で生きている馬の単勝(取消・除外は外した後)。払戻は確定、1 点 100 円 → 倍率。"""
    mk = market_probs(odds, fixed)
    rk = ranks_of(odds)
    rows = []
    for n, (q, ew, e3) in mk.items():
        x = r.runners[n]
        fin = x["fin"] if (x["ab"] in VALID_FINISH and x["fin"] and x["fin"] > 0) else None
        d = debut.get(n)
        rows.append({"date": r.date, "debut": d is not None, "band": d["band"] if d else "experienced", "newcomer": r.newcomer,
                     "oband": odds_band(odds[n]), "pop": rk[n], "odds": odds[n], "q": q, "expw": ew, "exp3": e3,
                     "win": fin == 1, "top3": fin is not None and fin <= 3,
                     "win_ret": r.win_pay.get(n, 0) / 100.0, "place_ret": r.place_pay.get(n, 0) / 100.0,
                     "year": r.date[:4], "price": d["sale"].price if d and d["sale"] else None,
                     "sale_age": d["sale"].age if d and d["sale"] else None})
    return rows


# ---- ブートストラップ(開催日のまとまり) --------------------------------------------------------------

class Boot:
    def __init__(self, days: list[str], n_boot: int = N_BOOT, seed: int = SEED):
        self.days = sorted(set(days))
        self.pos = {d: i for i, d in enumerate(self.days)}
        D = len(self.days)
        rng = np.random.default_rng(seed)
        self.W = rng.multinomial(D, np.full(D, 1.0 / D), size=n_boot).astype(np.float64) if D else np.zeros((n_boot, 0))

    def _sums(self, day_idx: np.ndarray, mask: np.ndarray, v: np.ndarray) -> np.ndarray:
        return np.bincount(day_idx[mask], weights=v[mask], minlength=len(self.days))

    def ratio(self, day_idx, mask, num, den, scale: float = 1.0) -> dict | None:
        nd, dd = self._sums(day_idx, mask, num), self._sums(day_idx, mask, den)
        if dd.sum() <= 0:
            return None
        with np.errstate(divide="ignore", invalid="ignore"):
            bs = (self.W @ nd) / (self.W @ dd)
        lo, hi = np.nanpercentile(bs, [2.5, 97.5])
        return {"v": round(float(nd.sum() / dd.sum()) * scale, 4), "ci95": [round(float(lo) * scale, 4), round(float(hi) * scale, 4)]}

    def diff(self, day_idx, mask_a, mask_b, num, den, scale: float = 1.0) -> dict | None:
        na, da = self._sums(day_idx, mask_a, num), self._sums(day_idx, mask_a, den)
        nb, db = self._sums(day_idx, mask_b, num), self._sums(day_idx, mask_b, den)
        if da.sum() <= 0 or db.sum() <= 0:
            return None
        with np.errstate(divide="ignore", invalid="ignore"):
            bs = (self.W @ na) / (self.W @ da) - (self.W @ nb) / (self.W @ db)
        lo, hi = np.nanpercentile(bs, [2.5, 97.5])
        v = na.sum() / da.sum() - nb.sum() / db.sum()
        return {"v": round(float(v) * scale, 4), "ci95": [round(float(lo) * scale, 4), round(float(hi) * scale, 4)]}


class Table:
    """1 つの窓 × 版の行の配列と集計。"""

    def __init__(self, rows: list[dict], boot: Boot):
        self.boot = boot
        self.n = len(rows)
        col = lambda k, dt=float: np.array([r[k] for r in rows], dtype=dt)  # noqa: E731
        self.day = np.array([boot.pos[r["date"]] for r in rows], dtype=np.int64)
        self.band = np.array([r["band"] for r in rows], dtype=object)
        self.tier = np.array([TIER.get(r["band"], r["band"]) for r in rows], dtype=object)
        self.oband = np.array([r["oband"] for r in rows], dtype=object)
        self.year = np.array([r["year"] for r in rows], dtype=object)
        self.debut = col("debut", bool)
        self.newcomer = col("newcomer", bool)
        self.pop, self.odds, self.expw, self.exp3 = col("pop"), col("odds"), col("expw"), col("exp3")
        self.win, self.top3 = col("win"), col("top3")
        self.win_ret, self.place_ret = col("win_ret"), col("place_ret")
        self.price = np.array([r["price"] if r["price"] is not None else np.nan for r in rows], dtype=float)
        self.ones = np.ones(self.n)

    def summary(self, mask: np.ndarray) -> dict:
        n = int(mask.sum())
        if n == 0:
            return {"n": 0}
        b, d = self.boot, self.day
        pr = self.price[mask]
        return {"n": n, "days": int(len(set(d[mask].tolist()))), "pop_mean": round(float(self.pop[mask].mean()), 2),
                "odds_median": round(float(np.median(self.odds[mask])), 1),
                "price_median_man": (round(float(np.nanmedian(pr)) / 1e4, 1) if np.isfinite(pr).any() else None),
                "win_rate": round(float(self.win[mask].mean()), 4), "exp_win": round(float(self.expw[mask].mean()), 4),
                "win_ae": b.ratio(d, mask, self.win, self.expw),
                "top3_rate": round(float(self.top3[mask].mean()), 4), "exp_top3": round(float(self.exp3[mask].mean()), 4),
                "top3_pt": b.ratio(d, mask, self.top3 - self.exp3, self.ones, 100.0),
                "win_roi": b.ratio(d, mask, self.win_ret, self.ones, 100.0),
                "place_roi": b.ratio(d, mask, self.place_ret, self.ones, 100.0)}

    def contrast(self, ma: np.ndarray, mb: np.ndarray) -> dict:
        b, d = self.boot, self.day
        return {"n": [int(ma.sum()), int(mb.sum())],
                "top3_pt": b.diff(d, ma, mb, self.top3 - self.exp3, self.ones, 100.0),
                "win_ae": b.diff(d, ma, mb, self.win, self.expw),
                "win_roi": b.diff(d, ma, mb, self.win_ret, self.ones, 100.0),
                "place_roi": b.diff(d, ma, mb, self.place_ret, self.ones, 100.0)}

    def report(self) -> dict:
        deb = self.debut
        out = {"all_debut": self.summary(deb), "experienced_same_races": self.summary(~deb),
               "bands": {k: self.summary(deb & (self.band == k)) for k in BANDS}}
        q5, q1 = deb & (self.band == "Q5"), deb & (self.band == "Q1")
        out["contrast_q5_q1"] = self.contrast(q5, q1)
        out["contrast_high_low"] = self.contrast(deb & (self.tier == "high"), deb & (self.tier == "low"))
        out["contrast_none_jp_vs_sold"] = self.contrast(deb & (self.band == "none_jp"), deb & np.isin(self.band, BANDS[:5]))
        out["cross_oband_tier"] = {f"{ob} | {t}": {k: v for k, v in self.summary(deb & (self.oband == ob) & (self.tier == t)).items()
                                                   if k in ("n", "top3_pt", "place_roi", "win_roi", "win_ae")}
                                   for ob, _ in ODDS_BANDS for t in ("low", "mid", "high", "none")}
        out["by_type"] = {ty: {k: {kk: vv for kk, vv in self.summary(deb & m & (self.band == k)).items()
                                   if kk in ("n", "pop_mean", "top3_pt", "win_roi", "place_roi")} for k in BANDS}
                          for ty, m in (("newcomer", self.newcomer), ("other", ~self.newcomer))}
        out["by_type_contrast_q5_q1"] = {ty: self.contrast(q5 & m, q1 & m) for ty, m in (("newcomer", self.newcomer), ("other", ~self.newcomer))}
        out["by_year_q5_q1_top3_pt"] = {}
        for y in sorted(set(self.year.tolist())):
            m = self.year == y
            c = self.boot.diff(self.day, q5 & m, q1 & m, self.top3 - self.exp3, self.ones, 100.0)
            out["by_year_q5_q1_top3_pt"][y] = {"n": [int((q5 & m).sum()), int((q1 & m).sum())], "v": c["v"] if c else None}
        return out


# ---- counts と run ------------------------------------------------------------------------------

def _prepare(results: bool):
    sales, hs_meta = load_hs()
    th = crop_thresholds(sales)
    sales_by = defaultdict(list)
    for s in sales:
        sales_by[s.hid].append(s)
    first = load_history(WINDOWS["M"][1])
    horses = load_horses()
    wins = {name: load_window(name, results) for name in WINDOWS}
    return sales, hs_meta, th, sales_by, first, horses, wins


def run_counts() -> dict:
    sales, hs_meta, th, sales_by, first, horses, wins = _prepare(results=False)
    out = {"made_at": datetime.now(JST).isoformat(timespec="seconds"), "head": git_head(), "hs": hs_meta,
           "hs_by_age": dict(Counter(s.age for s in sales)), "thresholds_man": {str(y): [round(v / 1e4) for v in t] for y, t in sorted(th.items())},
           "windows": {}}
    foreign_origins = Counter()
    for name, (races, meta) in wins.items():
        why, band_n, type_n, by_n, age_n = Counter(), Counter(), Counter(), Counter(), Counter()
        nc_runners = nc_debut = 0
        for r in races:
            st = starters(r)
            if len(st) < MIN_RUNNERS:
                why["few_runners"] += 1
                continue
            deb = debut_info(r, first, horses, sales_by, th, why)
            if r.newcomer:
                nc_runners += len(st)
                nc_debut += sum(1 for x in st.values() if is_debut(x["hid"], r.date, first))
            if not deb:
                why["no_debut_race"] += 1
                continue
            why["races_with_debut"] += 1
            for n, d in deb.items():
                band_n[d["band"]] += 1
                type_n["newcomer" if r.newcomer else "other"] += 1
                by_n[d["by"]] += 1
                if d["sale"]:
                    age_n[d["sale"].age] += 1
                if d["band"] == "foreign":
                    foreign_origins[horses[r.runners[n]["hid"]][1]] += 1
        out["windows"][name] = {"period": list(WINDOWS[name]), **meta, "reasons": dict(why), "debut_by_band": dict(band_n),
                                "debut_by_type": dict(type_n), "debut_by_birth_year": {str(k): v for k, v in sorted(by_n.items())},
                                "sale_age": {str(k): v for k, v in sorted(age_n.items())},
                                "newcomer_race_debut_share": round(nc_debut / nc_runners, 4) if nc_runners else None}
    out["foreign_origins"] = dict(foreign_origins.most_common())
    return out


def run_explore() -> dict:
    if JV_LOCK.exists():
        raise SystemExit(f"JV-Link の lock がある({JV_LOCK})。取得中なので keiba_jv_odds.db は開かない")
    fixed = json.loads(P37_MARKET.read_text(encoding="utf-8"))["market"]
    sales, hs_meta, th, sales_by, first, horses, wins = _prepare(results=True)
    out = {"made_at": datetime.now(JST).isoformat(timespec="seconds"), "head": git_head(), "hs": hs_meta, "market_fixed": fixed,
           "thresholds_man": {str(y): [round(v / 1e4) for v in t] for y, t in sorted(th.items())}, "windows": {}}
    for name, (races, meta) in wins.items():
        why = Counter()
        rows = {v: [] for v in VERSIONS}
        month, jv = None, None
        max_date = None
        for r in races:
            st = starters(r)
            if len(st) < MIN_RUNNERS:
                why["few_runners"] += 1
                continue
            deb = debut_info(r, first, horses, sales_by, th, why)
            if not deb:
                why["no_debut_race"] += 1
                continue
            if not r.has_pay:
                why["no_payout_rows"] += 1
                continue
            max_date = r.date
            fo = {n: float(x["odds"]) for n, x in st.items() if x["odds"] and x["odds"] > 0}
            if len(fo) >= MIN_RUNNERS:
                rows["final"] += race_rows(r, fo, deb, fixed)
            else:
                why["final_few"] += 1
            if r.date[:7] != month:
                if jv is not None:
                    jv.close()
                if JV_LOCK.exists():
                    raise SystemExit("読んでいる間に JV-Link の lock ができた。止める")
                jv, month = jdb.connect_ro(), r.date[:7]
            o10, reason = t10_odds(jv, r)
            if o10 is None:
                why[f"t10_{reason}"] += 1
                continue
            o10 = {n: v for n, v in o10.items() if n in st}  # 後で取り消した馬は外して割り直す
            if len(o10) < MIN_RUNNERS:
                why["t10_few"] += 1
                continue
            why["t10_ok"] += 1
            rows["t10"] += race_rows(r, o10, deb, fixed)
        if jv is not None:
            jv.close()
        if max_date and max_date > WINDOWS[name][1]:
            raise SystemExit(f"窓 {name} の上限より後の日付 {max_date} を読んだ")
        boot = Boot([x["date"] for v in VERSIONS for x in rows[v]])
        out["windows"][name] = {"period": list(WINDOWS[name]), **meta, "max_date_used": max_date, "reasons": dict(why),
                                "versions": {v: Table(rows[v], boot).report() for v in VERSIONS}}
    return out


def git_head() -> str:
    return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def dirty() -> bool:
    r = subprocess.run(["git", "status", "--porcelain", "--", str(THIS.relative_to(ROOT))], cwd=ROOT, capture_output=True, text=True)
    return bool(r.stdout.strip())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=("counts", "run"))
    a = ap.parse_args(argv)
    LOGS.mkdir(parents=True, exist_ok=True)
    if a.mode == "counts":
        res = run_counts()
        COUNTS.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    else:
        if OUT.exists():
            raise SystemExit(f"{OUT.name} がある(1 回だけ)")
        if dirty():
            raise SystemExit("このスクリプトに未コミットの変更がある。コミットしてから run")
        res = run_explore()
        OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in res.items() if k not in ("windows", "thresholds_man", "market_fixed")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
