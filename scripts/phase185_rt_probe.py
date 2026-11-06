"""phase185: 締切の直前のオッズは配信されているか(JV-Link 0B31・JRA 公式のページの試し)。設計 reports/phase185_rt_odds_probe_design.md v1.2。

使い方(当日に会話から手で 1 回ずつ。起動の前にユーザーの承認):
  python scripts/phase185_rt_probe.py plan   --date 2026-11-07   2 レースを規則で選ぶ(JV-Link・JRA は呼ばない)
  python scripts/phase185_rt_probe.py stage0 --date 2026-11-07   朝に 0B31 と JRA 公式のページを各 1 回だけ(応答の形)
  python scripts/phase185_rt_probe.py run    --date 2026-11-07   0B31 は P − 8 〜 P + 0 分の毎分 20 秒、JRA は P − 5 〜 P − 1 分の毎分 45 秒
  python scripts/phase185_rt_probe.py report --date 2026-11-07   2 章の判定(0B31 と JRA を別々に)

守り(0B31): 1 日 20 回まで、呼び出しの間は 30 秒以上、窓の間は jvlink.lock を持つ、調教の取得の枠の後 15 分に窓を重ねない、
lock・JV-Link を使う他のプロセスがあれば 0B31 を呼ばない。
守り(JRA): 1 日 12 回まで、予想の経路と同じ PoliteFetcher(robots・間隔 3 秒・再送なし)、送り先は www.jra.go.jp だけ、
運用の停止のファイル・403・429・503・Bot 対策の文言・robots の不許可でその日の JRA の側を止める。
STOP(data/rt_probe/STOP)は両方を止める。片方の恒久的な失敗は、その側だけを止める。
要約に書くのは時刻・区分・rc・件数・票数の合計だけ(オッズの値・結果は書かない)。生の応答は data/rt_probe/<日>/ だけ。
"""
from __future__ import annotations

import argparse
import contextlib
import json
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import jra_live  # noqa: E402
import live_launcher  # noqa: E402
from jvodds import fetch, o1  # noqa: E402
from keiba_ai.odds import BET_TYPE_WIN  # noqa: E402

SPEC = "0B31"
SOURCES = ("0B31", "jra")
JST = fetch.JST
RAW_DIR = ROOT / "data" / "rt_probe"
STOP = RAW_DIR / "STOP"
LOCK = fetch.LOCK
LOGS = ROOT / "reports" / "phase185_logs"
POST_FROM, POST_TO = "12:15", "13:45"
OFFSETS = tuple(range(-8, 1))  # 発走の何分前に呼ぶか(P − 8 〜 P + 0)
CALL_SEC = 20
WIN_BEFORE, WIN_AFTER = 9, 1  # 窓 [P − 9, P + 1](lock を持つ間)
DAY_CAP = 20
MIN_GAP_SEC = 30
STAGE0_FROM, STAGE0_TO = "08:15", "10:45"
N_RACES = 2
CONFLICT_PARTS = ("jvodds/fetch", "fetch_o2", "jvhist", "training/daily")  # JV-Link を使う物(trial_launcher の待ちは除く)
JRA_OFFSETS = tuple(range(-5, 0))  # P − 5 〜 P − 1
JRA_SEC = 45
JRA_DAY_CAP = 12
JRA_PROC_REQUESTS = 40
JRA_HOST = "www.jra.go.jp"
JRA_STOP_REASONS = ("stop_file", "jra_breaker", "jra_http_", "jra_bot_block", "jra_error:RobotsDisallowedError",
                    "jra_error:HTTPError", "jra_error:JraGuardError")
JRA_MIN_WIN = 2  # ok は「単勝・複勝のページを読めて、現在の時刻があり、単勝の値が 2 頭以上」
JRA_STAGE0_TRIES = 3  # JRA の段 0 は、一時的な失敗のときだけ 3 回まで
CLOSE_BEFORE = timedelta(minutes=1)  # 即PAT の締切は発走 1 分前(JRA 公式、impasse_review D6)
JUDGE_OFFSETS = range(-5, -1)  # 判定に使う呼び出し(P − 5 〜 P − 2、どちらの側も締切の前)


def plan_path(day: str) -> Path:
    return LOGS / f"plan_{day}.json"


def calls_path(day: str) -> Path:
    return LOGS / f"calls_{day}.jsonl"


