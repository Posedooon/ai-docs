"""phase226: JRA 公式のレーティング(重賞ランキングの月別ページ)の取り込みと、重賞の発走 10 分前の市場に対する記述。

設計 reports/phase226_jra_rating_design.md。fetch はユーザーの承認の後に 1 回(あるファイルは飛ばす)。
着順・払戻を読むのは run だけ。counts は QC(レース・馬名の当たり)と対象の件数だけ。

使い方:
    uv run python scripts/phase226_jra_rating.py fetch [--from 2018-01] [--to 2026-10]
    uv run python scripts/phase226_jra_rating.py parse
    uv run python scripts/phase226_jra_rating.py counts
    uv run python scripts/phase226_jra_rating.py run
"""
from __future__ import annotations

import argparse
import hashlib
import html as htmlmod
import json
import re
import subprocess
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase221_pool_depth as p  # noqa: E402
import phase222_class_split as c2  # noqa: E402
from keiba_ai import sources  # noqa: E402

THIS = Path(__file__).resolve()
RAW = ROOT / "data" / "raw" / "jra_rating"
PARSED = ROOT / "data" / "jra_rating" / "ratings.jsonl"
LOGS = ROOT / "reports" / "phase226_logs"
COUNTS, OUT = LOGS / "counts.json", LOGS / "run.json"
URL = "https://www.jra.go.jp/datafile/ranking/jyusyo/{y}/{m:02d}.html"
ORIGIN = "https://www.jra.go.jp/"
MAX_REQUESTS = 120
LAGS = (14, 7, 0)  # 主は 14 日(設計 3 章)。0 は「前日まで」(当日のレース自身の評価は使わない)
QC_GATE = 0.99
RANK_GROUPS = (("1", 1, 1), ("2-3", 2, 3), ("4-6", 4, 6), ("7+", 7, 999))
DIFF_GROUPS = (("0", 0, 0), ("-1..-3", -3, -1), ("-4..-7", -7, -4), ("-8-", -9999, -8))
ROMAN = {"Ⅰ": "G1", "Ⅱ": "G2", "Ⅲ": "G3"}
GRADE_RE = re.compile(r"(J[・･])?G([ⅠⅡⅢ])$")
NAME_RATING = re.compile(r"^(.*?)(\d{2,3})$")
DATE_RE = re.compile(r"(\d{1,2})月(\d{1,2})日")


# ---- 取得 ------------------------------------------------------------------------------------------

def months(a: str, b: str):
    y, m = int(a[:4]), int(a[5:7])
    y1, m1 = int(b[:4]), int(b[5:7])
    while (y, m) <= (y1, m1):
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def fetch(a: str, b: str) -> dict:
    from keiba_ai.cli import DEFAULT_USER_AGENT, build_default_fetcher

    RAW.mkdir(parents=True, exist_ok=True)
    f = build_default_fetcher(user_agent=DEFAULT_USER_AGENT, min_interval_seconds=3.0, max_requests_per_day=MAX_REQUESTS)
    got, skipped = [], []
    for y, m in months(a, b):
        out = RAW / f"{y}-{m:02d}.html"
        if out.exists():
            skipped.append(out.name)
            continue
        url = URL.format(y=y, m=m)
        if not url.startswith(ORIGIN):
            raise SystemExit(f"送り先が JRA 公式でない: {url}")
        r = f.get(url)
        r.encoding = "cp932"
        out.write_text(r.text, encoding="utf-8")
        got.append(out.name)
        print(f"{out.name} {r.status_code} {len(r.text)} 文字", flush=True)
    return {"got": len(got), "skipped": len(skipped), "requests": f._request_count, "first": got[:1], "last": got[-1:]}


# ---- 解析 ------------------------------------------------------------------------------------------

def norm_name(s: str) -> str:
    s = unicodedata.normalize("NFKC", s)
    s = re.sub(r"\s+", "", s)
    s = re.sub(r"\([^()]*\)$", "", s)  # 末尾の (米) など
    return s


def split_grade(raw: str) -> tuple[str, str]:
    s = raw.strip()
    m = GRADE_RE.search(s)
    if m:
        return s[:m.start()].strip(), ("J" if m.group(1) else "") + ROMAN[m.group(2)]
    if len(s) > 1 and s.endswith("L"):
        return s[:-1].strip(), "L"
    return s, "OP"


