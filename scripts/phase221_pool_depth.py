"""phase221 市場の深さ(発走 10 分前の単勝の売上)とレース番号で、市場の甘さは違うか(記述、Stage 1、α なし)。
設計 reports/phase221_pool_depth_design.md。

- 窓: 中央 2020-01-01〜2024-12-31(keiba_jv.db、sources.central_db("research")。研究方針 15.3 A6)。
- 発走前のオッズと売上: keiba_jv_odds.db の 0B41 区分 1 の as_of(発走予定 − 10 分、片側の窓 5 分)。
  売上はその時点の単勝票数の合計(win_sold、百円)。
- 市場の見込み: M-a(phase37 dev の固定の係数)。払戻は確定、1 点 100 円。区間は開催日のまとまりのブートストラップ(phase214 と同じ)。
- 読まない: 2025-01 以降。どの DB にも書かない。ネットワークなし。

  uv run python scripts/phase221_pool_depth.py counts   件数と売上の分位の境だけ(着順・払戻を読まない。何度でも)→ counts.json
  uv run python scripts/phase221_pool_depth.py run      1 回だけ(run.json があれば止まる。counts と件数が合わなければ止まる)→ run.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from jvodds import db as jdb  # noqa: E402
from keiba_ai import sources  # noqa: E402
from phase214_sale_price import (ALIVE_FLAGS, JST, JV_LOCK, MIN_RUNNERS, NOT_STARTED, P37_MARKET, T_MINUS, VALID_FINISH,  # noqa: E402
                                 WINDOW_MIN, Boot, _ro, market_probs, odds_band, ranks_of)

THIS = Path(__file__).resolve()
LOGS = ROOT / "reports" / "phase221_logs"
COUNTS, OUT = LOGS / "counts.json", LOGS / "run.json"
WINDOW = ("2020-01-01", "2024-12-31")
RN_GROUPS = (("1-3", 1, 3), ("4-6", 4, 6), ("7-9", 7, 9), ("10-11", 10, 11), ("12", 12, 12))
POP_GROUPS = (("1-3", 1, 3), ("4-7", 4, 7), ("8+", 8, 99))
ODDS_BANDS = ("<5", "5-9.9", "10-29.9", "30+")
POOL_BANDS = ("L", "M", "H")  # 年ごとの 3 分位(売上の小さい順)


@dataclass
class Race:
    rid: str
    date: str
    post: str | None
    rn: int
    track: str
    runners: dict = field(default_factory=dict)  # 馬番 → {ab, fin}
    win_pay: dict = field(default_factory=dict)
    place_pay: dict = field(default_factory=dict)
    has_pay: bool = False
    t10: dict | None = None  # 馬番 → 単勝(T−10 で生きていて、取消・除外でない馬)
    pool: int | None = None  # T−10 の単勝票数の合計(百円)


def _group(v: int, groups) -> str:
    for name, lo, hi in groups:
        if lo <= v <= hi:
            return name
    return groups[-1][0]


# ---- 読み込み ---------------------------------------------------------------------------------------

def load_races(results: bool) -> tuple[list[Race], dict, dict]:
    """results=False は着順・払戻を読まない(counts)。戻りは (レース, 出どころ, 日×場ごとの最終レースの番号)。"""
    d0, d1 = WINDOW
    ch = sources.central_db("research", until=d1)
    conn = _ro(ch.path)
    fin = "e.finish_position" if results else "NULL"
    rq = ("SELECT r.race_id, r.date, j.post_time, r.race_number, r.track_code FROM races r JOIN races_jv j ON j.race_id = r.race_id "
          "WHERE r.date BETWEEN ? AND ? AND r.surface IN ('芝', 'ダート')")
    races = {rid: Race(rid, d, post or None, int(rn or 0), str(tc)) for rid, d, post, rn, tc in conn.execute(rq, (d0, d1)).fetchall()}
    eq = (f"SELECT e.race_id, e.horse_number, j.abnormal, {fin} FROM entries e "
          "JOIN entries_jv j ON j.race_id = e.race_id AND j.horse_number = e.horse_number JOIN races r ON r.race_id = e.race_id "
          "WHERE r.date BETWEEN ? AND ?")
    for rid, num, ab, f in conn.execute(eq, (d0, d1)).fetchall():
        r = races.get(rid)
        if r is None or num is None:
            continue
        r.runners[int(num)] = {"ab": ab, "fin": f}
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
        raise SystemExit(f"窓の外の日付を読んだ({out[0].date}〜{out[-1].date})")
    last: dict[tuple[str, str], int] = {}
    for r in out:
        last[(r.date, r.track)] = max(last.get((r.date, r.track), 0), r.rn)
    return out, {"db": ch.record(), "races": len(out), "max_date": out[-1].date if out else None}, last


def starters(r: Race) -> set[int]:
    return {n for n, x in r.runners.items() if x["ab"] not in NOT_STARTED}


def fill_t10(jv, r: Race) -> str | None:
    """T−10 の単勝と売上を r に入れる。入らなければ理由。"""
    if not r.post or len(r.post) != 5:
        return "no_post"
    t = datetime.fromisoformat(f"{r.date}T{r.post}:00").replace(tzinfo=JST) - timedelta(minutes=T_MINUS)
    snap = jdb.as_of(jv, r.rid, t.isoformat(timespec="seconds"))
    if snap is None or datetime.fromisoformat(snap[0]) < t - timedelta(minutes=WINDOW_MIN):
        return "no_t10"
    st = starters(r)
    alive = {int(n): float(h["win"]) for n, h in snap[1].items()
             if h.get("win_flag") in ALIVE_FLAGS and h.get("win") is not None and h["win"] > 0 and int(n) in st}
    sold = [int(h["win_sold"]) for h in snap[1].values() if h.get("win_sold") is not None]
    if not sold or max(sold) <= 0:
        return "no_sold"
    if len(alive) < MIN_RUNNERS:
        return "t10_few"
    r.t10, r.pool = alive, max(sold)
    return None


def attach_t10(races: list[Race]) -> tuple[list[Race], Counter]:
    if JV_LOCK.exists():
        raise SystemExit(f"JV-Link の lock がある({JV_LOCK})。取得中なので keiba_jv_odds.db は開かない")
    why, ok = Counter(), []
    jv = jdb.connect_ro()
    try:
        for r in races:
            if len(starters(r)) < MIN_RUNNERS:
                why["few_runners"] += 1
                continue
            reason = fill_t10(jv, r)
            if reason:
                why[reason] += 1
                continue
            why["t10_ok"] += 1
            ok.append(r)
    finally:
        jv.close()
    return ok, why


def pool_borders(races: list[Race]) -> dict[str, list[float]]:
    """年ごとの売上の 3 分位の境(百円)。結果は読まない。"""
    by: dict[str, list[int]] = {}
    for r in races:
        by.setdefault(r.date[:4], []).append(r.pool)
    return {y: [float(v) for v in np.quantile(np.array(v), [1 / 3, 2 / 3])] for y, v in sorted(by.items())}


def pool_band(r: Race, borders: dict[str, list[float]]) -> str:
    b = borders[r.date[:4]]
    return "L" if r.pool <= b[0] else ("M" if r.pool <= b[1] else "H")


# ---- 行 ---------------------------------------------------------------------------------------------

def race_rows(r: Race, idx: int, fixed: dict, pb: str, is_last: bool) -> list[dict]:
    mk = market_probs(r.t10, fixed)
    rk = ranks_of(r.t10)
    rows = []
    for n, (q, ew, e3) in mk.items():
        x = r.runners[n]
        f = x["fin"] if (x["ab"] in VALID_FINISH and x["fin"] and x["fin"] > 0) else None
        rows.append({"date": r.date, "year": r.date[:4], "race": idx, "rng": _group(r.rn, RN_GROUPS), "last": is_last, "pool": pb,
                     "pop": rk[n], "popg": _group(rk[n], POP_GROUPS), "oband": odds_band(r.t10[n]), "odds": r.t10[n],
                     "expw": ew, "exp3": e3, "win": f == 1, "top3": f is not None and f <= 3,
                     "win_ret": r.win_pay.get(n, 0) / 100.0, "place_ret": r.place_pay.get(n, 0) / 100.0})
    return rows


class Boot2(Boot):
    def diff2(self, day_idx, pair1, pair2, num, den, scale: float = 1.0) -> dict | None:
        """(a1 − b1) − (a2 − b2)。穴バイアス(1〜3 番人気 − 8 番人気以下)の群の間の差に使う。"""
        s = [(self._sums(day_idx, m, num), self._sums(day_idx, m, den)) for m in (*pair1, *pair2)]
        if any(d.sum() <= 0 for _, d in s):
            return None
        with np.errstate(divide="ignore", invalid="ignore"):
            r = [(self.W @ n) / (self.W @ d) for n, d in s]
            bs = (r[0] - r[1]) - (r[2] - r[3])
        lo, hi = np.nanpercentile(bs, [2.5, 97.5])
        v = (s[0][0].sum() / s[0][1].sum() - s[1][0].sum() / s[1][1].sum()) - (s[2][0].sum() / s[2][1].sum() - s[3][0].sum() / s[3][1].sum())
        return {"v": round(float(v) * scale, 4), "ci95": [round(float(lo) * scale, 4), round(float(hi) * scale, 4)]}


class Table:
    def __init__(self, rows: list[dict], boot: Boot2):
        self.boot, self.n = boot, len(rows)
        col = lambda k, dt=float: np.array([r[k] for r in rows], dtype=dt)  # noqa: E731
        self.day = np.array([boot.pos[r["date"]] for r in rows], dtype=np.int64)
        self.race = col("race", np.int64)
        self.year, self.rng, self.pool, self.popg, self.oband = (np.array([r[k] for r in rows], dtype=object)
                                                                for k in ("year", "rng", "pool", "popg", "oband"))
        self.last = col("last", bool)
        self.pop, self.odds, self.expw, self.exp3 = col("pop"), col("odds"), col("expw"), col("exp3")
        self.win, self.top3, self.win_ret, self.place_ret = col("win"), col("top3"), col("win_ret"), col("place_ret")
        self.ones = np.ones(self.n)

    def summary(self, mask: np.ndarray, short: bool = False) -> dict:
        n = int(mask.sum())
        if n == 0:
            return {"n": 0}
        b, d = self.boot, self.day
        out = {"n": n, "races": int(len(set(self.race[mask].tolist()))),
               "top3_pt": b.ratio(d, mask, self.top3 - self.exp3, self.ones, 100.0),
               "win_roi": b.ratio(d, mask, self.win_ret, self.ones, 100.0),
               "place_roi": b.ratio(d, mask, self.place_ret, self.ones, 100.0)}
        if not short:
            out.update({"days": int(len(set(d[mask].tolist()))), "pop_mean": round(float(self.pop[mask].mean()), 2),
                        "odds_median": round(float(np.median(self.odds[mask])), 1),
                        "win_rate": round(float(self.win[mask].mean()), 4), "exp_win": round(float(self.expw[mask].mean()), 4),
                        "win_ae": b.ratio(d, mask, self.win, self.expw),
                        "top3_rate": round(float(self.top3[mask].mean()), 4), "exp_top3": round(float(self.exp3[mask].mean()), 4)})
        return out

    def bias(self, mask: np.ndarray) -> dict | None:
        """穴バイアス = 複勝の回収率(1〜3 番人気)− 複勝の回収率(8 番人気以下)、pt。"""
        return self.boot.diff(self.day, mask & (self.popg == "1-3"), mask & (self.popg == "8+"), self.place_ret, self.ones, 100.0)

    def group(self, mask: np.ndarray) -> dict:
        return {"all": self.summary(mask), "fav": self.summary(mask & (self.pop == 1)),
                "pop": {g: self.summary(mask & (self.popg == g)) for g, _, _ in POP_GROUPS},
                "oband": {b: self.summary(mask & (self.oband == b), short=True) for b in ODDS_BANDS},
                "bias_pt": self.bias(mask)}

    def contrast(self, ma: np.ndarray, mb: np.ndarray) -> dict:
        b, d = self.boot, self.day
        parts = {"all": (ma, mb), "fav": (ma & (self.pop == 1), mb & (self.pop == 1))}
        parts.update({f"pop_{g}": (ma & (self.popg == g), mb & (self.popg == g)) for g, _, _ in POP_GROUPS})
        parts.update({f"oband_{o}": (ma & (self.oband == o), mb & (self.oband == o)) for o in ODDS_BANDS})
        out = {k: {"n": [int(x.sum()), int(y.sum())],
                   "top3_pt": b.diff(d, x, y, self.top3 - self.exp3, self.ones, 100.0),
                   "win_roi": b.diff(d, x, y, self.win_ret, self.ones, 100.0),
                   "place_roi": b.diff(d, x, y, self.place_ret, self.ones, 100.0)} for k, (x, y) in parts.items()}
        out["bias_pt"] = b.diff2(d, (ma & (self.popg == "1-3"), ma & (self.popg == "8+")),
                                 (mb & (self.popg == "1-3"), mb & (self.popg == "8+")), self.place_ret, self.ones, 100.0)
        return out

    def report(self) -> dict:
        out = {"all": self.group(np.ones(self.n, dtype=bool)),
               "by_pool": {p: self.group(self.pool == p) for p in POOL_BANDS},
               "by_rn": {g: self.group(self.rng == g) for g, _, _ in RN_GROUPS},
               "last": {"last": self.group(self.last), "other": self.group(~self.last)},
               "contrast": {"pool_H_vs_L": self.contrast(self.pool == "H", self.pool == "L"),
                            "pool_M_vs_L": self.contrast(self.pool == "M", self.pool == "L"),
                            "last_vs_other": self.contrast(self.last, ~self.last),
                            "rn_12_vs_1-3": self.contrast(self.rng == "12", self.rng == "1-3")}}
        out["cross_rn_pool"] = {f"{g} | {p}": {k: self.summary((self.rng == g) & (self.pool == p) & (self.popg == k), short=True)
                                              for k in ("1-3", "8+")} for g, _, _ in RN_GROUPS for p in POOL_BANDS}
        out["by_year"] = {}
        for y in sorted(set(self.year.tolist())):
            m = self.year == y
            c1 = self.boot.diff(self.day, m & (self.pool == "H") & (self.pop == 1), m & (self.pool == "L") & (self.pop == 1),
                                self.place_ret, self.ones, 100.0)
            c2 = self.boot.diff2(self.day, (m & (self.pool == "H") & (self.popg == "1-3"), m & (self.pool == "H") & (self.popg == "8+")),
                                 (m & (self.pool == "L") & (self.popg == "1-3"), m & (self.pool == "L") & (self.popg == "8+")),
                                 self.place_ret, self.ones, 100.0)
            c3 = self.boot.diff(self.day, m & self.last & (self.pop == 1), m & ~self.last & (self.pop == 1), self.place_ret, self.ones, 100.0)
            out["by_year"][y] = {"n": int(m.sum()), "fav_place_roi_H_vs_L": c1["v"] if c1 else None,
                                 "bias_pt_H_vs_L": c2["v"] if c2 else None, "fav_place_roi_last_vs_other": c3["v"] if c3 else None}
        return out


# ---- counts と run ------------------------------------------------------------------------------

def _common(results: bool):
    races, meta, last = load_races(results)
    ok, why = attach_t10(races)
    borders = pool_borders(ok)
    return races, meta, last, ok, why, borders


def _counts_body(meta, last, ok, why, borders) -> dict:
    pools = {p: [] for p in POOL_BANDS}
    rn_n, last_n, by_year = Counter(), Counter(), Counter()
    for r in ok:
        pools[pool_band(r, borders)].append(r.pool)
        rn_n[_group(r.rn, RN_GROUPS)] += 1
        last_n["last" if r.rn == last[(r.date, r.track)] else "other"] += 1
        by_year[r.date[:4]] += 1
    return {**meta, "reasons": dict(why), "target_races": len(ok), "by_year": dict(sorted(by_year.items())),
            "pool_borders_man": {y: [round(v / 100, 1) for v in b] for y, b in borders.items()},  # 百円 → 万円
            "pool_median_man": {p: (round(float(np.median(v)) / 100, 1) if v else None) for p, v in pools.items()},
            "by_rn": {g: rn_n.get(g, 0) for g, _, _ in RN_GROUPS}, "last": dict(last_n),
            "last_rn_values": dict(Counter(v for v in last.values()).most_common())}


def run_counts() -> dict:
    races, meta, last, ok, why, borders = _common(results=False)
    return {"made_at": datetime.now(JST).isoformat(timespec="seconds"), "head": git_head(), "window": list(WINDOW),
            **_counts_body(meta, last, ok, why, borders)}


def run_explore() -> dict:
    fixed = json.loads(P37_MARKET.read_text(encoding="utf-8"))["market"]
    races, meta, last, ok, why, borders = _common(results=True)
    body = _counts_body(meta, last, ok, why, borders)
    prev = json.loads(COUNTS.read_text(encoding="utf-8")) if COUNTS.exists() else None
    if prev is None or prev["target_races"] != body["target_races"] or prev["pool_borders_man"] != body["pool_borders_man"]:
        raise SystemExit("counts.json が無いか、対象のレース数・売上の境が counts と合わない(先に counts を取り直す)")
    rows, no_pay = [], 0
    for i, r in enumerate(ok):
        if not r.has_pay:
            no_pay += 1
            continue
        rows += race_rows(r, i, fixed, pool_band(r, borders), r.rn == last[(r.date, r.track)])
    boot = Boot2([x["date"] for x in rows])
    return {"made_at": datetime.now(JST).isoformat(timespec="seconds"), "head": git_head(), "window": list(WINDOW), "market_fixed": fixed,
            **body, "no_payout_rows": no_pay, "rows": len(rows), "report": Table(rows, boot).report()}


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
        print(json.dumps(res, ensure_ascii=False))
    else:
        if OUT.exists():
            raise SystemExit(f"{OUT.name} がある(1 回だけ)")
        if dirty():
            raise SystemExit("このスクリプトに未コミットの変更がある。コミットしてから run")
        res = run_explore()
        text = json.dumps(res, ensure_ascii=False, indent=1)
        OUT.write_text(text, encoding="utf-8")
        print(json.dumps({k: v for k, v in res.items() if k not in ("report", "market_fixed")}, ensure_ascii=False))
        print("run.json sha256", hashlib.sha256(text.encode("utf-8")).hexdigest()[:12])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