def at(day: str, hhmm: str) -> datetime:
    return datetime.fromisoformat(f"{day}T{hhmm}:00").replace(tzinfo=JST)


def read_calls(day: str) -> list[dict]:
    p = calls_path(day)
    rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []
    return [r | {"source": r.get("source", SPEC)} for r in rows]


def append_call(day: str, row: dict) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    with calls_path(day).open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def inside_raw(p: Path) -> None:
    if RAW_DIR.resolve() not in p.resolve().parents:
        raise SystemExit(f"書き先が data/rt_probe の外: {p}")


# ---- 計画 ---------------------------------------------------------------------------
def window(post: datetime) -> tuple[datetime, datetime]:
    return post - timedelta(minutes=WIN_BEFORE), post + timedelta(minutes=WIN_AFTER)


def hits_slot(post: datetime, slots=fetch.TRAINING_SLOTS) -> bool:
    lo, hi = window(post)
    for s in slots:
        t = at(post.date().isoformat(), s)
        if lo < t + timedelta(minutes=fetch.SLOT_GUARD_MIN) and t < hi:
            return True
    return False


def select_races(posts: dict[str, str], day: str, slots=fetch.TRAINING_SLOTS) -> list[dict]:
    """発走 12:15〜13:45 を時刻の順に見て、最初の 1 レースと、場が違い窓が重ならない次の 1 レース。"""
    cands = []
    for rid, iso in posts.items():
        if len(rid) != 12 or rid[4:6] not in fetch.JRA_TRACKS or not iso:
            continue
        p = datetime.fromisoformat(iso)
        if at(day, POST_FROM) <= p <= at(day, POST_TO) and p.date().isoformat() == day and not hits_slot(p, slots):
            cands.append((p, rid))
    out: list[dict] = []
    for p, rid in sorted(cands):
        if out:
            prev = datetime.fromisoformat(out[-1]["post"])
            if rid[4:6] == out[-1]["race_id"][4:6] or window(p)[0] < window(prev)[1]:
                continue
        out.append({"race_id": rid, "post": p.isoformat(), "key": o1.rt_key(rid, day)})
        if len(out) == N_RACES:
            break
    return out


def conflicts(cmdlines: list[str] | None, lock: Path | None = None) -> list[str]:
    """0B31 を始めてはいけない理由(空なら始めてよい)。プロセスが読めなければ始めない側。"""
    out = []
    lock = lock or LOCK
    if lock.exists():
        out.append(f"lock がある: {lock}")
    if cmdlines is None:
        out.append("python のプロセスが読めない")
    else:
        for c in cmdlines:
            n = c.replace("\\", "/")
            if "phase185_rt_probe" not in n and any(k in n for k in CONFLICT_PARTS):
                out.append(f"JV-Link を使うプロセス: {c[:120]}")
    return out


# ---- 0B31 の呼び出し ------------------------------------------------------------------
def run_ps(key: str, raw: Path, summary: Path, spec: str = SPEC, run=subprocess.run) -> dict:
    inside_raw(raw)
    inside_raw(summary)
    raw.parent.mkdir(parents=True, exist_ok=True)
    cmd = [fetch.PS32, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(fetch.PS_SCRIPT),
           "-Key", key, "-RawPath", str(raw), "-SummaryPath", str(summary), "-DataSpec", spec]
    run(cmd, capture_output=True, text=True, timeout=120)
    if not summary.exists():
        return {"exception": "summary が無い(PowerShell が落ちた)"}
    return json.loads(summary.read_text(encoding="utf-8"))


def summarize(raw: Path, post: datetime) -> dict:
    """応答の区分・中間の発表時刻・票数だけ(オッズの値は読まない)。"""
    if not raw.exists():
        return {"records": 0}
    kinds, ann, sold = Counter(), [], {}
    for line in raw.read_text(encoding="cp932", errors="replace").splitlines():
        if "\t" not in line:
            continue
        rec = line.split("\t", 1)[1]
        try:
            r = o1.parse_o1(rec)
        except o1.ParseError:
            kinds["bad"] += 1
            continue
        kinds[r.data_kind] += 1
        if r.data_kind == "1" and r.announced_at:
            ann.append(r.announced_at)
            sold[r.announced_at] = r.win_sold
    ann = sorted(set(ann))
    latest = ann[-1] if ann else None
    return {"records": sum(kinds.values()), "kinds": dict(kinds), "announced_last5": [a[11:16] for a in ann[-5:]],
            "latest": latest, "latest_minus_post_min": round((datetime.fromisoformat(latest) - post).total_seconds() / 60, 1) if latest else None,
            "win_sold_latest": sold.get(latest)}


