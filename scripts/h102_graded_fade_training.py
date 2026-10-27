"""phase139(H102): 重賞の消し条件(phase120)に坂路の調教の条件を足す価値(2010〜2019、開発の外の例外、1 回だけ)。

設計: reports/phase139_graded_fade_training_design.md

    python scripts/h102_graded_fade_training.py --counts   # 件数・欠けの日・DB の境目・追加の候補の数(着順を見ない)
    python scripts/h102_graded_fade_training.py --run      # 1 回だけ(出力があれば止まる)

調教は keiba_training_hist.db(2003〜2018)+ keiba_training.db(2019 だけ)。重賞は 2019-12-31 まで。
"""
from __future__ import annotations

import bisect
import hashlib
import json
import math
import statistics
import sqlite3
import sys
from collections import defaultdict
from datetime import date as _date, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import graded_elim as ge  # noqa: E402
import graded_fade as gf  # noqa: E402
import graded_trends as gt  # noqa: E402
import phase120_backtest as pb  # noqa: E402

OUT_DIR = ROOT / "reports" / "phase139_logs"
HIST_DB = ROOT / "keiba_training_hist.db"
MAIN_DB = ROOT / "keiba_training.db"
TRAIN_FROM, HIST_LAST, LAST = "2003-01-01", "2018-12-31", "2019-12-31"
YEARS = range(2010, 2020)
MIN_GROUP = 10          # 順位を出す日・トレセンの最小の頭数
GAP_RATIO = 0.5         # 欠けの日: 年 × トレセン × 曜日の中央値のこの割合未満
BOUNDARY_TOL = 0.20     # 2018-12 と 2019-01 の日あたりの頭数の差の許容(設計 2 章)
MIN_ADDED, MIN_NEG_YEARS = 200, 6
V2_N, V2_N_SENS, V2_RATIO, V2_P = 10, 15, 0.3, 0.02    # 規則 v2(設計 5b)。比と P は --tune2 で候補 10〜15% に締めた値
V2_OVERLAP = 0.5        # 選んだ行と当たる馬がこの割合以上重なる行は飛ばす(レビュー v2-2)
V2_TOP = 10             # 1 レースに出す行の上限


def day(s: str) -> _date:
    return _date.fromisoformat(s)


# ---- 調教 ---------------------------------------------------------------------------
def rank_pct(vals: list) -> list:
    """同じ日・トレセンの中の順位の割合(0 = 最も速い)。同じ値は平均の順位。NULL でない値が MIN_GROUP 未満なら全部 None。"""
    xs = sorted(v for v in vals if v is not None)
    n = len(xs)
    if n < MIN_GROUP:
        return [None] * len(vals)
    out = []
    for v in vals:
        if v is None:
            out.append(None)
            continue
        lo, hi = bisect.bisect_left(xs, v), bisect.bisect_right(xs, v)
        out.append((lo + (hi - lo - 1) / 2) / (n - 1))
    return out


def _sources():
    return ((HIST_DB, TRAIN_FROM, HIST_LAST), (MAIN_DB, "2019-01-01", LAST))


def _stream(db: Path, d0: str, d1: str):
    c = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        yield from c.execute("SELECT date, center, time, horse_id, f4, lap1, lap2_1 FROM training_slope "
                             "WHERE date BETWEEN ? AND ? ORDER BY date, center, time, horse_id", (d0, d1))
    finally:
        c.close()


def load_slope(hids: set | None) -> tuple[dict, dict]:
    """(馬ごとの [(日付, 時刻, トレセン, f4, lap1, lap2_1, 4F の順位, 終いの順位)], {(日付, トレセン): 頭数})。"""
    by_horse: dict = defaultdict(list)
    n_day: dict = {}

    def flush(key, rows):
        n_day[key] = len(rows)
        p4 = rank_pct([r[4] for r in rows])
        p1 = rank_pct([r[5] for r in rows])
        for r, a, b in zip(rows, p4, p1):
            if hids is None or r[3] in hids:
                by_horse[r[3]].append((r[0], r[2], r[1], r[4], r[5], r[6], a, b))

    for db, d0, d1 in _sources():
        key, rows = None, []
        for r in _stream(db, d0, d1):
            k = (r[0], r[1])
            if k != key and rows:
                flush(key, rows)
                rows = []
            key = k
            rows.append(r)
        if rows:
            flush(key, rows)
    for h in by_horse:
        by_horse[h].sort()
    return dict(by_horse), n_day


