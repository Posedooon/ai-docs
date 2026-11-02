"""phase50 調教データの毎日の取得(設計 reports/phase50_training_fetch_trial_design.md v2.1 の 3・4・11 章)。

- 1 回の取得: 状態(fromtime)→ ログの「開始」→ jv_daily.ps1(32bit・見える窓)→ 要約の分類 → 状態の更新 → ログの「終了」。
- 取り込み: ログに「終了」があり、生のファイルの sha256 が合う回だけ training_versions に入れる。
- ログは 1 行 1 件の JSON。各行の prev は前の行(改行を除いた UTF-8)の sha256。1 行目は 0 を 64 個。書くのはこのモジュールだけ。
成績(着順・オッズ)は読まない。
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from training import jvdata  # noqa: E402

BASE = ROOT / "data" / "raw" / "jravan" / "daily"
DB = ROOT / "keiba_training.db"
PS32 = r"C:\Windows\SysWOW64\WindowsPowerShell\v1.0\powershell.exe"
PS_SCRIPT = ROOT / "scripts" / "training" / "jv_daily.ps1"
SPECS = ("SLOP", "WOOD")
INITIAL_FROM = "20261009105937"          # phase49 の照合の lastfiletimestamp
STUCK_MIN = 60
ZERO = "0" * 64

# ---- 戻り値の分類(設計 3 章・11.3。仕様書 4.9.0.1 の 53〜56 頁)----
OPEN_TEMP = {-411, -413, -421, -431, -504}
OPEN_KNOWN_PERM = {-2, -111, -112, -113, -114, -115, -116, -201, -202, -211, -301, -302, -303, -305, -401, -412, -501}
STATUS_TEMP = {-502}
READ_TEMP = {-402}


def classify(s: dict) -> str:
    """要約 → 'ok' / 'no_data' / 'temp' / 'perm'。表に無いコードは 'perm'(11.3)。"""
    if s.get("exception") or s.get("init_rc") != 0:
        return "perm"
    rc = s.get("open_rc")
    if rc == -1:
        return "no_data"
    if rc in OPEN_TEMP:
        return "temp"
    if rc != 0:
        return "perm"                       # 既知の恒久的な失敗・表に無いコード
    st = s.get("status_rc")
    if s.get("status_timeout"):
        return "temp"
    if st is not None and st < 0:
        return "temp" if st in STATUS_TEMP else "perm"
    if s.get("read_retry_exceeded"):
        return "temp"
    rr = s.get("read_rc")                   # JVRead の最後の戻り値(0 = 全部読み終わり)
    if rr == 0:
        return "ok"
    return "temp" if rr in READ_TEMP else "perm"


def next_fromtime(cur: str, cls: str, last_ts: str | None) -> str:
    """fromtime を進めるのは、正常で lastfiletimestamp が空でなく今の値より大きいときだけ(11.3)。"""
    if cls == "ok" and last_ts and last_ts.isdigit() and len(last_ts) == 14 and last_ts > cur:
        return last_ts
    return cur


# ---- 状態・状況のファイル(一時ファイルに書いて名前を変える)----
def _atomic_write(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def load_state(base: Path = BASE) -> dict:
    p = base / "state.json"
    st = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    return {spec: st.get(spec, INITIAL_FROM) for spec in SPECS} | {k: v for k, v in st.items() if k not in SPECS}


def save_state(state: dict, base: Path = BASE) -> None:
    _atomic_write(base / "state.json", state)


def set_status(state: str, reason: str, base: Path = BASE) -> None:
    _atomic_write(base / "status.json", {"state": state, "reason": reason, "at": now_iso()})


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


# ---- 取得のログ(ハッシュの連なり)----
def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def append_log(rec: dict, base: Path = BASE) -> str:
    base.mkdir(parents=True, exist_ok=True)
    p = base / "fetch_log.jsonl"
    prev = ZERO
    if p.exists():
        lines = p.read_bytes().splitlines()
        if lines:
            prev = _sha(lines[-1])
    line = json.dumps({**rec, "prev": prev}, ensure_ascii=False, sort_keys=True)
    with p.open("ab") as f:
        f.write(line.encode("utf-8") + b"\n")
    return _sha(line.encode("utf-8"))


def read_log(path: Path) -> list[dict]:
    """連なりを確かめて読む。切れていたら ValueError。"""
    if not path.exists():
        return []
    out, prev = [], ZERO
    for i, raw in enumerate(path.read_bytes().splitlines(), 1):
        rec = json.loads(raw.decode("utf-8"))
        if rec.get("prev") != prev:
            raise ValueError(f"取得のログの連なりが {i} 行目で切れている")
        prev = _sha(raw)
        out.append(rec)
    return out


def file_sha(path: Path) -> tuple[str | None, int]:
    if not path.exists():
        return None, 0
    b = path.read_bytes()
    return _sha(b), len(b.splitlines())


def read_summary(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))      # PowerShell の BOM があっても読む


# ---- 1 回の取得 ----
def run_once(spec: str, base: Path = BASE, launch=None, sleep=time.sleep, now=now_iso) -> dict:
    """1 つの dataspec を 1 回取得する。launch(cmd) は subprocess.Popen 相当(テストで差し替える)。"""
    state = load_state(base)
    fromtime = state[spec]
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    n = 0
    while (base / f"{spec}_{stamp}_{n}.txt").exists() or (base / f"{spec}_{stamp}_{n}.json").exists():
        n += 1
    raw, summ = base / f"{spec}_{stamp}_{n}.txt", base / f"{spec}_{stamp}_{n}.json"
    started = now()
    append_log({"type": "start", "spec": spec, "fromtime": fromtime, "raw": raw.name, "at": started}, base)
    cmd = [PS32, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(PS_SCRIPT), "-DataSpec", spec, "-FromTime", fromtime,
           "-RawPath", str(raw), "-SummaryPath", str(summ)]
    proc = (launch or _launch_visible)(cmd)
    t0, stuck = time.monotonic(), False
    while proc.poll() is None:                     # 強制終了しない
        if not stuck and time.monotonic() - t0 > STUCK_MIN * 60:
            set_status("stuck", f"{spec} の取得が {STUCK_MIN} 分を超えて続いている(ダイアログの可能性)", base)
            stuck = True
        sleep(5)
    s = read_summary(summ) if summ.exists() else {"exception": "要約が無い"}
    cls = classify(s)
    new_from = next_fromtime(fromtime, cls, s.get("lastfiletimestamp"))
    if new_from != fromtime:
        state[spec] = new_from
        save_state(state, base)
    sha, nlines = file_sha(raw)
    end = s.get("ended") or now()
    skew = None
    if s.get("max_file_ts"):
        try:
            ft = datetime.strptime(s["max_file_ts"], "%Y%m%d%H%M%S").astimezone()
            skew = (ft - datetime.fromisoformat(end)).total_seconds()
        except ValueError:
            skew = None
    rec = {"type": "end", "spec": spec, "fromtime": fromtime, "next_fromtime": new_from, "class": cls, "raw": raw.name,
           "raw_sha256": sha, "raw_lines": nlines, "started": s.get("started") or started, "ended": end, "stuck": stuck,
           "summary": {k: s.get(k) for k in ("init_rc", "open_rc", "readcount", "downloadcount", "lastfiletimestamp", "status_rc",
                                             "status_timeout", "read_rc", "read_retry_exceeded", "records", "files", "max_file_ts",
                                             "exception")},
           "file_ts_minus_end_sec": skew, "file_ts_after_end": bool(skew is not None and skew > 300)}
    append_log(rec, base)
    if stuck:
        set_status("running", f"{spec} の取得は終わった", base)
    return rec


SW_SHOWMINNOACTIVE = 7


def _startupinfo():
    """新しい窓を最小化・非アクティブで開く(タスクバーには出る。使っている窓からフォーカスを奪わない。2026-10-16)。"""
    if not hasattr(subprocess, "STARTUPINFO"):
        return None
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = SW_SHOWMINNOACTIVE
    return si


def _launch_visible(cmd):
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)     # 別の窓(ダイアログが出ても気づけるように。最小化で開く)
    return subprocess.Popen(cmd, creationflags=flags, startupinfo=_startupinfo())


# ---- 取り込み(設計 4.3・11.1)----
SCHEMA = """
CREATE TABLE IF NOT EXISTS training_versions (
    kind TEXT NOT NULL, center INTEGER NOT NULL, date TEXT NOT NULL, time TEXT NOT NULL, horse_id TEXT NOT NULL,
    div TEXT NOT NULL, made TEXT NOT NULL, body TEXT NOT NULL, jv_file TEXT NOT NULL, first_fetched_at TEXT NOT NULL,
    raw_file TEXT NOT NULL,
    PRIMARY KEY (kind, center, date, time, horse_id, made, div, jv_file));