def n_calls(day: str, source: str = SPEC) -> int:
    return sum(1 for r in read_calls(day) if r["source"] == source)


def classify(s: dict) -> str:
    if s.get("exception") or s.get("init_rc") != 0:
        return "stop"
    rc = s.get("open_rc")
    if rc == 0:
        return "ok"
    if rc in fetch.OPEN_TEMP or rc in fetch.NO_DATA:
        return "retry_next_minute"
    return "stop"


def one_call(day: str, race: dict, offset: int | None, stage: str, now=lambda: datetime.now(JST), run=subprocess.run) -> dict:
    if n_calls(day, SPEC) >= DAY_CAP:
        raise SystemExit(f"0B31 は 1 日 {DAY_CAP} 回の上限に達した")
    t = now()
    stem = f"{race['race_id']}_{stage}_{'' if offset is None else f'm{-offset}'}_{t:%H%M%S}"
    raw, summ = RAW_DIR / day / f"{stem}.txt", RAW_DIR / day / f"{stem}.summary.json"
    s = run_ps(race["key"], raw, summ, run=run)
    post = datetime.fromisoformat(race["post"])
    row = {"source": SPEC, "stage": stage, "race_id": race["race_id"], "key": race["key"], "post": race["post"], "offset": offset,
           "called_at": t.isoformat(timespec="seconds"), "sec_to_close": round((post - CLOSE_BEFORE - t).total_seconds()),
           "init_rc": s.get("init_rc"), "open_rc": s.get("open_rc"),
           "read_rc": s.get("read_rc"), "exception": s.get("exception"), "raw": raw.relative_to(RAW_DIR).as_posix()} | summarize(raw, post)
    row["class"] = classify(row)
    append_call(day, row)
    return row


# ---- JRA 公式のページの呼び出し(設計 6 章) ------------------------------------------------
class JraGuardError(Exception):
    """送り先・回数の守りで送らなかった。"""


class GuardedFetcher:
    """PoliteFetcher を包む: 送り先を www.jra.go.jp に限る、POST を数える、単勝・複勝のページの生の HTML を残す。"""

    def __init__(self, inner, raw: Path, budget: int):
        self.inner, self.raw, self.budget, self.posts = inner, raw, budget, 0

    def post(self, url: str, data: dict):
        if urlsplit(url).scheme != "https" or urlsplit(url).hostname != JRA_HOST:
            raise JraGuardError(f"送り先が {JRA_HOST} ではない: {url}")
        if self.posts >= self.budget:
            raise JraGuardError("1 回の呼び出しの POST の上限")
        tanpuku = str(data.get("cname", "")).startswith("pw151ou")
        if tanpuku:
            inside_raw(self.raw)  # 送る前に書き先を確かめる
        self.posts += 1
        resp = self.inner.post(url, data)
        if tanpuku and not self.raw.exists():
            self.raw.parent.mkdir(parents=True, exist_ok=True)
            self.raw.write_bytes(resp.content)
        return resp


class Jra:
    """JRA の側(1 プロセスに 1 つ。遮断器とトップ・一覧の使い回しを持つ)。fetch はテストで差し替える。"""

    def __init__(self, fetch_snapshot=None):
        self.pf = None
        self.breaker = None
        self.fetch_snapshot = fetch_snapshot or self._fetch_snapshot

    def _fetch_snapshot(self, race_id: str, race_date: str, fetcher, now: datetime):
        import requests

        from keiba_ai import jra_odds
        from keiba_ai.cli import DEFAULT_USER_AGENT
        from keiba_ai.fetcher import PoliteFetcher, RateLimiter, RobotsChecker

        if self.pf is None:
            session = requests.Session()
            self.pf = PoliteFetcher(user_agent=DEFAULT_USER_AGENT, rate_limiter=RateLimiter(min_interval=3.0),
                                    robots_checker=RobotsChecker(session=session), session=session, timeout=15.0,
                                    max_retries=0, max_requests_per_day=JRA_PROC_REQUESTS,
                                    net_max_wait=0)  # 設計どおり再送なし(phase225 の通信の不調の取り直しをこの試しには使わない)
            self.breaker = jra_odds.JraBreaker()
        fetcher.inner = self.pf
        return jra_odds.fetch_jra_snapshot(race_id, race_date, fetcher, breaker=self.breaker, now=now)