def gap_days(n_day: dict) -> set:
    """欠けの日 {(日付, トレセン)}(設計 2 章)。頭数が 年 × トレセン × 曜日の中央値の半分未満の日と、
    もう一方のトレセンにだけ記録がある日(こちらは 0 頭)。"""
    groups = defaultdict(list)
    for (d, ce), n in n_day.items():
        groups[(d[:4], ce, day(d).weekday())].append(n)
    med = {k: statistics.median(v) for k, v in groups.items()}
    gaps = set()
    for (d, ce), n in n_day.items():
        if n < GAP_RATIO * med[(d[:4], ce, day(d).weekday())]:
            gaps.add((d, ce))
        other = 1 - ce
        if (d, other) not in n_day:
            m = med.get((d[:4], other, day(d).weekday()))
            if m and n >= GAP_RATIO * med[(d[:4], ce, day(d).weekday())]:
                gaps.add((d, other))
    return gaps


def tertile(p: float) -> str:
    return "速い" if p <= 1 / 3 else "遅い" if p >= 2 / 3 else "中"


def train_conds(recs: list, D: str, gaps: set) -> list[str]:
    """1 頭・1 レースの調教の条件(設計 2 章)。D は含めない。条件を持たないときは []。"""
    dd = day(D)
    if dd - timedelta(days=14) < day(TRAIN_FROM):
        return []
    dates = [r[0] for r in recs]

    def win(a: int, b: int) -> list:
        return recs[bisect.bisect_left(dates, (dd - timedelta(days=a)).isoformat()):
                    bisect.bisect_right(dates, (dd - timedelta(days=b)).isoformat())]

    w90 = win(90, 1)
    if not w90:
        return []
    ce = w90[-1][2]                     # 当時の記録のトレセン(最も新しい坂路の行)
    if any(((dd - timedelta(days=k)).isoformat(), ce) in gaps for k in range(1, 15)):
        return []
    wk1 = [r for r in win(7, 1) if r[3] is not None]
    wk2 = [r for r in win(14, 8) if r[3] is not None]
    out = []
    if wk1:
        b = min(wk1, key=lambda r: (r[3], r[0], r[1]))
        out.append("TS:直前週の坂路あり")
        if b[6] is not None:
            out.append(f"TK:坂路4F{tertile(b[6])}")
        if b[7] is not None:
            out.append(f"TE:坂路終い{tertile(b[7])}")
        if b[4] is not None and b[5] is not None:
            out.append(f"TA:坂路加速{'あり' if b[4] < b[5] else 'なし'}")
    else:
        out.append("TS:直前週の坂路なし")
    out.append(f"TW:1週前の坂路{'あり' if wk2 else 'なし'}")
    return out


# ---- 指紋 ---------------------------------------------------------------------------
def fingerprint() -> dict:
    """調教の行の sha256(hist の全行 + main の 2019 の坂路の行だけ。レビュー 4)と行数。"""
    h, n = hashlib.sha256(), 0
    for db, d0, d1 in _sources():
        for r in _stream(db, d0, d1):
            h.update(repr(r).encode())
            n += 1
    return {"rows": n, "sha256": h.hexdigest()}


# ---- 当てはめ -----------------------------------------------------------------------
def poisson_cdf(o: int, e: float) -> float:
    return sum(math.exp(-e) * e ** k / math.factorial(k) for k in range(o + 1))


def select_v2(rows: list, min_n: int = 10, top: int = gf.TOP, ratio: float | None = None, p_max: float | None = None) -> list[dict]:
    """規則 v2(設計 5b): rows = [(条件の集合, 3着内, 帯の率, 馬)](過去の回の古い順)。
    同じ馬は条件ごとに最も新しい 1 走だけ数える(レビュー v2-2)。N ≥ min_n、O ≤ 0.5E、P(X ≤ O | E) ≤ 0.10。
    単独で満たす物を含む組は出さない。P の小さい順(同じなら N の多い順)に、すでに選んだ行と当たる馬が
    V2_OVERLAP 以上重なる行を飛ばして top 行。帯の率の無い馬は数えない。"""
    return _v2_pick(_v2_stats(rows, min_n), top, V2_RATIO if ratio is None else ratio, V2_P if p_max is None else p_max)


