"""地方競馬の予想(reports/phase51_nar_live_design.md v2)。出馬表の取得 → 地方モデルで予想 → keiba_nar.db に保存。

使い方:
  python scripts/nar_predict.py run [--date YYYY-MM-DD] [--tracks 44,45] [--skip-history] [--allow-stale]
  python scripts/nar_predict.py status [--date YYYY-MM-DD]

- モデル(config/nar_model.json)は「保留(未承認)」。保存する行の model_status は provisional(phase51 12章 軽微1 の条件を満たすときだけ approved)。
- --date は今日(JST)以降だけ。判定の期間(2026-07〜09)と keiba_nar.db の最終日以前は拒む(12章 重大2)。
- 前日までの結果は backfill_nar.run_all で補う(--skip-history で飛ばす)。開催日の欠けがあれば止める(--allow-stale で ok_stale として予想する)。
- 取得は 3 秒間隔、JRA の開催時間帯でも止めない。logs/backfill_nar.pause(一括処理・朝の予想が置く)・.stop に従う。Bot 対策・403 で止める。
- 予想オッズ・人気は使わない。保存するのはモデルの出す勝率・連対率・3着内率だけ。同じ入力の再実行では行を増やさない。

終了コード: 0 完了 / 1 一部のレースが失敗 / 10 モデル無し / 11 日付の拒否 / 12 履歴の欠け / 13 二重の起動 / 20+n 取得の停止(n は backfill_nar の Stop のコード。
          26 = 404・27 = サイトの一時的な不調(5xx)・28 = 通信の不調が 5 分続いた、phase250)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sqlite3
import subprocess
import sys
import zlib
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import backfill_nar as bf  # noqa: E402
from keiba_ai import nar  # noqa: E402
from keiba_ai import nar_model as nm  # noqa: E402
from keiba_ai.model_v2 import ConditionalLogit  # noqa: E402

JST = timezone(timedelta(hours=9))
NAR_DB = ROOT / "keiba_nar.db"
LOG_PATH = ROOT / "logs" / "nar_predict.log"
LOCK = ROOT / "logs" / "nar_predict.lock"
FREEZE = ROOT / "reports" / "nar_model_freeze.json"
JUDGE = ROOT / "reports" / "phase28_logs" / "judge.json"
HOLDOUT = ("2026-07-01", "2026-09-30")
JOCKEY_MISSING_MAX = 0.2
MIN_RUNNERS = 3
CODE_FILES = ("src/keiba_ai/nar_model.py", "src/keiba_ai/nar.py", "src/keiba_ai/parser.py", "scripts/nar_predict.py")
EXIT_OK, EXIT_PARTIAL, EXIT_NO_MODEL, EXIT_DATE, EXIT_STALE, EXIT_LOCK, EXIT_STOP_BASE = 0, 1, 10, 11, 12, 13, 20

SCHEMA = """
CREATE TABLE IF NOT EXISTS nar_shutuba (race_id TEXT NOT NULL, fetched_at TEXT NOT NULL, sha256 TEXT NOT NULL, body BLOB NOT NULL,
                                       PRIMARY KEY (race_id, sha256));
CREATE TABLE IF NOT EXISTS nar_predictions (
  prediction_id INTEGER PRIMARY KEY AUTOINCREMENT,
  race_id TEXT NOT NULL, race_date TEXT NOT NULL, track_code TEXT, race_number INTEGER, post_time TEXT,
  predicted_at TEXT NOT NULL, status TEXT NOT NULL, reason TEXT, post_hoc INTEGER NOT NULL DEFAULT 0,
  model_kind TEXT, model_sha256 TEXT NOT NULL, model_fitted_at TEXT, model_status TEXT NOT NULL,
  code_sha256 TEXT NOT NULL, code_commit TEXT, code_dirty INTEGER,
  shutuba_fetched_at TEXT, shutuba_sha256 TEXT, history_through TEXT, history_races INTEGER,
  input_sha256 TEXT, features_sha256 TEXT, features_json TEXT,
  race_json TEXT, horses_json TEXT, missing_json TEXT, notes_json TEXT,
  UNIQUE (race_id, model_sha256, code_sha256, features_sha256));