def parse_page(text: str, year: int, src: str) -> list[dict]:
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    out = []
    for table in re.findall(r"<table.*?</table>", text, flags=re.S):
        for tr in re.findall(r"<tr.*?</tr>", table, flags=re.S):
            cells = [htmlmod.unescape(re.sub(r"<[^>]+>", "", c)).replace("\xa0", " ") for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", tr, flags=re.S)]
            if len(cells) < 7:
                continue
            m = DATE_RE.search(cells[0])
            if not m:
                continue
            d = f"{year}-{int(m.group(1)):02d}-{int(m.group(2)):02d}"
            race_name, grade = split_grade(cells[2])
            finishers = []
            for pos, ch in enumerate(re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S)[3:7], start=1):
                # 実物は <span class="horse">名前</span><span class="rate">数値</span>(同着は 2 組)。予備に文字だけの形(名前+3 桁)
                pairs = re.findall(r'<span class="horse">(.*?)</span>\s*<span class="rate">\s*(\d{2,3})\s*</span>', ch, flags=re.S)
                if not pairs:
                    text_cell = htmlmod.unescape(re.sub(r"<[^>]+>", "\n", ch))
                    hits = (NAME_RATING.match(x.strip()) for x in text_cell.split("\n"))
                    pairs = [(h.group(1), h.group(2)) for h in hits if h and h.group(1).strip()]
                for name, rating in pairs:
                    name = htmlmod.unescape(re.sub(r"<[^>]+>", "", name)).replace("\xa0", " ").strip()
                    if name:
                        finishers.append({"pos": pos, "name_raw": name, "name": norm_name(name), "rating": int(rating), "dead_heat": len(pairs) > 1})
            if not finishers:
                continue  # まだ走っていないレース(空欄)
            for fin in finishers:
                out.append({"date": d, "track": cells[1].strip(), "race_raw": cells[2].strip(), "race_name": race_name, "grade": grade,
                            **fin, "src": src, "src_sha": sha})
    return out


def parse_all() -> dict:
    rows, files = [], sorted(RAW.glob("*.html"))
    for f in files:
        rows += parse_page(f.read_text(encoding="utf-8"), int(f.stem[:4]), f.stem)
    PARSED.parent.mkdir(parents=True, exist_ok=True)
    with PARSED.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    by_month = Counter(r["src"] for r in rows)
    return {"files": len(files), "rows": len(rows), "races": len({(r["date"], r["track"], r["race_raw"]) for r in rows}),
            "grades": dict(Counter(r["grade"] for r in rows)), "months": len(by_month), "sha": parsed_sha()}


def parsed_sha() -> str:
    return hashlib.sha256(PARSED.read_bytes()).hexdigest()[:12] if PARSED.exists() else ""


def load_parsed() -> list[dict]:
    return [json.loads(x) for x in PARSED.read_text(encoding="utf-8").splitlines() if x.strip()]


# ---- QC(結果は読まない) -------------------------------------------------------------------------

def db_names(until: str) -> tuple[dict, dict, set]:
    """(日×場 → [(race_id, race_name, 出走馬の名前の集合)], (race_id, 馬番) → 名前, 同名で 2 頭以上の名前)。"""
    ch = sources.central_db("research", until=until)
    conn = p._ro(ch.path)
    races = defaultdict(list)
    names_by_race: dict[str, set] = defaultdict(set)
    by_num: dict[tuple[str, int], str] = {}
    ids_by_name: dict[str, set] = defaultdict(set)
    for rid, hn, hid, name in conn.execute("SELECT e.race_id, e.horse_number, e.horse_id, e.horse_name FROM entries e JOIN races r ON r.race_id = e.race_id "
                                           "WHERE r.date >= '2018-01-01' AND r.date <= ?", (until,)):
        nn = norm_name(name or "")
        names_by_race[rid].add(nn)
        if hn is not None:
            by_num[(rid, int(hn))] = nn
        if hid:
            ids_by_name[nn].add(hid)
    for rid, d, tn, rn in conn.execute("SELECT race_id, date, track_name, race_name FROM races WHERE date >= '2018-01-01' AND date <= ?", (until,)):
        races[(d, (tn or "").strip())].append((rid, rn or "", names_by_race.get(rid, set())))
    conn.close()
    dup = {n for n, ids in ids_by_name.items() if len(ids) >= 2}
    return races, by_num, dup


