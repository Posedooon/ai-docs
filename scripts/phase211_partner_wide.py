"""phase211 抜けた人気の「相手のワイド」(記述、Stage 1。仮説の検定ではない)。設計 reports/phase211_partner_wide_design.md。

ユーザーの見立て(2026-11-04): 抜けて人気の馬がいるとき、相手どうしのワイドを買った方が高くつく。抜けた = 1 番人気の単勝が中央 1.9・地方 1.5 倍以下。
- 中央 keiba_jv.db 2020-01〜2024-12(研究方針 15.3 A6)。人気は 主 = 発走 10 分前(0B41 の区分 1 の as_of、phase146 の発走予定の表、
  片側の窓 5 分)、副 = 確定。地方 keiba_nar.db 2024-01〜2026-06(ばんえい除く、確定だけ。運用が書く DB なので月ごとの短い問い合わせ)。
- 払戻は確定、1 点 100 円。発走 10 分前に生きていて後で取り消した馬を含む点は返還(100 円)。区間は開催日のまとまりの 95%(デルタ法)。
- 読み取りだけ・ネットワークなし。出力 reports/phase211_logs/explore.json(あれば止まる)。
使い方: uv run python scripts/phase211_partner_wide.py
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sqlite3
import subprocess
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from itertools import combinations
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from db_window_nar import NAR_LIMIT  # noqa: E402
from jvodds import db as jdb  # noqa: E402
from market_band_roi import MIN_OVERROUND, MIN_STARTERS, months, summarize  # noqa: E402

from keiba_ai import sources  # noqa: E402
from keiba_ai.payouts import combination_key  # noqa: E402

OUT = ROOT / "reports" / "phase211_logs" / "explore.json"
POSTS = ROOT / "reports" / "phase146_logs" / "post_times.json"
JV_LOCK = ROOT / "data" / "raw" / "jravan" / "jvlink.lock"
NAR_DB = ROOT / "keiba_nar.db"
JRA_WIN = ("2020-01-01", "2024-12-31")  # 研究方針 15.3 A6。2025 以降は読まない
NAR_WIN = ("2024-01-01", NAR_LIMIT)
BANEI = "65"
JST = timezone(timedelta(hours=9))
T_MINUS, WINDOW_MIN = 10, 5  # phase146・H113 と同じ
ALIVE_FLAGS = ("ok", "cap")
STANDOUT = {"jra": 1.9, "nar": 1.5}  # ユーザーの定義(以下)
FAV_BANDS = {"jra": (("<=1.4", 1.4), ("1.5-1.9", 1.9), ("2.0-2.9", 2.9), ("3.0+", math.inf)),
             "nar": (("<=1.2", 1.2), ("1.3-1.5", 1.5), ("1.6-1.9", 1.9), ("2.0-2.9", 2.9), ("3.0+", math.inf))}
FORMS = {"W23": "ワイド 2-3 1 点(主)", "W234": "ワイド 2〜4 BOX 3 点", "W2345": "ワイド 2〜5 BOX 6 点",
         "WF2": "ワイド 1-2 1 点", "WF234": "ワイド 1 軸 2〜4 3 点", "T123": "3連複 1-2-3 1 点", "T1_234": "3連複 1 軸 2〜4 3 点",
         "Q23": "馬連 2-3 1 点", "P1": "1 番人気の複勝 1 点"}
PAIRS = (("W23", "WF2"), ("W23", "T123"), ("W234", "WF234"), ("W23", "Q23"))
YEAR_FORMS = ("W23", "W234", "WF2", "T123", "P1")
BET_TYPES = ("単勝", "複勝", "ワイド", "3連複", "馬連")
EPS = 1e-9


# ---- 判定(テストあり) -----------------------------------------------------------------------------

def form_points(o: list[int]) -> dict[str, list[tuple[str, tuple[int, ...]]]]:
    """形 → [(券種, 馬番の組)]。o = 人気の順の馬番(5 頭以上)。"""
    a = o[0]
    return {"W23": [("ワイド", (o[1], o[2]))],
            "W234": [("ワイド", p) for p in combinations(o[1:4], 2)],
            "W2345": [("ワイド", p) for p in combinations(o[1:5], 2)],
            "WF2": [("ワイド", (a, o[1]))],
            "WF234": [("ワイド", (a, x)) for x in o[1:4]],
            "T123": [("3連複", (a, o[1], o[2]))],
            "T1_234": [("3連複", (a, x, y)) for x, y in combinations(o[1:4], 2)],
            "Q23": [("馬連", (o[1], o[2]))],
            "P1": [("複勝", (a,))]}


def price(points: list[tuple[str, tuple[int, ...]]], pay: dict, starters: set[int]) -> tuple[int, int] | None:
    """(払戻の合計, 当たった点の数)。取り消した馬を含む点は返還 100 円(当たりに数えない)。券種の払戻の行が無ければ None。"""
    if any(bt not in pay for bt, _ in points):
        return None
    yen = hits = 0
    for bt, hs in points:
        if any(h not in starters for h in hs):
            yen += 100
            continue
        v = pay[bt].get(combination_key(list(hs), bt), 0) or 0
        yen += v
        hits += int(v > 0)
    return yen, hits


def fav_band(region: str, odds: float) -> str:
    o = round(odds, 1)
    return next(lab for lab, hi in FAV_BANDS[region] if o <= hi + EPS)


def is_standout(region: str, odds: float) -> bool:
    return round(odds, 1) <= STANDOUT[region] + EPS


def order_of(odds: dict[int, float], pops: dict[int, int] | None = None) -> list[int] | None:
    """人気の順の馬番。pops があれば確定の人気、無ければオッズの順(どちらも同じなら馬番の小さい方が上)。
    5 頭未満・1/オッズの和 < 1.05 は None。"""
    if len(odds) < MIN_STARTERS or sum(1.0 / o for o in odds.values()) < MIN_OVERROUND:
        return None
    key = (lambda n: (pops[n], n)) if pops is not None else (lambda n: (odds[n], n))
    return sorted(odds, key=key)


def final_starters(rows: list[tuple]) -> tuple[dict[int, float], dict[int, int], dict[int, int]]:
    """rows = [(馬番, 着順, 単勝, 人気)] → (馬番 → 確定の単勝, 馬番 → 人気, 馬番 → 着順(中止・着順なしは 99))。
    オッズか人気の無い馬(取消・除外)は入れない。"""
    odds, pops, fin = {}, {}, {}
    for hn, fp, wo, pop in rows:
        if hn is None or not wo or wo <= 0 or pop is None or not 0 < pop < 99:
            continue
        odds[int(hn)], pops[int(hn)] = float(wo), int(pop)
        fin[int(hn)] = int(fp) if fp and fp > 0 else 99
    return odds, pops, fin


# ---- 集計 -----------------------------------------------------------------------------------------

class Acc:
    """形ごとの 日 → [購入, 払戻, 点数, 当たった点]、レースの的中と的中のレースの払戻。"""

    def __init__(self):
        self.day = defaultdict(lambda: [0, 0, 0, 0])
        self.races = self.hit_races = self.excluded = 0
        self.hit_yen: list[int] = []

    def add(self, d: str, pts: int, res: tuple[int, int] | None):
        if res is None:
            self.excluded += 1
            return
        yen, hp = res
        v = self.day[d]
        v[0] += 100 * pts
        v[1] += yen
        v[2] += pts
        v[3] += hp
        self.races += 1
        if hp:
            self.hit_races += 1
            self.hit_yen.append(yen)

    def out(self) -> dict:
        s = summarize(self.day)
        return {"races": self.races, "points": s["n"], "roi": s["roi"], "lo": s["lo"], "hi": s["hi"],
                "race_hit_rate": round(self.hit_races / self.races, 4) if self.races else None,
                "hit_payout_median": round(float(np.median(self.hit_yen))) if self.hit_yen else None,
                "hit_payout_mean": round(float(np.mean(self.hit_yen))) if self.hit_yen else None,
                "excluded_no_payout_rows": self.excluded}


class Diff:
    """同じレースの 2 つの形の回収率の差(a − b)。日ごとの [Sa, Pa, Sb, Pb](phase182 と同じ)。"""

    def __init__(self):
        self.day = defaultdict(lambda: [0, 0, 0, 0])

    def add(self, d: str, sa: int, pa: int, sb: int, pb: int):
        v = self.day[d]
        v[0] += sa
        v[1] += pa
        v[2] += sb
        v[3] += pb

    def out(self) -> dict:
        Sa, Pa, Sb, Pb = (sum(v[i] for v in self.day.values()) for i in range(4))
        k = len(self.day)
        if not (Sa and Sb) or k < 2:
            return {"diff": None}
        ra, rb = Pa / Sa, Pb / Sb
        z = [(v[1] - ra * v[0]) / Sa - (v[3] - rb * v[2]) / Sb for v in self.day.values()]
        se = math.sqrt(sum(x * x for x in z) * k / (k - 1))
        return {"diff": round(ra - rb, 4), "lo": round(ra - rb - 1.96 * se, 4), "hi": round(ra - rb + 1.96 * se, 4), "days": k}


class Obs:
    """Q3(W23 と T123 が両方当たったときの払戻の大小)と、W23 の払戻の内訳(1 番人気が 3着内 / 外)。"""

    def __init__(self):
        self.v = defaultdict(float)
        self.ratios: list[float] = []

    def add(self, w23: tuple[int, int] | None, t123: tuple[int, int] | None, fav_in: bool):
        v = self.v
        v["races"] += 1
        v["fav_top3"] += fav_in
        if w23 is not None and w23[1]:
            side = "in" if fav_in else "out"
            v["w23_hit"] += 1
            v[f"w23_hit_fav_{side}"] += 1
            v[f"w23_yen_fav_{side}"] += w23[0]
        if w23 is not None and t123 is not None and w23[1] and t123[1]:
            v["both_hit"] += 1
            v["w23_gt_t123"] += w23[0] > t123[0]
            v["w23_ge_t123"] += w23[0] >= t123[0]
            self.ratios.append(w23[0] / t123[0])

    def out(self) -> dict:
        v = self.v
        r, b, w = v["races"] or 1, v["both_hit"] or 1, v["w23_hit"] or 1
        return {"races": int(v["races"]), "fav_top3_rate": round(v["fav_top3"] / r, 4), "w23_hit_races": int(v["w23_hit"]),
                "w23_hit_share_fav_out": round(v["w23_hit_fav_out"] / w, 4),
                "w23_return_share_fav_out": round(v["w23_yen_fav_out"] / ((v["w23_yen_fav_in"] + v["w23_yen_fav_out"]) or 1), 4),
                "w23_mean_pay_fav_in": round(v["w23_yen_fav_in"] / (v["w23_hit_fav_in"] or 1)),
                "w23_mean_pay_fav_out": round(v["w23_yen_fav_out"] / (v["w23_hit_fav_out"] or 1)),
                "both_hit_races": int(v["both_hit"]), "w23_gt_t123_share": round(v["w23_gt_t123"] / b, 4),
                "w23_ge_t123_share": round(v["w23_ge_t123"] / b, 4),
                "w23_over_t123_ratio_median": round(float(np.median(self.ratios)), 3) if self.ratios else None}


class Tally:
    """群(全体・抜けた / それ以外・帯)ごとの形・差・Q3、抜けた / それ以外の年ごとの形。"""

    def __init__(self, region: str):
        self.region = region
        self.acc = defaultdict(lambda: {f: Acc() for f in FORMS})
        self.diff = defaultdict(lambda: {f"{a}-{b}": Diff() for a, b in PAIRS})
        self.obs = defaultdict(Obs)
        self.year = defaultdict(Acc)  # (群, 年, 形)
        self.max_date: str | None = None

    def add(self, d: str, order: list[int], starters: set[int], fin: dict[int, int], pay: dict, fav_odds: float):
        self.max_date = max(self.max_date or d, d)
        so = "standout" if is_standout(self.region, fav_odds) else "other"
        pts = form_points(order)
        res = {f: price(pts[f], pay, starters) for f in FORMS}
        fav_in = fin.get(order[0], 99) <= 3
        for g in ("all", so, "band " + fav_band(self.region, fav_odds)):
            for f in FORMS:
                self.acc[g][f].add(d, len(pts[f]), res[f])
            for a, b in PAIRS:
                if res[a] is not None and res[b] is not None:
                    self.diff[g][f"{a}-{b}"].add(d, 100 * len(pts[a]), res[a][0], 100 * len(pts[b]), res[b][0])
            self.obs[g].add(res["W23"], res["T123"], fav_in)
        for f in YEAR_FORMS:
            self.year[(so, d[:4], f)].add(d, len(pts[f]), res[f])

    def out(self) -> dict:
        return {"max_date": self.max_date,
                "groups": {g: {"forms": {f: a.out() for f, a in self.acc[g].items()},
                               "diffs": {k: x.out() for k, x in self.diff[g].items()},
                               "q3_and_w23": self.obs[g].out()} for g in sorted(self.acc)},
                "by_year": {f"{so} {y} {f}": a.out() for (so, y, f), a in sorted(self.year.items())}}


# ---- 読み込み -------------------------------------------------------------------------------------

def month_rows(conn: sqlite3.Connection, d0: str, d1: str, skip: tuple[str, ...]) -> tuple[dict, dict, dict]:
    """ひと月の (race_id → 日付, race_id → [(馬番, 着順, 単勝, 人気)], race_id → {券種: {組番: 払戻}})。問い合わせは fetchall で短く。"""
    q = "SELECT race_id, date FROM races WHERE date BETWEEN ? AND ?" + (f" AND track_code NOT IN ({','.join('?' * len(skip))})" if skip else "")
    races = dict(conn.execute(q, (d0, d1, *skip)).fetchall())
    ent = defaultdict(list)
    for rid, hn, fp, wo, pop in conn.execute(
            "SELECT e.race_id, e.horse_number, e.finish_position, e.win_odds, e.popularity FROM entries e"
            " JOIN races r ON r.race_id = e.race_id WHERE r.date BETWEEN ? AND ?", (d0, d1)).fetchall():
        if rid in races:
            ent[rid].append((hn, fp, wo, pop))
    pay = defaultdict(lambda: defaultdict(dict))
    qp = ("SELECT p.race_id, p.bet_type, p.combination, p.payout_yen FROM payouts p JOIN races r ON r.race_id = p.race_id"
          f" WHERE r.date BETWEEN ? AND ? AND p.bet_type IN ({','.join('?' * len(BET_TYPES))})")
    for rid, bt, comb, yen in conn.execute(qp, (d0, d1, *BET_TYPES)).fetchall():
        if rid in races:
            pay[rid][bt][comb] = (pay[rid][bt].get(comb, 0) or 0) + (yen or 0)  # 同着は足す
    return races, ent, pay


def t10_odds(jv: sqlite3.Connection, rid: str, post: dict | None) -> tuple[dict[int, float] | None, str]:
    """発走 10 分前の生きている馬の単勝(phase146・H113 と同じ式)。(オッズ, 理由)。"""
    if not post or not post.get("post"):
        return None, "no_post"
    if post.get("n", 0) != 1:
        return None, "post_ambiguous"
    t = datetime.fromisoformat(f"{post['date']}T{post['post']}:00").replace(tzinfo=JST) - timedelta(minutes=T_MINUS)
    snap = jdb.as_of(jv, rid, t.isoformat(timespec="seconds"))
    if snap is None or datetime.fromisoformat(snap[0]) < t - timedelta(minutes=WINDOW_MIN):
        return None, "no_t10"
    return {int(n): float(h["win"]) for n, h in snap[1].items()
            if h.get("win_flag") in ALIVE_FLAGS and h.get("win") is not None and h["win"] > 0}, "ok"


def run_jra() -> dict:
    ch = sources.central_db("research", until=JRA_WIN[1])
    posts = json.loads(POSTS.read_text(encoding="utf-8"))["races"]
    if JV_LOCK.exists():
        raise SystemExit(f"JV-Link の lock がある({JV_LOCK})。取得中なので keiba_jv_odds.db は開かない")
    conn = sqlite3.connect(f"file:{ch.path.as_posix()}?mode=ro", uri=True, timeout=5)
    jv = jdb.connect_ro()
    tal = {"t10": Tally("jra"), "final": Tally("jra")}
    why: dict[str, int] = defaultdict(int)
    agree: dict[str, int] = defaultdict(int)  # 抜けた の T−10 × 確定
    n = 0
    for d0, d1 in months(*JRA_WIN):
        races, ent, pay = month_rows(conn, d0, d1, ())
        for rid in sorted(races):
            d = races[rid]
            p = pay.get(rid, {})
            if not p:
                why["no_payout_rows"] += 1
                continue
            odds, pops, fin = final_starters(ent.get(rid, []))
            starters = set(odds)
            of = order_of(odds, pops)
            if of is None:
                why["final_few_or_overround"] += 1
            else:
                tal["final"].add(d, of, starters, fin, p, odds[of[0]])
            n += 1
            if n % 500 == 0 and JV_LOCK.exists():
                raise SystemExit("読んでいる間に JV-Link の lock ができた。止める")
            o10, r = t10_odds(jv, rid, posts.get(rid))
            if o10 is None:
                why[r] += 1
                continue
            ot = order_of(o10)
            if ot is None:
                why["t10_few_or_overround"] += 1
                continue
            why["t10_ok"] += 1
            why["t10_fav_scratched_later"] += int(ot[0] not in starters)
            tal["t10"].add(d, ot, starters, fin, p, o10[ot[0]])
            if of is not None:
                agree[f"t10_{'standout' if is_standout('jra', o10[ot[0]]) else 'other'}"
                      f"__final_{'standout' if is_standout('jra', odds[of[0]]) else 'other'}"] += 1
    conn.close()
    jv.close()
    for v in tal.values():
        if (v.max_date or "") > JRA_WIN[1]:
            raise SystemExit(f"中央: 上限より後の日付 {v.max_date} を読んだ")
    return {"db": ch.record(), "races_read": n, "reasons": dict(why), "standout_t10_vs_final": dict(agree),
            "versions": {k: v.out() for k, v in tal.items()}}


def run_nar(pause: float = 0.2) -> dict:
    conn = sqlite3.connect(f"file:{NAR_DB.as_posix()}?mode=ro", uri=True, timeout=5)
    tal = Tally("nar")
    why: dict[str, int] = defaultdict(int)
    for d0, d1 in months(*NAR_WIN):
        races, ent, pay = month_rows(conn, d0, d1, (BANEI,))
        for rid in sorted(races):
            p = pay.get(rid, {})
            if not p:
                why["no_payout_rows"] += 1
                continue
            odds, pops, fin = final_starters(ent.get(rid, []))
            of = order_of(odds, pops)
            if of is None:
                why["final_few_or_overround"] += 1
                continue
            why["ok"] += 1
            tal.add(races[rid], of, set(odds), fin, p, odds[of[0]])
        time.sleep(pause)
    conn.close()
    if (tal.max_date or "") > NAR_LIMIT:
        raise SystemExit(f"地方: 上限より後の日付 {tal.max_date} を読んだ")
    return {"db": NAR_DB.name, "reasons": dict(why), "versions": {"final": tal.out()}}


def git_head() -> str:
    return subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10).stdout.strip()


def brief(res: dict) -> list[str]:
    """抜けたレースの形の回収率と Q3 を 1 行ずつ(標準出力の要約)。"""
    lines = []
    for region in ("jra", "nar"):
        for ver, v in res[region]["versions"].items():
            g = v["groups"].get("standout")
            if not g:
                continue
            fs = " ".join(f"{f} {x['roi']:.3f}[{x['lo']:.3f},{x['hi']:.3f}]" for f, x in g["forms"].items() if x["roi"] is not None)
            q = g["q3_and_w23"]
            lines.append(f"{region} {ver} 抜けた {q['races']}R: {fs} | Q3 両方的中 {q['both_hit_races']}R で W23>T123 {q['w23_gt_t123_share']}")
    return lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="phase211 抜けた人気の相手のワイド(記述)")
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args(argv)
    if args.out.exists():
        raise SystemExit(f"{args.out} がある(上書きしない)")
    t0 = time.time()
    res = {"jra": run_jra(), "nar": run_nar()}
    out = {"phase": "phase211", "made_at": datetime.now(JST).isoformat(timespec="seconds"), "head": git_head(),
           "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
           "posts_sha256": hashlib.sha256(POSTS.read_bytes()).hexdigest(),
           "windows": {"jra": list(JRA_WIN), "nar": list(NAR_WIN)}, "standout": STANDOUT, "forms": FORMS,
           "note": "記述(Stage 1、研究方針 15.3 A2・A6)。開発の期間の再使用で、確認と呼ばない。払戻は確定", **res,
           "seconds": round(time.time() - t0, 1)}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n".join(brief(res)))
    print("ok", args.out, out["seconds"], "秒")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
