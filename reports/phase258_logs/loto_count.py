"""phase258: 保存済みの SPAT4LOTO 結果一覧から、トリプル馬単の持ち越しを数える(記述だけ)。

使い方:
    uv run python reports/phase258_logs/loto_count.py --check-2026   # 2026 年の 1 ページだけで 11/10 の値を再現
    uv run python reports/phase258_logs/loto_count.py                # A・B・C → loto_count.json

定義は reports/phase258_triple_umatan_design.md 2.2。買い方 3 つと帯の線は結果を読む前に固定した物。
入力は data/raw/nankan_loto/loto_<年>.html(loto_fetch.py が保存)。地方の DB は読み取り専用で開く。
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sqlite3
import statistics
from pathlib import Path

import numpy as np
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = ROOT / "data" / "raw" / "nankan_loto"
OUT_PATH = Path(__file__).resolve().parent / "loto_count.json"
NAR_DB = ROOT / "keiba_nar.db"

JO = {"18": ("浦和", "42"), "19": ("船橋", "43"), "20": ("大井", "44"), "21": ("川崎", "45"), "36": ("門別", "30")}
HREF_RE = re.compile(r"/jyusyosiki/(\d{8})(\d{2})")
PAYOUT_RATE = 0.7
CAP_PER_10YEN = 60_000_000
BANDS = [
    ("なし", 0, 1),
    ("1,000万円未満", 1, 10_000_000),
    ("1,000〜3,000万円", 10_000_000, 30_000_000),
    ("3,000万円以上", 30_000_000, float("inf")),
]
TOP_BAND = "3,000万円以上"
REF_BAND = ("(参考)うち1億円以上", 100_000_000, float("inf"))
STRATS = {
    "小27点": ({1}, {2, 3, 4}),
    "中216点": ({1, 2}, {1, 2, 3, 4}),
    "大1728点": ({1, 2, 3}, {1, 2, 3, 4, 5}),
}
HOLDOUT = ("20260701", "20260930")  # 地方の取り置き。B・C から外す
C_FROM = "20231001"
SEED = 20261110
N_BOOT = 2000


def _num(text: str) -> int | None:
    m = re.search(r"\d[\d,]*", text)
    return int(m.group(0).replace(",", "")) if m else None


def parse_page(path: Path) -> list[dict]:
    # lxml はこのページを途中で切ってしまうので、標準の html.parser で読む
    soup = BeautifulSoup(path.read_bytes().decode("cp932", errors="replace"), "html.parser")
    out: list[dict] = []
    for tr in soup.select("tr.jdata"):
        try:
            out.append(_parse_row(tr))
        except Exception as exc:  # 形が違う行は中身を見せて止める
            html = re.sub(r"\s+", " ", str(tr))[:1500]
            raise SystemExit(f"[stop] {path.name}: 行が読めない({exc})\n{html}") from exc
    return out


def _parse_row(tr) -> dict:
    tds = tr.find_all("td", recursive=False)
    a = tr.select_one('a[href*="/jyusyosiki/"]')
    m = HREF_RE.search(a["href"])
    date, jo = m.group(1), m.group(2)
    if jo not in JO:
        raise ValueError(f"知らない場 {jo}")
    if "全返還" in tr.get_text():
        return {"date": date, "jo": jo, "void": True, "carry": _num(tds[-1].get_text())}
    if len(tds) != 14:
        raise ValueError(f"列が {len(tds)}")
    unit_yen = _num(tds[3].get_text())
    if not unit_yen or unit_yen % 10:
        raise ValueError(f"発売の単位 {tds[3].get_text()!r}")
    races = [_num(tds[i].get_text()) for i in (4, 6, 8)]
    tie = any("同着" in tds[i].get_text() for i in (0, 4, 6, 8))
    combos, pops = [], []
    for i in (5, 7, 9):
        nums = [int(x) for x in re.findall(r"ico-umanum(\d+)_", str(tds[i]))]
        pp = [int(x) for x in re.findall(r"\((\d+)人\)", tds[i].get_text())]
        if len(nums) != 2 or len(pp) != 2:
            raise ValueError(f"馬番・人気が読めない(列 {i})")
        combos.append(nums)
        pops.append(pp)
    for sp in tds[10].select(".sort_text"):
        sp.decompose()
    hits = _num(tds[10].get_text())
    pay = _num(tds[11].get_text())
    carry = _num(tds[13].get_text())
    if hits is None or carry is None or (hits > 0 and pay is None):
        raise ValueError("的中口数・払戻・繰越が読めない")
    return {
        "date": date, "jo": jo, "void": False, "unit": unit_yen // 10, "races": races, "tie": tie,
        "combos": combos, "pops": pops, "hits": hits, "pay": pay or 0, "carry": carry,
    }


def build_days(pages: dict[int, list[dict]]) -> tuple[list[dict], dict]:
    """ページをまたぐ重なりを日付と場で 1 つにし、場ごとに前回の繰越をつないで売上を逆算する。"""
    by_key: dict[tuple[str, str], dict] = {}
    meta = {"pages": {}, "overlap_same": 0, "overlap_diff": 0}
    for year in sorted(pages, reverse=True):
        grouped: dict[tuple[str, str], list[dict]] = {}
        for row in pages[year]:
            grouped.setdefault((row["date"], row["jo"]), []).append(row)
        dates = [k[0] for k in grouped]
        meta["pages"][str(year)] = {"rows": len(pages[year]), "days": len(grouped), "from": min(dates), "to": max(dates)}
        for key, rows in grouped.items():
            sig = sorted(json.dumps(r, sort_keys=True) for r in rows)
            if key in by_key:
                meta["overlap_same" if by_key[key]["sig"] == sig else "overlap_diff"] += 1
                continue
            by_key[key] = {"rows": rows, "sig": sig}
    days: list[dict] = []
    for (date, jo), v in by_key.items():
        rows = v["rows"]
        if any(r["void"] for r in rows):
            days.append({"date": date, "jo": jo, "void": True, "carry": rows[0]["carry"]})
            continue
        days.append({
            "date": date, "jo": jo, "void": False, "rows": rows, "unit": rows[0]["unit"],
            "tie": len(rows) > 1 or any(r["tie"] for r in rows),
            "hits": sum(r["hits"] for r in rows), "paid": sum(r["hits"] * r["pay"] for r in rows),
            "carry": max(r["carry"] for r in rows),
        })
    meta.update({"void_days": 0, "void_carry_mismatch": 0, "first_days": 0, "nonpositive_sales": [], "cap_days": 0, "units": {}})
    for jo in JO:
        prev = None
        chain = 0
        for d in sorted((x for x in days if x["jo"] == jo), key=lambda x: x["date"]):
            if d["void"]:
                meta["void_days"] += 1
                if prev is not None and d["carry"] != prev:
                    meta["void_carry_mismatch"] += 1
                continue
            d["prev"] = prev
            if prev is None:
                meta["first_days"] += 1
            else:
                d["pool"] = d["paid"] + d["carry"]
                d["sales"] = (d["pool"] - prev) / PAYOUT_RATE
                if d["sales"] <= 0:
                    meta["nonpositive_sales"].append({"date": d["date"], "jo": JO[jo][0], "prev": prev, "pool": d["pool"]})
                if d["hits"] > 0 and d["carry"] > 0:
                    meta["cap_days"] += 1
            if not prev:
                chain += 1
            d["chain"] = f"{jo}-{chain}"
            meta["units"][str(d["unit"])] = meta["units"].get(str(d["unit"]), 0) + 1
            prev = d["carry"]
    usable = [d for d in days if not d["void"] and d.get("prev") is not None and d["sales"] > 0]
    usable.sort(key=lambda x: (x["date"], x["jo"]))
    return usable, meta


def band_of(prev: int) -> str:
    for name, lo, hi in BANDS:
        if lo <= prev < hi:
            return name
    raise ValueError(prev)


def boot_ratio(num, den, rng, groups=None) -> list[float] | None:
    num = np.asarray(num, dtype=float)
    den = np.asarray(den, dtype=float)
    if groups is not None:
        _, inv = np.unique(np.asarray(groups), return_inverse=True)
        num = np.bincount(inv, weights=num)
        den = np.bincount(inv, weights=den)
    k = len(num)
    if k < 2:
        return None
    idx = rng.integers(0, k, size=(N_BOOT, k))
    r = num[idx].sum(axis=1) / den[idx].sum(axis=1)
    return [round(float(np.percentile(r, 2.5)), 4), round(float(np.percentile(r, 97.5)), 4)]


def summarize_a(days: list[dict], rng) -> dict:
    if not days:
        return {"days": 0}
    sales = sum(d["sales"] for d in days)
    ratios = [d["pool"] / d["sales"] for d in days]
    return {
        "days": len(days),
        "no_hit": sum(d["hits"] == 0 for d in days),
        "paid_over_sales": round(sum(d["paid"] for d in days) / sales, 4),
        "paid_over_sales_ci": boot_ratio([d["paid"] for d in days], [d["sales"] for d in days], rng, [d["chain"] for d in days]),
        "pool_over_sales": round(sum(d["pool"] for d in days) / sales, 4),
        "pool_over_sales_min": round(min(ratios), 4),
        "pool_over_sales_max": round(max(ratios), 4),
        "pool_over_100_days": sum(r > 1 for r in ratios),
        "median_sales": round(statistics.median(d["sales"] for d in days)),
        "median_prev": round(statistics.median(d["prev"] for d in days)),
    }


def n_points(first: set[int], second: set[int]) -> int:
    return sum(len(second - {f}) for f in first) ** 3


def strat_day(d: dict, first: set[int], second: set[int]) -> tuple[float, float, bool, int]:
    """その日の 費用・払戻・当たりか・同着で 0 口の行に当たった数。自分の口数を足して割る。"""
    m = d["unit"]
    cost = n_points(first, second) * m * 10

    def match(r: dict) -> bool:
        return all(p1 in first and p2 in second and p1 != p2 for p1, p2 in r["pops"])

    win, matched, tie_zero = 0.0, False, 0
    if not d["tie"]:
        if match(d["rows"][0]):
            matched = True
            per10 = min((d["pool"] + PAYOUT_RATE * cost) / (d["hits"] + m), CAP_PER_10YEN)
            win = m * math.floor(per10)
    else:
        for r in d["rows"]:
            if match(r):
                matched = True
                if r["hits"] > 0:
                    win += m * math.floor(r["hits"] * r["pay"] / (r["hits"] + m))
                else:
                    tie_zero += 1
    return cost, win, matched, tie_zero


def summarize_b(days: list[dict], first: set[int], second: set[int], rng) -> dict:
    if not days:
        return {"days": 0}
    res = [strat_day(d, first, second) for d in days]
    cost = [r[0] for r in res]
    win = [r[1] for r in res]
    total = sum(win)
    return {
        "days": len(days),
        "hit_days": sum(r[2] for r in res),
        "tie_zero_rows": sum(r[3] for r in res),
        "cost": round(sum(cost)),
        "payout": round(total),
        "roi": round(total / sum(cost), 4),
        "roi_ci": boot_ratio(win, cost, rng),
        "top1_share": round(max(win) / total, 4) if total else None,
        "avg_bettor": round(sum(d["paid"] for d in days) / sum(d["sales"] for d in days), 4),
    }


def in_holdout(d: dict) -> bool:
    return HOLDOUT[0] <= d["date"] <= HOLDOUT[1]


def count_c(days: list[dict], rng) -> dict:
    """当たった組の売れ方: s = 的中口数 ÷ 発売口数 × 3 レースの馬単の払戻倍率の積。"""
    con = sqlite3.connect(f"file:{NAR_DB.as_posix()}?mode=ro", uri=True)
    prods, ss, nohit = [], [], []
    missing = 0
    for d in days:
        if d["tie"] or in_holdout(d) or d["date"] < C_FROM:
            continue
        iso = f"{d['date'][:4]}-{d['date'][4:6]}-{d['date'][6:]}"
        q = ("select r.race_id, p.combination, p.payout_yen from races r join payouts p on p.race_id = r.race_id "
             "where r.track_code = ? and r.date = ? and p.bet_type = '馬単'")
        table: dict[tuple[int, tuple[int, ...]], int] = {}
        for race_id, comb, yen in con.execute(q, (JO[d["jo"]][1], iso)):
            table[(int(str(race_id)[-2:]), tuple(int(x) for x in re.findall(r"\d+", str(comb))))] = yen
        row = d["rows"][0]
        yens = [table.get((rn, tuple(c))) for rn, c in zip(row["races"], row["combos"])]
        if any(y is None for y in yens):
            missing += 1
            continue
        prod = math.prod(y / 100 for y in yens)
        prods.append(prod)
        ss.append(d["hits"] / (d["sales"] / 10) * prod)
        nohit.append(d["hits"] == 0)
    con.close()
    out = {"days": len(prods), "db_missing_days": missing}
    if len(prods) < 30:
        return out
    prods_a, ss_a, nohit_a = np.array(prods), np.array(ss), np.array(nohit)
    cuts = np.quantile(prods_a, [1 / 3, 2 / 3])
    grp = np.digitize(prods_a, cuts)
    overall = float(ss_a.mean())
    out["mean_s"] = round(overall, 4)
    idx = rng.integers(0, len(ss_a), size=(N_BOOT, len(ss_a)))
    out["tertiles"] = []
    for g, name in enumerate(["積が小さい(人気の組)", "中", "積が大きい(人気薄の組)"]):
        sel = grp == g
        boot = []
        for row_idx in idx:
            s_b, g_b = ss_a[row_idx], sel[row_idx]
            if g_b.any() and s_b.mean() > 0:
                boot.append(s_b[g_b].mean() / s_b.mean())
        out["tertiles"].append({
            "name": name, "days": int(sel.sum()), "no_hit": int(nohit_a[sel].sum()),
            "median_prod": round(float(np.median(prods_a[sel]))),
            "mean_s": round(float(ss_a[sel].mean()), 4),
            "ratio_to_all": round(float(ss_a[sel].mean()) / overall, 4),
            "ratio_ci": [round(float(np.percentile(boot, 2.5)), 4), round(float(np.percentile(boot, 97.5)), 4)],
        })
    return out


def check_2026() -> None:
    """11/10 にブラウザの上で出した値(2026 年の 1 ページだけ、各場の最初の日を外す)を再現する。"""
    days, meta = build_days({2026: parse_page(RAW_DIR / "loto_2026.html")})
    rng = np.random.default_rng(SEED)
    expect = {"なし": (236, 63, 0.511), "1,000万円未満": (23, 2, 0.795), "1,000〜3,000万円": (42, 8, 0.709), "3,000万円以上": (12, 3, 0.866)}
    ok = len(days) == 313
    print(f"使える日 {len(days)}(見込み 313)/ 全返還 {meta['void_days']} / 売上 0 以下 {len(meta['nonpositive_sales'])}")
    for name, _, _ in BANDS:
        s = summarize_a([d for d in days if band_of(d["prev"]) == name], rng)
        e = expect[name]
        same = s["days"] == e[0] and s["no_hit"] == e[1] and abs(s["paid_over_sales"] - e[2]) < 0.0006
        ok = ok and same
        print(f"  {name}: {s['days']} 回・的中なし {s['no_hit']}・払戻÷売上 {s['paid_over_sales']:.3f}"
              f"(見込み {e[0]}・{e[1]}・{e[2]:.3f}){'' if same else ' ← 違う'}")
    if not ok:
        raise SystemExit("[stop] 11/10 の値と合わない")
    print("照合 OK")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check-2026", action="store_true")
    args = ap.parse_args()
    if args.check_2026:
        check_2026()
        return
    paths = sorted(RAW_DIR.glob("loto_*.html"))
    pages = {int(p.stem.split("_")[1]): parse_page(p) for p in paths}
    if sorted(pages) != list(range(2014, 2027)):
        raise SystemExit(f"[stop] 13 ページそろっていない: {sorted(pages)}")
    days, meta = build_days(pages)
    rng = np.random.default_rng(SEED)
    periods = {
        "2014-2025(主)": [d for d in days if d["date"] < "20260101"],
        "2026(参考)": [d for d in days if d["date"] >= "20260101"],
        "全部": days,
    }
    out: dict = {"meta": meta, "A": {}, "A_top_band_by_year": {}, "B": {}, "C": {}}
    for pname, pdays in periods.items():
        out["A"][pname] = {name: summarize_a([d for d in pdays if band_of(d["prev"]) == name], rng) for name, _, _ in BANDS}
        out["A"][pname][REF_BAND[0]] = summarize_a([d for d in pdays if d["prev"] >= REF_BAND[1]], rng)
        bdays = [d for d in pdays if not in_holdout(d)]
        out["B"][pname] = {}
        for name in [b[0] for b in BANDS] + ["全部の帯"]:
            sel = bdays if name == "全部の帯" else [d for d in bdays if band_of(d["prev"]) == name]
            out["B"][pname][name] = {sname: summarize_b(sel, f, t, rng) for sname, (f, t) in STRATS.items()}
    for year in range(2014, 2027):
        sel = [d for d in days if d["date"][:4] == str(year) and band_of(d["prev"]) == TOP_BAND]
        out["A_top_band_by_year"][str(year)] = summarize_a(sel, rng)
    out["C"] = count_c(days, rng)
    out["meta"]["usable_days"] = len(days)
    out["meta"]["from"] = days[0]["date"]
    out["meta"]["to"] = days[-1]["date"]
    # 回ごとの値は JSON に残さない(サイトの利用条件は配布・転載不可。送るのは集計だけ)
    for row in meta["nonpositive_sales"]:
        print("売上が 0 以下になった日:", row)
    out["meta"]["nonpositive_sales"] = len(meta["nonpositive_sales"])
    OUT_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out["meta"], ensure_ascii=False, indent=1))
    print(f"→ {OUT_PATH.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
