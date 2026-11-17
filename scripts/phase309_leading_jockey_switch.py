"""phase309 リーディング騎手で連対した馬の乗り替わり(設計 reports/phase309_leading_jockey_switch_design.md)。

記述(研究方針 15.3 A2)。検定なし。中央 2020〜2024(keiba_jv.db)、地方 2023-10〜2026-06(帯広を除く)。
前走 1〜2 着の馬の今回を、前走の騎手がリーディング(地方 = 前走の場の前 365 日の勝ち数 1〜2 位、中央 = 全国の上位 5 人)か
× 今回が乗り替わりか継続か の 4 つの群に分け、3着内の超過(実際 − 見込み − 人気の帯の平均)を比べる。

使い方:
  uv run python scripts/phase309_leading_jockey_switch.py counts   # 群の件数だけ(オッズ・払戻を読まない)
  uv run python scripts/phase309_leading_jockey_switch.py run      # 1 回だけ(run.json があれば止まる)
"""
from __future__ import annotations

import argparse
import hashlib
from bisect import bisect_left
import json
import subprocess
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date as Date, datetime, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from db_window_nar import load_window_nar  # noqa: E402
from keiba_ai import sources  # noqa: E402
from nar_jockey_track import TRACK, harville_top3  # noqa: E402
from phase214_sale_price import JST, MIN_RUNNERS, NOT_STARTED, P37_MARKET, VALID_FINISH, Boot, _ro, market_probs, ranks_of  # noqa: E402
from phase274_trainer_jockey import BAND_NAMES, band_of, clean_name, nar_market, nar_trainer_keys  # noqa: E402

THIS = Path(__file__).resolve()
DEPS = ("scripts/phase274_trainer_jockey.py", "scripts/phase214_sale_price.py", "scripts/nar_jockey_track.py",
        "scripts/db_window_nar.py", "scripts/db_window.py")
LOGS = ROOT / "reports" / "phase309_logs"
COUNTS, OUT, TABLES_MD = LOGS / "counts.json", LOGS / "run.json", LOGS / "tables.md"
LOOKBACK_DAYS = 365
MIN_GROUP = 100  # 群がこれ未満なら値を出さず件数だけ
SPEC = {
    "jra": {"window": ("2020-01-01", "2024-12-31"), "lead_from": "2021-01-01", "lead_rank": 5, "new_top": 20, "half": "2023-01-01"},
    "nar": {"window": ("2023-10-01", "2026-06-30"), "lead_from": "2024-10-01", "lead_rank": 2, "new_top": 5, "half": "2025-09-01"},
}
EXAMPLE_NAMES = ("矢野貴之",)
NO_RANK = 10 ** 6


@dataclass
class Rides:
    """1 行 = 1 騎乗(取消・除外を除く)。配列はどれも同じ長さ。"""
    date: np.ndarray     # 'YYYY-MM-DD'
    race: np.ndarray
    horse: np.ndarray    # '' = 不明
    trainer: np.ndarray  # '' = 不明
    jockey: np.ndarray   # '' = 不明
    scope: np.ndarray    # リーディングを数える範囲(地方 = 場コード、中央 = '' で全国)
    klass: np.ndarray    # 人気の帯をそろえるマス(中央 flat/special、地方 場コード)
    big: np.ndarray      # 5 頭以上のレース
    fin: np.ndarray      # 着順(0 = 着外・中止・不明)
    band: np.ndarray     # 人気の帯 0〜3(counts では 0)
    e3: np.ndarray       # 3着内の見込み(nan = 無い)
    ew: np.ndarray
    wret: np.ndarray     # 単勝の払戻 ÷ 100(nan = 払戻の行の無いレース)
    pret: np.ndarray
    names: dict = field(default_factory=dict)  # 騎手 ID → 名前


# ---- 部品(作り物の行でテストする) ---------------------------------------------------------------------

def check_window(dates, window: tuple[str, str], label: str) -> None:
    """読んだ日付が窓の外なら止める(中央の 2025 年以降・地方の取り置きを読まない)。"""
    if len(dates) and (min(dates) < window[0] or max(dates) > window[1]):
        raise SystemExit(f"{label}: 窓の外の日付を読んだ({min(dates)}〜{max(dates)})")


def prev_index(horse, date, race) -> np.ndarray:
    """同じ馬の直前の走り(今回より前)の行番号。前走なし・馬が不明は -1。"""
    order = np.lexsort((np.asarray(race), np.asarray(date)))
    last: dict[str, int] = {}
    out = np.full(len(horse), -1, dtype=np.int64)
    for i in order:
        h = horse[i]
        if not h:
            continue
        if h in last:
            out[i] = last[h]
        last[h] = int(i)
    return out


