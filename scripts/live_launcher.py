"""予想サイトの常時の自動作成・自動更新(reports/phase59_live_automation_design.md 3・9・13・14章)。

ログオン時に 1 つだけ起動する(タスクスケジューラー、登録はユーザーが行う)。手で起動するとき:
  .venv\\Scripts\\pythonw.exe scripts\\live_launcher.py
止める: logs/live_launcher.stop を置く(30 秒以内に終わる。子は kill しない)。
ログ: logs/live_launcher/<日>.log。状態: logs/live_launcher_status.json(サイトの index に出る)。
全体の停止の印: logs/live_launcher.blocked(Bot 対策・403。消して再開するのはユーザー)。

- 順番に動かす子(一度に一つ、終わるまで次を始めない): 中央の30分前 → 地方の30分前 → 地方の朝 → 中央の朝 → 開催の確認
  → 地方の偏り → 中央の偏り → 夜の一括処理。各子の後にサイトを作り直す。
- 常駐の子: 閲覧のサーバー(127.0.0.1:8765)・T3(odds_capture、中央の開催日)・調教の取得(trial_launcher)。
- その日に 1 回だけの処理の状態は logs/live_launcher/state_<日>.json に残す(起動し直しても繰り返さない)。
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import date as _date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = str(ROOT / ".venv" / "Scripts" / "python.exe")
LOGS = ROOT / "logs"
DIR = LOGS / "live_launcher"
LOCK = LOGS / "live_launcher.lock"
STOP = LOGS / "live_launcher.stop"
BLOCKED = LOGS / "live_launcher.blocked"
STATUS = LOGS / "live_launcher_status.json"
JST = timezone(timedelta(hours=9))
PORT = 8765
TICK = 15.0
LONG_RUN = timedelta(minutes=10)
CREATE_NO_WINDOW = 0x08000000
BATCH_LOCK = LOGS / "weekend_batch.lock"
NAR_PAUSE = LOGS / "backfill_nar.pause"
# 子が残す lock(14章 中M2)。PID が書かれていて、そのプロセスが無ければ警告する
CHILD_LOCKS = [LOGS / "odds_capture.lock", LOGS / "nar_predict.lock", LOGS / "nar_bias_live.lock", BATCH_LOCK, NAR_PAUSE,
               LOGS / "jra_live" / "jra_live.lock"]
TRAINING_STATUS = ROOT / "data" / "raw" / "jravan" / "daily" / "status.json"


def hm(t: datetime) -> tuple[int, int]:
    return (t.hour, t.minute)


# ---- 子ごとの終了コードの扱い(9章の表) ---------------------------------------------------------
SKIP, RETRY, DAY_STOP, ALL_STOP, OK = "skip", "retry", "day_stop", "all_stop", "ok"


def action(job: str, rc: int) -> str:
    if rc == 0:
        return OK
    if job in ("nar_predict",):
        if rc == 13:
            return RETRY
        if rc == 12:
            return RETRY  # 履歴の欠け(8:50/9:10/9:30 に再試行、それでも欠ければその日は止める)
        if rc == 1:
            return OK  # 一部のレースの失敗(予想はある)
        return ALL_STOP if rc >= 20 else DAY_STOP
    if job in ("nar_pre", "nar_bias"):
        if rc == 13:
            return SKIP
        if rc >= 20:
            return ALL_STOP
        if rc == 1:
            return RETRY
        return DAY_STOP
    if job in ("jra_races", "jra_morning", "jra_pre", "jra_bias"):
        return {13: SKIP, 1: RETRY, 2: ALL_STOP, 14: DAY_STOP, 15: DAY_STOP}.get(rc, RETRY)
    if job == "weekend_batch":
        return RETRY if rc == 1 else DAY_STOP  # rc=1 は lock(10 分おきに 6 回まで)。2(Stop)はユーザーに知らせる
    return DAY_STOP


# ---- その日の状態 --------------------------------------------------------------------------------
@dataclass
class DayState:
    day: str
    path: Path
    data: dict = field(default_factory=dict)

    @classmethod
    def load(cls, day: str, d: Path = DIR) -> "DayState":
        p = d / f"state_{day}.json"
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        return cls(day, p, data)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")

    def get(self, k, default=None):
        return self.data.get(k, default)

    def set(self, k, v) -> None:
        self.data[k] = v
        self.save()

    def count(self, k: str) -> int:
        n = self.data.get(k, 0) + 1
        self.set(k, n)
        return n


# ---- 予定(どの子を、いつ動かすか) ---------------------------------------------------------------
def every(now: datetime, start: tuple[int, int], end: tuple[int, int], minutes: tuple[int, ...] | None = None, step: int | None = None) -> str | None:
    """今の時刻が窓の中で、刻みに当たっていれば、その刻みの鍵(同じ刻みで2回動かさないため)。"""
    if not (start <= hm(now) <= end):
        return None
    if minutes is not None:
        slot = max((m for m in minutes if m <= now.minute), default=None)
        if slot is None:
            return None
        return f"{now.hour:02d}:{slot:02d}"
    m = (now.minute // step) * step
    return f"{now.hour:02d}:{m:02d}"


def due_jobs(now: datetime, st: DayState) -> list[tuple[str, list[str], str]]:
    """今動かしてよい順番の子(優先の順)。(名前, 引数, 刻みの鍵)。"""
    day = st.day
    jobs = []
    jra = st.get("jra_races")  # None = まだ分からない / 0 = 開催なし / n
    stopped = set(st.get("day_stopped", []))

    def add(name, args, key):
        if key is None or name in stopped or st.get(f"done:{name}:{key}"):
            return
        nxt = st.get(f"retry_at:{name}")
        if nxt and now.isoformat() < nxt:
            return
        jobs.append((name, args, key))

    if jra:
        add("jra_pre", ["scripts/jra_live.py", "pre", "--date", day], every(now, (9, 0), (17, 0), step=5))
    if st.get("nar_predict_ok"):
        add("nar_pre", ["scripts/nar_pre.py", "--date", day], every(now, (9, 30), (21, 50), step=10))
    if not st.get("nar_predict_ok") and hm(now) >= (8, 30):
        add("nar_predict", ["scripts/nar_predict.py", "run", "--date", day], "once" if hm(now) < (21, 0) else None)
    if jra and not st.get("jra_morning_ok") and (7, 30) <= hm(now) <= (16, 30) and odds_capture_morning_done(day, now, st):
        add("jra_morning", ["scripts/jra_live.py", "morning", "--date", day], "once")
    if jra is None and (6, 30) <= hm(now) <= (15, 0):
        add("jra_races", ["scripts/jra_live.py", "races", "--date", day], "once")
    if st.get("nar_predict_ok"):
        add("nar_bias", ["scripts/nar_bias_live.py", "--date", day], every(now, (9, 45), (22, 0), minutes=(0, 15, 30, 45)))
    if jra:
        add("jra_bias", ["scripts/track_bias_fetch.py", "--date", day], every(now, (9, 52), (17, 30), minutes=(7, 22, 37, 52)))
    if jra and hm(now) >= (17, 30) and not st.get("odds_capture_running") and not st.get("weekend_batch_done"):
        add("weekend_batch", ["scripts/weekend_batch.py", day], "once" if hm(now) < (23, 0) else None)
    return jobs


def odds_capture_morning_done(day: str, now: datetime, st: DayState, db: Path = ROOT / "keiba_odds.db") -> bool:
    """T3 の朝の予想が終わったか(14章 中M6): weekend_batch.lock が無く、keiba_odds.db に当日の朝の予想がある。
    T3 を起動しない日・30 分を過ぎた場合は進む(ログとサイトに出す)。"""
    if not st.get("odds_capture_started"):
        return True
    if BATCH_LOCK.exists():
        return False
    try:
        c = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=5)
        n = c.execute("SELECT COUNT(*) FROM morning_predictions WHERE race_id LIKE ? AND substr(predicted_at,1,10)=?",
                      (f"{day[:4]}%", day)).fetchone()[0]
        c.close()
    except sqlite3.Error:
        n = 0
    if n:
        return True
    started = st.get("odds_capture_started")
    if started and now >= datetime.fromisoformat(started) + timedelta(minutes=30):
        if not st.get("warned_morning_wait"):
            st.set("warned_morning_wait", True)
            st.data.setdefault("warnings", []).append(f"{now:%H:%M} T3 の朝の予想が30分で終わらないため、中央の朝の版を始めた")
            st.save()
        return True
    return False


# ---- 子のプロセス ------------------------------------------------------------------------------
class Proc:
    """子のプロセス(テストで差し替える)。"""

    def __init__(self, name: str, args: list[str], logfile: Path):
        logfile.parent.mkdir(parents=True, exist_ok=True)
        self.name = name
        self.out = logfile.open("a", encoding="utf-8")
        self.out.write(f"\n===== {datetime.now(JST).isoformat(timespec='seconds')} {' '.join(args)}\n")
        self.out.flush()
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        self.p = subprocess.Popen([PY, *args], cwd=ROOT, stdout=self.out, stderr=subprocess.STDOUT, env=env,
                                  creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0)
        self.pid = self.p.pid

    def poll(self) -> int | None:
        rc = self.p.poll()
        if rc is not None and not self.out.closed:
            self.out.close()
        return rc


def pid_alive(pid) -> bool:
    if not pid:
        return False
    if os.name != "nt":
        try:
            os.kill(int(pid), 0)
            return True
        except OSError:
            return False
    import ctypes
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, int(pid))
    if not h:
        return False
    code = ctypes.c_ulong()
    ok = k.GetExitCodeProcess(h, ctypes.byref(code))
    k.CloseHandle(h)
    return bool(ok) and code.value == 259


def python_cmdlines() -> list[str] | None:
    """python のプロセスのコマンドライン(読むだけ。CIM)。読めなければ None(そのときは起動しない側に倒す)。"""
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
                              "Get-CimInstance Win32_Process -Filter \"Name like 'python%'\" | ForEach-Object { $_.CommandLine }"],
                             capture_output=True, text=True, timeout=60, creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0)
        if out.returncode != 0:
            return None
        return [x for x in out.stdout.splitlines() if x.strip()]
    except (OSError, subprocess.SubprocessError):
        return None


def running(cmdlines: list[str] | None, script: str) -> bool | None:
    """そのスクリプトの python のプロセスがあるか。読めなければ None。"""
    if cmdlines is None:
        return None
    return any(script in c for c in cmdlines)


def stale_locks(running_pids: set[int], now: float | None = None) -> list[str]:
    """子が終わっているのに残っている lock(14章 中M2)。自動では消さない。"""
    now = now or time.time()
    out = []
    for p in CHILD_LOCKS:
        if not p.exists():
            continue
        try:
            info = json.loads(p.read_text(encoding="utf-8") or "{}")
        except (OSError, ValueError):
            info = {}
        pid = info.get("pid") if isinstance(info, dict) else None
        if pid:
            if not pid_alive(pid):
                out.append(f"{p.name}(PID {pid} は終わっている)")
        elif not running_pids and now - p.stat().st_mtime > 30 * 60:
            out.append(f"{p.name}(30 分以上残っている、作った処理が分からない)")
    return out


# ---- 本体 ----------------------------------------------------------------------------------------
class Launcher:
    def __init__(self, clock=lambda: datetime.now(JST), spawn=Proc, cmdlines=python_cmdlines, build_site=True):
        self.clock = clock
        self.spawn = spawn
        self.cmdlines = cmdlines
        self.build_site_enabled = build_site
        self.seq = None  # (name, key, proc, started_at)
        self.server = None
        self.server_fails = 0
        self.server_next = 0.0
        self.odds = None
        self.training = None
        self.jobs_status: dict = {}
        self.warnings: list[str] = []
        self.st: DayState | None = None
        self.need_build = False

    # ログ・状態
    def say(self, msg: str) -> None:
        now = self.clock()
        DIR.mkdir(parents=True, exist_ok=True)
        with (DIR / f"{now.date().isoformat()}.log").open("a", encoding="utf-8") as f:
            f.write(f"{now.isoformat(timespec='seconds')} {msg}\n")

    def write_status(self) -> None:
        budgets = []
        day = self.clock().date().isoformat()
        for label, p in (("中央の予想", LOGS / "jra_live" / f"budget_{day}.json"), ("中央の偏り", LOGS / "track_bias_live" / f"budget_{day}.json"),
                         ("地方の偏り", LOGS / "nar_bias_live" / f"budget_{day}.json"), ("地方の30分前", LOGS / "nar_pre" / f"budget_{day}.json")):
            try:
                budgets.append(f"{label} {json.loads(p.read_text(encoding='utf-8')).get('pages', 0)} ページ")
            except (OSError, ValueError):
                pass
        try:
            tr = json.loads(TRAINING_STATUS.read_text(encoding="utf-8")).get("status")
        except (OSError, ValueError):
            tr = None
        warns = list(self.warnings) + (self.st.get("warnings", []) if self.st else [])
        if BLOCKED.exists():
            warns.insert(0, "全体を止めている(logs/live_launcher.blocked): " + BLOCKED.read_text(encoding="utf-8")[:200])
        jobs = dict(self.jobs_status)
        if tr:
            jobs["調教の取得(status.json)"] = {"last_ok": None, "last_result": tr}
        STATUS.write_text(json.dumps({"updated_at": self.clock().isoformat(timespec="seconds"), "jobs": jobs, "warnings": warns,
                                      "budgets": "今日の取得: " + "、".join(budgets) if budgets else ""},
                                     ensure_ascii=False, indent=1), encoding="utf-8")

    def record(self, name: str, rc: int, act: str) -> None:
        now = self.clock().isoformat(timespec="seconds")
        s = self.jobs_status.setdefault(name, {"last_ok": None, "last_result": None})
        s["last_result"] = f"{now[11:16]} 終了コード {rc}({act})"
        if act == OK:
            s["last_ok"] = now[5:16].replace("T", " ")

    # 常駐の子
    def ensure_server(self) -> None:
        if self.server is not None and self.server.poll() is None:
            return
        if time.monotonic() < self.server_next:
            return
        if self.server is not None:
            self.server_fails += 1
            self.say(f"閲覧のサーバーが終わった(終了コード {self.server.poll()})。起動し直す")
        self.server_next = time.monotonic() + min(300, 10 * (2 ** min(self.server_fails, 5)))
        self.server = self.spawn("server", ["-m", "http.server", str(PORT), "--bind", "127.0.0.1", "--directory", "viz/site"],
                                 DIR / "server.log")

    def ensure_training(self) -> None:
        st = self.st
        if self.training is not None and self.training.poll() is None:
            return
        if st.get("training_started"):
            return  # 1 日 1 回まで(14章 重大S4)
        try:
            info = json.loads(TRAINING_STATUS.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            info = {}
        if info.get("status") == "stopped":
            if not st.get("warned_training"):
                st.set("warned_training", True)
                self.warnings.append("調教の取得が stopped のため起動しない(phase50 の停止の規則。再開はユーザー)")
                self.say("調教の取得は stopped。起動しない")
            return
        if running(self.cmdlines(), "trial_launcher.py") is not False:
            return  # 既に動いている(部分一致、14章 中M3)か、確かめられない
        start = info.get("trial_start") or "2026-10-10"
        st.set("training_started", self.clock().isoformat(timespec="seconds"))
        self.say(f"調教の取得を起動する(--start {start})")
        self.training = self.spawn("training", ["scripts/training/trial_launcher.py", "--start", start], DIR / "training.log")

    def ensure_odds_capture(self) -> None:
        st = self.st
        now = self.clock()
        if self.odds is not None:
            rc = self.odds.poll()
            if rc is None:
                return
            self.say(f"T3(odds_capture)が終わった(終了コード {rc})")
            self.record("T3 odds_capture", rc, OK if rc == 0 else DAY_STOP)
            self.odds = None
            st.set("odds_capture_running", False)
            return
        if not st.get("jra_races") or st.get("odds_capture_started") or not ((7, 0) <= hm(now) <= (15, 0)):
            return
        log = LOGS / "odds_capture.log"
        if log.exists() and f"開始 run {st.day}" in log.read_text(encoding="utf-8", errors="replace"):
            st.set("odds_capture_started", "already")  # 自動では起動し直さない(14章 重大S3)
            self.warnings.append(f"T3 は今日すでに起動されている。自動では起動し直さない(手で起動すると phase48 19.9 の扱い)")
            return
        r = running(self.cmdlines(), "odds_capture.py")
        if r is None:
            return  # 確かめられない。次の回に
        if r:
            st.set("odds_capture_started", "already")
            return
        st.set("odds_capture_started", now.isoformat(timespec="seconds"))
        st.set("odds_capture_running", True)
        self.say("T3(odds_capture run)を起動する")
        self.odds = self.spawn("odds_capture", ["scripts/odds_capture.py", "run"], DIR / "odds_capture.log")

    # 順番に動かす子
    def finish_seq(self, rc: int) -> None:
        name, key, proc, started = self.seq
        self.seq = None
        st = self.st
        act = action(name, rc)
        self.say(f"終了 {name}({key}): 終了コード {rc} → {act}")
        self.record(name, rc, act)
        if act in (OK, SKIP):
            st.set(f"done:{name}:{key}", True)
            if name == "nar_predict" and act == OK:
                st.set("nar_predict_ok", True)
            if name == "jra_morning" and act == OK:
                st.set("jra_morning_ok", True)
            if name == "weekend_batch":
                st.set("weekend_batch_done", True)
            if name == "jra_races":
                st.set("jra_races", self.read_races())
        elif act == RETRY:
            n = st.count(f"tries:{name}")
            limits = {"nar_predict": 4, "weekend_batch": 6}
            if n >= limits.get(name, 3) and key == "once":
                self.stop_day(name, f"{n} 回失敗した")
            elif n >= limits.get(name, 3):
                st.set(f"done:{name}:{key}", True)  # この刻みは諦めて次の刻みへ
                st.set(f"tries:{name}", 0)
            else:
                wait = 20 if name == "nar_predict" and rc == 12 else 10
                st.set(f"retry_at:{name}", (self.clock() + timedelta(minutes=wait)).isoformat())
        elif act == DAY_STOP:
            self.stop_day(name, f"終了コード {rc}")
            if name == "weekend_batch":
                st.set("weekend_batch_done", True)
        elif act == ALL_STOP:
            BLOCKED.write_text(f"{self.clock().isoformat()} {name} → {rc}\n", encoding="utf-8")
            self.say(f"全体を止める({name} の終了コード {rc}。Bot 対策・取得の停止)")
        if act != ALL_STOP and self.build_site_enabled and name not in ("jra_races",):
            self.run_build_site()

    def read_races(self) -> int:
        """jra_live races の結果(logs/jra_live/races_<日>.json)。無ければ 0(開催なし)。"""
        p = LOGS / "jra_live" / f"races_{self.st.day}.json"
        try:
            return len(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return 0

    def stop_day(self, name: str, why: str) -> None:
        stopped = self.st.get("day_stopped", [])
        if name not in stopped:
            self.st.set("day_stopped", stopped + [name])
        msg = f"{self.clock():%H:%M} {name} をその日は止めた({why})"
        self.st.data.setdefault("warnings", []).append(msg)
        self.st.save()
        self.say(msg)

    def run_build_site(self) -> None:
        if BATCH_LOCK.exists():
            self.need_build = True  # 一括処理の間は作り直さない(既存の決まり)。lock が無くなってから
            return
        self.need_build = False
        self.write_status()
        p = self.spawn("build_site", ["scripts/build_site.py"], DIR / "build_site.log")
        t0 = time.monotonic()
        while p.poll() is None and time.monotonic() - t0 < 300:
            time.sleep(0.5)

    def tick(self) -> None:
        now = self.clock()
        day = now.date().isoformat()
        if self.st is None or self.st.day != day:
            self.st = DayState.load(day)
            self.warnings = []
            self.say(f"日付 {day} の予定を作る")
        self.ensure_server()
        if BLOCKED.exists():
            self.write_status()
            return
        self.ensure_odds_capture()
        self.ensure_training()
        if self.seq is not None:
            name, key, proc, started = self.seq
            rc = proc.poll()
            if rc is None:
                if now - started > LONG_RUN and not self.st.get(f"warned_long:{name}:{key}"):
                    self.st.set(f"warned_long:{name}:{key}", True)
                    self.say(f"{name} が 10 分を超えて動いている(kill しない。他の回は待つ)")
                return
            self.finish_seq(rc)
            running = {x.pid for x in (self.odds, self.training) if x is not None and x.poll() is None}
            for w in stale_locks(running):
                if w not in self.warnings:
                    self.warnings.append(f"残っている lock: {w}(自動では消さない。確かめてから消す)")
                    self.say(f"残っている lock: {w}")
            self.write_status()
            return
        if self.need_build and self.build_site_enabled:
            self.run_build_site()
        jobs = due_jobs(now, self.st)
        if not jobs:
            return
        name, args, key = jobs[0]
        if name in ("jra_bias", "weekend_batch") and BATCH_LOCK.exists():
            return  # 一括処理か別の取り込みが実行中
        if name == "weekend_batch" and running(self.cmdlines(), "odds_capture.py") is not False:
            return  # T3 がまだ動いている(か確かめられない)。終わってから(14章 中M5)
        self.say(f"開始 {name}({key}): {' '.join(args)}")
        self.seq = (name, key, self.spawn(name, args, DIR / f"{name}.log"), now)

    def loop(self) -> None:
        self.say(f"開始(pid {os.getpid()})")
        while not STOP.exists():
            try:
                self.tick()
            except Exception as exc:  # noqa: BLE001 - 1 回の失敗で常駐を終えない
                self.say(f"例外: {type(exc).__name__}: {exc}")
            time.sleep(TICK)
        self.say("停止のファイルがあるので終わる(子は kill しない)")


def single_instance():
    """開いたファイルをロックする(プロセスが終われば自動で解ける、14章 中M5)。取れなければ None。"""
    import msvcrt

    LOGS.mkdir(exist_ok=True)
    f = LOCK.open("a+")
    try:
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        f.close()
        return None
    f.seek(0)
    f.truncate()
    f.write(f"{os.getpid()} {datetime.now(JST).isoformat(timespec='seconds')}\n")
    f.flush()
    return f


def main() -> int:
    handle = single_instance()
    if handle is None:
        print("live_launcher は既に動いています")
        return 13
    Launcher().loop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