def jra_stopped(t: datetime) -> bool:
    from keiba_ai.odds_fetcher import odds_capture_stopped
    return odds_capture_stopped(t)


def classify_jra(row: dict) -> str:
    if row.get("status") == "interim" and row.get("as_of") and row.get("n_win", 0) >= JRA_MIN_WIN:
        return "ok"
    reason = row.get("reason") or ""
    return "stop" if any(reason.startswith(k) for k in JRA_STOP_REASONS) else "retry_next_minute"


def jra_call(day: str, race: dict, offset: int | None, stage: str, jra: Jra, now=lambda: datetime.now(JST)) -> dict:
    if n_calls(day, "jra") >= JRA_DAY_CAP:
        raise SystemExit(f"JRA は 1 日 {JRA_DAY_CAP} 回の上限に達した")
    t = now()
    stem = f"{race['race_id']}_{stage}_{'' if offset is None else f'm{-offset}'}_{t:%H%M%S}"
    raw = RAW_DIR / day / "jra" / f"{stem}.html"
    inside_raw(raw)
    gf = GuardedFetcher(None, raw, budget=3)
    if jra_stopped(t):
        status, reason, as_of, n_win = None, "stop_file", None, 0
    else:
        snap = jra.fetch_snapshot(race["race_id"], day, gf, t)
        status, reason, as_of = snap.status.value, snap.reason, snap.odds_as_of
        n_win = sum(1 for q in snap.quotes if q.bet_type == BET_TYPE_WIN and q.usable)
    got = now()
    post = datetime.fromisoformat(race["post"])
    a = datetime.fromisoformat(as_of) if as_of else None
    row = {"source": "jra", "stage": stage, "race_id": race["race_id"], "post": race["post"], "offset": offset,
           "called_at": t.isoformat(timespec="seconds"), "received_at": got.isoformat(timespec="seconds"),
           "sec_to_close": round((post - CLOSE_BEFORE - t).total_seconds()), "status": status, "reason": reason, "as_of": as_of,
           "latest_minus_post_min": round((a - post).total_seconds() / 60, 1) if a else None,
           "lag_sec": round((got - a).total_seconds()) if a else None, "n_win": n_win, "posts": gf.posts,
           "raw": raw.relative_to(RAW_DIR).as_posix() if raw.exists() else None}
    row["class"] = classify_jra(row)
    append_call(day, row)
    return row


# ---- 1 レースの窓 ---------------------------------------------------------------------
def sleep_until(t: datetime, now, sleep) -> None:
    d = (t - now()).total_seconds()
    if d > 0:
        sleep(d)


def schedule(post: datetime, sides: set[str]) -> list[tuple[datetime, str, int]]:
    ev = []
    if SPEC in sides:
        ev += [(post + timedelta(minutes=o, seconds=CALL_SEC), SPEC, o) for o in OFFSETS]
    if "jra" in sides:
        ev += [(post + timedelta(minutes=o, seconds=JRA_SEC), "jra", o) for o in JRA_OFFSETS]
    return sorted(ev)