def rank_table(win_dates, win_scopes, win_jockeys, queries, lookback: int = LOOKBACK_DAYS) -> dict:
    """(範囲, 日) ごとに、その日より前 lookback 日(日 − lookback 以上、日 未満)の勝ち数の順位 {騎手: 順位}。
    順位は 1 + 自分より勝ち数の多い騎手の数(同数は同じ順位)。勝ちの無い騎手は載らない。"""
    by_scope: dict[str, list] = defaultdict(list)
    for d, s, j in zip(win_dates, win_scopes, win_jockeys):
        if j:
            by_scope[s].append((d, j))
    q_by_scope: dict[str, set] = defaultdict(set)
    for s, d in queries:
        q_by_scope[s].add(d)
    out: dict = {}
    for s, qs in q_by_scope.items():
        wins = sorted(by_scope.get(s, []))
        cnt: Counter = Counter()
        hi = lo = 0
        for d in sorted(qs):
            lower = (Date.fromisoformat(d) - timedelta(days=lookback)).isoformat()
            while hi < len(wins) and wins[hi][0] < d:
                cnt[wins[hi][1]] += 1
                hi += 1
            while lo < hi and wins[lo][0] < lower:
                cnt[wins[lo][1]] -= 1
                if cnt[wins[lo][1]] == 0:
                    del cnt[wins[lo][1]]
                lo += 1
            neg = sorted(-v for v in cnt.values())
            out[(s, d)] = {j: 1 + bisect_left(neg, -c) for j, c in cnt.items()}
    return out


def other_horse_flag(race, jockey, prev_jockey) -> np.ndarray:
    """前走の騎手が今回のレースで別の馬に乗っているか(乗り替わりの行だけ True になりうる)。"""
    riders: dict[str, set] = defaultdict(set)
    for r, j in zip(race, jockey):
        if j:
            riders[r].add(j)
    return np.array([bool(pj) and pj != j and pj in riders[r] for r, j, pj in zip(race, jockey, prev_jockey)], dtype=bool)


# ---- 読み込み -------------------------------------------------------------------------------------------

def _to_rides(rows: list[tuple], names: dict) -> Rides:
    col = lambda i, t: np.array([r[i] for r in rows], dtype=t)  # noqa: E731
    return Rides(col(0, object), col(1, object), col(2, object), col(3, object), col(4, object), col(5, object), col(6, object),
                 col(7, bool), col(8, np.int64), col(9, np.int64), col(10, float), col(11, float), col(12, float), col(13, float), names)