def _v2_stats(rows: list, min_n: int) -> list:
    """条件ごとの (key, 馬の集合, N, O, E, P)。同じ馬は最も新しい 1 走だけ。"""
    last: dict = defaultdict(dict)            # key -> {馬: (3着内, 帯の率)}
    for i, (c, y, rate, hid) in enumerate(rows):
        if rate is None:
            continue
        h = hid or f"#{i}"
        for key in ge.keys_of(sorted(c), True):
            last[key][h] = (y, rate)
    out = []
    for key, hs in last.items():
        n = len(hs)
        if n < min_n:
            continue
        o = sum(y for y, _r in hs.values())
        e = sum(r for _y, r in hs.values())
        if o <= 0.5 * e:                      # 締める側の値はすべてこの内側(--tune2 の格子)
            out.append((key, set(hs), n, o, e, poisson_cdf(o, e)))
    return out


def _v2_pick(stats: list, top: int, ratio: float, p_max: float) -> list[dict]:
    assert ratio <= 0.5
    last ={k: hs for k, hs, *_x in stats}
    ok = {k: (p, n, o, e) for k, _hs, n, o, e, p in stats if o <= ratio * e and p <= p_max}
    singles = {k for k in ok if "|" not in k}
    cand = sorted(((p, -n, k, o, e) for k, (p, n, o, e) in ok.items()
                   if "|" not in k or not any(c in singles for c in k.split("|"))))
    out, chosen = [], []
    for p, negn, k, o, e in cand:
        hs = set(last[k])
        if any(len(hs & s) >= V2_OVERLAP * len(hs) for s in chosen):
            continue
        chosen.append(hs)
        out.append({"key": k, "n": -negn, "o": o, "e": round(e, 2), "p": p})
        if len(out) == top:
            break
    return out


def select_v1(rows: list) -> list[dict]:
    return gf.select([(c, y) for c, y, _r, _h in rows])


def evaluate(idx, wc_of, odds, by_horse, gaps, races, rate_by_year, selector=select_v1, alt=None) -> tuple[list, dict]:
    """各年の重賞に base・plus の規則を当てた行。行に着順を含む(--counts では使わない)。
    過去の馬の帯の率(規則 v2 の E)は 2000〜2009 の重賞で固定(rate_by_year[2010])。
    alt = 過去の行 → {名前: 規則} の関数を渡すと、行の "alt" に名前ごとの (fb, fp) を足す(--tune2 の件数用)。"""
    fixed_rate = rate_by_year[YEARS.start]
    cache: dict = {}

    def tc(hid, D):
        k = (hid, D)
        if k not in cache:
            cache[k] = train_conds(by_horse.get(hid, []), D, gaps) if hid else []
        return cache[k]

    rows, info = [], {"races": 0, "skipped_few_runs": 0, "rules_base": 0, "rules_plus": 0, "rules_plus_with_training": 0,
                      "cur_with_training": 0, "cur": 0}
    for r in races:
        runs = gf.main_runs(idx, r.name, r.date, r.tcode, r.surface, r.distance)
        if len(runs) < pb.MIN_RUNS:
            info["skipped_few_runs"] += 1
            continue
        info["races"] += 1
        prow = pb.past_rows(idx, wc_of, runs)
        ptc = [tc(hid, rr.date) for rr, rws in runs for hid, *_x in rws]
        prate = [fixed_rate.get(gt.pop_band(pop)) if gt.pop_band(pop) else None for _rr, rws in runs for *_x, pop, _num in rws]
        phid = [hid for _rr, rws in runs for hid, *_x in rws]
        rb = selector([(c, y, rt, h) for (c, y), rt, h in zip(prow, prate, phid)])
        rp = selector([(c | set(t), y, rt, h) for (c, y), t, rt, h in zip(prow, ptc, prate, phid)])
        info["rules_base"] += len(rb)
        info["rules_plus"] += len(rp)
        info["rules_plus_with_training"] += sum(1 for ru in rp if any(is_training_key(k) for k in ru["key"].split("|")))
        alt_rules = {}
        if alt:
            ab = alt([(c, y, rt, h) for (c, y), rt, h in zip(prow, prate, phid)])
            ap = alt([(c | set(t), y, rt, h) for (c, y), t, rt, h in zip(prow, ptc, prate, phid)])
            alt_rules = {name: (ab[name], ap[name]) for name in ab}
        ents = [x for x in idx.entries.get(r.rid, []) if x[3]]
        for hid, pp, jid, fin, pop, num in ents:
            c = pb.conds_of(idx, wc_of, r, ents, hid, pp, jid, num)
            t = tc(hid, r.date)
            info["cur"] += 1
            info["cur_with_training"] += bool(t)
            cp = c | set(t)
            fb = any(set(ru["key"].split("|")) <= c for ru in rb)
            fp = any(set(ru["key"].split("|")) <= cp for ru in rp)
            b = gt.pop_band(pop)
            rows.append({"year": int(r.date[:4]), "rid": r.rid, "fb": fb, "fp": fp, "top3": fin <= 3, "fin": fin, "pop": pop,
                         "band": b, "rate": rate_by_year[int(r.date[:4])].get(b) if b else None, "odds": odds.get((r.rid, num))})
            if alt_rules:
                rows[-1]["alt"] = {name: (any(set(ru["key"].split("|")) <= c for ru in ab),
                                          any(set(ru["key"].split("|")) <= cp for ru in ap))
                                   for name, (ab, ap) in alt_rules.items()}
    return rows, info


