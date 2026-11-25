"""phase338 ばんえいの 60 分前のオッズは発売中の値か(記述、設計 reports/phase338_banei_sale_check_design.md)。

  uv run python scripts/phase338_banei_sale_check.py   → reports/phase338_logs/sale_check.json

読むのは phase208 の記録 data/banei_odds/banei_odds.db の snap・snap_win だけ(mode=ro ですぐメモリへ写す)。
keiba_nar.db(着順・払戻)は開かない。phase245 の群(S・K)も作らない。
"""
from __future__ import annotations

import json
import sqlite3
import statistics
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import banei_sold as bs  # noqa: E402

OUT = ROOT / "reports" / "phase338_logs" / "sale_check.json"
TRACK = "65"
LINE = 0.95  # 設計 4 章の線(B・C とも)
M60_WINDOW = (50, 70)  # phase245 と同じ(config/banei_sold.json の window_min)
JST = timezone(timedelta(hours=9))


def odds_of(conn: sqlite3.Connection, snap_id: int) -> dict[int, float]:
    """取消の印が無く単勝 > 0 の馬だけ {馬番: 単勝}。"""
    return {n: o for n, o, sc in conn.execute(
        "SELECT horse_number, win_odds, scratched FROM snap_win WHERE snap_id=?", (snap_id,)) if not sc and o and o > 0}


def book_sum(odds: dict[int, float]) -> float | None:
    """Σ(1 ÷ 単勝)。馬がいなければ None。"""
    return sum(1.0 / o for o in odds.values()) if odds else None


def moved(a: dict[int, float], b: dict[int, float]) -> bool | None:
    """両方に単勝がある馬のうち 1 頭でも値が違えば True。共通の馬がいなければ None。"""
    both = set(a) & set(b)
    if not both:
        return None
    return any(a[n] != b[n] for n in both)


def race_rows(conn: sqlite3.Connection) -> tuple[list[dict], dict]:
    """レースごとの 60・30・5 分前の単勝と、朝のページの数え。発走時刻は 5 分前(無ければ最後の時点)の snap に合わせる。"""
    by: dict[str, list] = {}
    for sid, rid, label, at, post in conn.execute("SELECT id, race_id, label, fetched_at, page_post_time FROM snap ORDER BY id"):
        if rid[4:6] == TRACK:
            by.setdefault(rid, []).append({"id": sid, "label": label, "at": at, "post": post})
    morning = {"pages": 0, "with_odds": 0}
    rows = []
    for rid, ss in sorted(by.items()):
        for s in ss:
            if s["label"] == "morning":
                morning["pages"] += 1
                morning["with_odds"] += bool(odds_of(conn, s["id"]))
        timed = [s for s in ss if s["label"] in ("m60", "m30", "m20", "m10", "m5")]
        if not timed:
            continue
        m5s = [s for s in timed if s["label"] == "m5"]
        post = (m5s or timed)[-1]["post"]
        last = {s["label"]: s for s in timed if s["post"] == post}  # 同じ発走時刻の中で id の最後
        row = {"race_id": rid, "day": bs.rid_date(rid), "first": rid[-2:] == "01"}
        for lab in ("m60", "m30", "m5"):
            row[lab] = odds_of(conn, last[lab]["id"]) if lab in last else None
        mb = bs.minutes_before(rid, post, last["m60"]["at"]) if "m60" in last else None
        row["m60_min"] = mb
        row["m60_in_window"] = mb is not None and M60_WINDOW[0] <= mb <= M60_WINDOW[1]
        rows.append(row)
    return rows, morning


def quantile(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    i = q * (len(xs) - 1)
    lo = int(i)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (i - lo)


def _share(k: int, n: int) -> float | None:
    return round(k / n, 4) if n else None


def _part(rows: list[dict], band: tuple[float, float] | None) -> dict:
    """B(60→30 分前で動いたレース)と C(60 分前の合計が 5 分前の幅に入るレース)。60 分前が窓の中で単勝のあるレースだけ。"""
    use = [r for r in rows if r["m60"] and r["m60_in_window"]]
    b = [moved(r["m60"], r["m30"]) for r in use if r["m30"]]
    b = [x for x in b if x is not None]
    sums = [book_sum(r["m60"]) for r in use]
    c_in = sum(1 for s in sums if band and band[0] <= s <= band[1])
    return {"races_m60": len(use), "B_n": len(b), "B_moved": sum(b), "B_share": _share(sum(b), len(b)),
            "C_n": len(sums) if band else 0, "C_in": c_in, "C_share": _share(c_in, len(sums)) if band else None,
            "m60_sum_q05_q50_q95": [round(quantile(sums, q), 4) for q in (0.05, 0.5, 0.95)] if sums else None,
            "m60_fewer_horses_than_m5": sum(1 for r in use if r["m5"] and len(r["m60"]) < len(r["m5"]))}


def summarize(rows: list[dict], morning: dict) -> dict:
    s5 = [book_sum(r["m5"]) for r in rows if r["m5"]]
    band = (quantile(s5, 0.05), quantile(s5, 0.95)) if s5 else None
    first = [r for r in rows if r["first"]]
    rest = [r for r in rows if not r["first"]]
    p1, p2 = _part(first, band), _part(rest, band)

    def ok(p: dict) -> bool | None:
        if not p["B_n"] or not p["C_n"]:
            return None
        return p["B_share"] >= LINE and p["C_share"] >= LINE

    if ok(p2) is None or ok(p1) is None:
        reading = "判定できない(数が無い)"
    elif ok(p1) and ok(p2):
        reading = "60 分前は発売中の値と見てよい"
    elif ok(p2):
        reading = "1R だけ届かない(1R を外すかを聞く)"
    else:
        reading = "2R 以降も届かない(読み方を聞く)"
    mins = [r["m60_min"] for r in rows if r["m60_min"] is not None]
    return {"line": LINE, "days": sorted({r["day"] for r in rows}), "races": len(rows),
            "A_morning": morning, "m5_sum_band_q05_q95": [round(x, 4) for x in band] if band else None,
            "m5_sum_median": round(statistics.median(s5), 4) if s5 else None,
            "m60_minutes_before_median": round(statistics.median(mins), 1) if mins else None,
            "m60_outside_window": sum(1 for r in rows if r["m60"] is not None and not r["m60_in_window"]),
            "first_race": p1, "other_races": p2, "all": _part(rows, band),
            "by_day": {d: _part([r for r in rows if r["day"] == d], band) for d in sorted({r["day"] for r in rows})},
            "reading": reading}


def main() -> int:
    conn = bs.open_snapshot(bs.ODDS_DB)
    try:
        rows, morning = race_rows(conn)
    finally:
        conn.close()
    out = {"at": datetime.now(JST).isoformat(timespec="seconds"), **summarize(rows, morning),
           "note": "着順・払戻・確定の単勝は読んでいない。B = 60→30 分前で単勝が 1 頭でも違うレース、"
                   "C = 60 分前の Σ(1/単勝) が 5 分前の合計の 5〜95% の幅に入るレース。記述(検定なし)"}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("races", "A_morning", "m5_sum_band_q05_q95", "first_race", "other_races", "reading")},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