def qc(rows: list[dict], races: dict, dmin: str, dmax: str) -> dict:
    by_race: dict[tuple, list] = defaultdict(list)
    for r in rows:
        if dmin <= r["date"] <= dmax:
            by_race[(r["date"], r["track"], r["race_raw"])].append(r)
    race_ok = name_ok = name_n = 0
    missing = []
    for (d, tr, raw), fins in sorted(by_race.items()):
        cands = races.get((d, tr), [])
        best = max(cands, key=lambda c: len({f["name"] for f in fins} & c[2]), default=None)
        names = {f["name"] for f in fins}
        hit = names & best[2] if best else set()
        name_n += len(names)
        name_ok += len(hit)
        if best and hit == names:
            race_ok += 1
        else:
            missing.append({"date": d, "track": tr, "race": raw, "db_race": best[1] if best else None, "missing": sorted(names - hit)})
    n = len(by_race)
    return {"page_races": n, "race_ok": race_ok, "race_ok_rate": round(race_ok / n, 4) if n else None,
            "names": name_n, "name_ok": name_ok, "name_ok_rate": round(name_ok / name_n, 4) if name_n else None,
            "pass": bool(n and race_ok / n >= QC_GATE and name_ok / name_n >= QC_GATE), "unmatched": missing}


# ---- 特徴 ------------------------------------------------------------------------------------------

def build_index(rows: list[dict], dup: set) -> tuple[dict, int]:
    idx: dict[str, list] = defaultdict(list)
    skipped = 0
    for r in rows:
        if r["name"] in dup:
            skipped += 1
            continue
        idx[r["name"]].append((date.fromisoformat(r["date"]), r["rating"]))
    for v in idx.values():
        v.sort()
    return idx, skipped


def best365(idx: dict, name: str, t: date, lag: int) -> int | None:
    lst = idx.get(name)
    if not lst:
        return None
    hi, lo = t - timedelta(days=max(lag, 1)), t - timedelta(days=365)  # lag 0 でも当日のレース自身の評価は使わない(前日まで)
    vals = [r for d, r in lst if lo <= d <= hi]
    return max(vals) if vals else None


def _group(v, groups) -> str:
    for name, lo, hi in groups:
        if lo <= v <= hi:
            return name
    return groups[-1][0]


def race_feats(r: p.Race, by_num: dict, idx: dict, lag: int) -> dict:
    """馬番 → {has, best, rank, diff}。評価のある馬だけ順位(同点は同順位)。"""
    t = date.fromisoformat(r.date)
    best = {n: best365(idx, by_num.get((r.rid, n), ""), t, lag) for n in r.t10}
    rated = sorted({v for v in best.values() if v is not None}, reverse=True)
    rank_of = {v: i + 1 for i, v in enumerate(rated)}
    mx = rated[0] if rated else None
    return {n: {"has": v is not None, "best": v, "rank": rank_of.get(v), "diff": (v - mx) if v is not None else None} for n, v in best.items()}


def race_rows(r: p.Race, idx_race: int, fixed: dict, feats: dict) -> list[dict]:
    mk = p.market_probs(r.t10, fixed)
    rk = p.ranks_of(r.t10)
    rows = []
    for n, (q, ew, e3) in mk.items():
        x = r.runners[n]
        f = x["fin"] if (x["ab"] in p.VALID_FINISH and x["fin"] and x["fin"] > 0) else None
        ft = feats[n]
        rows.append({"date": r.date, "year": r.date[:4], "race": idx_race, "pop": rk[n], "odds": r.t10[n], "expw": ew, "exp3": e3,
                     "win": f == 1, "top3": f is not None and f <= 3,
                     "win_ret": r.win_pay.get(n, 0) / 100.0, "place_ret": r.place_pay.get(n, 0) / 100.0,
                     "has": ft["has"], "rankg": _group(ft["rank"], RANK_GROUPS) if ft["has"] else "none",
                     "diffg": _group(ft["diff"], DIFF_GROUPS) if ft["has"] else "none",
                     "ikki": bool(ft["has"] and ft["rank"] <= 3 and r.t10[n] >= 10.0),
                     "danger": bool(rk[n] <= 3 and (not ft["has"] or ft["rank"] >= 7))})
    return rows