def load_jra(results: bool) -> tuple[Rides, dict]:
    """results=False はオッズ・払戻を読まない(着順はリーディングと前走の連対を決めるのに読む)。"""
    window = SPEC["jra"]["window"]
    ch = sources.central_db("research", until=window[1])
    conn = _ro(ch.path)
    races = {rid: (d, "flat" if not (g or "").strip() else "special") for rid, d, g in conn.execute(
        "SELECT r.race_id, r.date, j.grade_code FROM races r JOIN races_jv j ON j.race_id = r.race_id "
        "WHERE r.date BETWEEN ? AND ? AND r.surface IN ('芝', 'ダート')", window).fetchall()}
    odds_col = "e.win_odds" if results else "NULL"
    ents = conn.execute(
        f"SELECT e.race_id, e.horse_number, e.horse_id, e.jockey_id, e.jockey_name, j.trainer_code, j.abnormal, e.finish_position, {odds_col} "
        "FROM entries e JOIN entries_jv j ON j.race_id = e.race_id AND j.horse_number = e.horse_number "
        "JOIN races r ON r.race_id = e.race_id WHERE r.date BETWEEN ? AND ?", window).fetchall()
    pays: dict[str, dict] = defaultdict(lambda: {"単勝": {}, "複勝": {}})
    if results:
        for rid, bt, comb, yen in conn.execute(
                "SELECT p.race_id, p.bet_type, p.combination, p.payout_yen FROM payouts p JOIN races r ON r.race_id = p.race_id "
                "WHERE r.date BETWEEN ? AND ? AND p.bet_type IN ('単勝', '複勝')", window).fetchall():
            if rid in races and str(comb).strip().isdigit():
                pays[rid][bt][int(comb)] = pays[rid][bt].get(int(comb), 0) + int(yen or 0)
    conn.close()
    check_window([d for d, _ in races.values()], window, "中央")
    by_race: dict[str, list] = defaultdict(list)
    for e in ents:
        if e[0] in races and e[1] is not None and e[6] not in NOT_STARTED and (not results or (e[8] and e[8] > 0)):
            by_race[e[0]].append(e)
    fixed = json.loads(P37_MARKET.read_text(encoding="utf-8"))["market"] if results else None
    jn: dict[str, Counter] = defaultdict(Counter)
    rows = []
    for rid in sorted(by_race, key=lambda x: (races[x][0], x)):
        v = by_race[rid]
        d, klass = races[rid]
        big = len(v) >= MIN_RUNNERS
        mk = rk = None
        if results and big:
            odds = {int(e[1]): float(e[8]) for e in v}
            mk, rk = market_probs(odds, fixed), ranks_of(odds)
        has = results and bool(pays[rid]["単勝"]) and bool(pays[rid]["複勝"])
        for e in v:
            num, jid = int(e[1]), str(e[3] or "").strip()
            fin = int(e[7]) if (e[6] in VALID_FINISH and e[7] and e[7] > 0) else 0
            if jid:
                jn[jid][clean_name(e[4])] += 1
            e3 = ew = np.nan
            band = 0
            if mk is not None:
                _, ew, e3 = mk[num]
                band = band_of(rk[num])
            rows.append((d, rid, e[2] or "", str(e[5] or "").strip(), jid, "", klass, big, fin, band, e3, ew,
                         pays[rid]["単勝"].get(num, 0) / 100.0 if has else np.nan, pays[rid]["複勝"].get(num, 0) / 100.0 if has else np.nan))
    src = {"db": ch.record(), "races": len(by_race), "max_date": max(d for d, _ in races.values()) if races else None}
    if results:
        src["market"] = "M-a(phase37 dev の固定の係数)"
    return _to_rides(rows, {k: c.most_common(1)[0][0] for k, c in jn.items()}), src


def load_nar(results: bool) -> tuple[Rides, dict]:
    """results=False はオッズ・払戻を読まない(取消・除外を含む数になる)。"""
    window = SPEC["nar"]["window"]
    tables = {"races": "race_id, date, track_code",
              "entries": "race_id, horse_id, horse_number, jockey_id, jockey_name, trainer_name, affiliation, finish_position"
                         + (", win_odds" if results else ""),
              "payouts": "race_id, bet_type" + (", combination, payout_yen" if results else "")}
    conn = load_window_nar(*window, tables=tables)
    races = {rid: (d, str(tc)) for rid, d, tc in conn.execute("SELECT race_id, date, track_code FROM races") if str(tc) in TRACK}
    sel = "win_odds" if results else "NULL"
    ents = conn.execute(f"SELECT race_id, horse_number, horse_id, jockey_id, jockey_name, trainer_name, affiliation, finish_position, {sel} "
                        "FROM entries").fetchall()
    pays: dict[str, dict] = defaultdict(lambda: {"単勝": {}, "複勝": {}})
    if results:
        for rid, bt, comb, yen in conn.execute("SELECT race_id, bet_type, combination, payout_yen FROM payouts WHERE bet_type IN ('単勝', '複勝')"):
            if rid in races and str(comb).strip().isdigit():
                pays[rid][bt][int(comb)] = pays[rid][bt].get(int(comb), 0) + int(yen or 0)
    conn.close()
    check_window([d for d, _ in races.values()], window, "地方")
    ents = [e for e in ents if e[0] in races and e[1] is not None and (not results or (e[8] and e[8] > 0))]
    tkeys = nar_trainer_keys([e[5] or "" for e in ents], [e[6] for e in ents])
    by_race: dict[str, list] = defaultdict(list)
    for e, tk in zip(ents, tkeys):
        by_race[e[0]].append((e, tk if (e[5] or "") else ""))
    jn: dict[str, Counter] = defaultdict(Counter)
    rows, mi, track, hcb, qs, h3s, t3, w1 = [], [], [], [], [], [], [], []
    for rid in sorted(by_race, key=lambda x: (races[x][0], x)):
        v = by_race[rid]
        d, tc = races[rid]
        big = len(v) >= MIN_RUNNERS
        has = results and bool(pays[rid]["単勝"]) and bool(pays[rid]["複勝"])
        q = h3 = rk = None
        if results and big:
            odds = {int(e[1]): float(e[8]) for e, _ in v}
            inv = np.array([1.0 / odds[int(e[1])] for e, _ in v])
            q = inv / inv.sum()
            h3 = harville_top3(q)
            rk = ranks_of(odds)
        hc = 0 if len(v) <= 7 else 1 if len(v) <= 11 else 2
        for k, (e, tk) in enumerate(v):
            num, jid = int(e[1]), str(e[3] or "").strip()
            fin = int(e[7]) if (e[7] and e[7] > 0) else 0
            if jid:
                jn[jid][clean_name(e[4])] += 1
            if q is not None:
                mi.append(len(rows))
                track.append(tc)
                hcb.append(hc)
                qs.append(q[k])
                h3s.append(h3[k])
                t3.append(float(0 < fin <= 3))
                w1.append(float(fin == 1))
            rows.append([d, rid, e[2] or "", tk, jid, tc, tc, big, fin, band_of(rk[num]) if rk else 0, np.nan, np.nan,
                         pays[rid]["単勝"].get(num, 0) / 100.0 if has else np.nan, pays[rid]["複勝"].get(num, 0) / 100.0 if has else np.nan])
    if mi:
        e3, ew = nar_market(np.array(track, dtype=object), np.array(hcb), np.array(qs), np.array(h3s), np.array(t3), np.array(w1),
                            np.zeros(len(mi), dtype=np.int64))
        for i, a, b in zip(mi, e3, ew):
            rows[i][10], rows[i][11] = float(a), float(b)
    src = {"db": "keiba_nar.db(load_window_nar)", "races": len(by_race), "max_date": max(d for d, _ in races.values()) if races else None}
    if results:
        src["market"] = "phase189 の形(Harville → 場 × 頭数の区分つきのロジスティック。場ごとに窓の全体で当てる)"
    return _to_rides([tuple(r) for r in rows], {k: c.most_common(1)[0][0] for k, c in jn.items()}), src