CREATE INDEX IF NOT EXISTS idx_versions_day ON training_versions (date, kind, center);
CREATE TABLE IF NOT EXISTS training_ingested_raw (raw_file TEXT PRIMARY KEY, sha256 TEXT, lines INTEGER, inserted INTEGER,
    updated INTEGER, bad INTEGER, ingested_at TEXT);
CREATE TABLE IF NOT EXISTS training_fetch_log (line_no INTEGER PRIMARY KEY, rec TEXT NOT NULL);
"""


class IngestConflict(RuntimeError):
    pass


def connect(path: Path | str = DB) -> sqlite3.Connection:
    c = sqlite3.connect(path)
    c.executescript(SCHEMA)
    return c


def ingest_raw(conn, raw: Path, fetched_at: str, min_date: str | None = None, label: str | None = None) -> dict:
    """生のファイル(filename<TAB>レコード、cp932)→ training_versions。同じ版は first_fetched_at を小さい方に。
    同じ主キーで本体が違えば IngestConflict。min_date を渡すと調教日がそれ以前の行を飛ばす。"""
    name = label or raw.name
    sha, nlines = file_sha(raw)
    done = conn.execute("SELECT sha256 FROM training_ingested_raw WHERE raw_file=?", (name,)).fetchone()
    if done and done[0] == sha:
        return {"skipped": 1}
    ins = upd = bad = skipped = 0
    for ln in raw.read_bytes().decode("cp932").splitlines():
        if "\t" not in ln:
            bad += 1
            continue
        jv_file, rec = ln.split("\t", 1)
        kind, div, made, body = jvdata.strip_header(rec)
        if kind not in ("HC", "WC"):
            continue
        try:
            r = jvdata.parse_line(kind, body)
        except jvdata.ParseError:
            bad += 1
            continue
        if min_date and r["date"] < min_date:
            skipped += 1
            continue
        key = (kind, r["center"], r["date"], r["time"], r["horse_id"], made, div, jv_file)
        old = conn.execute("SELECT body, first_fetched_at FROM training_versions WHERE kind=? AND center=? AND date=? AND time=? "
                           "AND horse_id=? AND made=? AND div=? AND jv_file=?", key).fetchone()
        if old is None:
            conn.execute("INSERT INTO training_versions (kind, center, date, time, horse_id, made, div, jv_file, body, first_fetched_at,"
                         " raw_file) VALUES (?,?,?,?,?,?,?,?,?,?,?)", (*key, body, fetched_at, name))
            ins += 1
        elif old[0] != body:
            raise IngestConflict(f"同じ主キーで本体が違う: {key}")
        elif fetched_at < old[1]:
            conn.execute("UPDATE training_versions SET first_fetched_at=?, raw_file=? WHERE kind=? AND center=? AND date=? AND time=? "
                         "AND horse_id=? AND made=? AND div=? AND jv_file=?", (fetched_at, name, *key))
            upd += 1
    conn.execute("INSERT OR REPLACE INTO training_ingested_raw VALUES (?,?,?,?,?,?,?)", (name, sha, nlines, ins, upd, bad, now_iso()))
    conn.commit()
    return {"inserted": ins, "updated": upd, "bad": bad, "skipped_old": skipped}


def ingest_from_log(conn, base: Path = BASE) -> dict:
    """ログに「終了」があり sha256 が合う回だけ取り込む。ログの写しも入れる。"""
    recs = read_log(base / "fetch_log.jsonl")
    tot = {"runs": 0, "inserted": 0, "updated": 0, "bad": 0, "sha_mismatch": 0}
    for i, rec in enumerate(recs, 1):
        conn.execute("INSERT OR IGNORE INTO training_fetch_log VALUES (?,?)", (i, json.dumps(rec, ensure_ascii=False, sort_keys=True)))
        if rec.get("type") != "end" or not rec.get("raw_sha256"):
            continue
        raw = base / rec["raw"]
        sha, _n = file_sha(raw)
        if sha != rec["raw_sha256"]:
            tot["sha_mismatch"] += 1
            continue
        res = ingest_raw(conn, raw, rec["ended"])
        if "skipped" in res:
            continue
        tot["runs"] += 1
        for k in ("inserted", "updated", "bad"):
            tot[k] += res[k]
    conn.commit()
    return tot



# ---- 照合の分の取り込み(設計 11.1。試行の開始の前に 1 回)----
VERIFY_DIR = ROOT / "data" / "raw" / "jravan" / "phase49_verify"
VERIFY_STAMP = "20261010030104"


def iso_of_mtime(path: Path) -> str:
    """ファイルの更新の時刻を、PowerShell の要約・now_iso と同じ形(yyyy-MM-ddTHH:mm:ss.fff+09:00)に。"""
    return datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(timespec="milliseconds")


def import_verify(conn, trial_start: str, vdir: Path = VERIFY_DIR, stamp: str = VERIFY_STAMP) -> dict:
    """phase49 の照合の生のファイルのうち、調教日が「試行の開始 − 15 日」以降の行を取り込む。取得の時刻は要約の更新の時刻。"""
    from datetime import date, timedelta
    min_date = (date.fromisoformat(trial_start) - timedelta(days=15)).isoformat()
    fetched = iso_of_mtime(vdir / f"summary_{stamp}.json")
    out = {"min_date": min_date, "fetched_at": fetched}
    for spec in SPECS:
        raw = vdir / f"{spec}_{stamp}.txt"
        out[spec] = ingest_raw(conn, raw, fetched, min_date=min_date, label=f"phase49_verify/{raw.name}")
    return out


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["import-verify", "ingest"])
    ap.add_argument("--start")
    a = ap.parse_args()
    c = connect()
    if a.command == "import-verify":
        print(json.dumps(import_verify(c, a.start), ensure_ascii=False, indent=1))
    else:
        print(json.dumps(ingest_from_log(c), ensure_ascii=False, indent=1))
