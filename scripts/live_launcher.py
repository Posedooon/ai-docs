"""予想サイトの常時の自動作成・自動更新(reports/phase59_live_automation_design.md 3・9・13・14・15章)。

ログオン時と 06:00 から 1 時間ごとに起動する(タスクスケジューラー。動いていれば 2 つ目は lock で終わる)。手で起動するとき:
  .venv\\Scripts\\pythonw.exe scripts\\live_launcher.py
止める: logs/live_launcher.stop を置く(30 秒以内に終わる。子は kill しない)。
ログ: logs/live_launcher/<日>.log。状態: logs/live_launcher_status.json(サイトの index に出る)。
全体の停止の印: logs/live_launcher.blocked(Bot 対策・403・取得の停止。消して再開するのはユーザー)。
地方の通信の不調が 2 開催日続いた印: logs/live_launcher.nar_net(知らせるだけで止めない。確かめたらユーザーが消す、phase192)。

- 順番に動かす子(一度に一つ、終わるまで次を始めない): 中央の30分前 → 地方の30分前 → 地方の朝 → 中央の朝 → 開催の確認
  → 地方の偏り → 中央の偏り → 夜の一括処理 → ばんえいの記録(phase208)・通過順位の取得(phase210、夜だけ)をいちばん後。
  子が終わったらサイトを作り直す(ばんえいの 3 つは除く)。
- 夜の一括処理を逃した開催日(PC が止まっていた)は、次の中央の開催の無い日の 22 時台に取り戻す(2026-11-04、総点検 3 章 4)。
  次の日も開催日なら、その日の夜の一括処理が取り戻す(weekend_batch の「実行し忘れた開催日」)。
- 常駐の子: 閲覧のサーバー(127.0.0.1:8765)・T3(odds_capture、中央の開催日)・調教の取得(trial_launcher)。
- その日に 1 回だけの処理の状態は logs/live_launcher/state_<日>.json に残す(起動し直しても繰り返さない)。
"""
from __future__ import annotations

import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = str(ROOT / ".venv" / "Scripts" / "python.exe")
LOGS = ROOT / "logs"
DIR = LOGS / "live_launcher"
# phase216 D3: 子の後の作り直しは、サイトが読む物が前の作り直しの始めから変わっていなければ見送る(1 時間に 1 回は作る)
HOUR_MOVE_MARK = ROOT / "data" / "hour_move" / "latest.json"  # phase246: 当日の 0B41 の記録が増えた合図(hour_move_run が書く)
SITE_INPUTS = (ROOT / "keiba.db", ROOT / "keiba_nar.db", ROOT / "keiba_extra.db", ROOT / "data" / "bets" / "bets.jsonl",
               ROOT / "data" / "reads" / "reads.jsonl", ROOT / "data" / "reads" / "review.jsonl", HOUR_MOVE_MARK)
BUILD_AT_LEAST_SEC = 3600
JV_SWEEP_SEC = 300  # JV-Link の lock の残りの片付けの間隔(phase203 8 章 3)


def site_inputs_stamp(paths=None) -> tuple:
    """サイトの入力の (名前, 大きさ, 更新時刻) の並び(-wal も)。SQLite は変わる行が無い commit ではファイルを書かない(11/05 nar_pre で確認)。"""
    out = []
    for p in (SITE_INPUTS if paths is None else paths):
        for q in (p, Path(f"{p}-wal")):
            try:
                s = q.stat()
                out.append((q.name, s.st_size, s.st_mtime_ns))
            except OSError:
                out.append((q.name, None, None))
    return tuple(out)
LOCK = LOGS / "live_launcher.lock"
PIDFILE = LOGS / "live_launcher.pid"
STOP = LOGS / "live_launcher.stop"
BLOCKED = LOGS / "live_launcher.blocked"
STATUS = LOGS / "live_launcher_status.json"
JST = timezone(timedelta(hours=9))
PORT = 8765
TICK = 15.0
LONG_RUN = timedelta(minutes=10)
CMDLINE_TTL = 300.0  # プロセスの一覧(powershell)を読み直す間隔
LOCK_CHECK_EVERY = timedelta(hours=1)
CREATE_NO_WINDOW = 0x08000000
BATCH_LOCK = LOGS / "weekend_batch.lock"
NAR_PAUSE = LOGS / "backfill_nar.pause"
# 子が残す lock(14章 中M2)。PID が書かれていれば生死で、無ければ古さで判定して警告する(自動では消さない)
CHILD_LOCKS = [LOGS / "odds_capture.lock", LOGS / "nar_predict.lock", LOGS / "nar_bias_live.lock", BATCH_LOCK, NAR_PAUSE,
               LOGS / "jra_live" / "jra_live.lock", LOGS / "banei_odds" / "banei_odds.lock", LOGS / "banei_db" / "banei_db.lock"]
TRAINING_DIR = ROOT / "data" / "raw" / "jravan" / "daily"
NAR_DB = ROOT / "keiba_nar.db"
ODDS_DB = ROOT / "keiba_odds.db"
KEIBA_DB = ROOT / "keiba.db"
BATCH_FROM = "2026-10-03"           # weekend_batch.CONFIRM_FROM
CATCHUP_DAYS = 7                    # 逃した一括処理を探す日数(今日の前の日から)
CATCHUP_HOURS = ((22, 0), (23, 0))  # 取り戻しを始める時間(地方の 30 分前・偏りの後。地方の取得を一時停止するため)
NAR_MANUAL_CHECK = timedelta(minutes=10)  # nar_predict をその日は止めた後、手で通した予想を DB で探す間隔(2026-11-07)


def hm(t: datetime) -> tuple[int, int]:
    return (t.hour, t.minute)


# ---- 子ごとの終了コードの扱い(9章の表、15章で修正) ---------------------------------------------
SKIP, RETRY, DAY_STOP, ALL_STOP, OK = "skip", "retry", "day_stop", "all_stop", "ok"


def action(job: str, rc: int) -> str:
    if rc == 0:
        return OK
    if job == "nar_predict":
        if rc in (12, 13, 28):
            return RETRY  # 履歴の欠け・通信の不調(20 分後に、4 回まで。地方の合計の上限は finish_seq、phase192)・lock
        if rc == 1:
            return OK  # 一部のレースの失敗。予想の行があるかは finish_seq で DB を見て確かめる
        return ALL_STOP if rc >= 20 else DAY_STOP
    if job in ("nar_pre", "nar_bias"):
        if rc == 13:
            return SKIP
        if rc >= 20:
            # backfill_nar の Stop のコード。8(通信の不調: 名前解決・接続断・タイムアウト)は刻みを飛ばして次の刻みで取り直す
            # (回数に数えない。phase225 v1.1。前は nar_pre が刻みの飛ばし・nar_bias がその日の停止)。
            # 0(停止ファイル)・2(Bot 対策)・5(HTTP の連続)などは今のまま全体の停止
            return TICK_SKIP if rc - 20 == 8 else ALL_STOP
        return RETRY if rc == 1 else DAY_STOP
    if job in JRA_JOBS:
        return {13: SKIP, 1: RETRY, 2: ALL_STOP, 14: DAY_STOP, 15: DAY_STOP, 16: DAY_STOP}.get(rc, RETRY)  # 28(通信の不調)も RETRY
    if job in ("weekend_batch", "batch_catchup"):
        return DAY_STOP  # 開始の前に lock が無いことを確かめているので、失敗は再試行しない(14章 中M5、15章)
    if job == "odds_digest":
        return RETRY if rc == 1 else DAY_STOP  # 1 = git の失敗。3 = 前の記録と違う(印は残した。止めて警告に出す)
    if job in BANEI_JOBS:
        # phase208: 1 = 一部の失敗(miss に記録済み)、28 = 通信の不調(平地に数えず止めない)、28 以外の 20+n は今と同じく全体の停止
        if rc in (0, 1):
            return OK
        if rc == 13:
            return SKIP
        if rc == 28:
            return RETRY if job == "banei_plan" else TICK_SKIP
        return ALL_STOP if rc >= 20 else DAY_STOP
    return DAY_STOP


