"""phase155 R1: 0B42(馬連の時系列)の品質の試験(設計 5 章。1 回。件数と一致率だけ)。

- 確定(区分 4)の馬連オッズと、keiba_hist.db / keiba.db の payouts の馬連の払戻(的中の 1 組だけ)の一致(許容 ±0.1 倍 × 100 円 = ±10 円)。
  照合は 2024-12-31 以前のレースだけ(reviewer 2)。payouts の馬連の行だけを読み、着順の列(entries)は開かない(テストで守る)。
- 1 レースの時点の数(race_thin の n_mid_kept)、最後の中間と 0B41 の最後の中間の時刻の差、区分 1 の flag の内訳、欠けたレースの理由。
- 出力 reports/phase155_logs/r1.json。0B41・0B42 の取得中は開かない(jvlink.lock・タスク)。

使い方: python scripts/jvodds/r1_umaren.py
"""
from __future__ import annotations

import json
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from jvodds import db as odb  # noqa: E402
from jvodds import db_umaren as udb  # noqa: E402

JST = timezone(timedelta(hours=9))
OUT = ROOT / "reports" / "phase155_logs" / "r1.json"
MAIN_DB, HIST_DB = ROOT / "keiba.db", ROOT / "keiba_hist.db"
CHECK_UNTIL = "2024-12-31"
TOL_YEN = 10
EARLY_MIN = 5  # 0B41 の最後の中間より 5 分より早く終わるレースを数える
JV_LOCK = ROOT / "data" / "raw" / "jravan" / "jvlink.lock"
JV_TASKS = ("keiba_jv_odds_weekly", "keiba_jv_odds_backfill", "keiba_jv_umaren_backfill")


def check_jv_free() -> None:
    import subprocess
    if JV_LOCK.exists():
        raise SystemExit(f"JV-Link の lock がある({JV_LOCK})。取得中なので DB を開かない")
    if sys.platform == "win32":
        for t in JV_TASKS:
            r = subprocess.run(["schtasks", "/Query", "/TN", t, "/FO", "CSV", "/NH"], capture_output=True, text=True)
            if r.returncode == 0 and "Running" in r.stdout:
                raise SystemExit(f"Windows のタスク {t} が動いている。終わってから")


def pair_key(combination: str) -> str:
    """payouts の "2-6" → umaren_ts の "02-06"。"""
    a, b = sorted(int(x) for x in combination.split("-"))
    return f"{a:02d}-{b:02d}"


def final_umaren(conn: sqlite3.Connection, race_id: str) -> dict[str, tuple[float | None, str]]:
    """確定(区分 4。無ければ 5)の {組: (倍率, flag)}。最新の発表の物。"""
    for kind in ("4", "5"):
        row = conn.execute("SELECT max(announced_at) FROM umaren_ts WHERE race_id=? AND data_kind=?", (race_id, kind)).fetchone()
        if row and row[0]:
            return {p: (o, f) for p, o, f in conn.execute("SELECT pair, odds, flag FROM umaren_ts WHERE race_id=? AND data_kind=? AND announced_at=?",
                                                          (race_id, kind, row[0]))}
    return {}


def umaren_payouts(conns: list[sqlite3.Connection], race_ids: set[str]) -> dict[str, list[tuple[str, int]]]:
    """race_id → [(組, 円)]。payouts の馬連の行だけ(着順の列は開かない)。同じ race_id は先の DB(keiba_hist)を採る。"""
    out: dict[str, list[tuple[str, int]]] = {}
    for c in conns:
        for rid, combo, yen in c.execute("SELECT race_id, combination, payout_yen FROM payouts WHERE bet_type='馬連'"):
            if rid in race_ids and rid not in out and yen:
                out.setdefault(rid, []).append((combo, int(yen)))
            elif rid in out and rid in race_ids and yen and all(x[0] != combo for x in out[rid]) and c is conns[0]:
                out[rid].append((combo, int(yen)))
    return out


def compare(final: dict[str, tuple[float | None, str]], pays: list[tuple[str, int]]) -> tuple[str, list[dict]]:
    """("match" / "mismatch" / "no_final_pair"), 詳しくは件数だけ。"""
    detail, status = [], "match"
    for combo, yen in pays:
        k = pair_key(combo)
        odds, flag = final.get(k, (None, None))
        if odds is None:
            status = "no_final_pair"
            detail.append({"flag": flag})
            continue
        if abs(odds * 100 - yen) > TOL_YEN:
            status = "mismatch" if status != "no_final_pair" else status
            detail.append({"diff_yen": round(odds * 100 - yen)})
    return status, detail