def is_training_key(k: str) -> bool:
    return ge.factor(k) in ("TK", "TE", "TA", "TS", "TW")


def summary(xs: list) -> dict:
    """phase120 の summarize と同じ量(候補の集合 1 つ)。"""
    if not xs:
        return {"n": 0}
    wb = [x for x in xs if x["band"] and x["rate"] is not None]
    per_race = defaultdict(lambda: [0, 0.0])
    for x in wb:
        per_race[x["rid"]][0] += 1
        per_race[x["rid"]][1] += x["top3"] - x["rate"]
    wo = [x for x in xs if x["odds"]]
    years = {}
    for y in YEARS:
        yb = [x for x in wb if x["year"] == y]
        if yb:
            years[str(y)] = [round(sum(x["top3"] - x["rate"] for x in yb) / len(yb) * 100, 2), len(yb)]
    return {"n": len(xs), "top3": sum(x["top3"] for x in xs), "win": sum(x["fin"] == 1 for x in xs),
            "rate": round(sum(x["top3"] for x in xs) / len(xs) * 100, 2),
            "expected_from_band": round(sum(x["rate"] for x in wb) / len(wb) * 100, 2) if wb else None,
            "diff_pt": round(sum(x["top3"] - x["rate"] for x in wb) / len(wb) * 100, 2) if wb else None,
            "diff_ci": pb.boot_diff(per_race), "by_year": years, "n_races": len({x["rid"] for x in xs}),
            "win_return": round(sum(x["odds"] for x in wo if x["fin"] == 1) / len(wo) * 100, 1) if wo else None}


def paired(rows: list) -> dict:
    """同じレースで対にした (plus の候補の差の平均) − (base の候補の差の平均)。レース単位のブートストラップ。"""
    per = defaultdict(lambda: np.zeros(4))      # [n_p, sum_p, n_b, sum_b]
    for x in rows:
        if not (x["band"] and x["rate"] is not None):
            continue
        d = x["top3"] - x["rate"]
        if x["fp"]:
            per[x["rid"]][:2] += (1, d)
        if x["fb"]:
            per[x["rid"]][2:] += (1, d)
    arr = np.array(list(per.values()))
    if not len(arr):
        return {"n_races": 0}

    def stat(a):
        return a[1] / a[0] - a[3] / a[2] if a[0] and a[2] else np.nan

    est = stat(arr.sum(0))
    rng = np.random.default_rng(pb.SEED)
    R = len(arr)
    bs = [stat(np.bincount(rng.integers(0, R, R), minlength=R) @ arr) for _ in range(pb.B)]
    return {"n_races": R, "diff_pt": round(float(est) * 100, 2),
            "ci": [round(float(np.nanpercentile(bs, 2.5)) * 100, 2), round(float(np.nanpercentile(bs, 97.5)) * 100, 2)]}


