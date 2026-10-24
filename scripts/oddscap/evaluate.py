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
    decision TEXT, decision_detail TEXT,
    PRIMARY KEY (race_id, evaluated_at)
);
"""

PLACE_MIN_RUNNERS = 8  # 複勝の買い方は T−10 の使える単勝オッズの頭数で8頭以上のレースだけ(設計 5章の既定)
UNORDERED = {"馬連", "ワイド", "3連複"}
# 枠連は組み合わせが枠番なので、馬番の買い目からは作れない(今の買い目 A に枠連は無い)


def decide_b1(plan: dict | None, win: dict, place: dict) -> tuple[str, list[dict], str | None]:
    """設計 5章 b1。判断に使うのは朝の予想の買い目 A と T−10 の記録だけ(結果の DB は使わない)。
    win・place は 馬番 → T−10 のオッズ(下限。数値が無ければ None。行が無い馬も None)。戻り値 (decision, 残す買い目, 詳細)。
    0. 馬番が分からない買い目があれば plan_unmapped(記録・紐付けの不具合。b1 の見送りには数えない)。
    1. 頭数の条件を先にかける: 複勝の買い目は、T−10 の使える単勝オッズの頭数が8頭未満なら外す(買い対象 = 条件をかけた後の買い目)。
    2. 残った買い対象に T−10 で使える数値のオッズが無い馬が1頭でもいれば、レースを見送る(繰り上げない)。複勝は複勝の下限、ほかは単勝で見る。
    3. 残りが無ければ no_bet、あれば buy。確率は正規化し直さない(使わない)。"""
    if plan is None:
        return "no_bet", [], "plan_null"
    if not isinstance(plan, dict):
        return "plan_unreadable", [], None
    bets = plan.get("bets") or []
    if not bets:
        return "no_bet", [], "no_bets_in_plan"
    for b in bets:
        nums = b.get("numbers") or []
        if not nums or any(n is None for n in nums) or b.get("type") == "枠連":
            return "plan_unmapped", [], json.dumps({"type": b.get("type"), "horses": b.get("horses")}, ensure_ascii=False)
    n_win = sum(1 for v in win.values() if v is not None)
    kept = [b for b in bets if not (b.get("type") == "複勝" and n_win < PLACE_MIN_RUNNERS)]
    if not kept:
        return "no_bet", [], f"place_runners_{n_win}"
    for b in kept:
        book = place if b.get("type") == "複勝" else win
        lacking = [n for n in b["numbers"] if book.get(n) is None]
        if lacking:
            return "skip_target_unavailable", [], json.dumps({"type": b.get("type"), "horses": lacking}, ensure_ascii=False)
    return "buy", kept, None


def combination(bet_type: str, nums: list[int]) -> str:
    if bet_type == "枠連":
        raise ValueError("枠連は枠番の組み合わせ(馬番からは作れない)")
    seq = sorted(nums) if bet_type in UNORDERED else list(nums)
    return "-".join(str(n) for n in seq)

def settle(bets: list[dict], payouts: list[tuple[str, str, int]], scratched: set[int], stake: int = 100) -> dict:
    """精算(設計 5章)。bets は decide_b1 が buy で返した買い目だけ。scratched は結果の DB の取消・除外(scratched_numbers と同じ基準)。
    T−10 の後に取消・除外になった馬を含む買い目は返還(購入額から除き、払戻にも数えない)。
    payouts は (券種, 組み合わせ, 払戻) の確定の配当。競走中止は外れ。回収率は R1・R2 では評価しない(この関数は Stage 3 用)。"""
    pay = {(bt, c): y for bt, c, y in payouts}
    out = {"stake": 0, "payout": 0, "refund": 0}
    for b in bets:
        nums = b["numbers"]
        if any(n in scratched for n in nums):
            out["refund"] += stake
            continue
        out["stake"] += stake
        out["payout"] += (pay.get((b["type"], combination(b["type"], nums))) or 0) * stake // 100
    return out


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
    cols = {r[1] for r in conn.execute("PRAGMA table_info(odds_capture_eval)")}
    for col in ("decision", "decision_detail"):
        if col not in cols:
            conn.execute(f"ALTER TABLE odds_capture_eval ADD COLUMN {col} TEXT")
    out = []
    for (rid, cat, reason, link, link_fail, mid, no_odds) in conn.execute(
            "SELECT race_id, primary_category, capture_reason, link_status, link_fail_reason, morning_prediction_id, no_odds_at_t10 "
            "FROM odds_capture_runs WHERE date=?", (day,)).fetchall():
        res = results(rid, src)
        reasons = [reason] if reason and reason != "ok" else []
        mixed = decision = detail = None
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
                    mrow = conn.execute("SELECT entries_json, plan_json FROM morning_predictions WHERE morning_prediction_id=?",
                                        (mid,)).fetchone() if mid else None
                    entries = json.loads(mrow[0] or "[]") if mrow else []
                    morning = {e["horse_number"]: norm(e["horse_name"]) for e in entries}
                    bad = [n for n, nm in res["running"].items()
                           if morning.get(n) != norm(nm) or n not in win or norm(win[n][0]) != norm(nm)]
                    if bad:
                        cat2, link2, lf2 = 3, "unlinked", "runner_mismatch"
                    else:
                        link2, lf2 = "linked", None
                    if link2 == "linked":
                        # b1 は欠けの判定の後(どの区分にも当たらないレースだけ)。X2 の印は b1 で見送らなかったレースだけ
                        try:
                            plan = json.loads(mrow[1]) if mrow and mrow[1] else None
                        except json.JSONDecodeError:
                            plan = "unreadable"
                        decision, _kept, detail = decide_b1(plan, {n: v[1] for n, v in win.items()}, place)
                        mixed = int(bool(set(no_scr) & set(morning))) if decision != "skip_target_unavailable" else None
        else:
            cat2, link2, lf2 = cat, link, link_fail
        rec = {"race_id": rid, "category": cat2, "reasons": reasons, "link": link2, "link_fail": lf2, "mixed_info": mixed,
               "decision": decision, "decision_detail": detail}
        conn.execute("INSERT INTO odds_capture_eval (race_id, evaluated_at, date, primary_category, reasons_json, link_status,"
                     " link_fail_reason, mixed_info, no_odds_scratched, no_odds_running, decision, decision_detail)"
                     " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                     (rid, state.now_iso(), day, cat2, json.dumps(reasons), link2, lf2, mixed, json.dumps(no_scr), json.dumps(no_run),
                      decision, detail))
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
            "SELECT e.race_id, e.primary_category, e.reasons_json, e.mixed_info, e.decision FROM odds_capture_eval e "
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
    # 朝の予想が理由つきで出なかった日(phase102)。一覧が無く行を書けなかった日もここに出る
    rep["morning_skipped"] = [{"date": d, **json.loads(det or "{}")} for d in days
                              for (det,) in conn.execute("SELECT detail FROM odds_capture_events WHERE date=? AND kind IN "
                                                         "('morning_skipped', 'backfill_start')", (d,))]
    # b1 の見送りは欠けに入れない。どの区分にも当たらないレースの中の件数と割合(設計 4章・5章)
    main = [e for e in evals if e[1] is None]
    dec = {k: sum(1 for e in main if e[4] == k) for k in ("buy", "skip_target_unavailable", "no_bet", "plan_unreadable", "plan_unmapped")}
    dec["undecided"] = sum(1 for e in main if e[4] is None)  # M7 より前の評価の行。1件以上なら evaluate をやり直す
    rep["decision"] = {"main_n": len(main), **dec, "skip_rate": rate(dec["skip_target_unavailable"], len(main)),
                       # plan_unmapped・plan_unreadable は記録の不具合。試験の合否では unclassified と同じ重さで扱う
                       "record_problems": dec["plan_unmapped"] + dec["plan_unreadable"] + dec["undecided"]}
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