def last_mid_0b41(conn: sqlite3.Connection, race_id: str) -> str | None:
    row = conn.execute("SELECT max(announced_at) FROM odds_ts WHERE race_id=? AND data_kind='1'", (race_id,)).fetchone()
    return row[0] if row and row[0] else None


def minutes(a: str, b: str) -> float:
    return (datetime.fromisoformat(a) - datetime.fromisoformat(b)).total_seconds() / 60


def run(uconn: sqlite3.Connection, oconn: sqlite3.Connection | None, pay_conns: list[sqlite3.Connection], until: str = CHECK_UNTIL) -> dict:
    races = [r for (r,) in uconn.execute("SELECT DISTINCT race_id FROM fetch_log WHERE ok=1 ORDER BY race_id")]
    thin = {r: (lm, cut, nt, nk) for r, lm, cut, nt, nk in uconn.execute("SELECT race_id, last_mid, cut_at, n_mid_total, n_mid_kept FROM race_thin")}
    flags = Counter(dict(uconn.execute("SELECT flag, COUNT(*) FROM umaren_ts WHERE data_kind='1' GROUP BY flag").fetchall()))
    kinds = Counter(dict(uconn.execute("SELECT data_kind, COUNT(DISTINCT race_id) FROM umaren_ts GROUP BY data_kind").fetchall()))
    check = {r for r in races if r[:4] <= until[:4] and r <= until.replace("-", "") + "99"}
    check = {r for r in check if _race_date_le(uconn, r, until)}
    pays = umaren_payouts(pay_conns, check)
    st = Counter()
    diffs = []
    by_year = {}
    for r in sorted(check):
        y = by_year.setdefault(r[:4], Counter())
        if r not in pays:
            st["no_payout_row"] += 1
            y["no_payout_row"] += 1
            continue
        fin = final_umaren(uconn, r)
        if not fin:
            st["no_final_rows"] += 1
            y["no_final_rows"] += 1
            continue
        status, detail = compare(fin, pays[r])
        st[status] += 1
        y[status] += 1
        diffs += [d["diff_yen"] for d in detail if "diff_yen" in d]
    kept = [v[3] for v in thin.values() if v[3] is not None]
    gaps, early = [], 0
    if oconn is not None:
        for r in races:
            lm = thin.get(r, (None,))[0]
            lo = last_mid_0b41(oconn, r)
            if lm and lo:
                g = minutes(lo, lm)
                gaps.append(g)
                early += g > EARLY_MIN
    gaps_sorted = sorted(gaps)
    q = lambda xs, p: (xs[min(len(xs) - 1, int(p * len(xs)))] if xs else None)  # noqa: E731
    n_checked = sum(st[k] for k in ("match", "mismatch", "no_final_pair"))
    return {"made_at": datetime.now(JST).isoformat(timespec="seconds"), "races_ok": len(races), "races_by_kind": dict(kinds),
            "flags_kind1_rows": dict(flags),
            "mid_points_kept": {"n_races": len(kept), "min": min(kept) if kept else None, "median": q(sorted(kept), 0.5), "max": max(kept) if kept else None},
            "last_mid_vs_0b41_minutes(0B41 − 0B42、正なら 0B42 が早く終わる)": {"n": len(gaps), "p05": q(gaps_sorted, 0.05), "median": q(gaps_sorted, 0.5),
                                                                        "p95": q(gaps_sorted, 0.95), f"early_more_than_{EARLY_MIN}min": early},
            "payout_check": {"until": until, "races_in_scope": len(check), "checked": n_checked, **dict(st),
                             "match_share": round(st["match"] / n_checked, 4) if n_checked else None,
                             "mismatch_diff_yen": {"n": len(diffs), "max_abs": max((abs(d) for d in diffs), default=None)},
                             "by_year": {y: dict(c) for y, c in sorted(by_year.items())}},
            "note": "件数と一致率だけ。payouts の馬連の行(的中の組)だけを読み、着順・他の券種は読んでいない。2024-12-31 以前だけ照合"}


def _race_date_le(uconn: sqlite3.Connection, race_id: str, until: str) -> bool:
    row = uconn.execute("SELECT min(announced_at) FROM umaren_ts WHERE race_id=?", (race_id,)).fetchone()
    return bool(row and row[0] and row[0][:10] <= until)


def main() -> int:
    if OUT.exists():
        raise SystemExit(f"{OUT.name} がある(R1 は 1 回)")
    check_jv_free()
    uconn = udb.connect_ro()
    oconn = odb.connect_ro() if odb.DB_PATH.exists() else None
    pay_conns = [sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True) for p in (HIST_DB, MAIN_DB) if p.exists()]
    out = run(uconn, oconn, pay_conns)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
