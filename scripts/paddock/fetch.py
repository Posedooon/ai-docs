"""phase201 段 1: パドックアイの馬別動画の取得(設計 reports/phase201_paddock_design.md)。

本体の venv で動かす(Playwright だけを使う)。plan と fetch は前回の cookie(DPAPI の暗号、
data/paddock/session.bin)で入れれば窓を出さずに取る。切れていれば窓を開き、ID とパスワードはユーザーが入れる。
  uv run python scripts/paddock/fetch.py plan  --date 2026-11-01    一覧だけ読んで量を出す
  uv run python scripts/paddock/fetch.py fetch --date 2026-11-01 --max-clips 400
  uv run python scripts/paddock/fetch.py check --date 2026-11-01    手元の DB と照合(通信なし)
  uv run python scripts/paddock/fetch.py fetch --targets reports/phase201_logs/targets_3a.json
      段 3a: 対象の馬の走だけ。夜(config/paddock.json の時間帯)だけ動き、確約と空きで止まる。本数は直近 24 時間で
      cap_per_24h(1,000)本まで。1 本ごとに数え直し、足りなければ古い分が外れるまで待つ(cap_max_wait_min 分まで。
      設計 phase201_nocap_design.md 7 章)。動画は D の置き場(guard.day_dir)。
      --auto-login はタスクの nightly.py だけが渡す(再開はタスクを手で起こす。11/06 ユーザーの決定)。ユーザーが credential.py set で登録した
      ID とパスワードで、起動のときと、途中でログインが切れたと確かめたときに入り直す(設計 phase201_autologin_design.md・
      phase201_nocap_design.md)。拒まれた恐れで止めたときは data/paddock/FETCH_STOP を立て、消すまで取得しない。
      500・502・503・504 だけが続いたときは今夜だけ止め、次の晩に自動で取る(5xx で止めた晩が 3 晩続けば FETCH_STOP。
      前回が落ちて残った fetch.lock は、書いてある PID の処理が死んでいれば fetch.lock.stale.<時刻> へ移して続ける。phase250 R9)。

守ること: 取り置き(中央 2026-01〜09)は拒む。着順と勝ち馬は保存の前に落とす。
cookie と要求ヘッダーはファイル・ログに出さない。止めるには data/paddock/STOP を置く。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import shutil
import sqlite3
import statistics
import struct
import sys
import time
import unicodedata
from collections import Counter, deque
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
from keiba_ai.fetcher import RateLimiter, is_net_failure  # noqa: E402
from paddock import credential, guard  # noqa: E402

BASE = "https://paddock-ai.jra-van.jp"
HOST = "paddock-ai.jra-van.jp"
SSO = "https://app.jra-van.jp/sso/"
SSO_HOST = "app.jra-van.jp"
DATA = ROOT / "data" / "paddock"
LOGS = ROOT / "reports" / "phase201_logs"
UA_TAG = "keiba-ai-research/0.1 (personal, non-commercial)"  # cli.DEFAULT_USER_AGENT と同じ
HOLDOUT = ("20260101", "20260930")  # 取り置き 中央 2026-01〜09(research_policy 14.7)
DROP_KEYS = {"rank", "winner_horse_name"}
MIN_FREE_BYTES = 10 * 1024**3
SERVER_STATUS = frozenset({500, 502, 503, 504})  # サイトの一時的な不調(phase250 R9: 続けば今夜だけ止め、次の晩に自動)
RETRY_STATUS = {429} | SERVER_STATUS
MAX_TRIES = 3
SERVER_STOP_NIGHTS = 3  # 5xx で今夜だけ止めた晩がこれだけ暦の上で続いたら FETCH_STOP(phase250 R9)
STALE_LOCK_SLACK_SEC = 1.0  # 処理の起きた時刻が lock の更新時刻よりこれ以上後なら、PID を使い回した別の処理とみなす


StopFetch = guard.Stop  # 取得を止める(理由をそのまま人に見せる)
MIN_MP4_BYTES = 100_000
FETCH_STOP = "FETCH_STOP"  # 段 3a: 拒まれた恐れで自動で立てる取得の止めの印(関節の推定は止めない。設計 phase201_nocap_design.md D2b)


class AuthStop(StopFetch):
    """401・403(ログインが切れたか拒まれた)。段 3a はログインが切れたと確かめられたときだけ入り直す。"""


class RefusedStop(StopFetch):
    """429 が続いた(5xx に 429 が 1 回でも混ざった物も。量の制限の恐れ)。段 3a は取得の止めの印を立てる。"""


class ServerStop(StopFetch):
    """500・502・503・504 だけが続いた(サイトの一時的な不調)。今夜だけ止め、印は立てない(phase250 R9)。"""


def _stop_kind(e: Exception) -> dict:
    for cls, kind in ((AuthStop, "auth"), (RefusedStop, "refused"), (ServerStop, "server")):
        if isinstance(e, cls):
            return {"stop_kind": kind}
    return {}


def _dispose(r) -> None:
    """Playwright の応答の本体を放す(呼ばないと context を閉じるまでメモリに残り、上限なしの晩で約 19GB になる)。"""
    if r is not None and hasattr(r, "dispose"):
        try:
            r.dispose()
        except Exception:  # noqa: BLE001  放せなくても取得は続ける
            pass


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def ymd(s: str) -> str:
    """2026-11-01 / 20261101 → 20261101。"""
    d = s.replace("-", "")
    if len(d) != 8 or not d.isdigit():
        raise ValueError(f"日付は YYYY-MM-DD か YYYYMMDD: {s!r}")
    return d


def check_dates(d_from: str, d_to: str) -> None:
    """取り置きにかかる範囲は、一覧の要求も含めて拒む。"""
    if not (d_to < HOLDOUT[0] or d_from > HOLDOUT[1]):
        raise ValueError(f"取り置き {HOLDOUT[0]}〜{HOLDOUT[1]} にかかる: {d_from}〜{d_to}")


def scrub(obj):
    """着順・勝ち馬を落とす(入れ子も)。"""
    if isinstance(obj, dict):
        return {k: scrub(v) for k, v in obj.items() if k not in DROP_KEYS}
    if isinstance(obj, list):
        return [scrub(v) for v in obj]
    return obj


def _retry_after(headers: dict, attempt: int) -> float:
    v = (headers or {}).get("retry-after", "")
    return max(float(v), 30.0) if v.isdigit() else 30.0 * 2**attempt


class Client:
    """1 本ずつ、間を 3 秒以上空けて読む。request は Playwright の APIRequestContext(テストでは偽物)。"""

    def __init__(self, request, data: Path = DATA, limiter: RateLimiter | None = None,
                 sleep=time.sleep, free_bytes=None, guard_fn=None) -> None:
        self.request = request
        self.data = data
        self.limiter = limiter or RateLimiter(min_interval=3.0)
        self.sleep = sleep
        self.free_bytes = free_bytes or (lambda: shutil.disk_usage(self.data).free)
        self.guard_fn = guard_fn or (lambda: None)  # 段 3a: 時間帯・確約・空き(guard.check)
        self.codes: Counter = Counter()

    def get(self, path: str, headers: dict | None = None):
        """200 は応答、404 は None。401・403 と、429・5xx が 3 回続いたときは StopFetch。
        3 回とも 500・502・503・504 なら ServerStop、429 が 1 回でも混ざれば RefusedStop(phase250 R9)。"""
        seen: list[int] = []
        for attempt in range(MAX_TRIES):
            self.guard_fn()
            if (self.data / "STOP").exists():
                raise StopFetch("data/paddock/STOP がある")
            if self.free_bytes() < MIN_FREE_BYTES:
                raise StopFetch("空きが 10GB 未満")
            self.limiter.wait(HOST)
            r = self.request.get(BASE + path, timeout=60_000, headers=headers)
            self.codes[r.status] += 1
            seen.append(r.status)
            if r.status == 200:
                return r
            _dispose(r)
            if r.status == 404:
                return None
            if r.status in (401, 403):
                raise AuthStop(f"{r.status}: ログインが切れたか拒まれた(login をやり直す)")
            if r.status in RETRY_STATUS and attempt < MAX_TRIES - 1:
                self.sleep(_retry_after(r.headers, attempt))
                continue
            break
        if r.status in RETRY_STATUS:
            if all(s in SERVER_STATUS for s in seen):
                raise ServerStop(f"{r.status}: {path} が続けて失敗")
            raise RefusedStop(f"{r.status}: {path} が続けて失敗")
        raise StopFetch(f"{r.status}: {path} が続けて失敗")


def load_manifest(data: Path = DATA) -> dict[tuple[str, str], dict]:
    p = data / "manifest.jsonl"
    rows: dict[tuple[str, str], dict] = {}
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                rows[(r["race_id"], r["horse_number"])] = r
    return rows


def _final(row: dict) -> bool:
    """取り直さない行。動画の場所が分かっていて取れなかった物は、次の実行で取り直す。"""
    return row["status"] in ("ok", "not_found", "bad_url") or (row["status"] == "no_movie" and "url" not in row)


def ok_times(done: dict, now_: datetime, hours: int = 24) -> list[datetime]:
    """manifest の ok の時刻のうち直近 hours 時間の物。読めない時刻は今として数える(多めに数える側)。"""
    since = now_ - timedelta(hours=hours)
    out = []
    for r in done.values():
        if r.get("status") != "ok":
            continue
        try:
            t = datetime.fromisoformat(r["at"])
        except (KeyError, TypeError, ValueError):
            t = now_
        if t.tzinfo is not None:  # 書き手はローカルの naive。念のためそろえる
            t = t.astimezone().replace(tzinfo=None)
        if t > since:
            out.append(t)
    return out


def recent_ok(data: Path, now_: datetime, hours: int = 24) -> int:
    """直近 24 時間に取れた本数(手動の起動が重なっても上限を越えないように、manifest の時刻で数える)。"""
    return len(ok_times(load_manifest(data), now_, hours))


class Quota:
    """段 3a の上限(設計 phase201_nocap_design.md 7 章): 直近 hours 時間に取れた本数を 1 本ごとに数え直す。

    cap に達していれば、古い分が外れるまで待つ(前の晩と同じ速さで外れていくので、毎晩ほぼ cap 本取れて交互にならず、
    どの 24 時間でも cap を越えない)。待ちが max_wait_min 分を越える、または時間帯の終わり(minutes_left)を越えるなら、
    待たずに止める理由を返す。
    """

    def __init__(self, cap: int, times, clock=datetime.now, sleep=time.sleep, max_wait_min: float = 0,
                 minutes_left=None, hours: int = 24) -> None:
        self.cap, self.clock, self.sleep, self.hours = cap, clock, sleep, hours
        self.max_wait, self.minutes_left, self.span = max_wait_min * 60, minutes_left, timedelta(hours=hours)
        self.times = deque(sorted(times))

    def _trim(self, t: datetime) -> None:
        while self.times and self.times[0] <= t - self.span:
            self.times.popleft()

    def before_clip(self) -> str | None:
        """取ってよければ None(要るだけ待ってから)。やめるなら理由。"""
        t = self.clock()
        self._trim(t)
        if len(self.times) < self.cap:
            return None
        free_at = self.times[len(self.times) - self.cap] + self.span
        wait = (free_at - t).total_seconds() + 1
        left = self.minutes_left(t) * 60 if self.minutes_left else float("inf")
        if wait > self.max_wait or wait >= left:
            return f"上限 {self.hours} 時間で {self.cap} 本(次に取れるのは {free_at:%m/%d %H:%M} ごろから)"
        self.sleep(wait)
        self._trim(self.clock())
        return None

    def add(self) -> None:
        self.times.append(self.clock())


def _check_mp4(v, body: bytes, url: str) -> None:
    """動画でない応答(ログイン画面が 200 で返る場合など)は取り直さずに止める。"""
    ctype = (v.headers or {}).get("content-type", "")
    if "video/mp4" not in ctype or len(body) < MIN_MP4_BYTES or body[4:8] != b"ftyp":
        raise StopFetch(f"動画でない応答({ctype or '種類なし'}・{len(body)} バイト): {url}")


def _append(p: Path, row: dict) -> None:
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def list_races(client: Client, d: str) -> list[str]:
    check_dates(d, d)
    ids: list[str] = []
    page = 1
    while True:
        r = client.get(f"/api/races?from={d}&to={d}&page={page}&per_page=40")
        if r is None:
            break
        j = r.json()
        _dispose(r)
        ids += [it["race_id"] for it in j.get("items", [])]
        if page * j.get("per_page", 40) >= j.get("total", 0):
            break
        page += 1
    return ids


def _movie_path(url: str | None) -> str | None:
    """同じサイトの /movies/ だけを許す。"""
    if not url:
        return None
    if url.startswith(BASE):
        url = url[len(BASE):]
    return url if url.startswith("/movies/") else None


def fetch_day(client: Client, d: str, max_clips: int, data: Path = DATA, only: set | None = None,
              raw: Path | None = None, quota: Quota | None = None) -> dict:
    """1 日分を取る。取れた物は manifest で飛ばすので、止めても続きから取れる。

    only を渡すと、その (race_id, 馬番) だけを取る(段 3a)。日を取り終えたとき、見つからなかった対象は not_found。
    raw は動画の置き場(既定は data/raw/日付)。quota は段 3a の直近 24 時間の上限(動画のある馬の前に数え直す)。
    """
    check_dates(d, d)
    out = raw or (data / "raw" / d)
    out.mkdir(parents=True, exist_ok=True)
    done = load_manifest(data)
    clips = 0
    try:
        race_ids = list_races(client, d)
        if only is not None:
            race_ids = [r for r in race_ids if any(k[0] == r for k in only)]
        for rid in race_ids:
            check_dates(rid[:8], rid[:8])
            rp = out / f"{rid}.json"
            if rp.exists():
                race = json.loads(rp.read_text(encoding="utf-8"))
            else:
                r = client.get(f"/api/races/{rid}")
                if r is None:
                    continue
                race = scrub(r.json())
                _dispose(r)
                rp.write_text(json.dumps(race, ensure_ascii=False, indent=1), encoding="utf-8")
            for h in race.get("racing_horse_list", []):
                nn = h["horse_number"]
                if only is not None and (rid, nn) not in only:
                    continue
                if (rid, nn) in done and _final(done[(rid, nn)]):
                    continue
                if clips >= max_clips:
                    return {"races": len(race_ids), "clips": clips, "stopped": f"上限 {max_clips} 本"}
                if quota is not None and h.get("movie_display_flag"):
                    why = quota.before_clip()
                    if why:
                        return {"races": len(race_ids), "clips": clips, "stopped": why}
                row = {"race_id": rid, "horse_number": nn, "horse_name": h.get("horse_name"),
                       "anomaly_name": h.get("anomaly_name", ""), "at": now()}
                if not h.get("movie_display_flag"):
                    row["status"] = "no_movie"
                else:
                    m = client.get(f"/api/races/{rid}/horses/{nn}/movie")
                    raw_url = m.json().get("url") if m is not None else None
                    _dispose(m)
                    url = _movie_path(raw_url)
                    if url is None:
                        row["status"] = "bad_url" if raw_url else "no_movie"
                    else:
                        # サイトの再生画面と同じく、レースの画面を Referer にする(無いと 404。11/03 に確認)
                        v = client.get(url, headers={"Referer": f"{BASE}/races/{rid}/horses"})
                        if v is None:
                            row.update(status="no_movie", url=url)
                        else:
                            try:
                                body = v.body()
                                _check_mp4(v, body, url)
                            finally:
                                _dispose(v)
                            f = out / f"{rid}_{nn}.mp4"
                            part = f.with_name(f.name + ".part")  # 書きかけを残さない(名前を変えてから manifest)
                            part.write_bytes(body)  # 書き込みの失敗(D が外れた等)はそのまま止まる
                            os.replace(part, f)
                            row.update(status="ok", url=url, bytes=len(body),
                                       sha256=hashlib.sha256(body).hexdigest(), file=f.name)
                            clips += 1
                            if quota is not None:
                                quota.add()
                _append(data / "manifest.jsonl", row)
                done[(rid, nn)] = row
        for rid, nn in sorted(only or ()):
            if (rid, nn) not in done:
                row = {"race_id": rid, "horse_number": nn, "at": now(), "status": "not_found"}
                _append(data / "manifest.jsonl", row)
                done[(rid, nn)] = row
    except StopFetch as e:
        return {"clips": clips, "stopped": str(e), **_stop_kind(e)}
    except ValueError:  # 取り置きにかかる日・レースは外へ(拒む)
        raise
    except Exception as e:  # noqa: BLE001  通信の切れ・タイムアウトなど。文には要求の記録が付きうるので型の名前だけ
        if is_net_failure(e):  # 通信の不調(名前解決・接続断・タイムアウト)。run_targets が数えずに待って続ける(phase225)
            return {"clips": clips, "stopped": f"通信の不調 {type(e).__name__}", "stop_kind": "net"}
        return {"clips": clips, "stopped": f"例外 {type(e).__name__}", "stop_kind": "error"}
    return {"races": len(race_ids), "clips": clips, "stopped": None}


def day_order(days, seed: int | None) -> list[str]:
    """取る日の順。seed が無ければ古い順(段 3a)。あれば乱数で混ぜる(段 3b: 欠けが年の終わりに寄らないように)。"""
    out = sorted(days)
    if seed is not None:
        random.Random(seed).shuffle(out)
    return out


def fetch_targets(client: Client, targets: list[dict], cap: int | None, data: Path = DATA, cfg: dict | None = None,
                  clock=datetime.now, sleep=None, order_seed: int | None = None) -> dict:
    """段 3a: 対象の走を日付の古い順に取る(order_seed があれば日の順を混ぜる。段 3b)。

    上限は直近 24 時間に取れた本数で、1 本ごとに数え直す(Quota、設計 phase201_nocap_design.md 7 章。
    cfg の cap_max_wait_min 分までは古い分が外れるのを待つ)。cap が None なら上限なし。
    """
    by_date: dict[str, set] = {}
    for t in targets:
        by_date.setdefault(t["pid"][:8], set()).add((t["pid"], t["nn"]))
    done = load_manifest(data)
    quota = None
    if cap is not None:
        win = (cfg or {}).get("window")
        quota = Quota(cap, ok_times(done, clock()), clock=clock, sleep=sleep or client.sleep,
                      max_wait_min=(cfg or {}).get("cap_max_wait_min", 0),
                      minutes_left=(lambda t: guard.minutes_left(t, win)) if win else None)
    total = 0
    for d in day_order(by_date, order_seed):
        keys = by_date[d]
        if all(k in done and _final(done[k]) for k in keys):
            continue
        if quota is not None:
            why = quota.before_clip()
            if why:
                return {"clips": total, "stopped": why}
        res = fetch_day(client, d, float("inf"), data=data, only=keys, raw=guard.day_dir("raw", d, cfg, data),
                        quota=quota)
        total += res.get("clips", 0)
        if res.get("stopped"):
            return {"clips": total, "stopped": res["stopped"], "last_date": d,
                    **({"stop_kind": res["stop_kind"]} if res.get("stop_kind") else {})}
    return {"clips": total, "stopped": None}


def hold_fetch(data: Path, why: str) -> None:
    """取得の止めの印を立てる(次の晩から要求を出さずに止まる。ユーザーが確かめて消す)。"""
    data.mkdir(parents=True, exist_ok=True)
    (data / FETCH_STOP).write_text(json.dumps({"at": now(), "why": why}, ensure_ascii=False), encoding="utf-8")


def night_of(t: datetime):
    """取得の晩の日付。時間帯(21:30〜07:30)が日をまたぐので正午で区切る(0:30 の起動は前の日の晩)。"""
    return (t - timedelta(hours=12)).date()


def server_stop_nights(runs: Path, tonight, name: str | None = None) -> int:
    """今夜の前の晩から暦の上で続けて、5xx で今夜だけ止めた晩の数(phase250 R9)。晩ごとに最後の回(runs.jsonl の
    server_stop)で見る。取得の止めの印を立てた晩(server_hold)で数えるのをやめる(ユーザーが印を消した後は 1 晩目から)。
    name は段の対象のファイルの名前(runs.jsonl の targets)。無ければ対象の取得の回(date が targets)を全部。読めない行は飛ばす。"""
    if not runs.exists():
        return 0
    last: dict = {}
    for line in runs.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            r = json.loads(line)
            if not isinstance(r, dict) or (r.get("targets") != name if name else r.get("date") != "targets"):
                continue
            last[night_of(datetime.fromisoformat(str(r.get("started"))))] = r  # 追記の順なので晩の最後の回が残る
        except ValueError:
            continue
    n, d = 0, tonight - timedelta(days=1)
    while d in last and last[d].get("server_stop") and not last[d].get("server_hold"):
        n, d = n + 1, d - timedelta(days=1)
    return n


def _relogin_refusal(n: int, since_clips: int, fresh_at: float | None, t: float, cfg: dict) -> str | None:
    """入り直さずに止める理由(無ければ None)。fresh_at は直近の新しいログインの時刻(cookie を戻しただけなら None)。"""
    if n >= cfg.get("relogin_max", 3):
        return f"入り直しが {n} 回に達した"
    if fresh_at is not None:
        if t - fresh_at < cfg.get("relogin_min_session_min", 15) * 60:
            return f"直近のログインから {cfg.get('relogin_min_session_min', 15)} 分たたずに 401・403"
        if since_clips < cfg.get("relogin_min_clips", 10):
            return f"直近のログインの後に {since_clips} 本しか取れずに 401・403"
    return None


def run_targets(client: Client, targets: list[dict], cfg: dict, relogin=None, data: Path = DATA,
                fresh_at: float | None = None, clock=time.monotonic, sleep=time.sleep, order_seed: int | None = None,
                runs_name: str | None = None, wall=datetime.now) -> dict:
    """段 3a の本体(設計 phase201_nocap_design.md D2)。401・403 で止まったら relogin で確かめ、切れていたときだけ入り直して続ける。

    relogin はタスクの --auto-login のときだけ渡す。返すのは "still"(ログインは生きている)・"background"・"auto"・"failed"。
    ログインが生きている 401・403、入った直後の 401・403、回数の上限、429 の連続では止めて、取得の止めの印を立てる。
    500・502・503・504 だけの連続は今夜だけ止め、印は立てない(次の晩に自動で取る)。その晩が SERVER_STOP_NIGHTS 晩続いたら
    印を立てる(runs.jsonl の server_stop で数える。runs_name は runs.jsonl の targets、wall は今夜を決める時計。phase250 R9)。
    通信の不調(名前解決の失敗・接続断・タイムアウト、is_net_failure)は errors・streak に数えず、error_wait_sec(60)秒あけて
    上限なしで続ける(窓の終わり・STOP・FETCH_STOP で止まる。phase225)。それ以外の例外は error_retries(3)回・error_streak_max まで。
    """
    total, since_clips, relogins, errors, streak, net_waits = 0, 0, [], [], 0, 0
    while True:
        res = fetch_targets(client, targets, cfg["cap_per_24h"], data=data, cfg=cfg, order_seed=order_seed)
        total += res.get("clips", 0)
        since_clips += res.get("clips", 0)
        kind = res.pop("stop_kind", None)
        if kind == "net":
            if (data / FETCH_STOP).exists():
                res["stopped"] += f"(data/paddock/{FETCH_STOP} がある)"
                break
            net_waits += 1
            print(f"通信の不調({net_waits} 回目)。{cfg.get('error_wait_sec', 60)} 秒あけて続ける(数えない)", flush=True)
            sleep(cfg.get("error_wait_sec", 60))
            continue
        if kind == "error":
            # 1 本も取れないまま続く失敗は、切断に見える量の制限の恐れ(11/06 reviewer)。error_streak_max 回で今夜は止める
            streak = streak + 1 if res.get("clips", 0) == 0 else 1
            limit = cfg.get("error_streak_max", 3)
            if len(errors) < cfg.get("error_retries", 3) and streak <= limit:
                errors.append({"at": now(), "what": res["stopped"]})
                sleep(cfg.get("error_wait_sec", 60))
                continue
            if streak > limit:
                res["stopped"] += f"(1 本も取れないまま通信の失敗が {streak} 回続いた)"
        if kind == "server":  # サイトの一時的な不調(phase250 R9)。今夜はここで止め、次の晩のタスクが自動で取る
            n = 1 + server_stop_nights(data / "runs.jsonl", night_of(wall()), runs_name)
            res["server_stop"] = n  # runs.jsonl に残り、次の晩の数えに使う
            if relogin is not None and n >= SERVER_STOP_NIGHTS:
                hold_fetch(data, f"{res['stopped']}: 5xx で止めた晩が {n} 晩続いた")
                res["server_hold"] = True
                res["stopped"] += f"(5xx で止めた晩が {n} 晩続いたので取得の止めの印を立てた)"
            else:
                res["stopped"] += f"(サイトの一時的な不調。今夜は止め、次の晩に自動で取る。{n} 晩目)"
            break
        if kind == "refused" and relogin is not None:
            hold_fetch(data, res["stopped"])
            res["stopped"] += "(取得の止めの印を立てた)"
        if kind != "auth" or relogin is None:
            break
        why = _relogin_refusal(len(relogins), since_clips, fresh_at, clock(), cfg)
        if why is None:
            how = relogin()
            relogins.append({"at": now(), "after": res["stopped"][:3], "how": how})
            if how == "still":
                why = "ログインは生きているのに 401・403(量の制限の恐れ)"
            elif how == "refused":
                why = "ログインの確かめの API が 200・401・403 以外(量の制限・メンテナンスの恐れ)"
            elif how == "failed":
                res["stopped"] += "→ 入り直しに失敗"
                break
            else:
                fresh_at, since_clips = clock(), 0
                continue
        hold_fetch(data, f"{res['stopped']}: {why}")
        res["stopped"] += f"→ 入り直さずに止めた({why}。取得の止めの印を立てた)"
        break
    res["clips"] = total
    if relogins:
        res["relogins"] = relogins
    if errors:
        res["errors"] = errors
    if net_waits:
        res["net_waits"] = net_waits  # 朝の確認(runs.jsonl)に出る。多ければ拒まれていないかを確かめる(reviewer v1.1 4)
    return res


def probe_mp4(path: Path) -> tuple[float, int, int]:
    """mp4 の moov から長さ(秒)と映像の幅・高さを読む(ffprobe が無いので)。"""
    b = path.read_bytes()
    dur: float | None = None
    wh = (0, 0)

    def walk(lo: int, hi: int) -> None:
        nonlocal dur, wh
        i = lo
        while i + 8 <= hi:
            size, typ = struct.unpack(">I4s", b[i:i + 8])
            hdr = 8
            if size == 1:
                size, hdr = struct.unpack(">Q", b[i + 8:i + 16])[0], 16
            elif size == 0:
                size = hi - i
            if size < hdr:
                return
            body = b[i + hdr:i + size]
            if typ in (b"moov", b"trak"):
                walk(i + hdr, i + size)
            elif typ == b"mvhd":
                ts, d = struct.unpack(">IQ", body[20:32]) if body[0] == 1 else struct.unpack(">II", body[12:20])
                dur = d / ts if ts else None
            elif typ == b"tkhd":
                w, h = struct.unpack(">II", body[-8:])
                if w and h:
                    wh = (w >> 16, h >> 16)
            i += size

    walk(0, len(b))
    if dur is None:
        raise ValueError(f"mvhd が無い: {path.name}")
    return dur, wh[0], wh[1]


def _norm(s: str | None) -> str:
    return unicodedata.normalize("NFKC", s or "").replace(" ", "")


def check_day(d: str, data: Path = DATA, db: Path | None = None) -> dict:
    """段 1 の合格(設計 4 章 a〜e)。DB からは馬番と馬名だけを読む(着順・オッズとはつながない)。"""
    if db is None:
        from keiba_ai.sources import central_db
        db = central_db("display").path
    out = data / "raw" / d
    races = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(out.glob("*.json"))}
    rows = [r for r in load_manifest(data).values() if r["race_id"][:8] == d]
    iso = f"{d[:4]}-{d[4:6]}-{d[6:]}"
    c = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        db_races = c.execute("SELECT race_id, track_code FROM races WHERE date = ?", (iso,)).fetchall()
        mismatch: list[str] = []
        denom = scratched = 0
        for rid, race in races.items():
            hit = [x for x, t in db_races if t == rid[8:10] and x[-2:] == rid[10:12]]
            if len(hit) != 1:
                mismatch.append(f"{rid}: DB のレースが {len(hit)} 件")
                continue
            dbh = dict(c.execute("SELECT horse_number, horse_name FROM entries WHERE race_id = ?",
                                 (hit[0],)).fetchall())
            api = {int(h["horse_number"]): h for h in race.get("racing_horse_list", [])}
            if set(dbh) != set(api):
                mismatch.append(f"{rid}: 馬番が違う DB {sorted(dbh)} / API {sorted(api)}")
            for n in sorted(set(dbh) & set(api)):
                if _norm(dbh[n]) != _norm(api[n].get("horse_name")):
                    mismatch.append(f"{rid}_{n:02d}: 馬名 {dbh[n]} / {api[n].get('horse_name')}")
            for n in dbh:
                name = (api.get(n) or {}).get("anomaly_name") or ""
                if "取消" in name or "除外" in name:
                    scratched += 1
                else:
                    denom += 1
    finally:
        c.close()
    ok = [r for r in rows if r.get("status") == "ok"]
    durs, bad = [], []
    for r in ok:
        dur, w, h = probe_mp4(out / r["file"])
        durs.append(dur)
        if not (5 <= dur <= 20 and (w, h) == (1280, 720)):
            bad.append(f"{r['file']}: {dur:.1f} 秒 {w}x{h}")
    dup = sum(v for v in Counter(r["sha256"] for r in ok).values() if v > 1)
    codes: Counter = Counter()
    runs_p = data / "runs.jsonl"
    if runs_p.exists():
        for line in runs_p.read_text(encoding="utf-8").splitlines():
            run = json.loads(line)
            if run.get("date") == d:
                codes.update({int(k): v for k, v in run.get("codes", {}).items()})
    rate = len(ok) / denom if denom else 0.0
    res = {
        "date": d, "db": db.name, "races_api": len(races), "races_db": len(db_races),
        "denominator": denom, "scratched": scratched, "ok": len(ok), "rate": round(rate, 4),
        "status_counts": dict(Counter(r["status"] for r in rows)),
        "mismatch": mismatch[:20], "n_mismatch": len(mismatch), "codes": dict(codes),
        "bad_files": bad[:20], "n_bad": len(bad), "dup_sha256": dup,
        "duration_s": ({"min": round(min(durs), 2), "median": round(statistics.median(durs), 2),
                        "max": round(max(durs), 2)} if durs else None),
    }
    res["pass"] = {
        "a_rate_99": rate >= 0.99,
        "b_match_100": not mismatch and len(races) == len(db_races),
        "c_no_403_429": codes[401] + codes[403] + codes[429] == 0,
        "d_files": not bad and bool(ok),
        "e_no_dup": dup == 0,
    }
    return res


def _user_agent(p) -> str:
    """普通の Chrome の UA にこのプロジェクトの印を足す(ログインと取得で同じにする)。"""
    b = p.chromium.launch(headless=True)
    try:
        v = b.version
    finally:
        b.close()
    return ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
            f"Chrome/{v} Safari/537.36 {UA_TAG}")


def _no_password_saving(profile: Path) -> None:
    """プロファイルでパスワードの保存を切る(Chromium の Preferences)。"""
    pref = profile / "Default" / "Preferences"
    pref.parent.mkdir(parents=True, exist_ok=True)
    d = json.loads(pref.read_text(encoding="utf-8")) if pref.exists() else {}
    d["credentials_enable_service"] = False
    d.setdefault("profile", {})["password_manager_enabled"] = False
    pref.write_text(json.dumps(d), encoding="utf-8")


def _context(p, headless: bool):
    profile = DATA / "profile"
    _no_password_saving(profile)
    return p.chromium.launch_persistent_context(str(profile), headless=headless, user_agent=_user_agent(p))


def _dpapi(data: bytes, protect: bool) -> bytes:
    """Windows の DPAPI(このユーザー・この PC でだけ戻せる暗号)。"""
    return credential.dpapi(data, protect)


def _save_cookies(ctx) -> None:
    """jra-van.jp の cookie を DPAPI の暗号で残す(ログインの cookie は窓を閉じると消える種類のため。11/03)。"""
    cookies = [c for c in ctx.cookies() if c["domain"].lstrip(".").endswith("jra-van.jp")]
    (DATA / "session.bin").write_bytes(_dpapi(json.dumps(cookies).encode(), protect=True))


def _restore_cookies(ctx) -> bool:
    p = DATA / "session.bin"
    if not p.exists():
        return False
    try:
        ctx.add_cookies(json.loads(_dpapi(p.read_bytes(), protect=False)))
    except (OSError, ValueError):
        return False
    return True


def _api_status(ctx, limiter: RateLimiter) -> int:
    limiter.wait(HOST)
    r = ctx.request.get(BASE + "/api/date-range")
    st = r.status
    _dispose(r)
    return st


def _logged_in(ctx, limiter: RateLimiter) -> bool:
    return _api_status(ctx, limiter) == 200


def _wait_login(ctx, limiter: RateLimiter, wait_min: float = 10, clock=time.monotonic, sleep=time.sleep) -> None:
    """窓でユーザーのログインを待つ。待つ間は URL だけを見て、API はパドックアイに戻ったとき(30 秒に 1 回まで)と 5 分ごとだけ。"""
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.goto(BASE + "/")
    print(f"開いた窓でログインしてください(ID とパスワードはご自身で入れる)。最長 {wait_min:.0f} 分待ちます。", flush=True)
    start = clock()
    last_api = start
    while True:
        back = page.url.startswith(BASE) and "/login" not in page.url
        t = clock()
        if (back and t - last_api >= 30) or t - last_api >= 300:
            last_api = t
            if _logged_in(ctx, limiter):
                return
        if t - start > wait_min * 60:
            raise StopFetch(f"{wait_min:.0f} 分でログインを確かめられなかった")
        sleep(5)


def _sso_fields(page):
    """JRA-VAN の SSO の欄(ID・パスワード・送る画像)。行き先か形が違えば None(入れない)。"""
    form = page.locator("form[action$='/sso/WSAlLgn0002.do']")
    fields = (form.locator("input[type=text][name=login_id]"), form.locator("input[type=password][name=login_password]"),
              form.get_by_alt_text("ログインして次へ進む", exact=True))
    if not page.url.startswith(SSO) or form.count() != 1 or any(f.count() != 1 for f in fields):
        return None
    return fields


def _submit_login(ctx, limiter: RateLimiter, login_id: str, password: str) -> str | None:
    """裏で /login/ → JRA-VAN の SSO の欄に入れて送る。入ったら None、だめなら理由(値は含めない)。"""
    page = ctx.new_page()
    try:
        limiter.wait(HOST)
        page.goto(BASE + "/login/", wait_until="networkidle", timeout=60_000)
        btn = page.get_by_role("button", name="ログイン", exact=True)
        if btn.count() != 1:
            return "パドックアイのログインのボタンが 1 つでない"
        limiter.wait(HOST)
        btn.click()
        page.wait_for_load_state("networkidle", timeout=60_000)
        fields = _sso_fields(page)
        if fields is None:
            return "JRA-VAN のログインの画面の形が違う"
        fields[0].fill(login_id)
        fields[1].fill(password)
        limiter.wait(SSO_HOST)
        fields[2].click()
        page.wait_for_load_state("networkidle", timeout=60_000)
    finally:
        page.close()
    return None if _logged_in(ctx, limiter) else "送った後も API が 200 にならない"


def _auto_login(ctx, limiter: RateLimiter, store=credential, submit=_submit_login) -> bool:
    """登録の ID とパスワードで 1 回だけ試す。送る前に印を書き、200 を確かめたときだけ消す(鍵がかかるのを防ぐ)。"""
    why = store.blocked()
    if why is not None:
        print(f"自動ログインは試さない(前の失敗の印: {why}。credential.py set でやり直す)。", flush=True)
        return False
    cred = store.load()
    if cred is None:
        print("自動ログインの登録が無いか戻せない。", flush=True)
        return False
    store.mark("試行の途中で終わった(成功を確かめる前)")
    try:
        why = submit(ctx, limiter, *cred)
    except Exception as e:  # 元の文には入れた値が混ざりうるので型の名前だけ
        why = f"例外 {type(e).__name__}"
    if why is not None:
        store.mark(why)
        print(f"自動ログインに失敗: {why}。以後は試さない。", flush=True)
        return False
    store.clear_mark()
    return True


def _relogin(ctx, limiter: RateLimiter, auto=None) -> str:
    """途中の 401・403 の後(タスクの --auto-login のときだけ)。設計 phase201_nocap_design.md D2。

    まず何もせずに API を 1 回見て、200 なら "still"(ログイン切れではない。入り直さない)。
    401・403(ログアウト)のときだけ、裏でサイトを開いて確かめ("background")、だめなら登録の ID で 1 回("auto"・"failed")。
    API が 200・401・403 以外(429・5xx など)なら "refused"(量の制限・メンテナンスの恐れ。ID は送らない)。
    """
    auto = auto or _auto_login
    try:
        st = _api_status(ctx, limiter)
        if st == 200:
            return "still"
        if st not in (401, 403):
            return "refused"
        page = ctx.new_page()
        try:
            limiter.wait(HOST)
            page.goto(BASE + "/", wait_until="networkidle", timeout=60_000)
        finally:
            page.close()
        st = _api_status(ctx, limiter)
        if st == 200:
            _save_cookies(ctx)
            return "background"
        if st not in (401, 403):
            return "refused"
    except Exception as e:  # 通信の失敗は入り直しの失敗に数える(値は出さない)
        print(f"入り直しの確かめで例外 {type(e).__name__}", flush=True)
        return "failed"
    if not auto(ctx, limiter):
        return "failed"
    _save_cookies(ctx)
    return "auto"


@contextmanager
def _session(p, limiter: RateLimiter, auto_login: bool = False, wait_min: float = 10, info: dict | None = None):
    """ログイン済みの context を渡す。前回の cookie で入れれば窓を出さず、切れていれば(--auto-login なら登録で 1 回試し)窓でログインを頼む。"""
    info = {} if info is None else info
    ctx = _context(p, headless=True)
    try:
        ok = _restore_cookies(ctx) and _logged_in(ctx, limiter)
        info["login"] = "cookie"
        if not ok:
            # 窓を出す前に、裏でサイトを開いて JRA-VAN 側の印で入り直せるか試す(外から動かすとき用)
            page = ctx.new_page()
            page.goto(BASE + "/", wait_until="networkidle", timeout=60_000)
            ok = _logged_in(ctx, limiter)
            page.close()
            info["login"] = "background"
        if not ok and auto_login:
            ok = _auto_login(ctx, limiter)
            info["login"] = "auto" if ok else "auto_failed"
    except BaseException:
        ctx.close()
        raise
    if not ok:
        ctx.close()
        ctx = _context(p, headless=False)
    try:
        if not ok:
            _wait_login(ctx, limiter, wait_min)
            info["login"] = "window"
        info["login_at"] = now()
        _save_cookies(ctx)
        print("ログインを確かめた。", flush=True)
        yield ctx
        _save_cookies(ctx)
    finally:
        ctx.close()


def cmd_plan(args) -> int:
    from playwright.sync_api import sync_playwright

    d = ymd(args.date)
    check_dates(d, d)
    limiter = RateLimiter(min_interval=3.0)
    with sync_playwright() as p, _session(p, limiter) as ctx:
        ids = list_races(Client(ctx.request, limiter=limiter), d)
    est = len(ids) * 15
    print(json.dumps({"date": d, "races": len(ids), "clips_est": est,
                      "minutes_est": round((len(ids) + 2 * est) * 3 / 60),
                      "gb_est": round(est * 5.4 / 1024, 1)}, ensure_ascii=False))
    return 0


_K32 = None


def _proc(pid: int) -> tuple[bool, float | None]:
    """(動いているか, 処理の起きた時刻の epoch 秒)。OpenProcess・GetExitCodeProcess・GetProcessTimes(部品は足さない)。
    その番号の処理が無い(ERROR_INVALID_PARAMETER)か終わっていれば動いていない。分からなければ動いている側(lock を移さない)。"""
    global _K32
    if os.name != "nt":
        return True, None
    import ctypes
    from ctypes import wintypes

    if _K32 is None:  # 共有の ctypes.windll には型を付けない(guard.pid_alive などが使う)
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        k.OpenProcess.restype = wintypes.HANDLE
        k.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        k.GetExitCodeProcess.restype = wintypes.BOOL
        k.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
        k.GetProcessTimes.restype = wintypes.BOOL
        k.CloseHandle.argtypes = (wintypes.HANDLE,)
        k.CloseHandle.restype = wintypes.BOOL
        _K32 = k
    k = _K32
    h = k.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ctypes.get_last_error() != 87, None  # 87 = その番号の処理は無い。5(権限が無い)などは動いている側
    try:
        code = wintypes.DWORD()
        if not k.GetExitCodeProcess(h, ctypes.byref(code)):
            return True, None
        if code.value != 259:  # 259 = STILL_ACTIVE
            return False, None
        ft = [wintypes.FILETIME() for _ in range(4)]
        if not k.GetProcessTimes(h, *(ctypes.byref(x) for x in ft)):
            return True, None
        return True, ((ft[0].dwHighDateTime << 32) | ft[0].dwLowDateTime) / 1e7 - 11644473600
    finally:
        k.CloseHandle(h)


def _stale_lock(p: Path, proc=None) -> tuple[str, str] | None:
    """持ち主の死んだ lock なら (中身, 理由)。PID が無い・読めない・持ち主が動いている(分からない)なら None(今のまま止める)。
    PID の処理が動いていても、起きた時刻が lock の更新時刻より後なら PID を使い回した別の処理(phase250 R9)。"""
    try:
        text = p.read_text(encoding="utf-8")
        mtime = p.stat().st_mtime
        pid = int(text.split()[0])
    except (OSError, ValueError, IndexError):
        return None
    if pid <= 0:
        return None
    alive, started = (proc or _proc)(pid)
    if not alive:
        return text, f"pid {pid} は動いていない"
    if started is not None and started > mtime + STALE_LOCK_SLACK_SEC:
        return text, f"pid {pid} は lock の後に起きた別の処理"
    return None


def _move_stale(p: Path, text: str) -> Path | None:
    """p を p.stale.<時刻> へ移す。移した中身が見た物と違えば(その間に別の取得が新しい lock を作った)戻して None。"""
    dst = p.with_name(f"{p.name}.stale.{datetime.now():%Y%m%d%H%M%S}")
    if dst.exists():
        return None
    try:
        os.rename(p, dst)
    except OSError:
        return None
    try:
        same = dst.read_text(encoding="utf-8") == text
    except OSError:
        same = False
    if not same:
        try:
            os.rename(dst, p)
        except OSError:
            pass
        return None
    return dst


def _lock(data: Path | None = None, info: dict | None = None, proc=None) -> Path:
    """data/paddock/fetch.lock を取る(中身は「PID 時刻」)。残っていれば、持ち主が死んでいるときだけ移して取り直す
    (移した名前と理由は info の stale_lock から runs.jsonl へ。PID が無い・持ち主が動いているなら今のまま止める。phase250 R9)。"""
    p = (data or DATA) / "fetch.lock"
    for _ in range(2):
        try:
            fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            stale = _stale_lock(p, proc)
            moved = _move_stale(p, stale[0]) if stale else None
            if moved is None:
                raise StopFetch(f"{p} がある(別の取得が動いているか、前回が落ちた。確かめて消す)") from None
            print(f"持ち主の死んだ {p.name} を {moved.name} へ移して続ける({stale[1]})", flush=True)
            if info is not None:
                info["stale_lock"] = {"moved_to": moved.name, "why": stale[1]}
            continue
        os.write(fd, f"{os.getpid()} {now()}".encode())
        os.close(fd)
        return p
    raise StopFetch(f"{p} がある(移した後にも別の取得が取った。確かめて消す)")


def cmd_fetch(args) -> int:
    from playwright.sync_api import sync_playwright

    targets, cfg, order_seed, tag = None, None, None, {}
    if args.targets:  # 段 3a: 夜だけ・24 時間の上限・確約と空きで止まる
        cfg = guard.ops()
        tj = json.loads(Path(args.targets).read_text(encoding="utf-8"))
        targets, order_seed = tj["clips"], tj.get("order_seed")
        tag = {"targets": Path(args.targets).name}
        for t in targets:
            check_dates(t["pid"][:8], t["pid"][:8])
        if args.cap is not None:  # 段 3b: config より下げるだけ(上げない)
            if not (type(args.cap) is int and args.cap > 0):
                raise SystemExit("--cap は 1 以上の数")
            base = cfg.get("cap_per_24h")
            cfg = {**cfg, "cap_per_24h": args.cap if base is None else min(base, args.cap)}
        d = "targets"
        guard.lower_priority()
    else:
        d = ymd(args.date)
        check_dates(d, d)
    DATA.mkdir(parents=True, exist_ok=True)
    started, res, client, info = now(), {}, None, {}
    lock = None
    try:
        wait_min = 10.0
        if cfg is not None:
            guard.check(cfg)
            cap = cfg.get("cap_per_24h", "無い")  # 書き違いで黙って上限なしに戻らない(設計 7 章)
            if not (cap is None or (type(cap) is int and cap > 0)):
                raise StopFetch(f"config/paddock.json の cap_per_24h が正しくない({cap!r}。1 以上の数か null)")
            held = DATA / FETCH_STOP
            if held.exists():  # 拒まれた恐れで前に止めた(D2b)。要求を 1 回も出さない
                raise StopFetch(f"data/paddock/{FETCH_STOP} がある({held.read_text(encoding='utf-8')[:200]})。確かめて消す")
            wait_min = min(cfg.get("login_wait_min", 10), guard.minutes_left(datetime.now(), cfg["window"]))
        lock = _lock(info=info)
        limiter = RateLimiter(min_interval=3.0)
        with sync_playwright() as p, _session(p, limiter, args.auto_login, wait_min, info) as ctx:
            client = Client(ctx.request, limiter=limiter,
                            guard_fn=(lambda: guard.check(cfg)) if cfg is not None else None)
            if targets is not None:
                fresh = time.monotonic() if info.get("login") != "cookie" else None  # cookie を戻しただけは新しいログインに数えない
                res = run_targets(client, targets, cfg, fresh_at=fresh, order_seed=order_seed, runs_name=tag.get("targets"),
                                  relogin=(lambda: _relogin(ctx, limiter)) if args.auto_login else None)
            else:
                res = fetch_day(client, d, args.max_clips)
    except StopFetch as e:
        res = {"stopped": str(e)}
    except ValueError:  # 取り置きにかかる日は外へ(拒む)
        raise
    except Exception as e:  # noqa: BLE001  ログイン中の通信の失敗など。記録は残す(文には要求の記録が付きうるので型の名前だけ)
        res = {**res, "stopped": f"例外 {type(e).__name__}"}
    finally:
        if lock is not None:
            lock.unlink(missing_ok=True)
        run = {"date": d, **tag, "started": started, "ended": now(), **info,
               "codes": {str(k): v for k, v in (client.codes if client else {}).items()}, **res}
        _append(DATA / "runs.jsonl", run)
        print(json.dumps(run, ensure_ascii=False))
    stopped = res.get("stopped")
    return 0 if not stopped or stopped.startswith("上限") or stopped.startswith("時間帯") else 1


def cmd_check(args) -> int:
    d = ymd(args.date)
    res = check_day(d)
    LOGS.mkdir(parents=True, exist_ok=True)
    (LOGS / f"stage1_check_{d}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if all(res["pass"].values()) else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("plan", "fetch", "check"):
        sp = sub.add_parser(name)
        if name == "fetch":
            g = sp.add_mutually_exclusive_group(required=True)
            g.add_argument("--date")
            g.add_argument("--targets", help="段 3a の対象(reports/phase201_logs/targets_3a.json)")
            sp.add_argument("--max-clips", type=int, default=400)
            sp.add_argument("--cap", type=int, help="段 3b: 直近 24 時間の上限を config より下げる(上げない)")
            sp.add_argument("--auto-login", action="store_true",
                            help="タスクの nightly.py だけが渡す。登録の ID とパスワードで、起動のときと途中で切れたときに入り直す")
        else:
            sp.add_argument("--date", required=True)
    args = ap.parse_args(argv)
    return {"plan": cmd_plan, "fetch": cmd_fetch, "check": cmd_check}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