def judge(added: dict, pair: dict) -> dict:
    """表示に加える目安(設計 3 章、すべて満たす)。"""
    ci = added.get("diff_ci") or [None, None]
    neg = sum(1 for v, _n in added.get("by_year", {}).values() if v < 0)
    c1 = added.get("n", 0) >= MIN_ADDED and ci[1] is not None and ci[1] < 0 and neg >= MIN_NEG_YEARS
    c2 = pair.get("diff_pt") is not None and pair["diff_pt"] <= 0
    return {"added_n_ok": added.get("n", 0) >= MIN_ADDED, "added_ci_upper_lt0": ci[1] is not None and ci[1] < 0,
            "neg_years": neg, "plus_not_worse": c2, "meets": bool(c1 and c2)}


# ---- 実行 ---------------------------------------------------------------------------
def prepare():
    idx, wc_of, odds = ge.load()
    all_races = ge.graded_races(idx, ("2000-01-01", LAST))
    by_year = defaultdict(list)
    for r in all_races:
        by_year[int(r.date[:4])].append(r)
    band_cum, rate_by_year = defaultdict(lambda: [0, 0]), {}
    for y in range(2000, YEARS.stop):
        rate_by_year[y] = {b: v[1] / v[0] for b, v in band_cum.items() if v[0]}
        for r in by_year[y]:
            for hid, pp, jid, fin, pop, num in idx.entries.get(r.rid, []):
                b = gt.pop_band(pop)
                if fin and b:
                    band_cum[b][0] += 1
                    band_cum[b][1] += fin <= 3
    hids = {e[0] for r in all_races if r.date >= TRAIN_FROM for e in idx.entries.get(r.rid, []) if e[0]}
    by_horse, n_day = load_slope(hids)
    races = [r for y in YEARS for r in by_year[y]]
    return idx, wc_of, odds, by_horse, n_day, races, rate_by_year, max(r.date for r in all_races)


def verify_hist(db: Path = HIST_DB) -> dict:
    """取り込みの内部の検査(phase49 3.3 と同じ量を 2003〜2018 に)。年 × トレセンの行数・日数・合計とラップの差、4 日超の空き、取り込みの記録。"""
    from training import verify as tv
    c = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    out = {"by_year": [dict(zip(("year", "center", "rows", "days", "sum_mismatch"), r)) for r in c.execute(
        "SELECT substr(date,1,4), center, COUNT(*), COUNT(DISTINCT date), SUM(sum_mismatch) FROM training_slope GROUP BY 1, 2 ORDER BY 1, 2")]}
    gaps = []
    for ce in (0, 1):
        days = [r[0] for r in c.execute("SELECT DISTINCT date FROM training_slope WHERE center=? ORDER BY date", (ce,))]
        gaps += [{"center": ce, "after": a, "next": b} for a, b in zip(days, days[1:]) if (day(b) - day(a)).days > tv.GAP_DAYS]
    out["gaps_over_days"] = gaps
    log = c.execute("SELECT COUNT(*), SUM(lines), SUM(inserted), SUM(same), SUM(bad), SUM(conflicts) FROM training_ingest_log").fetchone()
    out["ingest_log"] = dict(zip(("files", "lines", "inserted", "same", "bad", "conflicts"), log))
    out["conflict_rows"] = c.execute("SELECT COUNT(*) FROM training_conflict").fetchone()[0]
    c.close()
    return out


def boundary(n_day: dict) -> dict:
    out = {}
    for ce in (0, 1):
        a = [n for (d, c), n in n_day.items() if c == ce and d.startswith("2018-12")]
        b = [n for (d, c), n in n_day.items() if c == ce and d.startswith("2019-01")]
        ma, mb = (statistics.median(a) if a else None), (statistics.median(b) if b else None)
        out[str(ce)] = {"2018-12": ma, "2019-01": mb, "ok": bool(ma and mb and abs(mb - ma) / ma < BOUNDARY_TOL)}
    return out


def _write(name: str, obj) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")


