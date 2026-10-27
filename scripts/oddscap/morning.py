"""朝の予想(設計 7章)。一括処理と同じ cli.predict_race・同じ引数(違いは取消の除外だけ)を、履歴の写しの上で呼ぶ。

既存の予想の記録(keiba.db の predictions)には書かず、keiba_odds.db の morning_predictions と morning_shutuba にだけ書く。
netkeiba(出馬表・レース一覧)へのアクセスは weekend_batch.lock を持つ間だけ。JRA には触らない。
"""
from __future__ import annotations

import hashlib
import json
import logging
import platform
import re
import socket
import sqlite3
import sys
import time
import zlib
from dataclasses import replace
from pathlib import Path

from . import modules, snapshot, state

ROOT = Path(__file__).resolve().parents[2]
LOCK = ROOT / "logs" / "weekend_batch.lock"
NAR_PAUSE = ROOT / "logs" / "backfill_nar.pause"
LOCK_WAIT_SEC = 600   # 最大 10 分(暫定の基準、設計 16.3)
LOCK_RETRY_SEC = 30
_POST = re.compile(r"(\d{1,2}):(\d{2})発走")
JRA_TRACKS = frozenset(f"{i:02d}" for i in range(1, 11))

log = logging.getLogger("oddscap.morning")


class _Memo:
    """出馬表の本文を覚える fetcher(predict_race が取得した本文を、そのまま保存・再計算に使う)。"""

    def __init__(self, fetcher):
        self.fetcher, self.text, self.fetched_at = fetcher, None, None

    def get(self, url):
        resp = self.fetcher.get(url)
        self.text, self.fetched_at = resp.text, state.now_iso()
        return type("R", (), {"text": resp.text})()


class _Replay:
    def __init__(self, text: str):
        self.text = text

    def get(self, url):
        return type("R", (), {"text": self.text})()


def versions() -> dict:
    out = {"python": platform.python_version()}
    for name in ("bs4", "lxml", "numpy", "requests"):
        try:
            mod = __import__(name)
            out[name] = getattr(mod, "__version__", None) or getattr(getattr(mod, "etree", None), "__version__", None)
        except ImportError:
            out[name] = None
    return out


def acquire_batch_lock(sleep=time.sleep) -> bool:
    waited = 0
    while True:
        try:
            LOCK.open("x").close()
            return True
        except FileExistsError:
            if waited >= LOCK_WAIT_SEC:
                return False
            sleep(LOCK_RETRY_SEC)
            waited += LOCK_RETRY_SEC


def probs_of(pred) -> dict:
    fp = pred.finish
    return {"win": fp.win, "top2": fp.top2, "top3": fp.top3}


def plan_record(plan, entries: list[dict]) -> str | None:
    """買い目 A を JSON に(tracking.record_prediction と同じ形 + 馬番)。馬キーは horse_id か馬番の文字列(cli.predict_race)。
    馬番が分からない馬は None のまま残す(b1 の判定で見送りになる)。"""
    if plan is None:
        return None
    num = {}
    for e in entries:
        if e.get("horse_id"):
            num[e["horse_id"]] = e.get("horse_number")
        if e.get("horse_number") is not None:
            num.setdefault(str(e["horse_number"]), e.get("horse_number"))
    return json.dumps({
        "rule": plan.rule_key, "hit_probability": plan.hit_probability,
        "bets": [{"type": b.bet_type, "horses": list(b.horses), "numbers": [num.get(h) for h in b.horses], "p": b.model_probability}
                 for b in plan.bets],
        "best": {"type": plan.best_bet.bet_type, "horses": list(plan.best_bet.horses)} if plan.best_bet else None,
    }, ensure_ascii=False)


