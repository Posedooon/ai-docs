"""phase333 地方の成績を 2020-01-01〜2023-09-30 ぶん別の DB(keiba_nar_old.db)に取り足す(設計 `reports/phase333_nar_old_fetch_design.md` v0.3)。

使い方(Windows のタスク `keiba-phase333-nar-old` から 30 分ごとに run を起こす。窓は出さない):
  python scripts/phase333_nar_old_fetch.py validate   … 取る前の確かめ(3 章)。2020・2021・2022 から 10 レースずつ通過順を db.netkeiba と照らす
  python scripts/phase333_nar_old_fetch.py run        … 本取得(2 章)。続きから。--from=YYYY-MM-DD --to=YYYY-MM-DD は全期間の中だけ
  python scripts/phase333_nar_old_fetch.py check      … 取った後の確かめ(4 章)。DB を読むだけで外部へ行かない
  python scripts/phase333_nar_old_fetch.py status     … 今の進み(取れたレース数・残りの日数・印)。読むだけ

backfill_nar.py の Runner・run_all を使い、運用の印や記録に触る所は全部ここで差し替える(設計 2 章「差し替える物」):
- 保存先 keiba_nar_old.db(接続はここで開いて Runner に渡す)。keiba_nar.db は check の馬の ID のつながりだけ読み取り専用で開く。
- 止めの印 logs/phase333_nar_old.stop・一時停止 logs/phase333_nar_old.pause(モジュールの STOP_FILE・PAUSE_FILE と Runner.stop_file)。
- ログ logs/phase333_nar_old.log。validate は写して持ち、出力は reports/phase333_logs/validation.json。
- wait_if_paused は上書き: JRA の開催時間で止めない・運用の子の lock(live_launcher.CHILD_LOCKS のうち lock の 7 つ)の間は待つ・
  logs/live_launcher.blocked があればその場で終わる。
- HTTP のエラーは元の http_stop を通さない(logs/site_trouble/ に書かないため。get と get_bytes を上書きしてここで捌く)。

結果なしと「済み」(設計 2.1 節、v0.4):
- 結果なし(nar の「出走馬・着順を確認できない」)は reports/phase333_logs/no_result.jsonl に書き、run_all では取り直さない
  (404 の missing.jsonl とは別)。古いコードの回(11/23 01:37〜)の分は、lock を取った後に 1 回だけログから作る。
  新しい回の分は run_all の間だけ nar.fetch_and_store_nar_race を包んで拾い、その回にサイトから新しく取れたページが次に来た時と、
  最後まで回った時に書く。止まった回の書いていない分は捨てる。200 件続いて止まった回は、そのうえ相談の印 logs/phase333_nar_old.hold。
- 残り = どちらの一覧にも無く、レースと出走馬の行も無く、中止の控えでもないレース。回り終えたのに残りがあれば相談の印。
- 済みの前の確かめ: 前の回までに一覧に入ったレースを 1 回ずつ取り直す(始めと終わりに保存済みの 1 レースを見本に取り、
  取れなければ書かずに相談の印)。済み = 残り 0 かつ一覧の全部に確かめの行。

終了コード: 0 = 終わり・何もしない(済み・lock・止めの印)/1 = 期間・空き容量で始めない/2 = 403・Bot 対策・429(自分の blocked の印)/
3 = 連続 10 件の失敗/4 = 回数の上限/5 = その他の HTTP エラー/6 = 404 が 1 日 20 件を越えた・一覧の 404/
7 = サイトの不調(500〜504)が 3 回続いた/8 = 通信の不調が 30 分続いた/9 = 運用の全体の止めの印/10 = 照らしが 99% に届かない/
11 = 相談の印を書いた・ある(結果なしが 200 件続いた・回り終えたのに残りがある)。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import random
import re
import shutil
import sqlite3
import sys
import time
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import backfill_nar as bf  # noqa: E402  (src を sys.path に足すのもここ)
import live_launcher as ll  # noqa: E402
from keiba_ai import nar, storage  # noqa: E402
from keiba_ai.fetcher import BotBlockedError  # noqa: E402

FROM, TO = "2020-01-01", "2023-09-30"  # 設計 1 章。外の日付は始めない
VALIDATE_FROM, VALIDATE_TO = "2020-01-01", "2022-09-30"  # 学びに使う側だけ(設計 3 章)。取り置き 2022-10-01〜 からは引かない
VALIDATE_YEARS = (2020, 2021, 2022)
VALIDATE_PER_YEAR = 10
VALIDATE_DAYS_PER_YEAR = 25  # 1 年で一覧を読む日の上限(元の validate と同じ 25)
VALIDATE_SEED = 20261123
INTERVAL = 2.0  # 設計 2 章(ユーザー 11/23)。変えない
NET_MAX_WAIT = 1800.0  # 通信の不調の待ちは 1 回 30 分で打ち切る(設計 2 章)
SERVER_TROUBLE_WAIT = 600.0  # 500〜504 は 10 分待って取り直す
SERVER_TROUBLE_TRIES = 3  # 3 回続けば終わる
MISSING_PER_DAY = 20  # 404 が 1 日にこれを越えたら終わる
WAIT_STEP = 30.0  # 待ちの間に印を見る間隔(秒)
MIN_FREE_BYTES = 20 * 1024**3  # 空きが 20 GB 未満なら始めない(設計 1 章)
LOCK_WRITING_SEC = 60.0  # PID の読めない lock は、これより新しければ書きかけとみなす
NO_RESULT_STREAK = 200  # backfill_nar.run_all が結果なし(404 も数える)の続きで止まる件数(backfill_nar.py 308 行)
CONFIRM_FAIL_STREAK = 10  # 済みの前の確かめで、思わぬ失敗がこれだけ続いたら打ち切る(run_all の連続 10 件と同じ)
# 古いコードの回のログの行(backfill_nar.run_all の「結果なし(保存しない): <例外>」。404 は Missing の文、結果なしは nar.py 280 行の文)
LOG_NO_RESULT = re.compile(r"結果なし\(保存しない\): race_id=(\d{12}): (出走馬・着順を確認できない|HTTP 404)")
LOG_STREAK = "結果なしのページが200件続いた"  # backfill_nar.py 309 行。run が ERROR で書く

# 運用の子の lock(live_launcher.CHILD_LOCKS のうち backfill_nar.pause を除く lock)と全体の止めの印。ROOT からの相対で持つ
OPS_LOCKS_REL = tuple(p.relative_to(ll.ROOT) for p in ll.CHILD_LOCKS if p != ll.NAR_PAUSE)
OPS_BLOCKED_REL = ll.BLOCKED.relative_to(ll.ROOT)

log = logging.getLogger("phase333_nar_old")


@dataclass(frozen=True)
class Paths:
    root: Path

    @property
    def db(self) -> Path:
        return self.root / "keiba_nar_old.db"

    @property
    def current_db_for_check(self) -> Path:  # check の馬の ID のつながりだけ、読み取り専用で開く
        return self.root / "keiba_nar.db"

    @property
    def logs(self) -> Path:
        return self.root / "logs"

    @property
    def stop(self) -> Path:
        return self.logs / "phase333_nar_old.stop"

    @property
    def pause(self) -> Path:
        return self.logs / "phase333_nar_old.pause"

    @property
    def log(self) -> Path:
        return self.logs / "phase333_nar_old.log"

    @property
    def lock(self) -> Path:
        return self.logs / "phase333_nar_old.lock"

    @property
    def blocked(self) -> Path:
        return self.logs / "phase333_nar_old.blocked"

    @property
    def done(self) -> Path:
        return self.logs / "phase333_nar_old.done"

    @property
    def hold(self) -> Path:  # 相談の印(設計 2.1 節の 3・5)。弾かれた印(3 秒で再開)とは別
        return self.logs / "phase333_nar_old.hold"

    @property
    def out(self) -> Path:
        return self.root / "reports" / "phase333_logs"

    @property
    def validation(self) -> Path:
        return self.out / "validation.json"

    @property
    def check(self) -> Path:
        return self.out / "check.json"

    @property
    def missing(self) -> Path:
        return self.out / "missing.jsonl"

    @property
    def no_result(self) -> Path:
        return self.out / "no_result.jsonl"

    @property
    def ops_locks(self) -> tuple[Path, ...]:
        return tuple(self.root / r for r in OPS_LOCKS_REL)

    @property
    def ops_blocked(self) -> Path:
        return self.root / OPS_BLOCKED_REL


PATHS = Paths(ROOT)
DB_PATH = PATHS.db
STOP_FILE = PATHS.stop
PAUSE_FILE = PATHS.pause


class Missing(nar.NarPageError):
    """結果ページの 404。missing.jsonl に書いた後に投げる。run_all は「結果なし」に数えて次へ進む(連続の失敗には数えないが、
    結果なしの 200 件の続きには入る。結果なしの一覧には書かない)。"""


def _now() -> datetime:
    return datetime.now(bf.JST)


def _read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def read_missing(paths: Paths) -> list[dict]:
    return _read_jsonl(paths.missing)


def read_no_result(paths: Paths) -> list[dict]:
    return _read_jsonl(paths.no_result)


def no_result_outcomes(recs: list[dict]) -> dict[str, str]:
    """race_id → 済みの前の確かめの結果(no_result・stored・cancelled・404)。確かめの行が無ければ unconfirmed。"""
    out: dict[str, str] = {}
    for r in recs:
        if r.get("from") == "confirm":
            out[r["race_id"]] = str(r.get("outcome"))
        else:
            out.setdefault(r["race_id"], "unconfirmed")
    return out


def race_date(race_id: str) -> str:
    """地方の race_id(年 4 桁・場 2 桁・月日 4 桁・R 2 桁)の日。一覧の判定と同じ読み方(nar.discover_nar_race_ids)。"""
    return f"{race_id[:4]}-{race_id[6:8]}-{race_id[8:10]}"


def no_result_from_log(text: str) -> list[str]:
    """古いコードの回がログに残した結果なしのレース(設計 2.1 節の 2)。run_all は 404 も結果なしに数え、200 件続くと止まる。
    その止まりの直前 200 件(404 を含む)の中だけに出るレースは入れない(サイトの構造変化の疑い。次の回で取り直す)。
    同じレースが止まりの外でも結果なしとして出ていれば入れる(起こし直しで前の結果なしを取り直して止まった回の分)。"""
    events: list[tuple[str, bool]] = []  # (race_id, 結果なしか。False = 404)
    suspect: set[int] = set()
    for line in text.splitlines():
        m = LOG_NO_RESULT.search(line)
        if m:
            events.append((m.group(1), m.group(2) != "HTTP 404"))
        elif LOG_STREAK in line:
            suspect.update(range(max(0, len(events) - NO_RESULT_STREAK), len(events)))
    return sorted({rid for i, (rid, no_res) in enumerate(events) if no_res and i not in suspect})


def seed_no_result(paths: Paths) -> int | None:
    """結果なしの一覧のファイルが無ければ、ログから 1 回だけ作る(行が 0 でも空のファイルを作る)。自分の lock を取った後に呼ぶ。
    作った件数(作らなかったら None)。"""
    if paths.no_result.exists():
        return None
    text = paths.log.read_text(encoding="utf-8", errors="replace") if paths.log.exists() else ""
    rids = no_result_from_log(text)
    at = _now().isoformat(timespec="seconds")
    paths.out.mkdir(parents=True, exist_ok=True)
    with paths.no_result.open("w", encoding="utf-8", newline="\n") as f:
        for rid in rids:
            f.write(json.dumps({"at": at, "race_id": rid, "date": race_date(rid), "from": "log"}, ensure_ascii=False) + "\n")
    log.info("結果なしの一覧をログから作った: %d レース", len(rids))
    return len(rids)


def write_hold(paths: Paths, reason: str, race_ids: list[str] | None = None) -> None:
    """相談の印(設計 2.1 節の 3・5)。ある間は run も validate も始めない(終了コード 11)。消すのはユーザー。"""
    paths.logs.mkdir(parents=True, exist_ok=True)
    rec: dict = {"at": _now().isoformat(timespec="seconds"), "reason": reason}
    if race_ids:
        rec["race_ids"] = race_ids
    paths.hold.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    log.error("相談の印を書いた(%s): %s", paths.hold.name, reason)


# ---- 取得の Runner(差し替え) -------------------------------------------------------------------------------------
class OldRunner(bf.Runner):
    """backfill_nar.Runner の、運用の印・記録に触る所を差し替えた物。"""
    stop_file = STOP_FILE  # 通信の不調の待ちの間に見る停止ファイル(インスタンスでも paths.stop に替える)
    net_max_wait = NET_MAX_WAIT  # __init__ が fetcher に渡すのでクラスの属性で持つ

    def __init__(self, conn: sqlite3.Connection, paths: Paths = PATHS, sleep=time.sleep, now=_now):
        self.paths = paths
        self.stop_file = paths.stop
        self._sleep = sleep
        self._now = now
        super().__init__(conn, interval=INTERVAL)
        recs = read_missing(paths)
        self.missing: set[str] = {r["race_id"] for r in recs}
        self.missing_by_day: dict[str, int] = {}
        for r in recs:
            day = str(r.get("at", ""))[:10]
            self.missing_by_day[day] = self.missing_by_day.get(day, 0) + 1
        nr = read_no_result(paths)
        self.no_result: set[str] = {r["race_id"] for r in nr}
        self.confirmed: set[str] = {r["race_id"] for r in nr if r.get("from") == "confirm"}  # 済みの前の確かめで取り直した
        self.pending_no_result: list[str] = []  # まだ一覧に書いていない結果なし(異常な止まりの回は run が捨てる)

    # --- 結果なしの一覧(設計 2.1 節の 3) ---
    def noting(self, store):
        """run_all が呼ぶ nar.fetch_and_store_nar_race を包む(run の間だけ。nar.py は変えない)。結果なし(404 の Missing を除く
        NarPageError)は控えに足し、その回にサイトから新しく取って取れた・中止だったページが次に来た時に一覧へ書く
        (控えから読んだ取れた・中止は合図にしない。中止と払戻 0 のレースは毎回控えを通る = nar.py 269-278 行)。"""
        def wrapped(race_id, *args, **kwargs):
            fresh = self.cache.get(nar.NAR_RESULT_URL.format(race_id=race_id)) is None
            try:
                out = store(race_id, *args, **kwargs)
            except Missing:
                raise
            except nar.NarPageError:
                self.pending_no_result.append(race_id)
                raise
            if fresh:
                self.flush_no_result()
            return out
        return wrapped

    def _append_no_result(self, recs: list[dict]) -> None:
        self.paths.out.mkdir(parents=True, exist_ok=True)
        with self.paths.no_result.open("a", encoding="utf-8", newline="\n") as f:
            for rec in recs:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def flush_no_result(self) -> None:
        todo = [r for r in dict.fromkeys(self.pending_no_result) if r not in self.no_result]
        self.pending_no_result.clear()
        if not todo:
            return
        at = self._now().isoformat(timespec="seconds")
        self._append_no_result([{"at": at, "race_id": r, "date": race_date(r), "from": "run"} for r in todo])
        self.no_result.update(todo)

    def add_confirmed(self, outcomes: list[tuple[str, str]]) -> None:
        """確かめの取り直しの結果を 1 レース 1 行足す(no_result・stored・cancelled・404。設計 2.1 節の 5)。"""
        at = self._now().isoformat(timespec="seconds")
        self._append_no_result([{"at": at, "race_id": r, "date": race_date(r), "from": "confirm", "outcome": o}
                                for r, o in outcomes])
        self.confirmed.update(r for r, _ in outcomes)

    # --- 印と待ち ---
    def _check_marks(self) -> None:
        if self.paths.ops_blocked.exists():
            raise bf.Stop(9, f"運用の全体の止めの印({self.paths.ops_blocked.name})があるため、その場で終わります")
        if self.paths.stop.exists():
            raise bf.Stop(0, "停止ファイルがあるため終了します(再実行で続きから再開)")
        if self.paths.blocked.exists():
            raise bf.Stop(2, "弾かれた印(phase333_nar_old.blocked)があるため終わります")

    def wait_if_paused(self) -> None:
        """元の物(JRA の開催時間・backfill_nar.stop/pause)は見ない。運用の子の lock か自分の pause の間は、ページを取らずに待つ。"""
        announced = None
        while True:
            self._check_marks()
            held = [p.name for p in self.paths.ops_locks if p.exists()]
            if self.paths.pause.exists():
                held.append(self.paths.pause.name)
            if not held:
                if announced:
                    log.info("待ちを終えて続けます")
                return
            if held != announced:
                log.info("待ち(%s がある間は取らない)", "・".join(held))
                announced = held
            self._sleep(WAIT_STEP)

    def _wait(self, seconds: float) -> None:
        remaining = seconds
        while remaining > 0:
            self._check_marks()
            step = min(WAIT_STEP, remaining)
            self._sleep(step)
            remaining -= step

    def _block(self, reason: str, url: str) -> None:
        """自分の弾かれた印だけを書く(運用の印は書かない)。消すのはユーザー。"""
        self.paths.logs.mkdir(parents=True, exist_ok=True)
        self.paths.blocked.write_text(json.dumps({"at": self._now().isoformat(timespec="seconds"), "reason": reason, "url": url},
                                                 ensure_ascii=False), encoding="utf-8")
        log.error("弾かれた印を書いた: %s %s", reason, url)

    def _missing(self, url: str) -> Exception:
        """404。結果ページなら missing.jsonl に 1 行書いて Missing を返す(1 日 20 件を越えたら Stop)。一覧・カレンダーなら Stop。"""
        m = re.search(r"race_id=(\d{12})", url)
        if not (url.startswith(nar.NAR_RESULT_URL.split("{")[0]) and m):
            return bf.Stop(6, f"レースでないページが無い(HTTP 404)ため終わります: {url}")
        rid = m.group(1)
        now = self._now()
        day = now.date().isoformat()
        if rid not in self.missing:
            self.paths.out.mkdir(parents=True, exist_ok=True)
            with self.paths.missing.open("a", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps({"at": now.isoformat(timespec="seconds"), "race_id": rid, "url": url, "status": 404},
                                   ensure_ascii=False) + "\n")
            self.missing.add(rid)
            self.missing_by_day[day] = self.missing_by_day.get(day, 0) + 1
        log.warning("取れなかった(HTTP 404、一覧に書いて次へ): %s", rid)
        if self.missing_by_day.get(day, 0) > MISSING_PER_DAY:
            return bf.Stop(6, f"404 が今日 {MISSING_PER_DAY} 件を越えたため終わります")
        return Missing(f"race_id={rid}: HTTP 404(取れなかった一覧に書いた)")

    def _fetch(self, url: str):
        """1 ページ。元の http_stop を通さない(logs/site_trouble/ に書かない)。429・503 の 60・120・240 秒は PoliteFetcher の中。"""
        trouble = 0
        while True:
            try:
                return self._with_network_retry(lambda: self.fetcher.get(url))
            except BotBlockedError as exc:
                self._block("403・Bot 対策", url)
                raise bf.Stop(2, f"Bot 対策・403 を検知したため止めます: {url}") from exc
            except requests.HTTPError as exc:
                status = getattr(getattr(exc, "response", None), "status_code", None)
                if status == 429:
                    self._block("429(60・120・240 秒待ってもだめ)", url)
                    raise bf.Stop(2, f"429 が続いたため止めます: {url}") from exc
                if status in bf.SERVER_TROUBLE:
                    trouble += 1
                    log.warning("サイトの一時的な不調(HTTP %s、%d 回目): %s", status, trouble, url)
                    if trouble >= SERVER_TROUBLE_TRIES:
                        raise bf.Stop(7, f"サイトの不調(HTTP {status})が {trouble} 回続いたため終わります: {url}") from exc
                    self._wait(SERVER_TROUBLE_WAIT)
                    self.wait_if_paused()
                    continue
                if status == 404:
                    raise self._missing(url) from exc
                raise bf.Stop(5, f"HTTP エラー({status})のため終わります: {url}") from exc
            except RuntimeError as exc:
                if "request limit" in str(exc):
                    raise bf.Stop(4, "リクエスト上限に達したため止めます") from exc
                raise

    def get(self, url: str, cache: bool, check_pause: bool = True) -> str:
        if cache:
            hit = self.cache.get(url)
            if hit is not None:
                return hit
        if check_pause:
            self.wait_if_paused()
        text = self._fetch(url).text
        if cache:
            self.cache.put_provisional(url, text)
        return text

    def get_bytes(self, url: str) -> bytes:
        self.wait_if_paused()
        return self._fetch(url).content

    def is_complete(self, race_id: str) -> bool:
        """取れなかった一覧(404)と結果なしの一覧のレースは取り直さない(起こし直しのたびに同じページを取りに行かない)。"""
        return race_id in self.missing or race_id in self.no_result or super().is_complete(race_id)

    def refresh_jra_days_daily(self) -> None:  # 時刻では止めない(設計 2 章)。JRA のカレンダーも取らない
        return None


def swap_backfill_constants(paths: Paths) -> None:
    """backfill_nar のモジュールの定数を自分の物に替える(元の wait_if_paused 等が万一呼ばれても運用の印を見ない・書かない)。"""
    bf.DB_PATH = paths.db
    bf.STOP_FILE = paths.stop
    bf.PAUSE_FILE = paths.pause


def open_runner(paths: Paths) -> OldRunner:
    swap_backfill_constants(paths)
    conn = sqlite3.connect(paths.db)
    storage.init_db(conn)
    return OldRunner(conn, paths)


# ---- 期間・印・lock ---------------------------------------------------------------------------------------------
def period_ok(start: str, end: str) -> bool:
    try:
        s, e = date.fromisoformat(start), date.fromisoformat(end)
    except (TypeError, ValueError):
        return False
    return date.fromisoformat(FROM) <= s <= e <= date.fromisoformat(TO)


def refuse_by_marks(paths: Paths, check_done: bool) -> int | None:
    """始めない理由があれば終了コード、無ければ None。"""
    if paths.ops_blocked.exists():
        log.error("運用の全体の止めの印(%s)があるため始めない", paths.ops_blocked.name)
        return 9
    if paths.blocked.exists():
        log.error("弾かれた印(%s)があるため始めない(消すのはユーザー)", paths.blocked.name)
        return 2
    if paths.hold.exists():
        log.error("相談の印(%s)があるため始めない(消すのはユーザー)", paths.hold.name)
        return 11
    if check_done and paths.done.exists():
        log.info("済みの印があるため何もしない")
        return 0
    if paths.stop.exists():
        log.info("停止ファイルがあるため始めない")
        return 0
    return None


def take_lock(paths: Paths, _retry: bool = True) -> bool:
    """PID と時刻を書く。書いたプロセスが居ない lock は取り直す。動いていれば False(nar_bias_live の作法)。"""
    p = paths.lock
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        with p.open("x", encoding="utf-8") as f:
            f.write(json.dumps({"pid": os.getpid(), "at": time.time()}))
        return True
    except FileExistsError:
        pass
    try:
        info = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        info = {}
    pid = info.get("pid")
    if pid is None:
        try:
            if time.time() - p.stat().st_mtime < LOCK_WRITING_SEC:
                return False  # 書きかけ
        except OSError:
            pass
    elif ll.pid_alive(pid):
        return False
    if not _retry:
        return False
    log.warning("古い lock を取り直す(%s)", info)
    p.unlink(missing_ok=True)
    return take_lock(paths, _retry=False)


def release_lock(paths: Paths) -> None:
    try:
        if json.loads(paths.lock.read_text(encoding="utf-8")).get("pid") == os.getpid():
            paths.lock.unlink(missing_ok=True)
    except (OSError, ValueError):
        pass


# ---- 残りの数え(page_cache と DB を読むだけ。外部へ行かない) -----------------------------------------------------
def _cached(conn: sqlite3.Connection, url: str) -> str | None:
    row = conn.execute("SELECT content FROM page_cache WHERE cache_key = ?", (url,)).fetchone()
    return None if row is None else row[0]


def _stored(conn: sqlite3.Connection, rid: str) -> bool:
    """races と entries の行がある(払戻の行だけ 0 でもよい。控えを読み直すだけでサイトへ行かない側。設計 2.1 節の 4)。"""
    if conn.execute("SELECT 1 FROM races WHERE race_id = ?", (rid,)).fetchone() is None:
        return False
    return conn.execute("SELECT 1 FROM entries WHERE race_id = ? LIMIT 1", (rid,)).fetchone() is not None


def _cancelled_cached(conn: sqlite3.Connection, rid: str) -> bool:
    html = _cached(conn, nar.NAR_RESULT_URL.format(race_id=rid))
    if not html:
        return False
    ents = nar.parse_nar_race_result(html, rid)["entries"]
    return bool(ents) and nar.is_cancelled_page(html, ents)


def races_left(conn: sqlite3.Connection, start: str, end: str, listed: set[str]) -> dict:
    """控えのカレンダー・一覧から、残りのレース(設計 2.1 節の 4: 404・結果なしの一覧に無く、レースと出走馬の行も無く、
    中止の控えでもない)。控えを置いた後に保存が落ちたレースは残りに数える。控えが無い月は unknown。"""
    days: set[str] = set()
    unknown_months = []
    for y, m in bf.months(start, end):
        html = _cached(conn, nar.NAR_CALENDAR_URL.format(y=y, m=m))
        if html is None:
            unknown_months.append(f"{y}-{m:02d}")
            continue
        days |= set(re.findall(r"kaisai_date=(\d{8})", html))
    lo, hi = start.replace("-", ""), end.replace("-", "")
    days_sorted = sorted(d for d in days if lo <= d <= hi)
    days_left, left = 0, []
    for d in days_sorted:
        html = _cached(conn, nar.NAR_RACE_LIST_URL.format(date=d))
        if html is None:
            days_left += 1
            continue
        keep, _ = nar.discover_nar_race_ids(html, d)
        day_left = [r for r in keep if r not in listed and not _stored(conn, r) and not _cancelled_cached(conn, r)]
        if day_left:
            days_left += 1
            left += day_left
    return {"days": len(days_sorted), "days_left": days_left, "races_left": left, "unknown_months": unknown_months}


def is_finished(left: dict) -> bool:
    return not left["unknown_months"] and left["days"] > 0 and left["days_left"] == 0 and not left["races_left"]


def is_streak_stop(stop: bf.Stop) -> bool:
    """run_all の「結果なしが 200 件続いた」止まりか(backfill_nar.py 309 行は NarPageError から raise。連続 10 件の失敗は cause 無し)。"""
    return stop.code == 3 and isinstance(stop.__cause__, nar.NarPageError)


class _NoCache:
    """控えを通さない(見本の取得用。読みも書きもしない)。"""

    def get(self, key: str) -> None:
        return None

    def put_provisional(self, key: str, content: str) -> None:
        return None


def site_serves_results(runner: OldRunner, store) -> bool:
    """見本(設計 2.1 節の 5): 保存済みの 1 レース(race_id の小さい順の最初)の結果ページを控えを通さずに取り、nar の保存の判定で
    「取れた」になるか。保存は読み捨ての DB に書く(本物の DB と控えは変えない)。"""
    row = runner.conn.execute("SELECT race_id FROM races r WHERE EXISTS (SELECT 1 FROM entries e WHERE e.race_id = r.race_id) "
                              "ORDER BY race_id LIMIT 1").fetchone()
    if row is None:
        log.error("見本にする保存済みのレースが無い")
        return False
    scratch = sqlite3.connect(":memory:")
    try:
        storage.init_db(scratch)
        out = store(row[0], bf._FetchAdapter(runner), _NoCache(), scratch, known_date=race_date(row[0]))
    except bf.Stop:
        raise
    except Exception:  # noqa: BLE001  (結果なし・404・壊れたページ)
        log.exception("見本のレース %s が取れない", row[0])
        return False
    finally:
        scratch.close()
    log.info("見本のレース %s: %s", row[0], out.get("status"))
    return out.get("status") == "stored"


def confirm_no_result(runner: OldRunner, eligible: set[str], store) -> tuple[str, list[str]] | None:
    """済みの前の確かめ(設計 2.1 節の 5、ユーザー 11/23「1 回だけ取り直す」)。前の回までに一覧に入り、確かめの行が無いレースを
    1 回ずつ取り直す。run_all の外で回す(待ち・lock・印・間隔は runner.get が本取得と同じに見る)。始めと終わりに見本を取り、
    終わりの見本が取れた後に結果の行をまとめて書く。相談の印の理由とレースを返す(無ければ None)。Stop はそのまま上へ。"""
    todo = sorted(eligible - runner.confirmed)
    if not todo:
        return None
    log.info("済みの前の確かめ: 結果なしの一覧の %d レースを 1 回ずつ取り直す", len(todo))
    if not site_serves_results(runner, store):
        return "済みの前の確かめの始めの見本が取れない(サイトの不調の疑い)。確かめの行は書かない", []
    adapter = bf._FetchAdapter(runner)
    outcomes: list[tuple[str, str]] = []
    failed: list[str] = []
    streak = 0
    for rid in todo:
        try:
            out = store(rid, adapter, runner.cache, runner.conn, known_date=race_date(rid))
        except Missing:
            outcomes.append((rid, "404"))
        except nar.NarPageError:
            outcomes.append((rid, "no_result"))
        except bf.Stop:
            raise
        except Exception:  # noqa: BLE001
            log.exception("確かめの取り直しに失敗: race_id=%s", rid)
            failed.append(rid)
            streak += 1
            if streak >= CONFIRM_FAIL_STREAK:
                break
            continue
        else:
            outcomes.append((rid, out["status"]))  # stored か cancelled
            log.info("確かめの取り直しで結果が出た(%s): race_id=%s", out["status"], rid)
        streak = 0
    if not site_serves_results(runner, store):
        return f"済みの前の確かめの終わりの見本が取れない(サイトの不調の疑い)。この回の {len(outcomes)} レースの確かめの行は書かない", []
    runner.add_confirmed(outcomes)
    log.info("確かめの結果: %s", dict(Counter(o for _, o in outcomes)))
    if failed:
        return f"済みの前の確かめで思わぬ失敗 {len(failed)} レース", failed[:50]
    return None


# ---- run(設計 2 章) --------------------------------------------------------------------------------------------
def run(paths: Paths = PATHS, start: str = FROM, end: str = TO, *, make_runner=open_runner, run_all_fn=None,
        left_fn=races_left, disk_free=lambda p: shutil.disk_usage(p).free) -> int:
    if not period_ok(start, end):
        log.error("期間 %s〜%s は %s〜%s の外。始めない", start, end, FROM, TO)
        return 1
    rc = refuse_by_marks(paths, check_done=True)
    if rc is not None:
        return rc
    free = disk_free(paths.root)
    if free < MIN_FREE_BYTES:
        log.error("空きが %.1f GB(20 GB 未満)。始めない(ユーザーに聞く)", free / 1024**3)
        return 1
    if not take_lock(paths):
        log.info("ほかの回が動いている(%s)。何も取らずに終わる", paths.lock.name)
        return 0
    try:
        before = {r["race_id"] for r in read_no_result(paths)}  # 確かめの対象 = 前の回までに一覧に入った分(設計 2.1 節の 5)
        seed_no_result(paths)  # 古いコードの回の結果なし(一覧のファイルが無いときだけ。lock の後。設計 2.1 節の 2)
        runner = make_runner(paths)
        try:
            log.info("開始: run %s〜%s / 間隔 %.1f 秒 / 待つ lock %d 個 / 結果なしの一覧 %d(確かめ済み %d)", start, end, INTERVAL,
                     len(paths.ops_locks), len(runner.no_result), len(runner.confirmed))
            store = nar.fetch_and_store_nar_race
            nar.fetch_and_store_nar_race = runner.noting(store)  # run_all の間だけ(backfill_nar.py 290 行はモジュールの属性を引く)
            try:
                (run_all_fn or bf.run_all)(runner, start, end)
            finally:
                nar.fetch_and_store_nar_race = store
            runner.flush_no_result()
            if (start, end) != (FROM, TO):
                log.info("期間の一部だけなので済みの印は書かない")
                return 0
            left = left_fn(runner.conn, start, end, runner.missing | runner.no_result)
            log.info("残り: 開催日 %d のうち %d 日・レース %d・控えの無い月 %s", left["days"], left["days_left"],
                     len(left["races_left"]), left["unknown_months"])
            if left["races_left"]:  # 回り終えたのに残る = 取ってみて取れなかった(設計 2.1 節の 6)
                write_hold(paths, f"回り終えたのに残り {len(left['races_left'])} レース(取ってみて取れなかった)。取りに行き続けない",
                           left["races_left"][:50])
                return 11
            if not is_finished(left):
                return 0
            held = confirm_no_result(runner, before, store)
            if held:
                write_hold(paths, *held)
                return 11
            waiting = runner.no_result - runner.confirmed
            if waiting:
                log.info("この回に一覧へ入った結果なし %d レースは、次の回で確かめる(間を空ける)", len(waiting))
                return 0
            recheck = dict(Counter(no_result_outcomes(read_no_result(paths)).values()))
            paths.done.write_text(json.dumps({"at": _now().isoformat(timespec="seconds"), "days": left["days"],
                                              "missing": len(runner.missing), "no_result_recheck": recheck},
                                             ensure_ascii=False), encoding="utf-8")
            log.info("済みの印を書いた(結果なしの確かめ %s)", recheck)
            return 0
        except bf.Stop as stop:
            n = len(runner.pending_no_result)
            runner.pending_no_result.clear()  # 止まった回の書いていない結果なしは捨て、次の回で取り直す(設計 2.1 節の 3)
            (log.info if stop.code == 0 else log.error)("%s", stop)
            if is_streak_stop(stop):
                write_hold(paths, f"結果なしが {NO_RESULT_STREAK} 件続いた(サイトの構造変化の疑い)。書いていない {n} 件は一覧に入れない")
                return 11
            return stop.code
        finally:
            runner.conn.close()
    finally:
        release_lock(paths)


# ---- validate(設計 3 章。backfill_nar.validate を写して持つ) ------------------------------------------------------
def pick_validation_races(runner, rng: random.Random) -> tuple[list[tuple[str, str, str]], dict | None]:
    """2020・2021・2022 の学びの側から 10 レースずつ。1 年の中で場は 1 回まで(3 年で場ごとに 2 レース前後)、ばんえいは除く。
    戻り値: [(場, race_id, 日)]・最初に見た土曜の一覧の様子。"""
    hi = VALIDATE_TO.replace("-", "")
    chosen: list[tuple[str, str, str]] = []
    saturday = None
    for y in VALIDATE_YEARS:
        start, end = max(VALIDATE_FROM, f"{y}-01-01"), min(VALIDATE_TO, f"{y}-12-31")
        days = [d for d in runner.nar_days(start, end) if d <= hi]
        rng.shuffle(days)
        got: dict[str, tuple[str, str]] = {}
        for seen, d in enumerate(days):
            if len(got) >= VALIDATE_PER_YEAR or seen >= VALIDATE_DAYS_PER_YEAR:
                break
            html = runner.race_list(d)
            keep, skip = nar.discover_nar_race_ids(html, d)
            if saturday is None and date(int(d[:4]), int(d[4:6]), int(d[6:])).weekday() == 5:
                saturday = {"date": d, "kept_tracks": sorted({r[4:6] for r in keep}), "excluded": skip}
            dist = bf._distance_by_race(html)
            by_track: dict[str, list[str]] = {}
            for rid in keep:
                by_track.setdefault(rid[4:6], []).append(rid)
            tracks = sorted(by_track)
            rng.shuffle(tracks)
            for tr in tracks:
                if len(got) >= VALIDATE_PER_YEAR:
                    break
                if nar.is_banei(tr) or tr in got:
                    continue
                got[tr] = (max(by_track[tr], key=lambda r: dist.get(r, 0)), d)
        chosen += [(tr, rid, d) for tr, (rid, d) in sorted(got.items())]
    return chosen, saturday


def decode_db_page(raw: bytes) -> str:
    """db.netkeiba のレースページの文字コード。今は UTF-8(2026-11-23 に確かめた)、前は EUC-JP。UTF-8 で読めなければ EUC-JP。
    EUC-JP と決め打ちで読むと見出しが化けて「通過」の列が見つからず、照合が 0 頭になる(11/23 の 1 回目の不合格)。"""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("euc-jp", errors="replace")


def validate(runner: OldRunner) -> int:
    chosen, saturday = pick_validation_races(runner, random.Random(VALIDATE_SEED))
    adapter = bf._FetchAdapter(runner)
    results, total, match = [], 0, 0
    for tr, rid, d in chosen:
        iso = f"{d[:4]}-{d[4:6]}-{d[6:]}"
        try:
            out = nar.fetch_and_store_nar_race(rid, adapter, runner.cache, runner.conn, known_date=iso)
        except nar.NarPageError as exc:
            results.append({"race_id": rid, "track": tr, "year": d[:4], "status": "error", "notes": [str(exc)]})
            continue
        ours = {e["horse_number"]: e["passing_order"] for e in storage.get_entries_for_race(runner.conn, rid)}
        db_url = nar.NAR_DB_RACE_URL.format(race_id=rid)
        db_html = runner.cache.get(db_url)
        if db_html is None:
            db_html = decode_db_page(runner.get_bytes(db_url))
            runner.cache.put_provisional(db_url, db_html)
        truth = bf._db_passing(db_html)
        pairs = [(n, ours.get(n), t) for n, t in truth.items() if t]
        ok = sum(1 for _, a, b in pairs if a == b)
        total += len(pairs)
        match += ok
        results.append({"race_id": rid, "track": tr, "year": d[:4], "status": out["status"], "notes": out["notes"],
                        "horses": len(pairs), "match": ok, "mismatch": [(n, a, b) for n, a, b in pairs if a != b]})
        log.info("照合 %s: %d/%d", rid, ok, len(pairs))
    rate = match / total if total else 0.0
    if total == 0:
        log.error("照らす相手のページから通過順を 1 頭も読めていない(ページの形か文字コードが変わった見込み)")
    by_year: dict[str, int] = {}
    for _, _, d in chosen:
        by_year[d[:4]] = by_year.get(d[:4], 0) + 1
    report = {"period": [VALIDATE_FROM, VALIDATE_TO], "races": len(results), "by_year": by_year, "horses": total, "match": match,
              "rate": rate, "passed(>=0.99)": rate >= 0.99, "saturday_list": saturday, "results": results}
    runner.paths.out.mkdir(parents=True, exist_ok=True)
    runner.paths.validation.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    log.info("照合の結果: %d/%d頭 = %.4f(%dレース)→ %s", match, total, rate, len(results), "合格" if rate >= 0.99 else "不合格")
    return 0 if rate >= 0.99 else 10


def run_validate(paths: Paths = PATHS, *, make_runner=open_runner) -> int:
    rc = refuse_by_marks(paths, check_done=False)
    if rc is not None:
        return rc
    if not take_lock(paths):
        log.info("ほかの回が動いている(%s)。何も取らずに終わる", paths.lock.name)
        return 0
    try:
        runner = make_runner(paths)
        try:
            log.info("開始: validate %s〜%s / 間隔 %.1f 秒", VALIDATE_FROM, VALIDATE_TO, INTERVAL)
            return validate(runner)
        except bf.Stop as stop:
            (log.info if stop.code == 0 else log.error)("%s", stop)
            return stop.code
        finally:
            runner.conn.close()
    finally:
        release_lock(paths)


# ---- check(設計 4 章。「ある・ない」と件数だけ。着順・払戻・オッズの値では集計しない) -----------------------------------
def _ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)


def check(paths: Paths = PATHS) -> dict:
    conn = _ro(paths.db)
    try:
        by_track_month: dict[str, dict[str, int]] = {}
        for tr, ym, n in conn.execute("SELECT track_code, substr(date, 1, 7), count(*) FROM races GROUP BY 1, 2 ORDER BY 1, 2"):
            by_track_month.setdefault(tr or "", {})[ym or ""] = n
        no_entries = [r for (r,) in conn.execute(
            "SELECT race_id FROM races r WHERE NOT EXISTS (SELECT 1 FROM entries e WHERE e.race_id = r.race_id)")]
        no_payouts = [r for (r,) in conn.execute(
            "SELECT race_id FROM races r WHERE NOT EXISTS (SELECT 1 FROM payouts p WHERE p.race_id = r.race_id)")]
        filled: dict[str, dict] = {}
        for tr, yr, n, pas, f3, wo, bw in conn.execute(
                "SELECT r.track_code, substr(r.date, 1, 4), count(*), "
                "sum(e.passing_order IS NOT NULL AND e.passing_order != ''), sum(e.final_3f IS NOT NULL), "
                "sum(e.win_odds IS NOT NULL), sum(e.body_weight IS NOT NULL) "
                "FROM entries e JOIN races r ON r.race_id = e.race_id GROUP BY 1, 2 ORDER BY 1, 2"):
            filled.setdefault(tr or "", {})[yr or ""] = {
                "horses": n, "passing_order": pas / n, "final_3f": f3 / n, "win_odds": wo / n, "body_weight": bw / n}
        no_surface_distance = [r for r, tr in conn.execute(
            "SELECT race_id, track_code FROM races WHERE surface IS NULL OR surface = '' OR distance_m IS NULL OR distance_m = 0")
            if not nar.is_banei(tr)]
        prefix = nar.NAR_RESULT_URL.split("{")[0]
        cancelled = 0
        for key, html in conn.execute(
                "SELECT cache_key, content FROM page_cache p WHERE cache_key LIKE ? AND NOT EXISTS "
                "(SELECT 1 FROM races r WHERE r.race_id = substr(p.cache_key, ?))", (prefix + "%", len(prefix) + 1)):
            rid = key[len(prefix):]
            ents = nar.parse_nar_race_result(html, rid)["entries"] if html else []
            if ents and nar.is_cancelled_page(html, ents):
                cancelled += 1
        old_ids = {h for (h,) in conn.execute("SELECT DISTINCT horse_id FROM entries WHERE horse_id IS NOT NULL AND horse_id != ''")}
        # 結果なし(設計 4 章、ユーザー「日・場ごとの数」): 日・場ごとに 結果なしの数 / その日のその場のレース数 と、確かめで取れた数
        outcomes = no_result_outcomes(read_no_result(paths))
        by_day_track: dict[str, dict] = {}
        for rid, outcome in sorted(outcomes.items()):
            g = by_day_track.setdefault(f"{race_date(rid)} {rid[4:6]}", {"card": None, "no_result": 0, "got_on_recheck": 0, "races": {}})
            g["races"][rid[10:]] = outcome
            g["no_result"] += outcome == "no_result"
            g["got_on_recheck"] += outcome in ("stored", "cancelled")
        for key, g in by_day_track.items():
            d = key[:10].replace("-", "")
            html = _cached(conn, nar.NAR_RACE_LIST_URL.format(date=d))
            if html is not None:
                g["card"] = sum(1 for r in nar.discover_nar_race_ids(html, d)[0] if r[4:6] == key[11:])
    finally:
        conn.close()
    cur = _ro(paths.current_db_for_check)
    try:
        cur_ids = {h for (h,) in cur.execute(
            "SELECT DISTINCT e.horse_id FROM entries e JOIN races r ON r.race_id = e.race_id "
            "WHERE r.date >= '2023-10-01' AND e.horse_id IS NOT NULL AND e.horse_id != ''")}
    finally:
        cur.close()

    def lengths(ids: set[str]) -> dict[str, int]:
        out: dict[str, int] = {}
        for h in ids:
            k = f"{len(h)}{'桁の数字' if h.isdigit() else '字(数字以外を含む)'}"
            out[k] = out.get(k, 0) + 1
        return out

    missing = read_missing(paths)
    report = {
        "races_by_track_month": by_track_month,
        "races_without_entries": {"n": len(no_entries), "race_ids": no_entries},
        "races_without_payouts": {"n": len(no_payouts), "race_ids": no_payouts},
        "filled_share_by_track_year": filled,
        "no_surface_or_distance_outside_banei": {"n": len(no_surface_distance), "race_ids": no_surface_distance},
        "cancelled": cancelled,
        "missing_404": {"n": len(missing), "race_ids": [m["race_id"] for m in missing]},
        "no_result": {"n": len(outcomes), "by_outcome": dict(Counter(outcomes.values())), "by_day_track": by_day_track},
        "horse_id": {"old_horses": len(old_ids), "linked_to_current_2023_10_on": len(old_ids & cur_ids),
                     "old_id_form": lengths(old_ids), "current_2023_10_on_id_form": lengths(cur_ids)},
    }
    paths.out.mkdir(parents=True, exist_ok=True)
    paths.check.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return report


# ---- status(読むだけ) ------------------------------------------------------------------------------------------
def status(paths: Paths = PATHS) -> dict:
    outcomes = no_result_outcomes(read_no_result(paths))
    out: dict = {"races": None, "days": None, "days_left": None, "races_left": None, "unknown_months": None,
                 "missing_404": len(read_missing(paths)), "no_result": len(outcomes),
                 "no_result_recheck": dict(Counter(outcomes.values()))}
    if paths.db.exists():
        conn = _ro(paths.db)
        try:
            out["races"] = conn.execute("SELECT count(*) FROM races").fetchone()[0]
            left = races_left(conn, FROM, TO, {m["race_id"] for m in read_missing(paths)} | set(outcomes))
        finally:
            conn.close()
        out.update(days=left["days"], days_left=left["days_left"], races_left=len(left["races_left"]),
                   unknown_months=len(left["unknown_months"]))
    for name in ("done", "blocked", "hold", "stop", "pause", "lock"):
        p = getattr(paths, name)
        out[name] = p.read_text(encoding="utf-8") if p.exists() else None
    out["ops_blocked"] = paths.ops_blocked.exists()
    out["ops_locks_held"] = [p.name for p in paths.ops_locks if p.exists()]
    return out


# ---- 入口 -----------------------------------------------------------------------------------------------------
def _setup_log(paths: Paths) -> None:
    paths.logs.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [logging.FileHandler(paths.log, encoding="utf-8")]
    if sys.stderr is not None:  # pythonw(窓なし)のときはファイルだけ
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", handlers=handlers)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--from", dest="start", default=FROM)
    r.add_argument("--to", dest="end", default=TO)
    sub.add_parser("validate")
    sub.add_parser("check")
    sub.add_parser("status")
    a = ap.parse_args(argv)
    if a.cmd in ("run", "validate"):  # check・status はログを書かない(読むだけ)
        _setup_log(PATHS)
    if a.cmd == "run":
        return run(PATHS, a.start, a.end)
    if a.cmd == "validate":
        return run_validate(PATHS)
    data = check(PATHS) if a.cmd == "check" else status(PATHS)
    if sys.stdout is not None:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
        summary = data if a.cmd == "status" else {k: v for k, v in data.items() if k in ("cancelled", "horse_id")}
        if a.cmd == "check":
            summary["no_result"] = {k: v for k, v in data["no_result"].items() if k != "by_day_track"}
        print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    import no_window  # タスク(pythonw)から黒い窓を出さない

    no_window.install()
    t = time.time()
    code = main()
    log.info("終了コード %d / 所要 %.1f 時間", code, (time.time() - t) / 3600)
    raise SystemExit(code)
    raise SystemExit(code)