NET_STOP_DAYS = DIR / "net_stop_days.json"
NET_STOP_WINDOW_DAYS = 2  # この日数の中の別の日にも通信の不調(28)があれば「続いた」とみなす
NET_FAIL_ENV = "KEIBA_NET_FAIL_FILE"  # backfill_nar.NET_FAIL_ENV と同じ(子が通信の不調の種類を書く場所、phase147 N-6)
NET_WARN_DAY_LIMIT = 3  # 名前解決以外の 28 がその日の合計でこの回数になったら警告を 1 回出す(止めない。phase225 v1.1。前は地方をその日止めた)
NAR_JOBS = ("nar_pre", "nar_bias", "nar_predict")  # nar.netkeiba.com を取る子
JRA_JOBS = ("jra_races", "jra_morning", "jra_pre", "jra_bias")  # 中央の子(28 = 通信の不調を返す)
BANEI_JOBS = ("banei_plan", "banei_snap", "banei_db")  # ばんえいの記録(phase208)と通過順位の取得(phase210)。NAR_JOBS に入れない(通信の不調を平地に数えず、平地の子を止めない)
BANEI_DIR = LOGS / "banei_odds"
BANEI_LATE = timedelta(minutes=4)  # banei_odds.LATE_DEFAULT と同じ。これより遅れた時点は snap が諦めて miss に書く
TICK_SKIP = "tick_skip"  # その刻みを諦めて次の刻みへ(nar_pre の通信の不調、phase147 N-3)
NAR_NET_MARK = LOGS / "live_launcher.nar_net"  # 地方の通信の不調が 2 開催日続いた日。人が消すまで状態の先頭に出す(phase192、止めはしない)
NAR_NET_WARN = ("地方の取得が 2 開催日続けて通信の不調(接続断・タイムアウト)。アクセスの制限かもしれないので、"
                "地方のページが開けるか確かめる(止めてはいない。確かめたら logs/live_launcher.nar_net を消す): ")


def net_fail_path(name: str) -> Path:
    return DIR / "net_fail" / f"{name}.json"


def net_fail_kind_of(name: str, started: datetime) -> str:
    """子が書いた通信の不調の種類(dns / conn / timeout)。無い・読めない・子の開始より古いときは conn(安全側、phase147 N-6)。"""
    try:
        d = json.loads(net_fail_path(name).read_text(encoding="utf-8"))
        if datetime.fromisoformat(d["at"]) >= started.replace(microsecond=0) and d.get("kind") in ("dns", "conn", "timeout"):
            return d["kind"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return "conn"


def net_stop_escalates(day: str, path: Path | None = None) -> bool:
    """地方の子の通信の不調(終了コード 28)の日を記録し、直近 NET_STOP_WINDOW_DAYS 日の中の別の日にもあったか。"""
    p = path or NET_STOP_DAYS
    try:
        days = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        days = []
    if day not in days:
        days.append(day)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(sorted(days)[-30:]), encoding="utf-8")
    d0 = datetime.fromisoformat(day).date()
    return any(0 < (d0 - datetime.fromisoformat(d).date()).days <= NET_STOP_WINDOW_DAYS for d in days if d != day)


def mark_nar_net(day: str, path: Path | None = None) -> None:
    """地方の通信の不調が 2 開催日続いた日を印のファイルに足す(日ごとの警告は翌日に消えるため、phase192)。"""
    p = path or NAR_NET_MARK
    try:
        days = p.read_text(encoding="utf-8").split()
    except OSError:
        days = []
    if day not in days:
        write_atomic(p, " ".join(days + [day]) + "\n")


def write_atomic(p: Path, text: str) -> None:
    """一時のファイルに書いてから置き換える(書きかけを読まれて state が壊れると、済みの印が消えて朝の版などを繰り返すため。
    2026-11-03 の点検)。Windows で読み手がファイルを開いていて置き換えられないときは、少し待って試し、だめなら直に書く。"""
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    for _ in range(5):
        try:
            os.replace(tmp, p)
            return
        except PermissionError:
            time.sleep(0.05)
    p.write_text(text, encoding="utf-8")
    try:
        tmp.unlink()
    except OSError:
        pass


# ---- その日の状態 --------------------------------------------------------------------------------
@dataclass
class DayState:
    day: str
    path: Path
    data: dict = field(default_factory=dict)

    @classmethod
    def load(cls, day: str, d: Path | None = None) -> "DayState":
        p = (d or DIR) / f"state_{day}.json"
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        return cls(day, p, data)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(self.path, json.dumps(self.data, ensure_ascii=False, indent=1))

    def get(self, k, default=None):
        return self.data.get(k, default)

    def set(self, k, v) -> None:
        self.data[k] = v
        self.save()

    def count(self, k: str) -> int:
        n = self.data.get(k, 0) + 1
        self.set(k, n)
        return n

    def warn(self, msg: str) -> None:
        w = self.data.setdefault("warnings", [])
        if msg not in w:
            w.append(msg)
            self.save()


def missed_batch_day(today: str, d: Path | None = None, db: Path | None = None) -> str | None:
    """夜の一括処理を逃した直近の日。候補は、その日の状態に中央の開催があって済みの印が無い日と、状態の無い土日(PC が一日
    止まっていた)。そのうち keiba.db で中央の一括の予想がレースの数に足りない日(weekend_batch の「実行し忘れた開催日」と同じ数え方)。"""
    db = db or KEIBA_DB
    if not db.exists():
        return None
    t = date.fromisoformat(today)
    cands = []
    for i in range(1, CATCHUP_DAYS + 1):
        day = (t - timedelta(days=i)).isoformat()
        if day < BATCH_FROM:
            break
        if ((d or DIR) / f"state_{day}.json").exists():
            s = DayState.load(day, d)
            if s.get("jra_races") and not s.get("weekend_batch_done"):
                cands.append(day)
        elif (t - timedelta(days=i)).weekday() >= 5:
            cands.append(day)
    if not cands:
        return None
    jra = "substr(race_id, 5, 2) BETWEEN '01' AND '10'"
    c = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=5)
    try:
        for day in cands:  # 新しい日から。weekend_batch はそれより前の逃した日も足す
            n_races = c.execute(f"SELECT COUNT(*) FROM races WHERE date=? AND {jra}", (day,)).fetchone()[0]
            n_batch = c.execute(f"SELECT COUNT(DISTINCT race_id) FROM predictions WHERE race_date=? AND pre_race_flag='batch' AND {jra}",
                                (day,)).fetchone()[0]
            if n_races == 0 or n_batch < n_races:
                return day
    finally:
        c.close()
    return None