def run_race(day: str, race: dict, sides: set[str] | None = None, now=lambda: datetime.now(JST), sleep=time.sleep,
             run=subprocess.run, cmdlines=live_launcher.python_cmdlines, jra: Jra | None = None) -> list[dict]:
    """sides は呼ぶ側の集合(その日の間、恒久的な失敗で止めた側を取り除く。呼び出し側と共有する)。"""
    sides = set(SOURCES) if sides is None else sides
    post = datetime.fromisoformat(race["post"])
    sleep_until(window(post)[0], now, sleep)
    if STOP.exists():
        raise SystemExit("STOP がある")
    use = set(sides)
    if SPEC in use:
        why = conflicts(cmdlines())
        if why:
            use.discard(SPEC)  # このレースでは 0B31 を呼ばない(JRA は続ける)
            print("0B31 を呼ばない: " + " / ".join(why), file=sys.stderr)
    if not use:
        raise SystemExit("呼べる側が無い")
    jra = jra or Jra()
    rows, last = [], None
    with fetch.Lock(LOCK) if SPEC in use else contextlib.nullcontext():
        for target, src, off in schedule(post, use):
            if src not in sides:
                continue  # 恒久的な失敗で止めた側
            if now() > target + timedelta(seconds=40):
                continue  # その分を過ぎた(遅れて始まった)。呼び直さない
            sleep_until(target, now, sleep)
            if src == SPEC and last is not None and (now() - last).total_seconds() < MIN_GAP_SEC:
                sleep(MIN_GAP_SEC - (now() - last).total_seconds())
            if STOP.exists():
                raise SystemExit("STOP がある")
            if src == SPEC:
                last = now()
                row = one_call(day, race, off, "run", now=now, run=run)
            else:
                row = jra_call(day, race, off, "run", jra, now=now)
            rows.append(row)
            if row["class"] == "stop":
                sides.discard(src)
                print(f"{src} を止めた: {row.get('init_rc')} {row.get('open_rc')} {row.get('exception') or row.get('reason')}", file=sys.stderr)
                if not sides:
                    raise SystemExit("両方の側が恒久的な失敗で止まった")
    return rows


# ---- 判定 ---------------------------------------------------------------------------
def judge_race(rows: list[dict]) -> dict:
    """1 レース・1 つの側の判定(設計 6.1、取る前に固定)。
    判定に使うのは P − 5 〜 P − 2 の本番の呼び出し(どちらの側も締切 = 発走 1 分前より前)。
    成立: その中の ok の呼び出しのどれかが P − 5 〜 P − 2 の発表を返した。
    不成立: ok が 2 回以上あり、どれも P − 6 より新しくない。判定しない: それ以外(ok が足りない)。"""
    run_rows = [r for r in rows if r["stage"] == "run"]
    judged = [r for r in run_rows if r["offset"] in JUDGE_OFFSETS]
    ok = [r for r in judged if r["class"] == "ok" and r.get("latest_minus_post_min") is not None]
    if any(-5 <= r["latest_minus_post_min"] <= -2 for r in ok):
        verdict = "成立"
    elif len(ok) >= 2:
        verdict = "不成立"
    else:
        verdict = "判定しない"
    seq = [r["latest_minus_post_min"] for r in sorted(ok, key=lambda r: r["offset"])]
    p1 = [r["offset"] for r in run_rows if r.get("latest_minus_post_min") is not None and r["latest_minus_post_min"] > -2]
    return {"verdict": verdict, "n_calls": len(run_rows), "judged": len(judged), "judged_ok": len(ok),
            "failed": sum(1 for r in run_rows if r["class"] != "ok"),
            "every_minute": len(seq) >= 2 and all(b - a == 1 for a, b in zip(seq, seq[1:])),  # 副(記述)
            "latest_by_offset": {str(r["offset"]): r.get("latest_minus_post_min") for r in run_rows},
            "sec_to_close_by_offset": {str(r["offset"]): r.get("sec_to_close") for r in run_rows},
            "win_sold_by_offset": {str(r["offset"]): r.get("win_sold_latest") for r in run_rows if "win_sold_latest" in r},
            "lag_sec_by_offset": {str(r["offset"]): r.get("lag_sec") for r in run_rows if "lag_sec" in r},
            "first_offset_with_p1": min(p1) if p1 else None}


NONE_WORDING = {SPEC: "JV-Link では、今回の 2 レースで 6 分前より新しい発表を確認できない(即PAT の画面は確かめていない)",
                "jra": "JRA 公式のページでは、今回の 2 レースで 6 分前より新しいオッズを確認できない(即PAT の画面は確かめていない)"}


def overall_of(vs: list[str], src: str) -> str:
    if len(vs) == N_RACES and all(v == "成立" for v in vs):
        return "あり(2 レースとも、締切の前に 6 分前より新しい発表が返った)"
    if len(vs) == N_RACES and all(v == "不成立" for v in vs):
        return NONE_WORDING[src]
    if "成立" in vs and "不成立" in vs:
        return "確認できない(2 レースで食い違った)"
    if "成立" in vs:
        return "一部(1 レースだけ成立、もう 1 レースは判定しない)"
    return "確認できない"