# ---- 群 -------------------------------------------------------------------------------------------------

@dataclass
class Groups:
    unit: np.ndarray       # 前走 1〜2 着の今回(両方 5 頭以上、前走がリーディングの決まる日以降、騎手・調教師が分かる)
    lead: np.ndarray       # 前走の騎手がリーディング
    lead1: np.ndarray      # 前走の騎手が 1 位
    switch: np.ndarray     # 今回は乗り替わり
    same_tr: np.ndarray    # 前走と同じ調教師
    other_horse: np.ndarray
    new_top: np.ndarray    # 今回の騎手もリーディング級
    same_track: np.ndarray
    second: np.ndarray     # 今回の日が後半
    prev: np.ndarray
    prev_rank: np.ndarray


def make_groups(R: Rides, spec: dict, results: bool) -> Groups:
    n = len(R.date)
    prev = prev_index(R.horse, R.date, R.race)
    has_prev = prev >= 0
    p = np.where(has_prev, prev, 0)
    unit = (has_prev & R.big & R.big[p] & ((R.fin[p] == 1) | (R.fin[p] == 2)) & (R.date[p] >= spec["lead_from"])
            & (R.jockey != "") & (R.jockey[p] != "") & (R.trainer != "") & (R.trainer[p] != ""))
    if results:
        unit &= ~np.isnan(R.e3)
    won = R.fin == 1
    queries = {(R.scope[i], R.date[i]) for i in np.flatnonzero(unit)} | {(R.scope[p[i]], R.date[p[i]]) for i in np.flatnonzero(unit)}
    ranks = rank_table(R.date[won], R.scope[won], R.jockey[won], queries)
    prev_rank = np.full(n, NO_RANK, dtype=np.int64)
    new_rank = np.full(n, NO_RANK, dtype=np.int64)
    for i in np.flatnonzero(unit):
        j = p[i]
        prev_rank[i] = ranks[(R.scope[j], R.date[j])].get(R.jockey[j], NO_RANK)
        new_rank[i] = ranks[(R.scope[i], R.date[i])].get(R.jockey[i], NO_RANK)
    prev_j = np.where(has_prev, R.jockey[p], "")
    return Groups(unit=unit, lead=unit & (prev_rank <= spec["lead_rank"]), lead1=unit & (prev_rank <= 1),
                  switch=unit & (R.jockey != prev_j), same_tr=unit & (R.trainer == R.trainer[p]),
                  other_horse=unit & other_horse_flag(R.race, R.jockey, prev_j), new_top=unit & (new_rank <= spec["new_top"]),
                  same_track=unit & (R.klass == R.klass[p]), second=unit & (R.date >= spec["half"]),
                  prev=np.where(has_prev, prev, -1), prev_rank=prev_rank)