def run_counts() -> dict:
    if (OUT_DIR / "counts.json").exists():
        raise RuntimeError("counts.json が既にあります")
    idx, wc_of, odds, by_horse, n_day, races, rate_by_year, maxd = prepare()
    gaps = gap_days(n_day)
    rows, info = evaluate(idx, wc_of, odds, by_horse, gaps, races, rate_by_year)
    per_year = defaultdict(lambda: {"added": 0, "removed": 0, "base": 0, "plus": 0})
    for x in rows:                      # 印の数だけ(着順・3着内は使わない)
        py = per_year[str(x["year"])]
        py["added"] += x["fp"] and not x["fb"]
        py["removed"] += x["fb"] and not x["fp"]
        py["base"] += x["fb"]
        py["plus"] += x["fp"]
    out = {"head": ge.head(), "max_date_read": maxd, "fingerprint": fingerprint(), "verify_hist": verify_hist(), "train_days": len(n_day),
           "gap_days": len(gaps), "gap_days_by_year": {y: sum(1 for d, _c in gaps if d[:4] == y) for y in sorted({d[:4] for d, _ in gaps})},
           "boundary": boundary(n_day), "info": info, "flags_by_year": dict(sorted(per_year.items())),
           "added_total": sum(v["added"] for v in per_year.values())}
    _write("counts.json", out)
    return out


def run() -> dict:
    if (OUT_DIR / "run.json").exists():
        raise RuntimeError("run.json が既にあります(1 回だけ)")
    counts = json.loads((OUT_DIR / "counts.json").read_text(encoding="utf-8"))
    if not all(v["ok"] for v in counts["boundary"].values()):
        raise RuntimeError("DB の境目の頭数が 20% 以上違う(実行の前にユーザーと相談)")
    if fingerprint() != counts["fingerprint"]:
        raise RuntimeError("調教の行が counts の時点と違います")
    idx, wc_of, odds, by_horse, n_day, races, rate_by_year, maxd = prepare()
    rows, info = evaluate(idx, wc_of, odds, by_horse, gap_days(n_day), races, rate_by_year)
    if info != counts["info"]:
        raise RuntimeError("規則・候補の数が counts と違います")
    added = summary([x for x in rows if x["fp"] and not x["fb"]])
    pair = paired(rows)
    out = {"head": ge.head(), "max_date_read": maxd, "info": info,
           "added": added, "removed": summary([x for x in rows if x["fb"] and not x["fp"]]),
           "base_all": summary([x for x in rows if x["fb"]]), "plus_all": summary([x for x in rows if x["fp"]]),
           "not_flagged_plus": summary([x for x in rows if not x["fp"]]),
           "added_pop1_3": summary([x for x in rows if x["fp"] and not x["fb"] and x["pop"] and x["pop"] <= 3]),
           "paired_plus_minus_base": pair, "judge": judge(added, pair)}
    _write("run.json", out)
    return out


def _sel(n: int):
    return lambda rows: select_v2(rows, min_n=n, top=V2_TOP)


TUNE_GRID = [(r, p, t) for r in (0.5, 0.3) for p in (0.10, 0.05, 0.02, 0.01) for t in (10, 5, 3)]


def _multi(rows: list) -> dict:
    st = _v2_stats(rows, V2_N)
    return {f"r{r}_p{p}_t{t}": _v2_pick(st, t, r, p) for r, p, t in TUNE_GRID}


def run_tune2() -> dict:
    """規則 v2 を締める値の格子ごとの候補の数(ユーザーの判断 2026-10-28: 候補は出走の 10〜15%)。着順を見ない。"""
    if (OUT_DIR / "tune2.json").exists():
        raise RuntimeError("tune2.json が既にあります")
    idx, wc_of, odds, by_horse, n_day, races, rate_by_year, maxd = prepare()
    rows, _info = evaluate(idx, wc_of, odds, by_horse, gap_days(n_day), races, rate_by_year, _sel(V2_N), _multi)
    out = {"head": ge.head(), "max_date_read": maxd, "n": V2_N, "cur": len(rows), "grid": {}}
    for r, p, t in TUNE_GRID:
        name = f"r{r}_p{p}_t{t}"
        f = _flags([{"year": x["year"], "fb": x["alt"][name][0], "fp": x["alt"][name][1]} for x in rows if "alt" in x])
        out["grid"][name] = {"ratio": r, "p": p, "top": t, "base_share": round(f["base"] / len(rows), 4),
                             "plus_share": round(f["plus"] / len(rows), 4), "added": f["added"], "removed": f["removed"],
                             "years_with_added": sum(1 for v in f["by_year"].values() if v["added"] > 0)}
    _write("tune2.json", out)
    return out