# ---- 集計 ------------------------------------------------------------------------------------------

class Table:
    def __init__(self, rows: list[dict]):
        self.rows, self.n = rows, len(rows)
        self.boot = p.Boot2([r["date"] for r in rows])
        self.day = np.array([self.boot.pos[r["date"]] for r in rows], dtype=np.int64)
        col = lambda k, dt=float: np.array([r[k] for r in rows], dtype=dt)  # noqa: E731
        self.race = col("race", np.int64)
        self.year, self.rankg, self.diffg = (np.array([r[k] for r in rows], dtype=object) for k in ("year", "rankg", "diffg"))
        self.pop, self.odds = col("pop"), col("odds")
        self.ex3 = np.array([r["top3"] - r["exp3"] for r in rows], dtype=float)
        self.win_ret, self.place_ret = col("win_ret"), col("place_ret")
        self.has, self.ikki, self.danger = col("has", bool), col("ikki", bool), col("danger", bool)
        self.ones = np.ones(self.n)

    def grp(self, mask: np.ndarray) -> dict:
        n = int(mask.sum())
        if n == 0:
            return {"n": 0}
        b, d = self.boot, self.day
        v = float(self.ex3[mask].mean()) * 100
        by_year = {}
        for y in sorted(set(self.year[mask].tolist())):
            m = mask & (self.year == y)
            if m.sum() >= 30:
                by_year[y] = round(float(self.ex3[m].mean()) * 100, 2)
        same = sum(1 for yv in by_year.values() if (yv > 0) == (v > 0))
        return {"n": n, "races": int(len(set(self.race[mask].tolist()))), "pop_mean": round(float(self.pop[mask].mean()), 2),
                "odds_median": round(float(np.median(self.odds[mask])), 1),
                "top3_pt": b.ratio(d, mask, self.ex3, self.ones, 100.0), "win_roi": b.ratio(d, mask, self.win_ret, self.ones, 100.0),
                "place_roi": b.ratio(d, mask, self.place_ret, self.ones, 100.0), "by_year": by_year, "years_same_sign": [same, len(by_year)]}

    def report(self) -> dict:
        all_ = np.ones(self.n, dtype=bool)
        fav = self.pop <= 3
        return {"all": self.grp(all_), "has": self.grp(self.has), "none": self.grp(~self.has),
                "has_vs_none_top3_pt": self.boot.diff(self.day, self.has, ~self.has, self.ex3, self.ones, 100.0),
                "rank": {g: self.grp(self.rankg == g) for g, _, _ in RANK_GROUPS},
                "diff": {g: self.grp(self.diffg == g) for g, _, _ in DIFF_GROUPS},
                "ikki": self.grp(self.ikki), "longshot_other": self.grp(~self.ikki & (self.odds >= 10.0)),
                "ikki_vs_other_top3_pt": self.boot.diff(self.day, self.ikki, ~self.ikki & (self.odds >= 10.0), self.ex3, self.ones, 100.0),
                "danger": self.grp(self.danger), "fav_other": self.grp(fav & ~self.danger),
                "danger_vs_fav_top3_pt": self.boot.diff(self.day, self.danger, fav & ~self.danger, self.ex3, self.ones, 100.0)}


# ---- counts と run ------------------------------------------------------------------------------

def git_head() -> str:
    return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def dirty() -> bool:
    r = subprocess.run(["git", "status", "--porcelain", "--", str(THIS.relative_to(ROOT))], cwd=ROOT, capture_output=True, text=True)
    return bool(r.stdout.strip())


def targets(results: bool):
    races, meta, _last = p.load_races(results)
    ok, why = p.attach_t10(races)
    cls = c2.load_classes()
    by_cls = {"重賞": [r for r in ok if cls.get(r.rid) == "重賞"], "OP": [r for r in ok if cls.get(r.rid) == "OP"]}
    return by_cls, meta, why


