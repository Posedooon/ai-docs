"""phase224: WIN5 のキャリーオーバーの回の実効の期待値(計算機)。

TARGET の手元の JV-Data WF(C:\\TFJV\\W5_DATA)を読むだけ。着順・出走馬は読まない。
設計: reports/phase224_win5_carryover_design.md(位置は 2 章、計算は 3 章)。

使い方:
    uv run python scripts/phase224_win5_carryover.py [--root C:\\TFJV\\W5_DATA] [--force]
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path

RECORD_LEN = 7217
HEADER_LEN = 166
ENTRY_LEN = 29
MAX_ENTRIES = 243
OUT_DIR = Path("reports/phase224_logs")


def _num(text: str) -> int | None:
    text = text.strip()
    return int(text) if text else None


def parse_record(raw: bytes) -> dict:
    """WF 1 件を読む。空(中止)の回は sales=None。"""
    s = raw.decode("cp932", errors="replace")
    if len(s) != RECORD_LEN:
        raise ValueError(f"record length {len(s)} != {RECORD_LEN}")
    rec = {
        "kind": s[2],
        "date": s[11:19],
        "races": [s[21 + 8 * i:29 + 8 * i] for i in range(5)],
        "sales": _num(s[67:78]),
        "alive": [_num(s[78 + 11 * i:89 + 11 * i]) or 0 for i in range(5)],
        "flag_refund": s[133] == "1",
        "flag_void": s[134] == "1",
        "flag_nowin": s[135] == "1",
        "c_in": _num(s[136:151]) or 0,
        "c_out": _num(s[151:166]) or 0,
        "entries": [],
    }
    for k in range(MAX_ENTRIES):
        e = s[HEADER_LEN + ENTRY_LEN * k:HEADER_LEN + ENTRY_LEN * (k + 1)]
        if not e.strip():
            break
        rec["entries"].append({"combo": e[:10], "payout": _num(e[10:19]) or 0, "tickets": _num(e[19:29]) or 0})
    return rec


def load(root: Path) -> list[dict]:
    recs = []
    for path in sorted(root.rglob("WF*.DAT")):
        rec = parse_record(path.read_bytes())
        rec["file"] = path.name
        recs.append(rec)
    return recs


def summarize(recs: list[dict]) -> tuple[dict, list[dict]]:
    held: list[dict] = []
    skipped = Counter()
    for rec in recs:
        if rec["sales"] is None:
            skipped["中止(空)"] += 1
            continue
        if rec["flag_void"] or (rec["sales"] > 0 and sum(rec["alive"]) == 0):
            skipped["不成立(返還)"] += 1
            continue
        s_yen = rec["sales"] * 100
        paid = sum(e["payout"] * e["tickets"] for e in rec["entries"])
        winners = sum(e["tickets"] for e in rec["entries"])
        c_in, c_out = rec["c_in"], rec["c_out"]
        if winners > 0:
            rate = (paid - c_in) / s_yen
        else:
            rate = (c_out - c_in) / s_yen
        held.append({
            "date": rec["date"], "year": rec["date"][:4], "sales_yen": s_yen, "c_in": c_in, "c_out": c_out,
            "winners": winners, "paid": paid, "rate": round(rate, 4),
            "e": round(paid / s_yen, 4), "e_star": round(rate + c_in / s_yen, 4),
            "c_ratio": round(c_in / s_yen, 4),
            "payout_max": max((e["payout"] for e in rec["entries"]), default=0),
            "n_entries": len(rec["entries"]), "nowin": winners == 0,
        })
    # 事前の目安: 持ち越し ÷ 前の回の売上
    prev_sales = None
    for row in held:
        row["c_ratio_prev"] = round(row["c_in"] / prev_sales, 4) if prev_sales else 0.0
        prev_sales = row["sales_yen"]
    # 守り: 初期 = 前の回の残高
    mismatch = []
    for a, b in zip(held, held[1:]):
        if a["c_out"] != b["c_in"]:
            mismatch.append({"prev": a["date"], "next": b["date"], "prev_out": a["c_out"], "next_in": b["c_in"]})

    def group(rows: list[dict]) -> dict:
        if not rows:
            return {"n": 0}
        es = [r["e"] for r in rows]
        pays = [r["payout_max"] for r in rows if r["winners"] > 0]
        return {
            "n": len(rows),
            "e_mean": round(sum(es) / len(es), 4),
            "e_median": round(statistics.median(es), 4),
            "e_ge_1.0": sum(1 for r in rows if r["e"] >= 1.0),
            "e_ge_1.2": sum(1 for r in rows if r["e"] >= 1.2),
            "nowin": sum(1 for r in rows if r["nowin"]),
            "sales_median_yen": int(statistics.median(r["sales_yen"] for r in rows)),
            "payout_median": int(statistics.median(pays)) if pays else None,
            "payout_max": max(pays) if pays else None,
            "years": dict(sorted(Counter(r["year"] for r in rows).items())),
        }

    by_year = defaultdict(list)
    for r in held:
        by_year[r["year"]].append(r)
    year_table = {}
    for y in sorted(by_year):
        rows = by_year[y]
        base = [r["rate"] for r in rows if r["winners"] > 0]
        year_table[y] = {
            "n": len(rows), "nowin": sum(1 for r in rows if r["nowin"]),
            "c_in_gt0": sum(1 for r in rows if r["c_in"] > 0),
            "e_ge_1.0": sum(1 for r in rows if r["e"] >= 1.0),
            "rate_median": round(statistics.median(base), 4) if base else None,
            "rate_gt_0.71_n": sum(1 for r in rows if r["winners"] > 0 and r["rate"] > 0.71),
            "sales_median_yen": int(statistics.median(r["sales_yen"] for r in rows)),
        }
    summary = {
        "files": len(recs), "held": len(held), "skipped": dict(skipped),
        "period": [held[0]["date"], held[-1]["date"]] if held else None,
        "carry_mismatch": mismatch,
        "all": group(held),
        "c_in_gt0": group([r for r in held if r["c_in"] > 0]),
        "c_ratio_ge_0.3": group([r for r in held if r["c_ratio"] >= 0.3]),
        "c_ratio_ge_0.5": group([r for r in held if r["c_ratio"] >= 0.5]),
        "c_ratio_prev_ge_0.3": group([r for r in held if r["c_ratio_prev"] >= 0.3]),
        "c_ratio_prev_ge_0.5": group([r for r in held if r["c_ratio_prev"] >= 0.5]),
        "e_ge_1.0_rounds": [
            {k: r[k] for k in ("date", "sales_yen", "c_in", "winners", "payout_max", "rate", "e", "c_ratio", "c_ratio_prev")}
            for r in held if r["e"] >= 1.0
        ],
        "by_year": year_table,
    }
    return summary, held


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=r"C:\TFJV\W5_DATA")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    out_json = OUT_DIR / "win5.json"
    out_csv = OUT_DIR / "win5_rounds.csv"
    if (out_json.exists() or out_csv.exists()) and not args.force:
        raise SystemExit(f"出力がある({out_json})。--force で上書き")
    recs = load(Path(args.root))
    summary, held = summarize(recs)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    with out_csv.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(held[0].keys()))
        w.writeheader()
        w.writerows(held)
    print(json.dumps({k: v for k, v in summary.items() if k not in ("e_ge_1.0_rounds", "by_year")}, ensure_ascii=False, indent=1))
    print("by_year")
    for y, v in summary["by_year"].items():
        print(y, v)
    print("e >= 1.0 rounds")
    for r in summary["e_ge_1.0_rounds"]:
        print(r)


if __name__ == "__main__":
    main()