CREATE INDEX IF NOT EXISTS nar_predictions_date ON nar_predictions (race_date, race_id);
"""
COLS = ("race_id", "race_date", "track_code", "race_number", "post_time", "predicted_at", "status", "reason", "post_hoc",
        "model_kind", "model_sha256", "model_fitted_at", "model_status", "code_sha256", "code_commit", "code_dirty",
        "shutuba_fetched_at", "shutuba_sha256", "history_through", "history_races", "input_sha256", "features_sha256",
        "features_json", "race_json", "horses_json", "missing_json", "notes_json")

log = logging.getLogger("nar_predict")


class LiveRunner(bf.Runner):
    """予想用の取得(12章 重大1): 間隔 3 秒、JRA の開催時間帯でも止めない、JRA のカレンダーを取らない。一時停止・停止ファイルは backfill と同じ。"""

    def __init__(self, conn: sqlite3.Connection, interval: float = 3.0):
        super().__init__(conn, interval=max(interval, 3.0), pause_window=((0, 0), (0, 0)))

    def refresh_jra_days_daily(self) -> None:
        return None

    def load_jra_days(self) -> None:
        return None


def now_iso() -> str:
    return datetime.now(JST).isoformat(timespec="seconds")


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


# ---- モデル・コードの版 ----------------------------------------------------------------------
def model_info(path: Path = nm.MODEL_PATH, freeze: Path = FREEZE, judge: Path = JUDGE) -> dict | None:
    art = nm.load_artifact(path)
    if art is None:
        return None
    sha = sha256_bytes(path.read_bytes())
    status = "provisional"
    try:  # 12章 軽微1: 判定の合格と、凍結の記録の sha が今のモデルと一致するときだけ approved
        fz = json.loads(freeze.read_text(encoding="utf-8"))
        jd = json.loads(judge.read_text(encoding="utf-8"))
        if jd.get("pass") is True and sha in json.dumps(fz):
            status = "approved"
    except (OSError, ValueError):
        pass
    return {"artifact": art, "sha256": sha, "status": status, "kind": art.kind, "fitted_at": art.fitted_at}


def code_sha(root: Path = ROOT) -> str:
    h = hashlib.sha256()
    for f in CODE_FILES:
        h.update(f.encode())
        h.update((root / f).read_bytes())
    return h.hexdigest()


def git_state() -> tuple[str | None, int | None]:
    try:
        # git status は日本語名のパス(使い方.md 等)を UTF-8 で出す。Windows の既定(cp932)で読むと落ちるので明示する(2026-10-26)
        kw = {"cwd": ROOT, "capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace", "timeout": 30}
        head = (subprocess.run(["git", "rev-parse", "--short", "HEAD"], **kw).stdout or "").strip()
        dirty = (subprocess.run(["git", "status", "--porcelain"], **kw).stdout or "").strip()
        return head or None, int(bool(dirty))
    except (OSError, subprocess.SubprocessError, ValueError):
        return None, None


# ---- 日付・履歴 --------------------------------------------------------------------------------
def db_max_date(conn: sqlite3.Connection) -> str | None:
    return conn.execute("SELECT max(date) FROM races").fetchone()[0]


def check_date(day: str, today: str, db_max: str | None) -> str | None:
    """拒む理由(12章 重大2)。None なら許す。"""
    if day < today:
        return f"今日({today})より前の日付は予想しない(発走後の情報が混ざるため)"
    if HOLDOUT[0] <= day <= HOLDOUT[1]:
        return "合否の判定の期間(2026-07〜09)の日付は予想しない"
    if db_max and day <= db_max:
        return f"keiba_nar.db に結果がある日({db_max})以前の日付は予想しない"
    return None


DAY_DONE_HOUR = 23  # この時刻より前は、今日の地方のレース(ナイター)が終わっていないとみなす


def history_end(day: str, now: datetime) -> str:
    """結果を取り込む最後の日: day の前日。ただし今日のレースが終わっていない時刻なら昨日まで。"""
    prev = date.fromisoformat(day) - timedelta(days=1)
    done = now.date() if now.hour >= DAY_DONE_HOUR else now.date() - timedelta(days=1)
    return min(prev, done).isoformat()


def history_gaps(runner, conn: sqlite3.Connection, day: str, now: datetime | None = None) -> list[str]:
    """(DB の最終日, day) の間の地方の開催日で、keiba_nar.db に無い日(12章 重大4)。
    day の前日が今日で、今日のレースが終わっていない時刻なら、今日も欠けとする(途中までの取り込みを「そろった」と数えない)。"""
    now = now or datetime.now(JST)
    prev = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
    partial = [f"{prev}(今日のレースが終わっていない)"] if history_end(day, now) < prev else []
    last = db_max_date(conn)
    if last is None:
        return ["(DB が空)"]
    if last >= prev:
        return partial
    start = (date.fromisoformat(last) + timedelta(days=1)).isoformat()
    have = {r[0] for r in conn.execute("SELECT DISTINCT date FROM races WHERE date BETWEEN ? AND ?", (start, prev))}
    end = history_end(day, now)
    days = [f"{d[:4]}-{d[4:6]}-{d[6:]}" for d in runner.nar_days(start, end)] if start <= end else []
    return [d for d in days if d not in have] + partial


# ---- 1 レースの予想 ------------------------------------------------------------------------------
def input_sha(race: dict, entries: list[dict]) -> str:
    keys = ("horse_number", "post_position", "horse_id", "jockey_id", "trainer_name", "weight_carried", "sex_age", "scratched")
    obj = {"race": {k: race.get(k) for k in ("race_id", "distance_m", "conditions", "track_condition")},
           "entries": sorted(([e.get(k) for k in keys] for e in entries), key=lambda x: (x[0] is None, x[0] or 0))}
    return sha256_bytes(json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8"))


def features_sha(active: list[dict], X: np.ndarray) -> str:
    obj = {"horses": [[e["horse_number"], e["horse_id"]] for e in active], "X": np.round(X, 10).tolist()}
    return sha256_bytes(json.dumps(obj, sort_keys=True).encode("utf-8"))


def race_probs(art, X: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """勝率(τ つき)・連対率・3着内率。学習・判定と同じ関数(apply_tau・finish_probs)。"""
    model = ConditionalLogit(**art.model)
    if list(model.feature_names or []) != list(nm.FEATURES):
        raise ValueError("モデルの特徴量の並びが FEATURES と違う")
    win = nm.apply_tau(model.win_probabilities(X), art.calibration.get("tau", 1.0))
    top2, top3 = nm.finish_probs(win, art.calibration, X)
    return win, np.asarray(top2, dtype=float), np.asarray(top3, dtype=float)


def missing_counts(active: list[dict]) -> dict:
    keys = ("horse_id", "jockey_id", "trainer_name", "weight_carried", "post_position", "sex_age")
    return {"runners": len(active), **{k: sum(1 for e in active if e.get(k) in (None, "")) for k in keys}}


def predict_one(parsed: dict, day: str, hist, hinfo: dict, minfo: dict, code: str, commit, dirty, fetched_at: str | None,
                shutuba_sha: str | None, stale: bool) -> dict:
    """1 レースの行(nar_predictions の列)を作る。例外はここでは受け止めず、呼び出し側で failed にする。"""
    rid = parsed["race"]["race_id"]
    pr = parsed["race"]
    race = {"race_id": rid, "date": day, "track_code": rid[4:6], "distance_m": pr.get("distance_m"),
            "track_condition": pr.get("track_condition"), "conditions": pr.get("conditions"), "race_name": pr.get("race_name")}
    entries = parsed["entries"]
    active = sorted((e for e in entries if not e["scratched"]), key=lambda e: (e.get("horse_number") is None, e.get("horse_number") or 0))
    miss = missing_counts(active)
    predicted_at = now_iso()
    post_time = f"{day}T{parsed['post_time']}:00+09:00" if parsed.get("post_time") else None
    row = {"race_id": rid, "race_date": day, "track_code": rid[4:6], "race_number": int(rid[10:12]), "post_time": post_time,
           "predicted_at": predicted_at, "status": "ok_stale" if stale else "ok", "reason": None,
           "post_hoc": int(bool(parsed.get("has_chushi")) or bool(post_time and predicted_at >= post_time)),
           "model_kind": minfo["kind"], "model_sha256": minfo["sha256"], "model_fitted_at": minfo["fitted_at"],
           "model_status": minfo["status"], "code_sha256": code, "code_commit": commit, "code_dirty": dirty,
           "shutuba_fetched_at": fetched_at, "shutuba_sha256": shutuba_sha, "history_through": hinfo.get("history_through"),
           "history_races": hinfo.get("history_races"), "input_sha256": input_sha(race, entries), "features_sha256": None,
           "features_json": None, "race_json": json.dumps({**race, "post_time_text": parsed.get("post_time"),
                                                           "head_count": pr.get("head_count")}, ensure_ascii=False),
           "horses_json": None, "missing_json": json.dumps(miss, ensure_ascii=False), "notes_json": None}
    notes = []
    if hinfo.get("db_first_date") and hinfo.get("db_start") and hinfo["db_first_date"] != hinfo["db_start"]:
        notes.append(f"DB の最初の日付 {hinfo['db_first_date']} とモデルの慣らしの開始 {hinfo['db_start']} が違う")
    reason = None
    if pr.get("date") and pr["date"] != day:
        reason = f"出馬表の日付({pr['date']})が指定の日付と違う"
    elif not entries:
        row["status"], reason = "no_entries", "出馬表に出走馬が無い"
    elif len(active) < MIN_RUNNERS:
        row["status"], reason = "no_entries", f"取消を除いて {len(active)} 頭(3頭未満は予想しない)"
    elif any(e.get("horse_number") is None for e in active):
        reason = "馬番の無い馬がいる"
    elif len({e["horse_number"] for e in active}) != len(active):
        reason = "馬番が重複している"
    elif miss["horse_id"]:
        reason = f"馬の ID が取れない馬が {miss['horse_id']} 頭いる(学習では外す馬なので予想しない)"
    elif miss["jockey_id"] > JOCKEY_MISSING_MAX * len(active):
        reason = f"騎手の ID の欠けが {miss['jockey_id']}/{len(active)} 頭(20% を超える)"
    if reason:
        if row["status"] in ("ok", "ok_stale"):
            row["status"] = "failed"
        row["reason"] = reason
        row["notes_json"] = json.dumps(notes, ensure_ascii=False) if notes else None
        return row
    feats = hist.features_for_race(race, active)
    X = np.array([[f[n] for n in nm.FEATURES] for f in feats], dtype=float)
    win, top2, top3 = race_probs(minfo["artifact"], X)
    if not (np.all(np.isfinite(win)) and np.all(np.isfinite(top3))):
        raise ValueError("確率に有限でない値がある")
    hon = nm.honmei_index(top3, win)
    pm = {e["horse_number"]: (float(w), float(t2), float(t3), i == hon) for i, (e, w, t2, t3) in enumerate(zip(active, win, top2, top3))}
    horses = []
    for e in sorted(entries, key=lambda e: (e.get("horse_number") is None, e.get("horse_number") or 0)):
        p = None if e["scratched"] else pm.get(e.get("horse_number"))
        horses.append({"horse_number": e.get("horse_number"), "post_position": e.get("post_position"), "horse_name": e.get("horse_name"),
                       "horse_id": e.get("horse_id"), "jockey": e.get("jockey_name"), "jockey_id": e.get("jockey_id"),
                       "trainer": e.get("trainer_name"), "sex_age": e.get("sex_age"), "weight_carried": e.get("weight_carried"),
                       "scratched": e["scratched"], "win": p[0] if p else None, "top2": p[1] if p else None,
                       "top3": p[2] if p else None, "top3_max": bool(p and p[3])})
    row.update(features_sha256=features_sha(active, X),
               features_json=json.dumps({"names": list(nm.FEATURES), "horse_numbers": [e["horse_number"] for e in active],
                                         "X": np.round(X, 10).tolist()}),
               horses_json=json.dumps(horses, ensure_ascii=False),
               notes_json=json.dumps(notes, ensure_ascii=False) if notes else None)
    return row


def save_row(conn: sqlite3.Connection, row: dict) -> str:
    """inserted / duplicate。上書きはしない(12章 中4: NOT NULL 違反などは例外のまま)。"""
    cur = conn.execute(f"INSERT INTO nar_predictions ({','.join(COLS)}) VALUES ({','.join('?' * len(COLS))}) "
                       "ON CONFLICT(race_id, model_sha256, code_sha256, features_sha256) DO NOTHING", [row[c] for c in COLS])
    conn.commit()
    return "inserted" if cur.rowcount == 1 else "duplicate"


def failed_row(rid: str, day: str, reason: str, minfo: dict, code: str, commit, dirty, **kw) -> dict:
    row = {c: None for c in COLS}
    row.update(race_id=rid, race_date=day, track_code=rid[4:6], race_number=int(rid[10:12]), predicted_at=now_iso(),
               status="failed", reason=reason[:500], post_hoc=0, model_kind=minfo["kind"], model_sha256=minfo["sha256"],
               model_fitted_at=minfo["fitted_at"], model_status=minfo["status"], code_sha256=code, code_commit=commit,
               code_dirty=dirty, **kw)
    return row


# ---- 実行 ------------------------------------------------------------------------------------
def _setup_logging() -> None:
    LOG_PATH.parent.mkdir(exist_ok=True)
    handlers: list[logging.Handler] = [logging.FileHandler(LOG_PATH, encoding="utf-8")]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", handlers=handlers)


def run(day: str, tracks: set[str] | None, skip_history: bool, allow_stale: bool, db_path: Path = NAR_DB,
        runner_factory=LiveRunner, today: str | None = None, jra_dbs=nm.JRA_DBS,
        now: datetime | None = None) -> tuple[int, dict]:
    minfo = model_info()
    if minfo is None:
        return EXIT_NO_MODEL, {"error": "モデル(config/nar_model.json)が無い・読めない"}
    conn = sqlite3.connect(db_path, timeout=30)
    conn.execute("PRAGMA busy_timeout = 30000")
    ensure_schema(conn)
    now = now or datetime.now(JST)
    today = today or now.date().isoformat()
    why = check_date(day, today, db_max_date(conn))
    if why:
        return EXIT_DATE, {"error": why}
    runner = runner_factory(conn)
    # 通信の不調は 5 分で諦めて 28(launcher は回数に数えず 20 分後に取り直す)。前は上限なしで、順番の子を全部待たせた(phase250 R4)
    runner.net_max_wait = bf.LIVE_NET_MAX_WAIT
    summary = {"date": day, "model_status": minfo["status"], "races": 0, "inserted": 0, "duplicate": 0, "failed": 0,
               "no_entries": 0, "post_hoc": 0, "stale": False}
    try:
        if not skip_history:
            last = db_max_date(conn)
            start = (date.fromisoformat(last) + timedelta(days=1)).isoformat() if last else minfo["artifact"].periods["warmup"][0]
            end = history_end(day, now)
            if start <= end:
                log.info("前日までの結果を取り込む: %s〜%s", start, end)
                bf.run_all(runner, start, end)
        gaps = history_gaps(runner, conn, day, now)
        if gaps:
            summary["history_gaps"] = gaps
            if not allow_stale:
                return EXIT_STALE, {**summary, "error": f"履歴が欠けている開催日: {gaps}(--allow-stale で予想は ok_stale)"}
            summary["stale"] = True
        ymd = day.replace("-", "")
        keep, _skip = nar.discover_nar_race_ids(runner.get(nar.NAR_RACE_LIST_URL.format(date=ymd), cache=False), ymd)
        rids = [r for r in keep if not nar.is_banei(r[4:6]) and (not tracks or r[4:6] in tracks)]
        if not rids:
            log.info("予想の対象なし(%s)", day)
            return EXIT_OK, {**summary, "note": "予想の対象なし"}
        code = code_sha()
        commit, dirty = git_state()
        parsed: list[tuple[str, dict | None, str | None, str | None, str | None]] = []
        for rid in rids:
            html = runner.get(nar.NAR_SHUTUBA_URL.format(race_id=rid), cache=False)
            fetched_at = now_iso()
            sha = sha256_bytes(html.encode("utf-8"))
            conn.execute("INSERT INTO nar_shutuba (race_id, fetched_at, sha256, body) VALUES (?,?,?,?) ON CONFLICT DO NOTHING",
                         (rid, fetched_at, sha, zlib.compress(html.encode("utf-8"))))
            conn.commit()
            try:
                parsed.append((rid, nar.parse_nar_shutuba(html, rid), fetched_at, sha, None))
            except Exception as exc:  # noqa: BLE001 - そのレースだけ failed
                parsed.append((rid, None, fetched_at, sha, f"解析の失敗: {type(exc).__name__}: {exc}"))
        extra = {e["horse_id"] for _r, p, *_ in parsed if p for e in p["entries"] if e.get("horse_id")}
        hist, hinfo = nm.build_history(day, extra, nar_db=db_path, jra_dbs=jra_dbs, db_start=minfo["artifact"].periods["warmup"][0])
        for rid, p, fetched_at, sha, err in parsed:
            summary["races"] += 1
            try:
                row = (failed_row(rid, day, err, minfo, code, commit, dirty, shutuba_fetched_at=fetched_at, shutuba_sha256=sha)
                       if p is None else predict_one(p, day, hist, hinfo, minfo, code, commit, dirty, fetched_at, sha, summary["stale"]))
            except Exception as exc:  # noqa: BLE001
                log.exception("race_id=%s の予想に失敗", rid)
                row = failed_row(rid, day, f"予想の失敗: {type(exc).__name__}: {exc}", minfo, code, commit, dirty,
                                 shutuba_fetched_at=fetched_at, shutuba_sha256=sha)
            if row["status"] in ("failed", "no_entries"):
                summary[row["status"]] += 1
                log.warning("race_id=%s %s: %s", rid, row["status"], row["reason"])
            summary["post_hoc"] += row["post_hoc"] or 0
            if row["status"] in ("ok", "ok_stale"):
                summary[save_row(conn, row)] += 1
            else:
                save_row(conn, row)
        summary["history_through"] = hinfo.get("history_through")
    except bf.Stop as stop:
        log.error("取得の停止: %s", stop)
        return EXIT_STOP_BASE + stop.code, {**summary, "error": f"取得の停止: {stop}"}
    finally:
        conn.close()
    if summary["failed"] > summary["races"] / 2:
        log.warning("失敗が半分を超えた(%d/%d)。サイトの構造の変化などを確かめる", summary["failed"], summary["races"])
    return (EXIT_PARTIAL if summary["failed"] else EXIT_OK), summary


def latest_rows(conn: sqlite3.Connection, day: str) -> list[sqlite3.Row]:
    """レースごとの表示する行: 発走前の ok の最新 → ok の最新(発走後)→ 最新の失敗(12章 重大2・軽微3)。"""
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT * FROM nar_predictions WHERE race_date=? ORDER BY race_id, prediction_id", (day,)).fetchall()
    best: dict[str, sqlite3.Row] = {}
    rank = lambda r: (r["status"] in ("ok", "ok_stale"), r["status"] in ("ok", "ok_stale") and not r["post_hoc"], r["prediction_id"])  # noqa: E731
    for r in rows:
        if r["race_id"] not in best or rank(r) > rank(best[r["race_id"]]):
            best[r["race_id"]] = r
    return [best[k] for k in sorted(best)]


def status(day: str, db_path: Path = NAR_DB) -> dict:
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        rows = latest_rows(conn, day)
    except sqlite3.OperationalError:
        return {"date": day, "races": 0, "note": "nar_predictions の表が無い"}
    out = {"date": day, "races": len(rows), "by_status": {}, "post_hoc": 0, "scratch_mismatch": 0, "rows": []}
    for r in rows:
        out["by_status"][r["status"]] = out["by_status"].get(r["status"], 0) + 1
        out["post_hoc"] += r["post_hoc"] or 0
        # 出馬表で出走扱い → 結果で取消(単勝オッズなし)の不一致(12章 中10)
        if r["horses_json"]:
            res = {n: o for n, o in conn.execute("SELECT horse_number, win_odds FROM entries WHERE race_id=?", (r["race_id"],))}
            if res:
                out["scratch_mismatch"] += sum(1 for h in json.loads(r["horses_json"])
                                               if not h["scratched"] and h["horse_number"] in res and res[h["horse_number"]] is None)
        out["rows"].append({"race_id": r["race_id"], "status": r["status"], "predicted_at": r["predicted_at"],
                            "post_hoc": r["post_hoc"], "reason": r["reason"]})
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="地方競馬の予想(暫定版・未承認モデル)")
    ap.add_argument("command", choices=("run", "status"))
    ap.add_argument("--date", default=None)
    ap.add_argument("--tracks", default=None, help="場コードをカンマ区切り(例 44,45)")
    ap.add_argument("--skip-history", action="store_true")
    ap.add_argument("--allow-stale", action="store_true")
    a = ap.parse_args(argv)
    day = a.date or datetime.now(JST).date().isoformat()
    if a.command == "status":
        print(json.dumps(status(day), ensure_ascii=False, indent=1))
        return 0
    _setup_logging()
    try:
        LOCK.open("x").close()
    except FileExistsError:
        print(f"別の nar_predict が動いているか、古い lock が残っています({LOCK})。確かめてから消してください")
        return EXIT_LOCK
    try:
        tracks = set(a.tracks.split(",")) if a.tracks else None
        code, summary = run(day, tracks, a.skip_history, a.allow_stale)
    finally:
        LOCK.unlink(missing_ok=True)
    log.info("要約: %s", json.dumps(summary, ensure_ascii=False))
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