def run_counts() -> dict:
    rows = load_parsed()
    jmax = sources.jv_max_date()
    races, by_num, dup = db_names(jmax)
    q = qc(rows, races, "2020-01-01", jmax)
    idx, skipped = build_index(rows, dup)
    by_cls, meta, why = targets(results=False)
    cov = {}
    for cls, rs in by_cls.items():
        for lag in LAGS:
            n = has = 0
            for r in rs:
                ft = race_feats(r, by_num, idx, lag)
                n += len(ft)
                has += sum(1 for v in ft.values() if v["has"])
            cov[f"{cls}_lag{lag}"] = {"races": len(rs), "runners": n, "rated": has, "rate": round(has / n, 4) if n else None}
    return {"made_at": datetime.now(p.JST).isoformat(timespec="seconds"), "head": git_head(), "ratings_sha": parsed_sha(), "ratings_rows": len(rows),
            "ratings_months": sorted({r["src"] for r in rows})[:1] + sorted({r["src"] for r in rows})[-1:],
            "db": meta, "t10_reasons": dict(why), "dup_names": len(dup), "rows_skipped_dup": skipped, "qc": q, "coverage": cov}


def run_explore() -> dict:
    prev = json.loads(COUNTS.read_text(encoding="utf-8")) if COUNTS.exists() else None
    if prev is None or not prev["qc"]["pass"]:
        raise SystemExit("counts.json が無いか QC の門(99%)を通っていない(run しない)")
    if prev["ratings_sha"] != parsed_sha():
        raise SystemExit("ratings.jsonl が counts の時と違う(counts を取り直す)")
    rows_r = load_parsed()
    _races, by_num, dup = db_names(p.WINDOW[1])
    idx, _ = build_index(rows_r, dup)
    fixed = json.loads(p.P37_MARKET.read_text(encoding="utf-8"))["market"]
    by_cls, meta, why = targets(results=True)
    report, sizes = {}, {}
    for cls, rs in by_cls.items():
        for lag in LAGS:
            rows = []
            for i, r in enumerate(rs):
                if not r.has_pay:
                    continue
                rows += race_rows(r, i, fixed, race_feats(r, by_num, idx, lag))
            sizes[f"{cls}_lag{lag}"] = len(rows)
            report[f"{cls}_lag{lag}"] = Table(rows).report() if rows else {"n": 0}
    return {"made_at": datetime.now(p.JST).isoformat(timespec="seconds"), "head": git_head(), "window": list(p.WINDOW), "lags": list(LAGS),
            "ratings_sha": parsed_sha(), "db": meta, "t10_reasons": dict(why), "rows": sizes, "report": report}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=("fetch", "parse", "counts", "run"))
    ap.add_argument("--from", dest="a", default="2018-01")
    ap.add_argument("--to", dest="b", default="2026-10")
    a = ap.parse_args(argv)
    LOGS.mkdir(parents=True, exist_ok=True)
    if a.mode == "fetch":
        print(json.dumps(fetch(a.a, a.b), ensure_ascii=False))
    elif a.mode == "parse":
        print(json.dumps(parse_all(), ensure_ascii=False))
    elif a.mode == "counts":
        res = run_counts()
        COUNTS.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({k: v for k, v in res.items() if k != "qc"}, ensure_ascii=False))
        print(json.dumps({k: v for k, v in res["qc"].items() if k != "unmatched"}, ensure_ascii=False))
        print("unmatched", len(res["qc"]["unmatched"]), json.dumps(res["qc"]["unmatched"][:10], ensure_ascii=False))
    else:
        if OUT.exists():
            raise SystemExit(f"{OUT.name} がある(1 回だけ)")
        if dirty():
            raise SystemExit("このスクリプトに未コミットの変更がある。コミットしてから run")
        res = run_explore()
        text = json.dumps(res, ensure_ascii=False, indent=1)
        OUT.write_text(text, encoding="utf-8")
        print(json.dumps({k: v for k, v in res.items() if k != "report"}, ensure_ascii=False))
        print("run.json sha256", hashlib.sha256(text.encode("utf-8")).hexdigest()[:12])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