def four(G: Groups, base) -> dict[str, np.ndarray]:
    """base の中の 4 つの群。"""
    return {"LS": base & G.lead & G.switch, "LK": base & G.lead & ~G.switch,
            "NS": base & ~G.lead & G.switch, "NK": base & ~G.lead & ~G.switch}


def count_groups(G: Groups, nar: bool) -> dict:
    main = G.unit & G.same_tr
    c = {k: int(v.sum()) for k, v in four(G, main).items()}
    ls = main & G.lead & G.switch
    out = {"units": int(G.unit.sum()), "same_trainer": int(main.sum()), "main": c,
           "split_a": {"other_horse": int((ls & G.other_horse).sum()), "not": int((ls & ~G.other_horse).sum())},
           "split_b": {"new_top": int((ls & G.new_top).sum()), "other": int((ls & ~G.new_top).sum())},
           "transfer": {k: int(v.sum()) for k, v in four(G, G.unit & ~G.same_tr).items()},
           "halves": {h: {k: int(v.sum()) for k, v in four(G, main & (G.second if h == "second" else ~G.second)).items()} for h in ("first", "second")},
           "narrow_rank1": {"LS": int((main & G.lead1 & G.switch).sum()), "LK": int((main & G.lead1 & ~G.switch).sum())}}
    if nar:
        out["same_track"] = {k: int(v.sum()) for k, v in four(G, main & G.same_track).items()}
    return out


# ---- 集計 -----------------------------------------------------------------------------------------------

class Ctx:
    """マスの平均を引いた値とブートストラップ。"""

    def __init__(self, R: Rides):
        self.R = R
        ok = R.big & ~np.isnan(R.e3)
        self.ok = ok
        ku, kc = np.unique(R.klass, return_inverse=True)
        self.cell = kc.astype(np.int64) * len(BAND_NAMES) + R.band
        top3 = ((R.fin >= 1) & (R.fin <= 3)).astype(float)
        win = (R.fin == 1).astype(float)
        self.top3, self.win, self.top2 = top3, win, ((R.fin >= 1) & (R.fin <= 2)).astype(float)
        e3, ew = np.nan_to_num(R.e3), np.nan_to_num(R.ew)
        self.paid = ok & ~np.isnan(R.wret) & ~np.isnan(R.pret)
        self.r3 = np.where(ok, top3 - e3 - self._cell_mean(top3 - e3, ok), 0.0)
        self.rw = np.where(ok, win - ew - self._cell_mean(win - ew, ok), 0.0)
        wr, pr = np.where(self.paid, R.wret, 0.0), np.where(self.paid, R.pret, 0.0)
        self.wd = wr - self._cell_mean(wr, self.paid)
        self.pd = pr - self._cell_mean(pr, self.paid)
        self.ones = np.ones(len(R.date))
        self.boot = Boot(sorted(set(R.date[ok].tolist())))
        self.day = np.array([self.boot.pos.get(d, 0) for d in R.date], dtype=np.int64)

    def _cell_mean(self, v, use) -> np.ndarray:
        size = int(self.cell.max()) + 1
        cnt = np.bincount(self.cell[use], minlength=size)
        s = np.bincount(self.cell[use], weights=v[use], minlength=size)
        return (s / np.maximum(cnt, 1))[self.cell]

    def evaluate(self, mask) -> dict:
        R, n = self.R, int(mask.sum())
        if n < MIN_GROUP:
            return {"n": n, "measurable": False}
        mp = mask & self.paid
        b, d = self.boot, self.day
        out = {"n": n, "win": round(float(self.win[mask].mean()), 4), "top2": round(float(self.top2[mask].mean()), 4),
               "top3": round(float(self.top3[mask].mean()), 4), "exp3": round(float(R.e3[mask].mean()), 4),
               "expw": round(float(R.ew[mask].mean()), 4),
               "band_share": [round(float((R.band[mask] == k).mean()), 3) for k in range(len(BAND_NAMES))],
               "ex3": b.ratio(d, mask, self.r3, self.ones, 100.0), "exw": b.ratio(d, mask, self.rw, self.ones, 100.0)}
        if mp.any():
            out.update({"paid": int(mp.sum()), "win_roi": round(float(R.wret[mp].mean()) * 100, 1),
                        "place_roi": round(float(R.pret[mp].mean()) * 100, 1),
                        "win_roi_diff": b.ratio(d, mp, self.wd, self.ones, 100.0), "place_roi_diff": b.ratio(d, mp, self.pd, self.ones, 100.0)})
        return out

    def diff(self, a, b_) -> dict:
        na, nb = int(a.sum()), int(b_.sum())
        if min(na, nb) < MIN_GROUP:
            return {"n": [na, nb], "measurable": False}
        b, d = self.boot, self.day
        return {"n": [na, nb], "ex3": b.diff(d, a, b_, self.r3, self.ones, 100.0), "exw": b.diff(d, a, b_, self.rw, self.ones, 100.0),
                "top3_raw": b.diff(d, a, b_, self.top3, self.ones, 100.0), "top2_raw": b.diff(d, a, b_, self.top2, self.ones, 100.0)}

    def did(self, a, b_, c, e) -> dict:
        """(a − b) − (c − e) の 3着内の超過(同じ重みのブートストラップ)。"""
        ns = [int(m.sum()) for m in (a, b_, c, e)]
        if min(ns) < MIN_GROUP:
            return {"n": ns, "measurable": False}
        W = self.boot.W
        sums = [(np.bincount(self.day[m], weights=self.r3[m], minlength=W.shape[1]), np.bincount(self.day[m], minlength=W.shape[1]).astype(float))
                for m in (a, b_, c, e)]
        with np.errstate(divide="ignore", invalid="ignore"):
            bs = [(W @ s) / (W @ k) for s, k in sums]
        rep = (bs[0] - bs[1]) - (bs[2] - bs[3])
        pt = [s.sum() / k.sum() for s, k in sums]
        lo, hi = np.nanpercentile(rep, [2.5, 97.5])
        return {"n": ns, "ex3": {"v": round(float((pt[0] - pt[1]) - (pt[2] - pt[3])) * 100, 4), "ci95": [round(float(lo) * 100, 4), round(float(hi) * 100, 4)]}}