def run_morning(odds: sqlite3.Connection, day: str, netkeiba_fetcher, sleep=time.sleep) -> dict:
    """その日の全レースの朝の予想を作って記録する。戻り値は要約。"""
    sys.path.insert(0, str(ROOT / "src"))
    sys.path.insert(0, str(ROOT / "scripts"))
    from keiba_ai import cli
    from keiba_ai.cache import TwoStageCache
    from keiba_ai.model_v2 import load_artifact
    from keiba_ai.tracking import code_commit
    import weekend_batch as wb

    host = socket.gethostname()
    summary = {"day": day, "races": 0, "ok": 0, "failed": 0, "reason": None}
    try:
        wb.check_freeze()
        freeze_ok = True
    except wb.Stop as exc:
        summary["reason"] = f"freeze:{exc}"
        return summary
    baseline = modules.load_baseline()
    if baseline is None:
        summary["reason"] = "module_baseline_missing"
        return summary
    digest, base_ok = modules.module_digest(baseline)
    changes = modules.classify_changes(modules.git_status(), baseline)
    blocking = modules.blocking_changes(changes, baseline)
    if blocking or changes["unknown"]:
        # 予測が読み込む・凍結の・T3 自身の変更か、読み込みの名前を隠しうる変更があれば開始しない(保留)
        summary["reason"] = f"worktree:{json.dumps({**changes, 'blocking': blocking}, ensure_ascii=False)}"
        return summary
    # 予測に読み込まれない dirty は dirty_other に足して記録し、続ける(phase132 O-1c。10/18・10/24 は 1 日の欠けになった)
    changes = {**changes, "dirty_other": changes["dirty_other"] + changes["dirty"], "dirty": []}
    commit = code_commit()
    if not acquire_batch_lock(sleep):
        summary["reason"] = "batch_lock_busy"
        return summary
    paused = False
    try:
        if not NAR_PAUSE.exists():
            NAR_PAUSE.write_text("odds_capture_morning", encoding="utf-8")
            paused = True
        snap, info = snapshot.make_snapshot(day)
        prev = __import__("oddscap.prevday", fromlist=["latest_record"]).latest_record(odds, day)
        log_text = snapshot.BATCH_LOG.read_text(encoding="utf-8", errors="replace") if snapshot.BATCH_LOG.exists() else None
        comp = snapshot.completeness(snap, prev, log_text)
        d_prev = comp.get("d_prev")
        pmiss = snapshot.passing_missing_count(snap, d_prev) if d_prev else None
        race_ids = [r for r in cli.discover_race_ids_for_date(day.replace("-", ""), netkeiba_fetcher, track_codes=JRA_TRACKS)]
        artifact = replace(load_artifact(), adopted=False)
        for rid in race_ids:
            summary["races"] += 1
            memo = _Memo(netkeiba_fetcher)
            row = {"race_id": rid, "predicted_at": None, "status": "failed", "reason": None}
            try:
                result, pred = cli.predict_race(rid, memo, TwoStageCache(sqlite3.connect(":memory:")), snap,
                                                auto_fetch_odds=False, as_of=day, model_v2=artifact, batch_race_date=day)
                predicted_at = state.now_iso()
                if pred.finish is None:
                    raise ValueError("no_prediction")
                html = memo.text or getattr(pred, "shutuba_html", "")
                _r2, pred2 = cli.predict_race(rid, _Replay(html), TwoStageCache(sqlite3.connect(":memory:")), snap,
                                              auto_fetch_odds=False, as_of=day, model_v2=artifact, batch_race_date=day)
                recompute = "true" if pred2.finish is not None and probs_of(pred2) == probs_of(pred) else "false"
                m = _POST.search(html)
                post = f"{day}T{int(m.group(1)):02d}:{m.group(2)}:00+09:00" if m else None
                race = result["race"]
                sha = hashlib.sha256(html.encode("utf-8")).hexdigest()
                odds.execute("INSERT INTO morning_shutuba (race_id, fetched_at, sha256, body) VALUES (?,?,?,?)",
                             (rid, memo.fetched_at or predicted_at, sha, zlib.compress(html.encode("utf-8"))))
                entries = [{"horse_id": e.get("horse_id"), "horse_name": e.get("horse_name"), "horse_number": e.get("horse_number"),
                            "post_position": e.get("post_position"), "jockey": e.get("jockey_name"),
                            "weight_carried": e.get("weight_carried"), "sex_age": e.get("sex_age")} for e in result["entries"]]
                row.update(predicted_at=predicted_at, status="ok" if recompute == "true" else "failed",
                           reason=None if recompute == "true" else "recompute_mismatch")
                odds.execute(
                    "INSERT INTO morning_predictions (race_id, predicted_at, as_of, shutuba_fetched_at, shutuba_sha256, shutuba_going,"
                    " post_time, history_snapshot_sha256, history_rows, history_through, passing_missing, completeness_ok,"
                    " completeness_reason, model_kind, freeze_ok, module_digest, module_baseline_ok, code_commit, dirty, dirty_other,"
                    " host, versions_json, probs_json, plan_json, verdict, entries_json, race_json, status, reason, recompute_ok)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (rid, predicted_at, day, memo.fetched_at, sha, race.get("track_condition"), post, info["sha256"], info["rows"],
                     info["through"], pmiss, int(comp["ok"]), comp["reason"], "a1:general", int(freeze_ok), digest, int(base_ok),
                     commit, 0, json.dumps(changes["dirty_other"], ensure_ascii=False), host, json.dumps(versions()),
                     json.dumps(probs_of(pred), ensure_ascii=False, default=str),
                     plan_record(getattr(pred, "plan_a", None), entries),
                     str(getattr(pred, "skip_decision", None)), json.dumps(entries, ensure_ascii=False),
                     json.dumps({k: race.get(k) for k in ("distance_m", "surface", "conditions", "track_condition", "race_name")},
                                ensure_ascii=False), row["status"], row["reason"], recompute))
                summary["ok" if row["status"] == "ok" else "failed"] += 1
            except Exception as exc:  # noqa: BLE001 - そのレースは朝の予想なし(区分1 no_prediction)
                summary["failed"] += 1
                odds.execute("INSERT INTO morning_predictions (race_id, predicted_at, as_of, status, reason, host) VALUES (?,?,?,?,?,?)",
                             (rid, state.now_iso(), day, "failed", f"{type(exc).__name__}: {exc}"[:300], host))
                if type(exc).__name__ == "BotBlockedError":
                    summary["reason"] = "netkeiba_blocked"
                    break
        summary["completeness"] = comp
    finally:
        if paused and NAR_PAUSE.exists():
            NAR_PAUSE.unlink()
        if LOCK.exists():
            LOCK.unlink()  # 自分で作った lock だけ(acquire が成功したときだけここに来る)
    return summary