def judge(rows: list[dict]) -> dict:
    out = {}
    for src in SOURCES:
        by: dict[str, list[dict]] = {}
        for r in rows:
            if r.get("source", SPEC) == src:
                by.setdefault(r["race_id"], []).append(r)
        races = {rid: judge_race(v) for rid, v in by.items() if any(x["stage"] == "run" for x in v)}
        out[src] = {"overall": overall_of([v["verdict"] for v in races.values()], src), "races": races}
    return out


# ---- コマンド ------------------------------------------------------------------------
def cmd_plan(day: str) -> None:
    posts = jra_live.post_times(day)
    races = select_races(posts, day)
    why = conflicts(live_launcher.python_cmdlines())
    obj = {"date": day, "n_posts": len(posts), "races": races, "conflicts_at_plan": why,
           "windows": [[w.isoformat() for w in window(datetime.fromisoformat(r["post"]))] for r in races]}
    LOGS.mkdir(parents=True, exist_ok=True)
    plan_path(day).write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(obj, ensure_ascii=False, indent=1))


def load_plan(day: str) -> list[dict]:
    p = plan_path(day)
    if not p.exists():
        raise SystemExit(f"計画が無い: {p}(先に plan)")
    return json.loads(p.read_text(encoding="utf-8"))["races"]


def stage0_rows(day: str, source: str) -> list[dict]:
    return [r for r in read_calls(day) if r["stage"] == "0" and r["source"] == source]


def stopped_sources(rows: list[dict]) -> set[str]:
    """恒久的な失敗(class stop)の行がある側。その日の間は呼ばない(再起動しても calls_<日>.jsonl から引き継ぐ)。"""
    return {r["source"] for r in rows if r.get("class") == "stop"}


def cmd_stage0(day: str) -> None:
    """0B31 は 1 回だけ(lock などで呼べなければ、後でもう一度 stage0 を起こせる)。
    JRA は ok か恒久的な失敗まで、一時的な失敗のときだけ 3 回まで。"""
    races = load_plan(day)
    t = datetime.now(JST)
    if not (at(day, STAGE0_FROM) <= t <= at(day, STAGE0_TO)):
        raise SystemExit(f"段 0 は {STAGE0_FROM}〜{STAGE0_TO} だけ")
    if STOP.exists():
        raise SystemExit("STOP がある")
    if stage0_rows(day, SPEC):
        print("0B31 の段 0 はもう済み(1 回だけ)")
    else:
        why = conflicts(live_launcher.python_cmdlines())
        if why:
            print("0B31 の段 0 を今は呼ばない: " + " / ".join(why))
        else:
            with fetch.Lock(LOCK):
                print(json.dumps(one_call(day, races[0], None, "0"), ensure_ascii=False, indent=1))
    j0 = stage0_rows(day, "jra")
    if j0 and (j0[-1]["class"] != "retry_next_minute" or len(j0) >= JRA_STAGE0_TRIES):
        print(f"JRA の段 0 はもう済み({j0[-1]['class']}、{len(j0)} 回)")
    else:
        print(json.dumps(jra_call(day, races[0], None, "0", Jra()), ensure_ascii=False, indent=1))


def cmd_run(day: str) -> None:
    rows = read_calls(day)
    sides = {s for s in SOURCES if (r := stage0_rows(day, s)) and r[-1]["class"] == "ok"} - stopped_sources(rows)
    if not sides:
        raise SystemExit("段 0 が ok で済み、止めていない側が無い(本番に進まない)")
    print("呼ぶ側: " + ", ".join(sorted(sides)))
    done = {r["race_id"] for r in rows if r["stage"] == "run"}
    jra = Jra()
    for race in load_plan(day):
        if race["race_id"] in done:
            continue
        for r in run_race(day, race, sides, jra=jra):
            print(r["source"], r["race_id"], r["offset"], r["class"], r.get("latest_minus_post_min"))


def cmd_report(day: str) -> None:
    rows = read_calls(day)
    obj = {"date": day, "n_calls": dict(Counter(r["source"] for r in rows))} | judge(rows)
    (LOGS / f"report_{day}.json").write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(obj, ensure_ascii=False, indent=1))


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("plan", "stage0", "run", "report"))
    ap.add_argument("--date", required=True)
    a = ap.parse_args(argv)
    {"plan": cmd_plan, "stage0": cmd_stage0, "run": cmd_run, "report": cmd_report}[a.cmd](a.date)


if __name__ == "__main__":
    main()