# ---- 予定(どの子を、いつ動かすか) ---------------------------------------------------------------
def every(now: datetime, start: tuple[int, int], end: tuple[int, int], minutes: tuple[int, ...] | None = None,
          step: int | None = None) -> str | None:
    """今の時刻が窓の中なら、今の刻みの鍵(同じ刻みで 2 回動かさないため)。刻みの中なら遅れても 1 回だけ動く。"""
    if not (start <= hm(now) <= end):
        return None
    if minutes is not None:
        slot = max((m for m in minutes if m <= now.minute), default=None)
        if slot is None:
            return None
        return f"{now.hour:02d}:{slot:02d}"
    return f"{now.hour:02d}:{(now.minute // step) * step:02d}"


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
    if not st.get("nar_predict_ok") and (8, 30) <= hm(now) < (21, 0):
        add("nar_predict", ["scripts/nar_predict.py", "run", "--date", day], "once")
    if jra and not st.get("jra_morning_ok") and (7, 30) <= hm(now) <= (16, 30) and odds_capture_morning_done(day, now, st):
        add("jra_morning", ["scripts/jra_live.py", "morning", "--date", day], "once")
    if jra is None and (6, 30) <= hm(now) <= (15, 0):
        add("jra_races", ["scripts/jra_live.py", "races", "--date", day], "once")
    if st.get("nar_predict_ok"):
        add("nar_bias", ["scripts/nar_bias_live.py", "--date", day], every(now, (9, 45), (22, 0), minutes=(0, 15, 30, 45)))
    if jra:
        add("jra_bias", ["scripts/track_bias_fetch.py", "--date", day], every(now, (9, 52), (17, 30), minutes=(7, 22, 37, 52)))
    if jra and (17, 30) <= hm(now) < (23, 0) and not st.get("weekend_batch_done"):
        add("weekend_batch", ["scripts/weekend_batch.py", day], "once")  # T3 が動いていないことは tick で確かめる
    if jra == 0 and st.get("batch_catchup_for") and CATCHUP_HOURS[0] <= hm(now) < CATCHUP_HOURS[1]:
        add("batch_catchup", ["scripts/weekend_batch.py", st.get("batch_catchup_for")], "once")  # 逃した日(check_batch_catchup)
    if jra and (21, 0) <= hm(now) < (23, 50):
        add("odds_digest", ["scripts/phase104_odds_digest.py", "--date", day], "once")  # phase104 5.1 の I
    if jra and st.get("weekend_batch_done") and (21, 0) <= hm(now) < (23, 50):
        # T3 の事後の区分(区分・紐付け・b1 の判断だけ。回収率・的中は出さない。phase132 O-5)。結果の取り込みの後
        add("odds_eval", ["scripts/odds_capture.py", "evaluate", "--date", day], "once")
    add("bets_settle", ["scripts/bets_settle.py"], every(now, (10, 0), (23, 50), minutes=(20,)))  # 自分の馬券の精算(phase126、1 時間ごと)
    # ばんえいの記録(phase208)。いちばん後に置く(tick は先頭の 1 つだけを起こすので、他の子が due の間は回らない)
    if (10, 0) <= hm(now) <= (19, 0):
        add("banei_plan", ["scripts/banei_odds.py", "plan", "--date", day], "once")
    if st.get("done:banei_plan:once"):
        add("banei_snap", ["scripts/banei_odds.py", "snap", "--date", day], banei_snap_key(day, now))
    # ばんえいの通過順位の取得(phase210)。夜だけ 10 分ごとに 150 ページまで(取り切った後は前日までの増分だけ)
    add("banei_db", ["scripts/banei_db_fetch.py", "run", "--max-pages", "150"],
        every(now, (22, 10), (23, 50), step=10) or every(now, (0, 0), (7, 30), step=10))
    return jobs


