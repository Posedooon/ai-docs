"""事後の判定と集計(設計 4章・7.7 条件4・18.3)。結果の DB(keiba.db、読み取りだけ)は完全性の確認にだけ使う。
回収率は計算しない(R1・R2 では評価しない。設計 11章)。"""
from __future__ import annotations

import json
import math
import sqlite3
import statistics
import unicodedata
import re
from pathlib import Path

from . import state

ROOT = Path(__file__).resolve().parents[2]
KEIBA_DB = ROOT / "keiba.db"

EVAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS odds_capture_eval (
    race_id TEXT NOT NULL, evaluated_at TEXT NOT NULL, date TEXT NOT NULL, primary_category INTEGER, reasons_json TEXT,
    link_status TEXT, link_fail_reason TEXT, mixed_info INTEGER, no_odds_scratched TEXT, no_odds_running TEXT,
    PRIMARY KEY (race_id, evaluated_at)
);
"""


def norm(name: str | None) -> str:
    from keiba_ai.odds import normalize_horse_name
    return normalize_horse_name(name)


def results(race_id: str, src: Path = KEIBA_DB) -> dict | None:
    c = sqlite3.connect(f"file:{src.as_posix()}?mode=ro", uri=True)
    rows = c.execute("SELECT horse_number, horse_name, finish_position, win_odds FROM entries WHERE race_id=?", (race_id,)).fetchall()
    c.close()
    if not rows:
        return None
    scratched = {n for n, _nm, f, w in rows if f is None and w is None and n}
    return {"running": {n: nm for n, nm, f, w in rows if n and n not in scratched}, "scratched": scratched, "n_entries": len(rows)}


def evaluate_day(conn, day: str, src: Path = KEIBA_DB) -> list[dict]:
    conn.executescript(EVAL_SCHEMA)
    out = []
    for (rid, cat, reason, link, link_fail, mid, no_odds) in conn.execute(
            "SELECT race_id, primary_category, capture_reason, link_status, link_fail_reason, morning_prediction_id, no_odds_at_t10 "
            "FROM odds_capture_runs WHERE date=?", (day,)).fetchall():
        res = results(rid, src)
        reasons = [reason] if reason and reason != "ok" else []
        mixed = None
        nos = json.loads(no_odds or "[]")
        no_scr = no_run = []
        if cat is None or cat == 3 or link == "pending_runners":
            if res is None:
                cat2, link2, lf2 = (cat or 3), "unlinked", link_fail or "no_result_yet"
            else:
                quotes = conn.execute("SELECT horse_number, horse_name, bet_type, odds_low FROM odds_capture_quotes WHERE race_id=?",
                                      (rid,)).fetchall()
                win = {n: (nm, lo) for n, nm, bt, lo in quotes if bt == "win"}
                place = {n: lo for n, nm, bt, lo in quotes if bt == "place"}
                no_scr = [n for n in nos if n in res["scratched"]]
                no_run = [n for n in nos if n not in res["scratched"]]
                missing = [n for n in res["running"] if win.get(n, (None, None))[1] is None
                           or (res["n_entries"] >= 5 and place.get(n) is None)]
                cat2, link2, lf2 = cat, link, link_fail
                if missing:
                    cat2, link2, lf2 = 2, "not_evaluated", None
                    reasons.append("missing_odds")
                elif cat is None:
                    entries = json.loads(conn.execute("SELECT entries_json FROM morning_predictions WHERE morning_prediction_id=?",
                                                      (mid,)).fetchone()[0] or "[]") if mid else []
                    morning = {e["horse_number"]: norm(e["horse_name"]) for e in entries}
                    bad = [n for n, nm in res["running"].items()
                           if morning.get(n) != norm(nm) or n not in win or norm(win[n][0]) != norm(nm)]
                    if bad:
                        cat2, link2, lf2 = 3, "unlinked", "runner_mismatch"
                    else:
                        link2, lf2 = "linked", None
                    mixed = int(bool(no_scr)) if link2 == "linked" else None
        else:
            cat2, link2, lf2 = cat, link, link_fail
        rec = {"race_id": rid, "category": cat2, "reasons": reasons, "link": link2, "link_fail": lf2, "mixed_info": mixed}
        conn.execute("INSERT INTO odds_capture_eval VALUES (?,?,?,?,?,?,?,?,?,?)",
                     (rid, state.now_iso(), day, cat2, json.dumps(reasons), link2, lf2, mixed, json.dumps(no_scr), json.dumps(no_run)))
        out.append(rec)
    return out


def _q(xs: list[float], p: float) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    return s[max(0, math.ceil(p * len(s)) - 1)]  # 順位の点(補間しない)


def report(conn, days: list[str], all_target_races: dict[str, int] | None = None) -> dict:
    """18.3 の量。分母の「対象の全レース」は all_target_races(日 → 件数)。無ければ runs の件数。"""
    rep = {"days": days}
    evals = []
    for d in days:
        latest = conn.execute(
            "SELECT e.race_id, e.primary_category, e.reasons_json, e.mixed_info FROM odds_capture_eval e "
            "JOIN (SELECT race_id, MAX(evaluated_at) m FROM odds_capture_eval WHERE date=? GROUP BY race_id) x "
            "ON e.race_id=x.race_id AND e.evaluated_at=x.m", (d,)).fetchall()
        evals += latest
    n_all = sum((all_target_races or {}).values()) or len(evals)
    by_cat = {k: sum(1 for e in evals if e[1] == k) for k in (1, 2, 4, 3)}
    # 独立の一覧にあって記録に無いレース(朝の予想の一覧から漏れた等)は区分1 の not_run(レビュー M5)
    rep["not_run"] = max(0, n_all - len(evals))
    by_cat[1] += rep["not_run"]
    den1 = n_all
    den2 = den1 - by_cat[1]
    den4 = den2 - by_cat[2]
    den3 = den4 - by_cat[4]
    rate = lambda a, b: (a / b) if b else None  # noqa: E731
    rep["categories"] = {"1": {"n": by_cat[1], "den": den1, "rate": rate(by_cat[1], den1)},
                         "2": {"n": by_cat[2], "den": den2, "rate": rate(by_cat[2], den2)},
                         "4": {"n": by_cat[4], "den": den4, "rate": rate(by_cat[4], den4)},
                         "3": {"n": by_cat[3], "den": den3, "rate": rate(by_cat[3], den3)}}
    total = sum(by_cat.values())
    rep["overall"] = {"n": total, "den": n_all, "rate": rate(total, n_all)}
    rep["unclassified"] = sum(1 for e in evals if "unclassified" in json.loads(e[2] or "[]"))
    rep["mixed_info"] = sum(1 for e in evals if e[3])
    ds = [r[0] for d in days for r in conn.execute(
        "SELECT d_seconds FROM odds_capture_runs WHERE date=? AND d_seconds IS NOT NULL AND primary_category IS NOT 1 "
        "AND primary_category IS NOT 2", (d,))]
    rep["D"] = {"n": len(ds), "median": statistics.median(ds) if ds else None, "p95": _q(ds, 0.95), "p99": _q(ds, 0.99),
                "max": max(ds) if ds else None}
    if ds:
        base = _q(ds, 0.99) if len(ds) >= 100 else max(ds)
        lmax_min = math.ceil(base / 60.0)
        rep["D"]["L_max_candidate_min"] = lmax_min if lmax_min <= 5 else None
        rep["D"]["over_5min"] = lmax_min > 5
        rep["D"]["d1_exclusion_n"] = sum(1 for x in ds if x > lmax_min * 60) if lmax_min <= 5 else None
    reqs = {}
    for d in days:
        n = state.request_count(conn, d)
        rows = conn.execute("SELECT sent_at, COALESCE(received_at, failed_at, sent_at) FROM odds_capture_requests "
                            "WHERE date=? ORDER BY seq", (d,)).fetchall()
        # 規則は「前の受信の完了(または失敗)から次の送信まで」(レビュー M9)
        gaps = [(state.parse_iso(b[0]) - state.parse_iso(a[1])).total_seconds() for a, b in zip(rows, rows[1:])]
        reqs[d] = {"n": n, "min_gap_done_to_sent": min(gaps) if gaps else None}
    rep["requests"] = reqs
    return rep
