"""地方の発走 30 分前の予想し直し(reports/phase59_live_automation_design.md 13.2・14章)。**表示用**。

使い方: python scripts/nar_pre.py [--date 今日]
- 発走の 35〜15 分前に入ったレースのうち、朝の行が ok / ok_stale で、まだ確かめていないものを対象にする。
- 出馬表を取り直し(1 レース 1 ページ、3 秒間隔、1 日 80 ページまで)、朝と同じ関数(nar_predict.predict_one)で予想する。
  入力が朝と同じなら duplicate(行は増えない)。取消・騎手の変更などで入力が変われば新しい行になる。
- nar_predict.py は変えない(予想の行の code_sha256 に入っているため)。作った行の notes_json に {"source": "nar_pre"} を入れる。
- 履歴(前日まで)が朝の行と違えば保存しない(確認できない)。stale は朝の行から引き継ぐ。
- 確かめた記録: logs/nar_pre/<日>.jsonl(race_id・結果・理由・shutuba の sha)。サイトと処理済みの判定はこれを読む。

終了コード: 0 成功 / 1 一部の失敗 / 10 モデル無し / 11 日付の拒否 / 13 lock / 14 1日の上限 / 20+n 取得の停止
"""
from __future__ import annotations

import argparse
import json
import logging
import sqlite3
import sys
import zlib
from datetime import date as _date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import nar_predict as npd  # noqa: E402
from keiba_ai import nar  # noqa: E402
from keiba_ai import nar_model as nm  # noqa: E402

JST = npd.JST
LOG_DIR = ROOT / "logs" / "nar_pre"
WINDOW = (timedelta(minutes=15), timedelta(minutes=35))  # 発走の 35〜15 分前
NO_SAVE_BEFORE = timedelta(minutes=5)
DAILY_PAGES = 80
EXIT_BUDGET = 14
log = logging.getLogger("nar_pre")


class BudgetExceeded(Exception):
    pass


class Budget:
    def __init__(self, day: str, limit: int = DAILY_PAGES, log_dir: Path = LOG_DIR):
        log_dir.mkdir(parents=True, exist_ok=True)
        self.path = log_dir / f"budget_{day}.json"
        self.limit = limit
        self.used = json.loads(self.path.read_text(encoding="utf-8")).get("pages", 0) if self.path.exists() else 0

    def take(self) -> None:
        if self.used >= self.limit:
            raise BudgetExceeded(f"1日の取得の上限({self.limit} ページ)に達した")
        self.used += 1
        self.path.write_text(json.dumps({"pages": self.used}), encoding="utf-8")