def leader_list(C: Ctx, G: Groups, nar: bool) -> list[dict]:
    """リーディングになった騎手ごと(地方は場 × 騎手)の L-S・L-K。読みに使わない(後から並べた物)。"""
    R = C.R
    idx = np.flatnonzero(G.unit & G.same_tr & G.lead)
    groups: dict[tuple, list] = defaultdict(list)
    for i in idx:
        j = G.prev[i]
        groups[(R.scope[j], R.jockey[j])].append(i)
    out = []
    for (sc, jid), ii in groups.items():
        ii = np.array(ii)
        row = {"track": TRACK.get(sc, "") if nar else "", "jockey": R.names.get(jid, jid)}
        for g, mm in (("LS", ii[G.switch[ii]]), ("LK", ii[~G.switch[ii]])):
            n = len(mm)
            if n:
                var = (R.e3[mm] * (1 - R.e3[mm])).sum()
                row[g] = {"n": n, "top3": round(float(C.top3[mm].mean()), 3), "exp3": round(float(R.e3[mm].mean()), 3),
                          "ex3": round(float(C.r3[mm].mean()) * 100, 1), "se": round(float(np.sqrt(var) / n) * 100, 1)}
        out.append(row)
    return sorted(out, key=lambda r: -(r.get("LS", {}).get("n", 0) + r.get("LK", {}).get("n", 0)))


def example_rows(C: Ctx, G: Groups) -> dict:
    """ユーザーの例(矢野貴之): リーディングかどうかを問わず「前走でその騎手が乗って連対」の今回。"""
    R = C.R
    p = np.where(G.prev >= 0, G.prev, 0)
    out = {}
    for name in EXAMPLE_NAMES:
        ids = [k for k, v in R.names.items() if v == name]
        m = G.unit & G.same_tr & np.isin(R.jockey[p], ids)
        out[name] = {"ids": ids, "all": {"S": C.evaluate(m & G.switch), "K": C.evaluate(m & ~G.switch)},
                     "as_leader": {"S": C.evaluate(m & G.lead & G.switch), "K": C.evaluate(m & G.lead & ~G.switch)}}
    return out