def banei_snap_key(day: str, now: datetime, d: Path | None = None) -> str | None:
    """ばんえいの計画(logs/banei_odds/plan_<日>.json)の目標の時刻のうち、過ぎてから BANEI_LATE 以内の最後のもの(HH:MM)。
    無ければ None。計画は banei_odds.py が書く(発走時刻が変われば書き直す)。"""
    try:
        plan = json.loads(((d or BANEI_DIR) / f"plan_{day}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    best = None
    for r in (plan.get("races") or {}).values():
        for _lab, t in r.get("targets") or []:
            tt = datetime.fromisoformat(t)
            if tt <= now <= tt + BANEI_LATE and (best is None or tt > best):
                best = tt
    return best.strftime("%H:%M") if best else None


BANEI_BUILD_LABELS = ("m60", "m5")  # phase229 Q1 案 a(ユーザー 11/07「おすすめ」)


def banei_builds(name: str, key: str | None, day: str, d: Path | None = None) -> bool:
    """ばんえいの子のうち、終わったらサイトを作り直す物(phase229): 朝の計画(banei_plan)と、目標の時刻 key(HH:MM)が
    どれかのレースの 60 分前・5 分前に当たる banei_snap。通過の取得(banei_db)と他の時点は作り直さない。"""
    if name == "banei_plan":
        return True
    if name != "banei_snap" or not key:
        return False
    try:
        plan = json.loads(((d or BANEI_DIR) / f"plan_{day}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return any(lab in BANEI_BUILD_LABELS and t[11:16] == key
               for r in (plan.get("races") or {}).values() for lab, t in (r.get("targets") or []))


def odds_capture_morning_done(day: str, now: datetime, st: DayState, db: Path | None = None) -> bool:
    """T3 の朝の予想が終わったか(14章 中M6): weekend_batch.lock が無く、keiba_odds.db に当日の朝の予想がある。
    T3 をこの起動スクリプトが起動していない日・時刻が読めない・30 分を過ぎた場合は進む(ログとサイトに出す)。"""
    started = st.get("odds_capture_started_at")
    if not started:
        return not BATCH_LOCK.exists()
    if BATCH_LOCK.exists():
        return False
    try:
        c = sqlite3.connect(f"file:{(db or ODDS_DB).as_posix()}?mode=ro", uri=True, timeout=5)
        n = c.execute("SELECT COUNT(*) FROM morning_predictions WHERE substr(predicted_at,1,10)=?", (day,)).fetchone()[0]
        c.close()
    except sqlite3.Error:
        n = 0
    if n:
        return True
    summary = t3_morning_summary(day)
    if summary is not None and summary.get("reason"):  # T3 が理由を付けて朝の予想を出さなかった。待たずに進む(phase102)
        st.warn(f"{now:%H:%M} T3 が朝の予想を出さなかった(理由: {summary['reason'][:300]})。中央の朝の版を始めた")
        return True
    try:
        t0 = datetime.fromisoformat(started)
    except ValueError:
        return True
    if now >= t0 + timedelta(minutes=30):
        st.warn(f"{now:%H:%M} T3 の朝の予想が30分で終わらないため、中央の朝の版を始めた")
        return True
    return False


def t3_morning_summary(day: str, log: Path | None = None) -> dict | None:
    """logs/odds_capture.log のその日の最後の「朝の予想: {...}」(T3 の要約)。無い・読めなければ None。"""
    p = log or LOGS / "odds_capture.log"
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        i = line.find("朝の予想: {")
        if i < 0:
            continue
        try:
            d = json.loads(line[i + len("朝の予想: "):])
        except ValueError:
            continue
        if d.get("day") == day:
            return d
    return None


def t3_worktree_block() -> list[str] | None:
    """次の T3 の朝の予想を止める未コミットの変更(oddscap の判定の dirty・unknown)。確かめられなければ None。"""
    try:
        from oddscap import modules
        ch = modules.classify_changes(modules.git_status(), modules.load_baseline())
    except Exception:  # noqa: BLE001  (確かめられないことだけを伝える)
        return None
    return ch["dirty"] + ch["unknown"]


# ---- 子のプロセス ------------------------------------------------------------------------------
_DATE_IN_NAME = re.compile(r"\d{4}-\d{2}-\d{2}")


def dated_log(logfile: Path, today: str | None = None) -> Path:
    """子の出力のファイルを日付ごとに分ける(phase132 O-7。build_site.log が 1 つのファイルで 14MB になった)。
    名前に日付があればそのまま。古いファイルは自動では消さない(手で消してよい)。"""
    if _DATE_IN_NAME.search(logfile.name):
        return logfile
    today = today or datetime.now(JST).date().isoformat()
    return logfile.with_name(f"{logfile.stem}_{today}{logfile.suffix}")


class Proc:
    """子のプロセス(テストで差し替える)。出力はファイルへ。"""

    def __init__(self, name: str, args: list[str], logfile: Path):
        logfile = dated_log(logfile)
        logfile.parent.mkdir(parents=True, exist_ok=True)
        self.name = name
        self.out = logfile.open("a", encoding="utf-8")
        self.out.write(f"\n===== {datetime.now(JST).isoformat(timespec='seconds')} {' '.join(args)}\n")
        self.out.flush()
        nf = net_fail_path(name)
        nf.unlink(missing_ok=True)  # 前の回の記録を読み違えない(phase147 N-6)
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", NET_FAIL_ENV: str(nf)}
        self.p = subprocess.Popen([PY, *args], cwd=ROOT, stdout=self.out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                  env=env, creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0)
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


def port_in_use(port: int = PORT) -> bool:
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def stale_locks(seq_running: bool, now: float | None = None) -> list[str]:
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
        elif not seq_running and now - p.stat().st_mtime > 30 * 60:
            out.append(f"{p.name}(30 分以上残っている。作った処理が動いていないか確かめる)")
    return out


# 別のタスク・道具の止めの印(launcher は消さない・起こさない。あることだけ知らせる。2026-11-03 の点検)
OUTSIDE_STOPS = {ROOT / "data" / "raw" / "jravan" / "odds_ts" / "STOP": "0B41 の取得が止めの印で止まっている(空きが 10GB を切った等)",
                 ROOT / "data" / "raw" / "jravan" / "umaren_ts" / "STOP": "0B42 の取得が止めの印で止まっている(空きが 10GB を切った等)",
                 ROOT / "data" / "ipat" / "STOP": "自動購入が止めの印で止まっている(phase186)"}
DISK_WARN_GB = 15


def outside_problems(stops: dict | None = None, free_gb: float | None = None) -> list[str]:
    """別のタスクの止めの印と、ディスクの空き(DISK_WARN_GB を切ったら)。"""
    out = [f"{why}({p.relative_to(ROOT) if p.is_relative_to(ROOT) else p})" for p, why in (stops or OUTSIDE_STOPS).items() if p.exists()]
    if free_gb is None:
        try:
            import shutil
            free_gb = shutil.disk_usage(ROOT).free / 1e9
        except OSError:
            free_gb = None
    if free_gb is not None and free_gb < DISK_WARN_GB:
        out.append(f"ディスクの空きが {free_gb:.1f}GB(0B41・0B42 の取得は 10GB を切ると止まる)")
    return out


def boot_time() -> float | None:
    """OS の起動時刻(Windows のみ。取れなければ None)。"""
    try:
        import ctypes
        f = ctypes.windll.kernel32.GetTickCount64
        f.restype = ctypes.c_ulonglong
        return time.time() - f() / 1000
    except (AttributeError, OSError):
        return None


def clear_preboot_locks(boot: float | None = None) -> list[str]:
    """OS の起動より前に作られた lock・pause を消す。作った処理は再起動で必ず終わっているため。"""
    boot = boot if boot is not None else boot_time()
    if boot is None:
        return []
    out = []
    for p in CHILD_LOCKS:
        try:
            if p.exists() and p.stat().st_mtime < boot - 60:
                p.unlink()
                out.append(p.name)
        except OSError:
            pass
    return out


def training_info(d: Path | None = None) -> tuple[str | None, str | None]:
    """調教の取得の状態(status.json の state)と、最後の起動の trial_start(fetch_log.jsonl の launcher_start)。"""
    d = d or TRAINING_DIR
    try:
        state = json.loads((d / "status.json").read_text(encoding="utf-8")).get("state")
    except (OSError, ValueError):
        state = None
    start = None
    try:
        for line in (d / "fetch_log.jsonl").read_text(encoding="utf-8").splitlines():
            if '"launcher_start"' in line:
                start = json.loads(line).get("trial_start") or start
    except (OSError, ValueError):
        pass
    return state, start


def nar_ok_rows(day: str, db: Path | None = None) -> int:
    try:
        c = sqlite3.connect(f"file:{(db or NAR_DB).as_posix()}?mode=ro", uri=True, timeout=10)
        n = c.execute("SELECT COUNT(*) FROM nar_predictions WHERE race_date=? AND status IN ('ok','ok_stale')", (day,)).fetchone()[0]
        c.close()
        return n
    except sqlite3.Error:
        return 0


# ---- 影の記録の点検(phase105・107 の記録が黙って止まるのを防ぐ、2026-10-26)-------------------------
SIGNALS_DIR = ROOT / "data" / "signals"
SHADOW_DIR = ROOT / "data" / "shadow_special"
SHADOW_FIXED = ROOT / "reports" / "phase107_logs" / "fixed.json"
RECORD_CHECK_HOURS = (12, 21)  # この時間帯に 1 時間ごと(発走前の予想とサイトの作り直しが何度か済んだ後)
RECORD_WARN = "影の記録が 0 件"


PLACE_DIR = ROOT / "data" / "place_trial"  # phase183 の前向きの記録(R4)。見張りが無かったので足す(2026-11-03)


def record_counts(day: str, signals_dir: Path, shadow_dir: Path, place_dir: Path | None = None) -> dict[str, int]:
    """その日の影の記録の行数 {jra, nar, jra_shadow, nar_place}(data/signals・data/shadow_special・data/place_trial の YYYY-MM.jsonl)。
    無ければ 0。place_dir を渡さなければ nar_place は数えない。"""
    out = {"jra": 0, "nar": 0, "jra_shadow": 0}
    for d in (signals_dir, shadow_dir):
        p = d / f"{day[:7]}.jsonl"
        if not p.exists():
            continue
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                x = json.loads(line)
            except ValueError:
                continue
            if x.get("date") == day and x.get("kind") in out:
                out[x["kind"]] += 1
    if place_dir is not None:
        out["nar_place"] = 0
        p = place_dir / f"{day[:7]}.jsonl"
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                try:
                    out["nar_place"] += json.loads(line).get("date") == day
                except ValueError:
                    continue
    return out


RECORD_ERR_WARN = "記録の書き込みに失敗したレース"


def record_error_counts(day: str) -> dict:
    """build_site・site_nar が数えた記録の失敗(scripts/record_errors.py)。読めなければ空。"""
    try:
        import record_errors
        return record_errors.counts(day)
    except Exception:  # noqa: BLE001 見張りが落ちても自動運用は止めない
        return {}


NAR_GAP_WARN = "地方 DB にレースの無い日"
NAR_GAP_BACK = 7  # 前日までの何日を見るか


def nar_gap_days(db: Path, day: str, back: int = NAR_GAP_BACK) -> list[str]:
    """前日までの back 日のうち keiba_nar.db にレースが 1 つも無い日(H003 の「欠けた日」の規則に当たる。成績は読まない)。
    DB が無い・読めないときは空(警告は出さない。取り込みの失敗は別の警告が出る)。"""
    d1 = date.fromisoformat(day)
    days = [(d1 - timedelta(days=i)).isoformat() for i in range(back, 0, -1)]
    if not db.exists():
        return []
    try:
        c = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=10)
        try:
            have = {d for (d,) in c.execute("SELECT DISTINCT date FROM races WHERE date BETWEEN ? AND ?", (days[0], days[-1]))}
        finally:
            c.close()
    except sqlite3.Error:
        return []
    return [d for d in days if d not in have]


PIN_WARN = "固定が合わない"


def pin_problems() -> list[str]:
    """動いている固定と今のファイルが合わない物(「止まる物: パス」、phase188 の pin_guard.check)。確かめられなければその旨の 1 行。"""
    try:
        import pin_guard
        return pin_guard.check_lines()
    except Exception as ex:  # noqa: BLE001 見張りが落ちても自動運用は止めない
        return [f"確かめられなかった({type(ex).__name__}: {ex})"]


def shadow_period(path: Path) -> tuple[str, str] | None:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d["start"], d["end"]
    except (OSError, ValueError, KeyError):
        return None


def missing_records(st: "DayState", counts: dict[str, int], period: tuple[str, str] | None) -> list[str]:
    """0 件で警告する記録。発走前の予想(jra_pre / nar_pre)が 1 回でも終わった後だけ見る。"""
    out = []
    if st.get("jra_races") and any(k.startswith("done:jra_pre:") for k in st.data):
        if counts["jra"] == 0:
            out.append("中央の印(data/signals)")
        if period and period[0] <= st.day <= period[1] and counts["jra_shadow"] == 0:
            out.append("平場の影(data/shadow_special)")
    if st.get("nar_predict_ok") and any(k.startswith("done:nar_pre:") for k in st.data):
        if counts["nar"] == 0:
            out.append("地方の印(data/signals)")
        if counts.get("nar_place", 1) == 0:  # 見送りのレースも 1 行書くので、地方の予想がある日の 0 件は欠け
            out.append("地方の ◎ の複勝(data/place_trial)")
    return out


# ---- 本体 ----------------------------------------------------------------------------------------
class Launcher:
    def __init__(self, clock=lambda: datetime.now(JST), spawn=Proc, cmdlines=python_cmdlines, build_site=True,
                 port_check=port_in_use, mono=time.monotonic, worktree_check=t3_worktree_block, pin_check=pin_problems,
                 jv_sweep=None):
        self.clock = clock
        self.jv_sweep = jv_sweep  # 本番は main が jvlink_lock.sweep を渡す(テストは本物の lock の場所に触れない、phase203 8 章 4)
        self.worktree_check = worktree_check
        self.pin_check = pin_check
        self.pins_day: str | None = None  # 固定を確かめた日(起動のときと日付が替わったときに 1 回)
        self.pin_found: list[str] = []
        self.spawn = spawn
        self._cmdlines = cmdlines
        self._cmd_cache: tuple[float, list[str] | None] | None = None
        self.mono = mono
        self.port_check = port_check
        self.build_site_enabled = build_site
        self.seq = None  # (name, key, proc, started_at, DayState)
        self.build = None  # build_site の子(打ち切らずに終わるのを待つ)
        self.need_build = False
        self.built_stamp: tuple | None = None  # 前の作り直しの始めの入力の印と時刻(phase216 D3)
        self.built_at = 0.0
        self.hour_move_seen: int | None = None  # phase246 の合図の更新時刻(起動の時点の物では作り直さない)
        self.jv_sweep_at: float | None = None  # JV-Link の lock の残りの片付けの最後(phase203 8 章 3)
        self.server = None
        self.server_fails = 0
        self.server_next = 0.0
        self.odds = None
        self.training = None
        self.jobs_status: dict = {}
        self.warnings: list[str] = []
        self.st: DayState | None = None
        self.next_lock_check: datetime | None = None

    # ログ・状態
    def say(self, msg: str) -> None:
        try:
            now = self.clock()
            DIR.mkdir(parents=True, exist_ok=True)
            with (DIR / f"{now.date().isoformat()}.log").open("a", encoding="utf-8") as f:
                f.write(f"{now.isoformat(timespec='seconds')} {msg}\n")
        except OSError:
            pass

    def warn(self, msg: str) -> None:
        if msg not in self.warnings:
            self.warnings.append(msg)
            self.say("警告: " + msg)
            self.need_build = True

    def cmdlines(self) -> list[str] | None:
        t = self.mono()
        if self._cmd_cache is None or t - self._cmd_cache[0] > CMDLINE_TTL:
            self._cmd_cache = (t, self._cmdlines())
        return self._cmd_cache[1]

    def write_status(self) -> None:
        budgets = []
        day = self.clock().date().isoformat()
        for label, p in (("中央の予想", LOGS / "jra_live" / f"budget_{day}.json"), ("中央の偏り", LOGS / "track_bias_live" / f"budget_{day}.json"),
                         ("地方の偏り", LOGS / "nar_bias_live" / f"budget_{day}.json"), ("地方の30分前", LOGS / "nar_pre" / f"budget_{day}.json"),
                         ("ばんえいの記録", BANEI_DIR / f"budget_{day}.json"),
                         ("ばんえいの通過(夜)", LOGS / "banei_db" / f"budget_{(self.clock() - timedelta(hours=12)).date().isoformat()}.json")):
            try:
                budgets.append(f"{label} {json.loads(p.read_text(encoding='utf-8')).get('pages', 0)} ページ")
            except (OSError, ValueError):
                pass
        state, _start = training_info()
        warns = list(self.warnings) + (self.st.get("warnings", []) if self.st else [])
        if NAR_NET_MARK.exists():
            try:
                warns.insert(0, NAR_NET_WARN + NAR_NET_MARK.read_text(encoding="utf-8")[:200].strip())
            except OSError:
                warns.insert(0, NAR_NET_WARN)
        if BLOCKED.exists():
            warns.insert(0, "全体を止めている(logs/live_launcher.blocked): " + BLOCKED.read_text(encoding="utf-8")[:200])
        jobs = dict(self.jobs_status)
        if state:
            # status.json は落ちても running のまま残るので、プロセスが無ければそう書く(2026-11-03 の点検、11/02 に黙って消えた例)
            alive = running(self.cmdlines(), "trial_launcher.py") if state == "running" else None
            jobs["調教の取得"] = {"last_ok": None,
                                 "last_result": f"status.json: {state}" + ("(プロセスが見当たらない)" if alive is False else "")}
        try:
            write_atomic(STATUS, json.dumps({"updated_at": self.clock().isoformat(timespec="seconds"), "jobs": jobs, "warnings": warns,
                                             "budgets": ("今日の取得: " + "、".join(budgets)) if budgets else ""},
                                            ensure_ascii=False, indent=1))
        except OSError:
            pass

    def record(self, name: str, rc: int, act: str) -> None:
        now = self.clock().isoformat(timespec="seconds")
        s = self.jobs_status.setdefault(name, {"last_ok": None, "last_result": None})
        s["last_result"] = f"{now[11:16]} 終了コード {rc}({act})"
        if act in (OK, SKIP):
            s["last_ok"] = now[5:16].replace("T", " ")

    # 常駐の子
    def ensure_server(self) -> None:
        if self.server is not None and self.server.poll() is None:
            return
        if self.mono() < self.server_next:
            return
        if self.server is not None:
            self.server_fails += 1
            self.say(f"閲覧のサーバーが終わった(終了コード {self.server.poll()})")
            self.server = None
        self.server_next = self.mono() + min(300, 10 * (2 ** min(self.server_fails, 5)))
        if self.port_check():
            if not self.st or not self.st.get("warned_port"):
                self.say(f"ポート {PORT} は既に使われている(前の起動のサーバーとみなし、起動しない)")
                if self.st:
                    self.st.set("warned_port", True)
            return
        day = self.clock().date().isoformat()
        self.server = self.spawn("server", ["scripts/site_server.py", str(PORT)], DIR / f"server_{day}.log")  # no-cache(phase63)

    def ensure_training(self) -> None:
        st = self.st
        if self.training is not None and self.training.poll() is None:
            return
        if st.get("training_checked"):
            return  # 起動は 1 日 1 回まで(14章 重大S4)。stopped の日もここで終わる
        state, start = training_info()
        if state == "stopped":
            st.set("training_checked", True)
            self.warn("調教の取得が stopped のため起動しない(phase50 の停止の規則。再開はユーザー)")
            return
        r = running(self.cmdlines(), "trial_launcher.py")
        if r is None:
            return  # 確かめられない。次の回に
        if r:
            return  # 既に動いている(部分一致、14章 中M3)。回数に数えず、後の回でも確かめる(2026-10-16: 0 時に動いていて後で落ちた日に起動し直せなかった)
        st.set("training_checked", True)
        if not start:
            self.warn("調教の取得の trial_start がログに無いため起動しない")
            return
        self.say(f"調教の取得を起動する(--start {start})")
        self.training = self.spawn("training", ["scripts/training/trial_launcher.py", "--start", start], DIR / "training.log")

    def odds_running(self) -> bool | None:
        if self.odds is not None and self.odds.poll() is None:
            return True
        return running(self.cmdlines(), "odds_capture.py")

    def ensure_odds_capture(self) -> None:
        st = self.st
        now = self.clock()
        if self.odds is not None:
            rc = self.odds.poll()
            if rc is None:
                return
            self.say(f"T3(odds_capture)が終わった(終了コード {rc})")
            self.record("T3 odds_capture", rc, OK if rc == 0 else DAY_STOP)
            if rc != 0:
                st.warn(f"{now:%H:%M} T3(odds_capture)が終了コード {rc} で終わった(ログ logs/odds_capture.log を確かめる)")
            self.odds = None
            return
        if not st.get("jra_races") or st.get("odds_capture_checked") or not ((7, 0) <= hm(now) <= (15, 0)):
            return
        log = LOGS / "odds_capture.log"
        if log.exists() and f"開始 run {st.day}" in log.read_text(encoding="utf-8", errors="replace"):
            st.set("odds_capture_checked", True)  # 自動では起動し直さない(14章 重大S3)
            st.warn("T3 は今日すでに起動されている。自動では起動し直さない(手で起動すると phase48 19.9 の扱い)")
            return
        r = running(self.cmdlines(), "odds_capture.py")
        if r is None:
            return
        st.set("odds_capture_checked", True)
        if r:
            return
        st.set("odds_capture_started_at", now.isoformat(timespec="seconds"))
        self.say("T3(odds_capture run)を起動する")
        self.odds = self.spawn("odds_capture", ["scripts/odds_capture.py", "run"], DIR / "odds_capture.log")

    # 順番に動かす子
    def finish_seq(self, rc: int) -> None:
        name, key, proc, started, st = self.seq  # 開始した日の状態に書く(日付をまたいでも、15章)
        self.seq = None
        act = action(name, rc)
        if name == "nar_predict" and act == OK and nar_ok_rows(st.day) == 0:
            act = RETRY  # 予想の行が無い(例外で落ちた等)
        kind = ""
        # 通信の不調(28: 名前解決の失敗・接続断・タイムアウト)は、どの子でも回数・その日の停止・全体の停止に数えず取り直す
        # (phase225、ユーザー 11/06「DNS は制限なく」「接続断も広げて」)。403・Bot 対策・HTTP の連続(20・22・25)は今までどおり全体の停止
        net = rc == 28 and name in NAR_JOBS + JRA_JOBS + BANEI_JOBS
        if net:
            kind = net_fail_kind_of(name, started)
            if kind != "dns":
                # 名前解決の失敗は要求が届かないので数えない(phase147 N-4)。名前解決以外は印と警告だけ(止めない)
                if name in NAR_JOBS and net_stop_escalates(st.day):
                    # 2 開催日続いた: アクセスの制限の可能性があるので人に知らせる(phase192、ユーザー 11/03「止めないで」)
                    mark_nar_net(st.day)
                group = "nar" if name in NAR_JOBS else "jra" if name in JRA_JOBS else "banei"
                # ばんえいは miss に残るので警告に出さない(phase208)。地方・中央は 3 回で警告 1 回(止めない)
                if st.count(f"net28_other:{group}") == NET_WARN_DAY_LIMIT and group != "banei":
                    st.warn(f"{group} の通信の不調(名前解決以外)がその日 {NET_WARN_DAY_LIMIT} 回(止めずに取り直している。"
                            "ページが開けるか・拒まれていないかを確かめる)")
            if act == TICK_SKIP:
                st.count(f"net28_skips:{name}")
        self.say(f"終了 {name}({key}): 終了コード {rc}{f'({kind})' if kind else ''} → {act}")
        self.record(name, rc, act)
        if act in (OK, SKIP):
            st.set(f"done:{name}:{key}", True)
            st.set(f"tries:{name}", 0)
            if name == "nar_predict" and act == OK:
                st.set("nar_predict_ok", True)
            if name == "jra_morning" and act == OK:
                st.set("jra_morning_ok", True)
            if name == "weekend_batch":
                st.set("weekend_batch_done", True)
            if name == "batch_catchup":
                DayState.load(st.get("batch_catchup_for")).set("weekend_batch_done", True)  # 同じ日をもう探さない
            if name == "jra_races":
                n = self.read_races(st.day)
                if n or hm(self.clock()) >= (7, 0) or st.count("tries:jra_races_empty") >= 4:
                    st.set("jra_races", n)
                else:  # 一覧がまだ空(未掲載)。07:00 までは 30 分おきに取り直す(15章)
                    st.set(f"done:{name}:{key}", False)
                    st.set(f"retry_at:{name}", (self.clock() + timedelta(minutes=30)).isoformat())
        elif act == RETRY:
            if name == "jra_pre":
                pass  # 5 分ごとの刻みが再試行になる(他のレースを止めない、15章)
            elif net:
                # 通信の不調は回数(tries)に数えず、10 分後(nar_predict は 20 分後)に取り直す。上限なし(phase225)
                wait = 20 if name == "nar_predict" else 10
                st.set(f"retry_at:{name}", (self.clock() + timedelta(minutes=wait)).isoformat())
                st.count(f"net_retries:{name}")
            else:
                n = st.count(f"tries:{name}")
                # 中央の開催の確認は朝の通信の不調 3 回でその日の中央が全部止まっていた(10/26)。10 分おきに 08:30 ごろまで(2026-11-03)
                limit = 4 if name == "nar_predict" else 12 if name == "jra_races" else 3
                if n >= limit and key == "once":
                    self.stop_day(st, name, f"{n} 回失敗した")
                elif n >= limit:
                    st.set(f"done:{name}:{key}", True)  # この刻みは諦めて次の刻みへ
                    st.set(f"tries:{name}", 0)
                else:
                    wait = 20 if name == "nar_predict" and rc in (12, 28) else 10
                    st.set(f"retry_at:{name}", (self.clock() + timedelta(minutes=wait)).isoformat())
        elif act == TICK_SKIP:
            st.set(f"done:{name}:{key}", True)
            st.set(f"tries:{name}", 0)
            if name in ("nar_pre", "nar_bias"):  # ばんえいの snap は miss に残るので警告に出さない(phase208)
                st.warn(f"{name} は通信の不調で刻みを飛ばした(次の刻みで取り直す。地方 v4 の入力が欠けることがある)")  # 同じ文は 1 回だけ残る
        elif act == DAY_STOP:
            self.stop_day(st, name, f"終了コード {rc}")
            if name in ("jra_pre", "jra_morning") and rc == 15:
                self.stop_day(st, "jra_pre" if name == "jra_morning" else "jra_morning", "中央の予想が続けて失敗した")
            if name == "weekend_batch":
                st.set("weekend_batch_done", True)
            if name == "batch_catchup":  # 失敗は再試行しない(次の開催日の夜の一括処理が足す)
                DayState.load(st.get("batch_catchup_for")).set("weekend_batch_done", True)
        elif act == ALL_STOP:
            BLOCKED.write_text(f"{self.clock().isoformat()} {name} → 終了コード {rc}\n", encoding="utf-8")
            self.say(f"全体を止める({name} の終了コード {rc}。Bot 対策・取得の停止)")
        if name != "jra_races" and name not in BANEI_JOBS:  # ばんえいの記録はサイトに出さない(phase208)
            self.mark_build(name)
        elif act == OK and banei_builds(name, key, st.day):  # ばんえいの表示(phase229): 朝の計画と 60・5 分前の記録の後だけ
            self.mark_build(name)

    def read_races(self, day: str) -> int:
        """jra_live races の結果(logs/jra_live/races_<日>.json)。無ければ 0。"""
        p = LOGS / "jra_live" / f"races_{day}.json"
        try:
            return len(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return 0

    def stop_day(self, st: DayState, name: str, why: str) -> None:
        stopped = st.get("day_stopped", [])
        if name not in stopped:
            st.set("day_stopped", stopped + [name])
        st.warn(f"{self.clock():%H:%M} {name} をその日は止めた({why})")
        self.say(f"{name} をその日は止めた({why})")

    def check_hour_move(self, mark: Path | None = None) -> None:
        """phase246: 1 時間で急に売れた馬の記録が増えたら(合図のファイルが変わったら)作り直しの印。札を発走の前に出すため。"""
        try:
            m = (mark or HOUR_MOVE_MARK).stat().st_mtime_ns
        except OSError:
            return
        if self.hour_move_seen is not None and m != self.hour_move_seen:
            self.mark_build("hour_move")
        self.hour_move_seen = m

    def mark_build(self, name: str) -> None:
        """子の後の作り直し。サイトの入力(DB・馬券・読み)が前の作り直しの始めから変わっていなければ見送る(phase216 D3)。
        1 時間に 1 回は作る。警告(warn)・止めたとき(BLOCKED)・長い子の終わりは今までどおり need_build を直に立てる。"""
        if self.built_stamp is None or site_inputs_stamp() != self.built_stamp or self.mono() - self.built_at >= BUILD_AT_LEAST_SEC:
            self.need_build = True
        else:
            self.say(f"{name} の後の作り直しは見送り(サイトの入力に変化なし)")

    def maybe_build(self) -> None:
        """サイトを作り直す。一括処理の lock の間はしない(既存の決まり)。前の作り直しが終わるまで次を始めない。"""
        if self.build is not None:
            rc = self.build.poll()
            if rc is None:
                return
            self.record("サイトの作り直し", rc, OK if rc == 0 else RETRY)
            self.build = None
        if not (self.need_build and self.build_site_enabled) or BATCH_LOCK.exists():
            return
        self.need_build = False
        self.built_stamp, self.built_at = site_inputs_stamp(), self.mono()  # 作り直しが読む前の印(途中で変われば次の子で作る)
        self.write_status()
        self.build = self.spawn("build_site", ["scripts/build_site.py"], DIR / "build_site.log")

    def check_locks(self, now: datetime) -> None:
        if self.next_lock_check and now < self.next_lock_check:
            return
        self.next_lock_check = now + LOCK_CHECK_EVERY
        for w in stale_locks(self.seq is not None):
            self.warn(f"残っている lock: {w}(自動では消さない。確かめてから消す)")
        self.warnings = [w for w in self.warnings if not w.startswith("ほかの処理: ")]
        for w in outside_problems():
            self.warn(f"ほかの処理: {w}")

    def check_worktree(self, now: datetime) -> None:
        """夜(18 時〜)と朝(〜6 時台)に 1 時間ごと、次の T3 の朝の予想を止める変更が無いかを確かめて警告する(phase102)。"""
        if not ((18, 0) <= hm(now) or hm(now) < (7, 0)):
            return
        key = f"worktree_checked:{now:%H}"
        if self.st.get(key):
            return
        self.st.set(key, True)
        paths = self.worktree_check()
        self.warnings = [w for w in self.warnings if not w.startswith(("次の T3 の朝の予想", "T3 の朝の予想を止める"))]
        if paths is None:
            self.warn("T3 の朝の予想を止める変更があるかを確かめられなかった(git status)")
        elif paths:
            self.warn(f"次の T3 の朝の予想が止まる未コミットの変更: {', '.join(paths[:10])}(コミットか片づけを)")

    def check_pins(self, now: datetime) -> None:
        """起動のときと 1 時間ごとに、動いている固定と今のファイルを比べて、合わなければ警告する(phase188)。
        日に 1 回だと、昼に固定のファイルが変わって記録が止まっても翌日まで気づかなかった(2026-11-03 の点検で毎時に)。"""
        key = now.strftime("%Y-%m-%d %H")
        if self.pins_day == key:
            return
        self.pins_day = key
        self.pin_found = self.pin_check()
        self.warnings = [w for w in self.warnings if not w.startswith(PIN_WARN)]
        if self.pin_found:
            self.warn(f"{PIN_WARN}: {'、'.join(self.pin_found[:5])}(記録・予想が黙って止まる。uv run python scripts/pin_guard.py check)")

    def check_jvlink_stale(self) -> None:
        """5 分ごとに、新しい形(phase203)の持ち主が親も子も死んだ jvlink.lock だけを stale へ移す。旧の形には触らない。"""
        t = self.mono()
        if self.jv_sweep is None or (self.jv_sweep_at is not None and t - self.jv_sweep_at < JV_SWEEP_SEC):
            return
        self.jv_sweep_at = t
        try:
            r = self.jv_sweep()
        except Exception as exc:  # noqa: BLE001 - 片付けの失敗で launcher を止めない
            self.say(f"JV-Link の lock の片付けに失敗: {type(exc).__name__}: {exc}")
            return
        if r.startswith("moved"):
            self.say(f"JV-Link の lock の残り(持ち主の親も子も終わっていた)を {r[6:]} へ移した")

    def check_records(self, now: datetime) -> None:
        """12〜21 時台に 1 時間ごと、その日の影の記録(印・平場の影)が 0 件なら警告する(固定の不一致や例外で黙って止まるため)。"""
        if not (RECORD_CHECK_HOURS[0] <= now.hour <= RECORD_CHECK_HOURS[1]):
            return
        key = f"records_checked:{now:%H}"
        if self.st.get(key):
            return
        self.st.set(key, True)
        missing = missing_records(self.st, record_counts(self.st.day, SIGNALS_DIR, SHADOW_DIR, PLACE_DIR), shadow_period(SHADOW_FIXED))
        self.warnings = [w for w in self.warnings if not w.startswith((RECORD_WARN, NAR_GAP_WARN, RECORD_ERR_WARN))]
        errs = record_error_counts(self.st.day)
        if errs:  # 0 件でなくても、一部のレースの記録が例外で落ちたら知らせる(2026-11-03)
            self.warn(f"{RECORD_ERR_WARN}: " + "、".join(f"{k} {v.get('n', 0)} レース(最後 {v.get('last', '')})" for k, v in errs.items())
                      + "(logs/record_errors_<日>.json。欠けは後から補わない)")
        if missing:
            pins = f"合わない固定: {'、'.join(self.pin_found[:3])}" if self.pin_found else "固定は一致(例外か対象のレースが無い)"
            self.warn(f"{RECORD_WARN}: {'、'.join(missing)}({pins}。logs/live_launcher/build_site_<日>.log を確かめる)")
        gaps = nar_gap_days(NAR_DB, self.st.day)
        if gaps:
            self.warn(f"{NAR_GAP_WARN}: {'、'.join(gaps)}(H003 の前向きで『欠けた日』として行が減る。取り込みの欠けなら補う。phase115 H)")

    def check_batch_catchup(self, now: datetime) -> None:
        """中央の開催の無い日の取り戻しの時間に 1 回、逃した夜の一括処理を探す(結果は状態に残し、due_jobs が起こす)。"""
        st = self.st
        if st.get("jra_races") != 0 or "batch_catchup_for" in st.data or not (CATCHUP_HOURS[0] <= hm(now) < CATCHUP_HOURS[1]):
            return
        try:
            day = missed_batch_day(st.day)
        except sqlite3.Error as exc:
            self.say(f"逃した一括処理の確認に失敗: {exc}")
            day = None
        st.set("batch_catchup_for", day or "")
        if day:
            self.say(f"{day} の夜の一括処理が済んでいないので取り戻す")

    def check_nar_predict_manual(self, now: datetime) -> None:
        """nar_predict をその日は止めた後、手で通した予想が DB にあれば止めた印を外して nar_predict_ok にする(10 分ごとに読むだけ)。
        2026-11-07: 朝に 4 回落ちて止めた後、直して 11:11 に手で通したが launcher は知らず、nar_pre・nar_bias が一日動かなかった。"""
        st = self.st
        if st.get("nar_predict_ok") or "nar_predict" not in st.get("day_stopped", []):
            return
        nxt = st.get("manual_check_at:nar_predict")
        if nxt and now.isoformat() < nxt:
            return
        st.set("manual_check_at:nar_predict", (now + NAR_MANUAL_CHECK).isoformat())
        n = nar_ok_rows(st.day)
        if n == 0:
            return
        st.set("day_stopped", [x for x in st.get("day_stopped", []) if x != "nar_predict"])
        st.set("nar_predict_ok", True)
        st.warn(f"{now:%H:%M} nar_predict を止めた後に手で通した予想を見つけた({n} レース)。nar_pre・nar_bias を再開する")
        self.say(f"nar_predict: 手で通した予想が DB にある({n} レース)。止めた印を外し、nar_pre・nar_bias を動かす")

    def tick(self) -> None:
        now = self.clock()
        day = now.date().isoformat()
        if self.st is None or self.st.day != day:
            self.st = DayState.load(day)
            self.warnings = []
            self.next_lock_check = None
            self.say(f"日付 {day} の予定を作る")
        self.ensure_server()
        self.check_locks(now)
        self.check_worktree(now)
        self.check_pins(now)
        self.check_records(now)
        self.check_jvlink_stale()
        self.check_hour_move()
        if BLOCKED.exists():
            if not self.st.get("blocked_built"):
                self.st.set("blocked_built", True)
                self.need_build = True  # 止めたことをサイトに出す(1 回)
            self.maybe_build()
            self.write_status()
            return
        self.ensure_odds_capture()
        self.ensure_training()
        if self.seq is not None:
            name, key, proc, started, _st = self.seq
            rc = proc.poll()
            long_msg = f"{name} が 10 分を超えて動いている({started:%H:%M} 開始。kill しない。他の処理は待つ)"
            if rc is None:
                if now - started > LONG_RUN:
                    self.warn(long_msg)
                self.maybe_build()
                return
            if long_msg in self.warnings:      # 終わったら「動いている」の警告は消し、かかった時間をログにだけ残す(2026-10-18)
                self.warnings.remove(long_msg)
                self.say(f"{name} は {started:%H:%M} から {(now - started).total_seconds() / 60:.0f} 分かかって終わった")
                self.need_build = True
            self.finish_seq(rc)
            self.write_status()
            self.maybe_build()
            return
        self.maybe_build()
        self.check_batch_catchup(now)
        self.check_nar_predict_manual(now)
        jobs = due_jobs(now, self.st)
        if not jobs:
            return
        name, args, key = jobs[0]
        if name in ("jra_bias", "weekend_batch", "batch_catchup") and BATCH_LOCK.exists():
            return  # 一括処理か別の取り込みが実行中
        if name in ("weekend_batch", "batch_catchup") and self.odds_running() is not False:
            return  # T3 がまだ動いている(か確かめられない)。終わってから(14章 中M5)
        self.say(f"開始 {name}({key}): {' '.join(args)}")
        self.seq = (name, key, self.spawn(name, args, DIR / f"{name}.log"), now, self.st)

    def loop(self) -> None:
        self.say(f"開始(pid {os.getpid()})")
        for name in clear_preboot_locks():
            self.say(f"再起動の前から残っていた {name} を消した")
        while not STOP.exists():
            try:
                self.tick()
            except Exception as exc:  # noqa: BLE001 - 1 回の失敗で常駐を終えない
                try:
                    self.say(f"例外: {type(exc).__name__}: {exc}")
                except Exception:  # noqa: BLE001
                    pass
            time.sleep(TICK)
        self.say("停止のファイルがあるので終わる(子は kill しない)")


def single_instance(lock: Path | None = None, pidfile: Path | None = None):
    """lock のファイルの先頭の 1 バイトをロックする(プロセスが終われば自動で解ける、14章 中M5)。取れなければ None。
    ロックしたファイルには書かない(位置がずれないように)。PID は別のファイルに書く。"""
    import msvcrt

    lock = lock or LOCK
    pidfile = pidfile or PIDFILE
    lock.parent.mkdir(parents=True, exist_ok=True)
    f = lock.open("a+b")
    f.seek(0)
    try:
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        f.close()
        return None
    pidfile.write_text(f"{os.getpid()} {datetime.now(JST).isoformat(timespec='seconds')}\n", encoding="utf-8")
    return f


def main() -> int:
    handle = single_instance()
    if handle is None:
        print("live_launcher は既に動いています")
        return 13
    import jvlink_lock
    Launcher(jv_sweep=jvlink_lock.sweep).loop()
    return 0


if __name__ == "__main__":
    import no_window  # 画面なし(pythonw)のこのプロセスから起こす子に黒い画面を出さない(11/08)
    no_window.install()
    raise SystemExit(main())