def journal(day: str, log_dir: Path = LOG_DIR) -> list[dict]:
    p = log_dir / f"{day}.jsonl"
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def write_journal(day: str, rec: dict, log_dir: Path = LOG_DIR) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    with (log_dir / f"{day}.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"at": npd.now_iso(), **rec}, ensure_ascii=False) + "\n")


def morning_rows(conn, day: str) -> dict[str, sqlite3.Row]:
    """レースごとの朝の行(nar_pre が作ったものを除く、ok / ok_stale の最初の行)。"""
    conn.row_factory = sqlite3.Row
    out = {}
    for r in conn.execute("SELECT * FROM nar_predictions WHERE race_date=? AND status IN ('ok','ok_stale') "
                          "ORDER BY prediction_id", (day,)):
        if "nar_pre" in (r["notes_json"] or ""):
            continue
        out.setdefault(r["race_id"], r)
    return out


def due(rows: dict, checked: set[str], now: datetime) -> list[str]:
    out = []
    for rid, r in rows.items():
        if rid in checked or not r["post_time"]:
            continue
        t = datetime.fromisoformat(r["post_time"])
        if t - WINDOW[1] <= now <= t - WINDOW[0]:
            out.append((r["post_time"], rid))
    return [rid for _pt, rid in sorted(out)]


def run(day: str, db_path: Path = npd.NAR_DB, runner_factory=npd.LiveRunner, clock=lambda: datetime.now(JST),
        budget: Budget | None = None, log_dir: Path = LOG_DIR, build_history=nm.build_history, jra_dbs=nm.JRA_DBS) -> tuple[int, dict]:
    minfo = npd.model_info()
    if minfo is None:
        return npd.EXIT_NO_MODEL, {"error": "モデルが無い"}
    now = clock()
    conn = sqlite3.connect(db_path, timeout=30)
    conn.execute("PRAGMA busy_timeout = 30000")
    npd.ensure_schema(conn)
    summary = {"date": day, "targets": 0, "inserted": 0, "duplicate": 0, "skipped": 0, "failed": 0}
    try:
        why = npd.check_date(day, now.date().isoformat(), npd.db_max_date(conn))
        if why:
            return npd.EXIT_DATE, {**summary, "error": why}
        rows = morning_rows(conn, day)
        checked = {r["race_id"] for r in journal(day, log_dir) if r.get("result") != "failed"}
        for rid, r in rows.items():  # 他の処理の間に窓を過ぎたレースは「確認できない」として残す(14章 中M4)
            if rid not in checked and r["post_time"] and now > datetime.fromisoformat(r["post_time"]) - WINDOW[0]:
                write_journal(day, {"race_id": rid, "result": "skipped", "why": "30分前の窓を過ぎた(他の処理の間など)"}, log_dir)
                checked.add(rid)
        targets = due(rows, checked, now)
        summary["targets"] = len(targets)
        if not targets:
            return npd.EXIT_OK, summary
        budget = budget or Budget(day, log_dir=log_dir)
        runner = runner_factory(conn)
        runner.net_retries = npd.bf.LIVE_NET_RETRIES  # 通信の不調は 10 分で諦める(phase132 O-3)
        runner.dns_max_wait = npd.bf.LIVE_DNS_MAX_WAIT  # 名前解決の失敗は 5 分で諦め、次の刻みで取り直す(回数に数えない。phase147 N-3・phase225)
        parsed = []
        for rid in targets:
            budget.take()
            html = runner.get(nar.NAR_SHUTUBA_URL.format(race_id=rid), cache=False)
            sha = npd.sha256_bytes(html.encode("utf-8"))
            fetched_at = npd.now_iso()
            conn.execute("INSERT INTO nar_shutuba (race_id, fetched_at, sha256, body) VALUES (?,?,?,?) ON CONFLICT DO NOTHING",
                         (rid, fetched_at, sha, zlib.compress(html.encode("utf-8"))))
            conn.commit()
            try:
                parsed.append((rid, nar.parse_nar_shutuba(html, rid), fetched_at, sha))
            except Exception as exc:  # noqa: BLE001
                write_journal(day, {"race_id": rid, "result": "failed", "why": f"解析の失敗: {type(exc).__name__}", "shutuba_sha": sha}, log_dir)
                summary["failed"] += 1
        if not parsed:
            return npd.EXIT_PARTIAL, summary
        extra = {e["horse_id"] for _r, p, *_ in parsed for e in p["entries"] if e.get("horse_id")}
        hist, hinfo = build_history(day, extra, nar_db=db_path, jra_dbs=jra_dbs, db_start=minfo["artifact"].periods["warmup"][0])
        code = npd.code_sha()
        commit, dirty = npd.git_state()
        for rid, p, fetched_at, sha in parsed:
            m = rows[rid]
            base = {"race_id": rid, "shutuba_sha": sha}
            post = f"{day}T{p['post_time']}:00+09:00" if p.get("post_time") else m["post_time"]
            if clock() > datetime.fromisoformat(post) - NO_SAVE_BEFORE:
                write_journal(day, {**base, "result": "skipped", "why": "発走の5分前を過ぎた"}, log_dir)
                summary["skipped"] += 1
                continue
            if (hinfo.get("history_through"), hinfo.get("history_races")) != (m["history_through"], m["history_races"]):
                write_journal(day, {**base, "result": "skipped", "why": "履歴が朝と違う(確認できない)",
                                    "history": [hinfo.get("history_through"), hinfo.get("history_races")],
                                    "morning_history": [m["history_through"], m["history_races"]]}, log_dir)
                summary["skipped"] += 1
                continue
            try:
                row = npd.predict_one(p, day, hist, hinfo, minfo, code, commit, dirty, fetched_at, sha, m["status"] == "ok_stale")
            except Exception as exc:  # noqa: BLE001
                log.exception("race_id=%s の予想に失敗", rid)
                write_journal(day, {**base, "result": "failed", "why": f"{type(exc).__name__}: {exc}"[:300]}, log_dir)
                summary["failed"] += 1
                continue
            notes = json.loads(row["notes_json"]) if row["notes_json"] else []
            row["notes_json"] = json.dumps(notes + [{"source": "nar_pre"}], ensure_ascii=False)
            if row["status"] not in ("ok", "ok_stale"):
                npd.save_row(conn, row)
                write_journal(day, {**base, "result": "failed", "why": row["reason"]}, log_dir)
                summary["failed"] += 1
                continue
            res = npd.save_row(conn, row)
            changed = row["input_sha256"] != m["input_sha256"]
            write_journal(day, {**base, "result": res, "input_changed": changed}, log_dir)
            summary[res] += 1
    except npd.bf.Stop as stop:
        return npd.EXIT_STOP_BASE + stop.code, {**summary, "error": f"取得の停止: {stop}"}
    except BudgetExceeded as exc:
        return EXIT_BUDGET, {**summary, "error": str(exc)}
    finally:
        conn.close()
    return (npd.EXIT_PARTIAL if summary["failed"] else npd.EXIT_OK), summary


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="地方の発走30分前の予想し直し(表示用)")
    ap.add_argument("--date", default=None)
    a = ap.parse_args(argv)
    day = a.date or datetime.now(JST).date().isoformat()
    _date.fromisoformat(day)
    npd._setup_logging()
    try:
        npd.LOCK.open("x").close()  # nar_predict と同じ lock(同じ表に書くため)
    except FileExistsError:
        print(json.dumps({"error": f"lock が取れない({npd.LOCK.name})"}, ensure_ascii=False))
        return npd.EXIT_LOCK
    try:
        code, summary = run(day)
    finally:
        npd.LOCK.unlink(missing_ok=True)
    log.info("要約: %s", json.dumps(summary, ensure_ascii=False))
    print(json.dumps(summary, ensure_ascii=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
