"""予想の記録と自動の答え合わせ (reports/phase6_design.md 検証計画3・7章-6/7)。

- predictions テーブルに追記のみ(上書き禁止)で記録する。
- 同一レース・同一モデルで複数回予想した場合は、select_predictions の source ごとの最後の予想を採用する
  (batch = 一括の予想、pre_race = 'before'・'same_day' で確定オッズを除く、auto = 自動の発走前の予想で確定オッズを除く)。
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


BATCH_FLAG = "batch"  # 結果の取り込み後に、凍結したモデルで全レースを同じ条件で作った予想(phase18)
PRE_RACE_FLAGS = ("before", "same_day")
AUTO_FLAG = "auto"  # 自動で作った発走前の予想(phase59)。表示用で、事前登録の主指標・副指標には入れない


def record_prediction(conn: sqlite3.Connection, race: dict, prediction, model_kind: str, is_primary: bool,
                      flag: str | None = None) -> int:
    """predict の結果を1件追記する。flag を渡すと pre_race_flag をそれで固定する(一括処理は 'batch')。"""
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
        "confidence, pre_race_flag, odds_as_of, scratched_json, odds_source, odds_json, plan_b_json, jockey_adj_json) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            prediction.race_id, race.get("date"), predicted_at, model_kind, int(is_primary),
            file_hash(ROOT / "config" / "model_v2.json"), file_hash(ROOT / "config" / "betting_rules.json"),
            code_commit(), snap.status.value if snap else None, snap.fetched_at if snap else None,
            getattr(prediction, "probability_source", "model"), json.dumps(probs, ensure_ascii=False), plan_json,
            decision.verdict if decision else None, decision.grade if decision else None,
            decision.confidence_score if decision else None, flag or pre_race_flag(race.get("date"), predicted_at),
            getattr(snap, "odds_as_of", None) if snap else None,
            json.dumps(getattr(prediction, "scratched_excluded", []) or [], ensure_ascii=False),
            snap.source if snap else None,
            json.dumps({prediction.horse_names.get(k, k): v for k, v in (getattr(prediction, "win_odds", {}) or {}).items()},
                       ensure_ascii=False) if getattr(prediction, "win_odds", None) else None,
            json.dumps(prediction.plan_b, ensure_ascii=False) if getattr(prediction, "plan_b", None) else None,
            json.dumps(prediction.jockey_adj, ensure_ascii=False) if getattr(prediction, "jockey_adj", None) else None,
        ),
    )
    conn.commit()
    return cur.lastrowid


def select_predictions(conn: sqlite3.Connection, model_kind: str, since: str | None, source: str = "batch") -> list[sqlite3.Row]:
    """答え合わせに使う予想を、レースごとに1件選ぶ(reports/confirm/preregistration.md 修正1)。

    source="batch": 一括の予想('batch')の最後のもの = 主指標。
    source="pre_race": 発走前の予想('before'・'same_day' で、確定オッズで作ったものを除く)の最後のもの = 副指標。
    source="auto": 自動の発走前の予想('auto' で、確定オッズで作ったものを除く)の最後のもの = 表示用(phase59)。
    """
    conn.row_factory = sqlite3.Row
    if source == "batch":
        cond, params = "pre_race_flag = ?", [BATCH_FLAG]
    elif source == "pre_race":
        cond, params = "pre_race_flag IN (?, ?) AND COALESCE(odds_status, '') != 'final'", list(PRE_RACE_FLAGS)
    elif source == "auto":
        cond, params = "pre_race_flag = ? AND COALESCE(odds_status, '') != 'final'", [AUTO_FLAG]
    else:
        raise ValueError(f"unknown source: {source}")
    sql = f"SELECT * FROM predictions WHERE model_kind=? AND {cond} " + ("AND race_date >= ? " if since else "") + "ORDER BY predicted_at"
    rows = conn.execute(sql, [model_kind, *params, *([since] if since else [])]).fetchall()
    latest: dict[str, sqlite3.Row] = {}
    for r in rows:
        latest[r["race_id"]] = r  # 後のもので上書き = 最後の予想
    return list(latest.values())


def _honmei(probs: dict) -> str:
    return max(probs, key=lambda k: (probs[k]["top3"] or probs[k]["top2"] or 0))


def evaluate_predictions(conn: sqlite3.Connection, model_kind: str, since: str | None = None, source: str = "batch",
                         seed: int = 0) -> dict:
    """記録済み予想の答え合わせ。確定結果が無いレースは未確定として数える。

    1番人気 = 確定単勝オッズ最小(同じオッズなら馬番の小さい方)。本命が取消・除外(着順なし・単勝オッズなし)の
    レースは除外して件数を別に出す。95%区間はレース単位の正規近似と、開催日ごとのブロック・ブートストラップ(参考)。
    """
    import random

    from keiba_ai.payouts import combination_key

    preds = select_predictions(conn, model_kind, since, source)
    stats = {"races": 0, "pending": 0, "honmei_scratched": 0, "honmei_place_hits": 0, "fav_place_hits": 0,
             "plan_hits": 0, "plan_points": 0, "plan_payout": 0.0, "plan_pred_sum": 0.0, "plan_pred_n": 0, "by_verdict": {}}
    paired: list[tuple[str, int]] = []
    for p in preds:
        entries = conn.execute(
            "SELECT horse_id, horse_number, finish_position, win_odds FROM entries WHERE race_id=?", (p["race_id"],)
        ).fetchall()
        payouts = {(b, c): y for b, c, y in conn.execute(
            "SELECT bet_type, combination, payout_yen FROM payouts WHERE race_id=?", (p["race_id"],))}
        if not entries or not payouts:
            stats["pending"] += 1
            continue
        by_key = {(e[0] or str(e[1])): e for e in entries}
        num = {k: e[1] for k, e in by_key.items()}
        probs = json.loads(p["probs_json"])
        if not probs:
            continue
        honmei = _honmei(probs)
        he = by_key.get(honmei)
        if he is None or (he[2] is None and not he[3]):
            stats["honmei_scratched"] += 1
            continue
        h_hit = ("複勝", str(num[honmei])) in payouts
        runners = [e for e in entries if e[3]]
        fav_hit = None
        if runners:
            fav = min(runners, key=lambda e: (e[3], e[1] or 99))
            fav_hit = ("複勝", str(fav[1])) in payouts
        stats["races"] += 1
        stats["honmei_place_hits"] += int(h_hit)
        if fav_hit is not None:
            stats["fav_place_hits"] += int(fav_hit)
            paired.append((p["race_date"] or "", int(h_hit) - int(fav_hit)))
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
            if plan.get("hit_probability") is not None:  # 採用条件⑤(実績÷予測)の予測の側(phase115 A)
                stats["plan_pred_sum"] += float(plan["hit_probability"])
                stats["plan_pred_n"] += 1
        v = stats["by_verdict"].setdefault(p["verdict"] or "不明", {"races": 0, "plan_hits": 0, "honmei_place_hits": 0})
        v["races"] += 1
        v["plan_hits"] += int(plan_hit)
        v["honmei_place_hits"] += int(h_hit)
    n = stats["races"]
    vals = [d for _, d in paired]
    diff = sum(vals) / len(vals) if vals else None
    se = (math.sqrt(sum((x - diff) ** 2 for x in vals) / (len(vals) - 1) / len(vals)) if len(vals) > 1 else None)
    block_ci = None
    days = sorted({d for d, _ in paired})
    if len(days) >= 2:
        by_day: dict[str, list[int]] = {}
        for d, x in paired:
            by_day.setdefault(d, []).append(x)
        rng = random.Random(seed)
        boots = []
        for _ in range(2000):
            pick = [x for d in (rng.choice(days) for _ in days) for x in by_day[d]]
            boots.append(sum(pick) / len(pick))
        boots.sort()
        block_ci = (boots[int(0.025 * len(boots))], boots[int(0.975 * len(boots)) - 1])
    return {
        "model_kind": model_kind, "source": source, "since": since, "races_evaluated": n, "pending": stats["pending"],
        "honmei_scratched_excluded": stats["honmei_scratched"], "race_days": len(days),
        "honmei_place_rate": stats["honmei_place_hits"] / n if n else None,
        "favorite_place_rate": stats["fav_place_hits"] / len(vals) if vals else None,
        "paired_diff_honmei_minus_favorite": diff,
        "paired_diff_ci95": (diff - 1.96 * se, diff + 1.96 * se) if se is not None else None,
        "paired_diff_ci95_day_block(参考)": block_ci,
        "plan_hit_rate": stats["plan_hits"] / n if n else None,
        "plan_roi(参考)": stats["plan_payout"] / stats["plan_points"] if stats["plan_points"] else None,
        "plan_mean_hit_probability": stats["plan_pred_sum"] / stats["plan_pred_n"] if stats["plan_pred_n"] else None,
        "plan_races_with_hit_probability": stats["plan_pred_n"],
        "by_verdict": stats["by_verdict"],
    }


def honmei_agreement(conn: sqlite3.Connection, model_kind: str, since: str | None = None, source: str = "pre_race") -> dict:
    """発走前(既定は pre_race、auto も可)と一括の両方があるレースで、本命が一致した割合(一括の予想の公平さの確認材料)。"""
    pre = {r["race_id"]: _honmei(json.loads(r["probs_json"])) for r in select_predictions(conn, model_kind, since, source)
           if json.loads(r["probs_json"])}
    bat = {r["race_id"]: _honmei(json.loads(r["probs_json"])) for r in select_predictions(conn, model_kind, since, "batch")
           if json.loads(r["probs_json"])}
    both = sorted(set(pre) & set(bat))
    same = sum(1 for r in both if pre[r] == bat[r])
    return {"races_with_both": len(both), "honmei_same": same, "share": same / len(both) if both else None,
            "differ": [r for r in both if pre[r] != bat[r]]}