def analyze(R: Rides, nar: bool) -> dict:
    spec = SPEC["nar" if nar else "jra"]
    G = make_groups(R, spec, results=True)
    C = Ctx(R)
    main = G.unit & G.same_tr
    g = four(G, main)
    ls = g["LS"]
    res = {"counts": count_groups(G, nar), "cells": {k: C.evaluate(v) for k, v in g.items()},
           "head1_LS_minus_LK": C.diff(g["LS"], g["LK"]),
           "head2_did": C.did(g["LS"], g["LK"], g["NS"], g["NK"]),
           "N_S_minus_N_K": C.diff(g["NS"], g["NK"]),
           "split_a": {"other_horse": {**C.evaluate(ls & G.other_horse), "vs_LK": C.diff(ls & G.other_horse, g["LK"])},
                       "not": {**C.evaluate(ls & ~G.other_horse), "vs_LK": C.diff(ls & ~G.other_horse, g["LK"])}},
           "split_b": {"new_top": {**C.evaluate(ls & G.new_top), "vs_LK": C.diff(ls & G.new_top, g["LK"])},
                       "other": {**C.evaluate(ls & ~G.new_top), "vs_LK": C.diff(ls & ~G.new_top, g["LK"])}}}
    t = four(G, G.unit & ~G.same_tr)
    res["transfer"] = {"LS": C.evaluate(t["LS"]), "LK": C.evaluate(t["LK"]), "diff": C.diff(t["LS"], t["LK"])}
    res["halves"] = {}
    for h, hm in (("first", ~G.second), ("second", G.second)):
        q = four(G, main & hm)
        res["halves"][h] = C.diff(q["LS"], q["LK"])
    res["narrow_rank1"] = C.diff(main & G.lead1 & G.switch, main & G.lead1 & ~G.switch)
    if nar:
        q = four(G, main & G.same_track)
        res["same_track"] = C.diff(q["LS"], q["LK"])
    res["all_units_top2"] = round(float(C.top2[main].mean()), 4) if main.any() else None
    res["leaders"] = leader_list(C, G, nar)
    if nar:
        res["examples"] = example_rows(C, G)
    return res


# ---- 表 -------------------------------------------------------------------------------------------------

def _ci(d: dict | None) -> str:
    if not d:
        return "—"
    return f"{d['v']:+.1f} [{d['ci95'][0]:+.1f}, {d['ci95'][1]:+.1f}]"


def _cell(name: str, c: dict) -> str:
    if not c.get("measurable", True):
        return f"| {name} | {c['n']} | (100 未満) | | | | | |"
    return (f"| {name} | {c['n']} | {c['top2'] * 100:.1f}% | {c['top3'] * 100:.1f}% | {c['exp3'] * 100:.1f}% | {_ci(c['ex3'])} | "
            f"{c.get('win_roi', '—')}% / {c.get('place_roi', '—')}% | {_ci(c.get('place_roi_diff'))} |")


def _diff(name: str, d: dict) -> str:
    if not d.get("measurable", True):
        return f"| {name} | {d['n']} | (100 未満) | | |"
    return f"| {name} | {d['n']} | {_ci(d['ex3'])} | {_ci(d.get('top3_raw'))} | {_ci(d.get('top2_raw'))} |"