def _flags(rows: list) -> dict:
    per = defaultdict(lambda: {"added": 0, "removed": 0, "base": 0, "plus": 0})
    for x in rows:                      # 印の数だけ(着順・3着内は使わない)
        py = per[str(x["year"])]
        py["added"] += x["fp"] and not x["fb"]
        py["removed"] += x["fb"] and not x["fp"]
        py["base"] += x["fb"]
        py["plus"] += x["fp"]
    return {"by_year": dict(sorted(per.items())), **{k: sum(v[k] for v in per.values()) for k in ("added", "removed", "base", "plus")}}


def run_counts2() -> dict:
    """規則 v2 の件数(設計 5b)。着順を見ない。"""
    if (OUT_DIR / "counts2.json").exists():
        raise RuntimeError("counts2.json が既にあります")
    idx, wc_of, odds, by_horse, n_day, races, rate_by_year, maxd = prepare()
    gaps = gap_days(n_day)
    out = {"head": ge.head(), "max_date_read": maxd, "fingerprint": fingerprint(), "boundary": boundary(n_day),
           "fixed_band_rate": rate_by_year[YEARS.start], "params": {"n": V2_N, "n_sens": V2_N_SENS, "ratio": V2_RATIO, "p": V2_P, "top": V2_TOP}}
    for n in (V2_N, V2_N_SENS):
        rows, info = evaluate(idx, wc_of, odds, by_horse, gaps, races, rate_by_year, _sel(n))
        out[f"n{n}"] = {"info": info, "flags": _flags(rows)}
    _write("counts2.json", out)
    return out


def run2() -> dict:
    """規則 v2 の本番(1 回だけ)。"""
    if (OUT_DIR / "run2.json").exists():
        raise RuntimeError("run2.json が既にあります(1 回だけ)")
    counts = json.loads((OUT_DIR / "counts2.json").read_text(encoding="utf-8"))
    if not all(v["ok"] for v in counts["boundary"].values()):
        raise RuntimeError("DB の境目の頭数が 20% 以上違う(実行の前にユーザーと相談)")
    if fingerprint() != counts["fingerprint"]:
        raise RuntimeError("調教の行が counts2 の時点と違います")
    idx, wc_of, odds, by_horse, n_day, races, rate_by_year, maxd = prepare()
    gaps = gap_days(n_day)
    out = {"head": ge.head(), "max_date_read": maxd, "params": counts["params"]}
    for n in (V2_N, V2_N_SENS):
        rows, info = evaluate(idx, wc_of, odds, by_horse, gaps, races, rate_by_year, _sel(n))
        if info != counts[f"n{n}"]["info"]:
            raise RuntimeError(f"N ≥ {n} の規則・候補の数が counts2 と違います")
        added, pair = summary([x for x in rows if x["fp"] and not x["fb"]]), paired(rows)
        out[f"n{n}"] = {"info": info, "added": added, "removed": summary([x for x in rows if x["fb"] and not x["fp"]]),
                        "base_all": summary([x for x in rows if x["fb"]]), "plus_all": summary([x for x in rows if x["fp"]]),
                        "base_pop1_3": summary([x for x in rows if x["fb"] and x["pop"] and x["pop"] <= 3]),
                        "added_pop1_3": summary([x for x in rows if x["fp"] and not x["fb"] and x["pop"] and x["pop"] <= 3]),
                        "not_flagged_base": summary([x for x in rows if not x["fb"]]),   # 帯の率の合い方の記述(レビュー v2-3)
                        "paired_plus_minus_base": pair, "judge": judge(added, pair)}
    rows1, _i = evaluate(idx, wc_of, odds, by_horse, gaps, races, rate_by_year, select_v1)
    out["ref_v1_base_all"] = summary([x for x in rows1 if x["fb"]])     # 参考: 今の表示の規則(25 頭・0 頭)の 2010〜2019
    _write("run2.json", out)
    return out


def main(argv: list[str]) -> int:
    if "--counts" in argv:
        out = run_counts()
    elif "--run" in argv:
        out = run()
    elif "--counts2" in argv:
        out = run_counts2()
    elif "--tune2" in argv:
        out = run_tune2()
    elif "--run2" in argv:
        out = run2()
    else:
        print(__doc__)
        return 2
    print(json.dumps(out, ensure_ascii=False, indent=1, default=float))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
