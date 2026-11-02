"""phase184: 直前のオッズの動きと勝ち(中央 2020〜2024、記述)。設計 reports/phase184_late_move_design.md。

counts: 0B41 の生ファイルと予定の発走時刻と races だけ(着順・払戻は読まない)→ reports/phase184_logs/counts.json。
run: 着順・払戻を足して群ごとの表(1 回。出力があれば止まる。入力の指紋が counts と違う・台帳に開始の行が無ければ止まる)。
0B41 は data/raw/jravan/odds_ts/YYYYMMDD/ の生ファイルから読む(取得中の keiba_jv_odds.db は開かない)。窓の外のフォルダは開かない。
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from db_window import load_window  # noqa: E402
from hist_recheck import TABLES  # noqa: E402
from jvodds import o1  # noqa: E402

RAW = ROOT / "data" / "raw" / "jravan" / "odds_ts"
POST_TABLE = ROOT / "reports" / "phase146_logs" / "post_times.json"
LOGS = ROOT / "reports" / "phase184_logs"
COUNTS = LOGS / "counts.json"
RUN = LOGS / "run.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
LO, HI = "2020-01-01", "2024-12-31"
JST = timezone(timedelta(hours=9))
JRA_TRACKS = {f"{i:02d}" for i in range(1, 11)}
ALIVE = ("ok", "cap")
MIN_ALIVE = 8
T10_MIN, T10_WINDOW = 10, 5  # P − 10 の as_of。発表が P − 15 より古ければ欠け
V_MIN = 2  # 即PAT の締切(P − 1)の前に見て買える最後の値
LATE_MARGIN_MIN = 3.0
FINAL_KINDS = ("4", "5", "3")  # 確定 → 確定(月曜)→ 最終
GROUPS = (("大きく売れた", 1.5, math.inf), ("売れた", 1.2, 1.5), ("横ばい", 1 / 1.2, 1.2),
          ("売れなかった", 1 / 1.5, 1 / 1.2), ("大きく売れなかった", 0.0, 1 / 1.5))
MOVES = {"all": ("p10", "pf"), "vis": ("p10", "pv"), "inv": ("pv", "pf")}  # 全体・見える・見えない
CAL_EDGES = (1.5, 2, 2.5, 3, 4, 5, 6, 8, 10, 13, 16, 20, 25, 30, 40, 50, 70, 100, 150)
BANDS = ((0.0, 5.0), (5.0, 10.0), (10.0, 20.0), (20.0, 50.0), (50.0, math.inf))
N_BOOT, SEED = 2000, 184


# ---- 0B41 の生ファイル ---------------------------------------------------------------
@dataclass
class Snap:
    at: datetime
    odds: dict[int, float]  # 生きている馬だけ
    sold: int | None


@dataclass
class RaceOdds:
    rid: str
    date: str
    post: datetime
    t10: Snap | None
    v: Snap | None
    last: Snap | None
    final: dict[int, float] | None
    final_sold: int | None
    n_snaps: int
    bad: int


def check_day(day: str) -> None:
    if not (LO.replace("-", "") <= day <= HI.replace("-", "")):
        raise SystemExit(f"窓の外のフォルダは開かない: {day}")


def race_files(rid: str, date: str, raw: Path = RAW) -> list[Path]:
    day = date.replace("-", "")
    check_day(day)
    d = raw / day
    return sorted(d.glob(f"{rid}_*.txt.gz")) + sorted(d.glob(f"{rid}_*.txt"))


def read_records(paths: list[Path], rid: str) -> tuple[list[o1.O1Record], int]:
    """ファイルの行は「ファイル名\\tレコード」。同じ (区分, 発表, 作成日) は最初の 1 つ。読めない行は数えて捨てる。"""
    out, seen, bad = [], set(), 0
    for p in paths:
        opener = gzip.open if p.suffix == ".gz" else open
        with opener(p, "rt", encoding="cp932", errors="replace") as f:
            for line in f.read().splitlines():
                if "\t" not in line:
                    continue
                try:
                    r = o1.parse_o1(line.split("\t", 1)[1])
                except o1.ParseError:
                    bad += 1
                    continue
                key = (r.data_kind, r.announced_at, r.made_on)
                if r.race_id == rid and key not in seen:
                    seen.add(key)
                    out.append(r)
    return out, bad


def alive(rec: o1.O1Record) -> dict[int, float]:
    return {n: ov.value for n, ov, _pop in rec.win if ov.flag in ALIVE and ov.value and ov.value > 0}


def snaps_of(recs: list[o1.O1Record]) -> list[Snap]:
    by_at = {}
    for r in recs:
        if r.data_kind == "1" and r.announced_at and r.announced_at not in by_at:
            by_at[r.announced_at] = Snap(datetime.fromisoformat(r.announced_at), alive(r), r.win_sold)
    return [by_at[k] for k in sorted(by_at)]


def as_of(snaps: list[Snap], t: datetime, window_min: int | None = None) -> Snap | None:
    """t 以前の最新の中間オッズ。window があれば発表が t − window より古いと欠け。"""
    best = None
    for s in snaps:
        if s.at <= t:
            best = s
    if best is not None and window_min is not None and best.at < t - timedelta(minutes=window_min):
        return None
    return best


def final_of(recs: list[o1.O1Record]) -> o1.O1Record | None:
    for k in FINAL_KINDS:
        rs = [r for r in recs if r.data_kind == k]
        if rs:
            return max(rs, key=lambda r: r.made_on)
    return None


def extract(rid: str, date: str, post_hhmm: str, raw: Path = RAW) -> RaceOdds:
    post = datetime.fromisoformat(f"{date}T{post_hhmm}:00").replace(tzinfo=JST)
    recs, bad = read_records(race_files(rid, date, raw), rid)
    snaps = snaps_of(recs)
    fin = final_of(recs)
    return RaceOdds(rid, date, post, as_of(snaps, post - timedelta(minutes=T10_MIN), T10_WINDOW),
                    as_of(snaps, post - timedelta(minutes=V_MIN)), snaps[-1] if snaps else None,
                    alive(fin) if fin else None, fin.win_sold if fin else None, len(snaps), bad)


def normalize(odds: dict[int, float]) -> dict[int, float]:
    s = sum(1.0 / o for o in odds.values())
    return {n: (1.0 / o) / s for n, o in odds.items()}


def group_of(m: float) -> str:
    for name, lo, hi in GROUPS:
        if lo <= m < hi:
            return name
    raise ValueError(m)


def bin_of(o: float, edges=CAL_EDGES) -> int:
    for k, e in enumerate(edges):
        if o < e:
            return k
    return len(edges)


def band_of(o: float) -> str:
    for lo, hi in BANDS:
        if lo <= o < hi:
            return f"{lo:g}-{hi:g}"
    raise ValueError(o)


# ---- 母集団 -------------------------------------------------------------------------
def load_population(conn) -> tuple[list[RaceOdds], dict]:
    post = json.loads(POST_TABLE.read_text(encoding="utf-8"))["races"]
    miss = defaultdict(int)
    pop = []
    for rid, date, surf in conn.execute("SELECT race_id, date, surface FROM races WHERE date BETWEEN ? AND ? ORDER BY race_id",
                                        (LO, HI)):
        if len(rid) != 12 or rid[4:6] not in JRA_TRACKS:
            continue
        if surf not in ("芝", "ダート"):
            miss["平地でない"] += 1
            continue
        e = post.get(rid)
        if not e or not e["post"] or e["n"] != 1:
            miss["予定の時刻なし"] += 1
            continue
        r = extract(rid, date, e["post"])
        if r.t10 is None:
            miss["T−10 なし"] += 1
        elif len(r.t10.odds) < MIN_ALIVE:
            miss["T−10 で 8 頭未満"] += 1
        elif r.final is None:
            miss["確定なし"] += 1
        else:
            pop.append(r)
    return pop, dict(miss)


def horse_rows(r: RaceOdds) -> list[dict]:
    """T−10・V・F のどれでも生きている馬。p は各時点で生きている馬で正規化。"""
    p10, pv, pf = normalize(r.t10.odds), normalize(r.v.odds), normalize(r.final)
    out = []
    for n in sorted(set(p10) & set(pv) & set(pf)):
        out.append({"rid": r.rid, "date": r.date, "num": n, "o10": r.t10.odds[n], "ov": r.v.odds[n], "of": r.final[n],
                    "p10": p10[n], "pv": pv[n], "pf": pf[n]})
    return out


def late_flags(pop: list[RaceOdds]) -> set[str]:
    gaps, by_month = {}, defaultdict(list)
    for r in pop:
        if r.last:
            g = (r.last.at - r.post).total_seconds() / 60
            gaps[r.rid] = g
            by_month[r.date[:7]].append(g)
    med = {m: median(v) for m, v in by_month.items()}
    return {r.rid for r in pop if r.rid in gaps and gaps[r.rid] > med[r.date[:7]] + LATE_MARGIN_MIN}


def fingerprint(pop: list[RaceOdds]) -> str:
    rows = [[r.rid, r.post.isoformat(), r.t10.at.isoformat(), sorted(r.t10.odds.items()),
             r.v.at.isoformat() if r.v else None, sorted((r.v.odds if r.v else {}).items()), sorted(r.final.items())] for r in pop]
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()


def q(vals: list[float], ps=(0.05, 0.25, 0.5, 0.75, 0.95)) -> dict:
    if not vals:
        return {}
    a = np.array(vals, dtype=float)
    return {f"p{int(p * 100)}": round(float(np.quantile(a, p)), 3) for p in ps} | {"mean": round(float(a.mean()), 3), "n": len(vals)}


def counts_obj(pop: list[RaceOdds], miss: dict) -> dict:
    by_year = defaultdict(lambda: {"races": 0, "horses": 0, "v_eq_t10": 0})
    v_gap, last_gap, last_step = [], [], []
    share = defaultdict(lambda: {"after_t10": [], "after_v": [], "after_last": []})
    groups = {k: defaultdict(int) for k in MOVES}
    mag = defaultdict(lambda: {"vis": [], "inv": []})
    for r in pop:
        y = r.date[:4]
        by_year[y]["races"] += 1
        if r.v is None:
            continue
        rows = horse_rows(r)
        by_year[y]["horses"] += len(rows)
        by_year[y]["v_eq_t10"] += int(r.v.at == r.t10.at)
        v_gap.append((r.post - r.v.at).total_seconds() / 60)
        last_gap.append((r.last.at - r.post).total_seconds() / 60)
        if r.final_sold and r.final_sold > 0:
            for key, s in (("after_t10", r.t10), ("after_v", r.v), ("after_last", r.last)):
                if s.sold is not None:
                    share[y][key].append(1 - s.sold / r.final_sold)
        for h in rows:
            for k, (a, b) in MOVES.items():
                groups[k][group_of(h[b] / h[a])] += 1
            mag[y]["vis"].append(abs(math.log(h["pv"] / h["p10"])))
            mag[y]["inv"].append(abs(math.log(h["pf"] / h["pv"])))
    return {
        "missing": miss, "by_year": dict(by_year),
        "minutes_post_minus_v": q(v_gap), "minutes_last_mid_minus_post": q(last_gap),
        "pool_share_after": {y: {k: q(v) for k, v in d.items()} for y, d in sorted(share.items())},
        "abs_log_move": {y: {k: round(float(np.mean(v)), 4) for k, v in d.items()} for y, d in sorted(mag.items())},
        "group_counts": {k: dict(v) for k, v in groups.items()},
        "n_no_v": sum(1 for r in pop if r.v is None), "bad_lines": sum(r.bad for r in pop),
    }


# ---- 集計 ---------------------------------------------------------------------------
def attach_results(conn, rows: list[dict]) -> None:
    fin = {(rid, int(n)): f for rid, n, f in conn.execute("SELECT race_id, horse_number, finish_position FROM entries") if n}
    pay = defaultdict(dict)
    for rid, bt, comb, yen in conn.execute("SELECT race_id, bet_type, combination, payout_yen FROM payouts WHERE bet_type IN ('単勝','複勝')"):
        pay[(rid, bt)][str(comb)] = yen or 0
    for h in rows:
        f = fin.get((h["rid"], h["num"]))
        h["win"] = int(f == 1)  # 競走中止は負け
        h["pay_w"] = pay[(h["rid"], "単勝")].get(str(h["num"]), 0)
        h["pay_p"] = pay[(h["rid"], "複勝")].get(str(h["num"]), 0)
        h["plc"] = int(h["pay_p"] > 0)


def attach_expect(rows: list[dict]) -> dict:
    """e = 窓の全馬で、その時点の単勝オッズの帯の勝率(同じくらいのオッズの馬の勝率)。"""
    table = {}
    for key, col in (("e10", "o10"), ("ev", "ov"), ("ef", "of")):
        n, w = defaultdict(int), defaultdict(int)
        for h in rows:
            b = bin_of(h[col])
            n[b] += 1
            w[b] += h["win"]
        rate = {b: w[b] / n[b] for b in n}
        for h in rows:
            h[key] = rate[bin_of(h[col])]
        table[key] = {str(b): [n[b], round(rate[b], 5)] for b in sorted(n)}
    return table


COLS = ("n", "win", "plc", "e10", "ev", "ef", "pay_w", "pay_p")


class Boot:
    """開催日のまとまりのブートストラップ。全部の群で同じ引き方を使う。"""

    def __init__(self, days: list[str]):
        self.days = sorted(set(days))
        self.idx = {d: i for i, d in enumerate(self.days)}
        rng = np.random.default_rng(SEED)
        draws = rng.integers(0, len(self.days), size=(N_BOOT, len(self.days)))
        self.w = np.stack([np.bincount(d, minlength=len(self.days)) for d in draws]).astype(float)

    def summary(self, rows: list[dict]) -> dict:
        if not rows:
            return {"n": 0}
        m = np.zeros((len(self.days), len(COLS)))
        for h in rows:
            m[self.idx[h["date"]]] += [1, h["win"], h["plc"], h["e10"], h["ev"], h["ef"], h["pay_w"], h["pay_p"]]
        tot = m.sum(0)
        bs = self.w @ m

        def ci(num: int, den: int, scale: float = 1.0) -> list[float]:
            with np.errstate(divide="ignore", invalid="ignore"):
                v = bs[:, num] / bs[:, den] * scale
            return [round(float(np.nanquantile(v, 0.025)), 3), round(float(np.nanquantile(v, 0.975)), 3)]

        top = max(h["pay_w"] for h in rows)
        n = tot[0]
        return {
            "n": int(n), "wins": int(tot[1]), "win_rate": round(tot[1] / n, 4), "median_of": round(float(median(h["of"] for h in rows)), 1),
            "ae10": round(tot[1] / tot[3], 3), "ae10_ci": ci(1, 3), "aev": round(tot[1] / tot[4], 3), "aev_ci": ci(1, 4),
            "aef": round(tot[1] / tot[5], 3), "aef_ci": ci(1, 5),
            "roi_win": round(tot[6] / n, 1), "roi_win_ci": ci(6, 0), "roi_win_ex_top": round((tot[6] - top) / (n - 1), 1) if n > 1 else None,
            "roi_place": round(tot[7] / n, 1), "roi_place_ci": ci(7, 0),
        }


def by_group(rows: list[dict], move: str) -> dict[str, list[dict]]:
    a, b = MOVES[move]
    out = {name: [] for name, _lo, _hi in GROUPS}
    for h in rows:
        out[group_of(h[b] / h[a])].append(h)
    return out


def tables(rows: list[dict], late: set[str], boot: Boot) -> dict:
    res = {"all_horses": boot.summary(rows), "moves": {}, "by_band": {}, "by_year": {}, "excl_late": {}, "continuation": {}}
    for mv in MOVES:
        g = by_group(rows, mv)
        res["moves"][mv] = {k: boot.summary(v) for k, v in g.items()}
        res["excl_late"][mv] = {k: boot.summary([h for h in v if h["rid"] not in late]) for k, v in g.items()}
    for mv in ("all", "vis"):
        res["by_band"][mv], res["by_year"][mv] = {}, {}
        for k, v in by_group(rows, mv).items():
            bands, years = defaultdict(list), defaultdict(list)
            for h in v:
                bands[band_of(h["o10"])].append(h)
                years[h["date"][:4]].append(h)
            res["by_band"][mv][k] = {b: boot.summary(x) for b, x in sorted(bands.items())}
            res["by_year"][mv][k] = {y: boot.summary(x) for y, x in sorted(years.items())}
    for k, v in by_group(rows, "vis").items():  # 見える動きの後に、見えない動きが続くか戻るか
        lm = [math.log(h["pf"] / h["pv"]) for h in v]
        res["continuation"][k] = {"n": len(v), "mean_log_inv": round(float(np.mean(lm)), 4) if lm else None,
                                  "share_inv_ge_1": round(float(np.mean([x >= 0 for x in lm])), 3) if lm else None}
    return res


# ---- 守り・出力 ----------------------------------------------------------------------
def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8").stdout.strip()


def write(p: Path, obj: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


def cmd_counts() -> None:
    conn = load_window(LO, HI, tables={"races": TABLES["races"]})
    pop, miss = load_population(conn)
    fp = fingerprint(pop)
    obj = {"meta": {"head": git("rev-parse", "HEAD"), "window": [LO, HI], "max_date": max(r.date for r in pop), "input_sha256": fp,
                    "n_races": len(pop)}} | counts_obj(pop, miss)
    write(COUNTS, obj)
    print(json.dumps(obj["meta"], ensure_ascii=False))


def cmd_run() -> None:
    if RUN.exists():
        raise SystemExit(f"出力がもうある(1 回だけ): {RUN}")
    if git("status", "--porcelain", "--", "scripts/phase184_late_move.py"):
        raise SystemExit("スクリプトがコミットされていない")
    c = json.loads(COUNTS.read_text(encoding="utf-8"))
    fp = c["meta"]["input_sha256"]
    ledger = LEDGER.read_text(encoding="utf-8")
    if "phase184" not in ledger or fp[:16] not in ledger:
        raise SystemExit("oos_ledger 6 章に開始の行(phase184 と指紋の先頭 16 桁)が無い")
    conn = load_window(LO, HI)
    pop, _miss = load_population(conn)
    if fingerprint(pop) != fp:
        raise SystemExit("入力の指紋が counts と違う")
    pop = [r for r in pop if r.v is not None]
    rows = [h for r in pop for h in horse_rows(r)]
    attach_results(conn, rows)
    cal = attach_expect(rows)
    boot = Boot([h["date"] for h in rows])
    obj = {"meta": {"head": git("rev-parse", "HEAD"), "window": [LO, HI], "max_date": max(r.date for r in pop), "input_sha256": fp,
                    "n_races": len(pop), "n_horses": len(rows), "n_days": len(boot.days)},
           "calibration": cal} | tables(rows, late_flags(pop), boot)
    write(RUN, obj)
    for mv in MOVES:
        for k, v in obj["moves"][mv].items():
            print(mv, k, v.get("n"), v.get("ae10"), v.get("aef"), v.get("aef_ci"), v.get("roi_win"), v.get("roi_win_ci"), v.get("roi_place"))


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("counts", "run"))
    a = ap.parse_args(argv)
    {"counts": cmd_counts, "run": cmd_run}[a.cmd]()


if __name__ == "__main__":
    main()