def tables(res: dict) -> str:
    L = ["# phase309 の表(run の出力から作った物。読みは設計書)", ""]
    for mk, title in (("jra", "中央(リーディング = 全国の前 365 日の勝ち数 上位 5 人)"), ("nar", "地方(リーディング = 前走の場の前 365 日の勝ち数 1〜2 位)")):
        r = res[mk]
        L += [f"## {title}", "", f"前走 1〜2 着・同じ調教師の今回 {r['counts']['same_trainer']} 走(今回の連対率 {r['all_units_top2'] * 100:.1f}%)", "",
              "| 群 | 走 | 連対率 | 3着内率 | 見込み | 3着内の超過 pt | 単 / 複の回収率 | 複の帯の平均との差 |", "|---|---|---|---|---|---|---|---|"]
        for k, nm in (("LS", "リーディング → 乗り替わり"), ("LK", "リーディング → 継続"), ("NS", "それ以外 → 乗り替わり"), ("NK", "それ以外 → 継続")):
            L.append(_cell(nm, r["cells"][k]))
        L += ["", "| 差 | 走 | 3着内の超過の差 pt | 生の 3着内率の差 | 生の連対率の差 |", "|---|---|---|---|---|",
              _diff("① 乗り替わり − 継続(リーディング)", r["head1_LS_minus_LK"]),
              f"| ② ① − (それ以外の同じ差) | {r['head2_did']['n']} | {_ci(r['head2_did'].get('ex3'))} | | |",
              _diff("参考: それ以外の 乗り替わり − 継続", r["N_S_minus_N_K"]),
              _diff("(a) 前走の騎手が同じレースで別の馬 − 継続", r["split_a"]["other_horse"]["vs_LK"]),
              _diff("(a) 前走の騎手は乗っていない − 継続", r["split_a"]["not"]["vs_LK"]),
              _diff("(b) 新しい騎手も上位 − 継続", r["split_b"]["new_top"]["vs_LK"]),
              _diff("(b) 新しい騎手は上位でない − 継続", r["split_b"]["other"]["vs_LK"]),
              _diff("転厩した馬の ①", r["transfer"]["diff"]),
              _diff("前半の ①", r["halves"]["first"]), _diff("後半の ①", r["halves"]["second"]),
              _diff("1 位だけの ①", r["narrow_rank1"])]
        if mk == "nar":
            L.append(_diff("今回も同じ場の ①", r["same_track"]))
        L += ["", "分けの群の値:", "", "| 群 | 走 | 連対率 | 3着内率 | 見込み | 3着内の超過 pt | 単 / 複の回収率 | 複の帯の平均との差 |", "|---|---|---|---|---|---|---|---|",
              _cell("(a) 別の馬に乗った", r["split_a"]["other_horse"]), _cell("(a) 乗っていない", r["split_a"]["not"]),
              _cell("(b) 新しい騎手も上位", r["split_b"]["new_top"]), _cell("(b) 上位でない", r["split_b"]["other"])]
        if mk == "nar":
            for name, ex in r["examples"].items():
                L += ["", f"ユーザーの例 {name}(前走でこの騎手が乗って連対、同じ調教師):", "", "| 群 | 走 | 連対率 | 3着内率 | 見込み | 3着内の超過 pt | 単 / 複の回収率 | 複の帯の平均との差 |", "|---|---|---|---|---|---|---|---|",
                      _cell("乗り替わり(全部)", ex["all"]["S"]), _cell("継続(全部)", ex["all"]["K"]),
                      _cell("乗り替わり(リーディングのとき)", ex["as_leader"]["S"]), _cell("継続(リーディングのとき)", ex["as_leader"]["K"])]
        L += ["", "騎手ごとの一覧(後から並べた物。読みに使わない。超過 ± は 2 項の近似の SE):", "", "| 場 | 騎手 | 乗り替わり 走 | 3着内率 | 見込み | 超過 | 継続 走 | 3着内率 | 見込み | 超過 |", "|---|---|---|---|---|---|---|---|---|---|"]
        for row in r["leaders"][:40]:
            s, k = row.get("LS", {}), row.get("LK", {})
            fmt = lambda x: (f"{x['n']} | {x['top3'] * 100:.1f}% | {x['exp3'] * 100:.1f}% | {x['ex3']:+.1f} ± {x['se']:.1f}" if x else "0 | | | ")  # noqa: E731
            L.append(f"| {row['track']} | {row['jockey']} | {fmt(s)} | {fmt(k)} |")
        L.append("")
    return "\n".join(L)


# ---- 実行 -----------------------------------------------------------------------------------------------

def git_head() -> str:
    return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def dirty() -> bool:
    r = subprocess.run(["git", "status", "--porcelain", "--", str(THIS.relative_to(ROOT)).replace("\\", "/"), *DEPS],
                       cwd=ROOT, capture_output=True, text=True)
    return bool(r.stdout.strip())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=("counts", "run"))
    a = ap.parse_args(argv)
    LOGS.mkdir(parents=True, exist_ok=True)
    head = {"made_at": datetime.now(JST).isoformat(timespec="seconds"), "head": git_head(),
            "script_sha256": hashlib.sha256(THIS.read_bytes()).hexdigest(), "spec": SPEC, "lookback_days": LOOKBACK_DAYS, "min_group": MIN_GROUP}
    if a.mode == "counts":
        res = dict(head)
        for mk, loader in (("jra", load_jra), ("nar", load_nar)):
            R, src = loader(results=False)
            res[mk] = {"source": src, "note": "オッズを読まない数(run とは少し違う)", **count_groups(make_groups(R, SPEC[mk], results=False), mk == "nar")}
        COUNTS.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0
    if OUT.exists():
        raise SystemExit(f"{OUT.name} がある(1 回だけ)")
    if dirty():
        raise SystemExit("このスクリプトか依存に未コミットの変更がある。コミットしてから run")
    res = dict(head)
    for mk, loader in (("jra", load_jra), ("nar", load_nar)):
        R, src = loader(results=True)
        res[mk] = {"source": src, **analyze(R, mk == "nar")}
    text = json.dumps(res, ensure_ascii=False, indent=1)
    OUT.write_text(text, encoding="utf-8")
    TABLES_MD.write_text(tables(res), encoding="utf-8")
    print(f"run.json sha256 {hashlib.sha256(text.encode('utf-8')).hexdigest()[:12]} / 表は {TABLES_MD.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
