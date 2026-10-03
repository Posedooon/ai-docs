"""予想の記録と自動の答え合わせ (reports/phase6_design.md 検証計画3・7章-6/7)。

- predictions テーブルに追記のみ(上書き禁止)で記録する。
- 同一レース・同一モデルで複数回予想した場合は「発走前(pre_race_flag != 'after')の最後の予想」を採用する。
- 答え合わせは entries(確定着順)と payouts(実際の払戻)で行う。結果が未取込のレースは「未確定」。
- 主指標(事前固定): 本命(3着内率1位)の複勝的中 と 1番人気(確定単勝オッズ最小)の複勝的中 の
  対応のある差(同じレース)。回収率は参考。
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import subprocess
from datetime import date, datetime
from pathlib import Path

from keiba_ai.odds import now_jst_iso

ROOT = Path(__file__).resolve().parents[2]


def file_hash(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    except OSError:
        return None


def code_commit() -> str | None:
    import os

    git = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "MinGit" / "cmd" / "git.exe"
    for exe in (str(git), "git"):
        try:
            out = subprocess.run([exe, "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=10)
            if out.returncode == 0:
                return out.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            continue
    return None


def pre_race_flag(race_date: str | None, predicted_at: str) -> str:
    """'before'(開催日より前)/ 'same_day'(当日。発走時刻は未取得のため発走前か確認できない)/ 'after' / 'unknown'。"""
    if not race_date:
        return "unknown"
    d = datetime.fromisoformat(predicted_at).date()
    rd = date.fromisoformat(race_date)
    return "before" if d < rd else ("same_day" if d == rd else "after")


def record_prediction(conn: sqlite3.Connection, race: dict, prediction, model_kind: str, is_primary: bool) -> int:
    """predict の結果を1件追記する。"""
    fp = prediction.finish
    probs = {}
    if fp is not None:
        for k in fp.win:
            probs[k] = {
                "name": prediction.horse_names.get(k),
                "win": fp.win[k], "top2": fp.top2[k], "top3": fp.top3[k] if fp.top3 is not None else None,
            }
    plan = prediction.plan_a
    plan_json = None
    if plan is not None:
        plan_json = json.dumps({
            "rule": plan.rule_key, "hit_probability": plan.hit_probability,
            "bets": [{"type": b.bet_type, "horses": list(b.horses), "p": b.model_probability} for b in plan.bets],
            "best": {"type": plan.best_bet.bet_type, "horses": list(plan.best_bet.horses)},
        }, ensure_ascii=False)
    snap = prediction.odds_snapshots[0] if prediction.odds_snapshots else None
    decision = prediction.skip_decision
    predicted_at = now_jst_iso()
    cur = conn.execute(
        "INSERT INTO predictions (race_id, race_date, predicted_at, model_kind, is_primary, model_hash, rules_hash, "
        "code_commit, odds_status, odds_fetched_at, probability_source, probs_json, plan_json, verdict, grade, "
        "confidence, pre_race_flag, odds_as_of, scratched_json, odds_source, odds_json) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            prediction.race_id, race.get("date"), predicted_at, model_kind, int(is_primary),
            file_hash(ROOT / "config" / "model_v2.json"), file_hash(ROOT / "config" / "betting_rules.json"),
            code_commit(), snap.status.value if snap else None, snap.fetched_at if snap else None,
            getattr(prediction, "probability_source", "model"), json.dumps(probs, ensure_ascii=False), plan_json,
            decision.verdict if decision else None, decision.grade if decision else None,
            decision.confidence_score if decision else None, pre_race_flag(race.get("date"), predicted_at),
            getattr(snap, "odds_as_of", None) if snap else None,
            json.dumps(getattr(prediction, "scratched_excluded", []) or [], ensure_ascii=False),
            snap.source if snap else None,
            json.dumps({prediction.horse_names.get(k, k): v for k, v in (getattr(prediction, "win_odds", {}) or {}).items()},
                       ensure_ascii=False) if getattr(prediction, "win_odds", None) else None,
        ),
    )
    conn.commit()
    return cur.lastrowid


def _latest_pre_race(conn: sqlite3.Connection, model_kind: str, since: str | None) -> list[sqlite3.Row]:
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT * FROM predictions WHERE model_kind=? AND pre_race_flag != 'after' "
        + ("AND race_date >= ? " if since else "")
        + "ORDER BY predicted_at",
        (model_kind, since) if since else (model_kind,),
    ).fetchall()
    latest: dict[str, sqlite3.Row] = {}
    for r in rows:
        latest[r["race_id"]] = r  # 後のもので上書き = 最後の予想
    return list(latest.values())


def evaluate_predictions(conn: sqlite3.Connection, model_kind: str, since: str | None = None) -> dict:
    """記録済み予想の答え合わせ。確定結果が無いレースは未確定として数える。"""
    from keiba_ai.payouts import combination_key

    preds = _latest_pre_race(conn, model_kind, since)
    stats = {"races": 0, "pending": 0, "honmei_place_hits": 0, "fav_place_hits": 0, "paired": [],
             "plan_hits": 0, "plan_points": 0, "plan_payout": 0.0, "by_verdict": {}}
    for p in preds:
        entries = conn.execute(
            "SELECT horse_id, horse_number, finish_position, win_odds FROM entries WHERE race_id=?", (p["race_id"],)
        ).fetchall()
        payouts = {(b, c): y for b, c, y in conn.execute(
            "SELECT bet_type, combination, payout_yen FROM payouts WHERE race_id=?", (p["race_id"],))}
        if not entries or not payouts:
            stats["pending"] += 1
            continue
        num = {(e[0] or str(e[1])): e[1] for e in entries}
        probs = json.loads(p["probs_json"])
        if not probs:
            continue
        honmei = max(probs, key=lambda k: (probs[k]["top3"] or probs[k]["top2"] or 0))
        h_hit = honmei in num and ("複勝", str(num[honmei])) in payouts
        runners = [e for e in entries if e[3]]
        fav_hit = None
        if runners:
            fav = min(runners, key=lambda e: e[3])
            fav_hit = ("複勝", str(fav[1])) in payouts
        stats["races"] += 1
        stats["honmei_place_hits"] += int(h_hit)
        if fav_hit is not None:
            stats["fav_place_hits"] += int(fav_hit)
            stats["paired"].append(int(h_hit) - int(fav_hit))
        plan_hit = False
        if p["plan_json"]:
            plan = json.loads(p["plan_json"])
            payout_units = 0.0
            for b in plan["bets"]:
                if all(h in num for h in b["horses"]):
                    key = (b["type"], combination_key([num[h] for h in b["horses"]], b["type"]))
                    payout_units += payouts.get(key, 0) / 100.0
            plan_hit = payout_units > 0
            stats["plan_hits"] += int(plan_hit)
            stats["plan_points"] += len(plan["bets"])
            stats["plan_payout"] += payout_units
        v = stats["by_verdict"].setdefault(p["verdict"] or "不明", {"races": 0, "plan_hits": 0})
        v["races"] += 1
        v["plan_hits"] += int(plan_hit)
    n = stats["races"]
    paired = stats.pop("paired")
    diff = sum(paired) / len(paired) if paired else None
    se = (math.sqrt(sum((x - diff) ** 2 for x in paired) / (len(paired) - 1) / len(paired)) if len(paired) > 1 else None)
    return {
        "model_kind": model_kind, "since": since, "races_evaluated": n, "pending": stats["pending"],
        "honmei_place_rate": stats["honmei_place_hits"] / n if n else None,
        "favorite_place_rate": stats["fav_place_hits"] / len(paired) if paired else None,
        "paired_diff_honmei_minus_favorite": diff,
        "paired_diff_ci95": (diff - 1.96 * se, diff + 1.96 * se) if se is not None else None,
        "plan_hit_rate": stats["plan_hits"] / n if n else None,
        "plan_roi(参考)": stats["plan_payout"] / stats["plan_points"] if stats["plan_points"] else None,
        "by_verdict": stats["by_verdict"],
    }
