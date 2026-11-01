"""phase185: 締切の直前のオッズは配信されているか(JV-Link 0B31 の試し)。設計 reports/phase185_rt_odds_probe_design.md v1.1。

使い方(当日に会話から手で 1 回ずつ。起動の前にユーザーの承認):
  python scripts/phase185_rt_probe.py plan   --date 2026-11-07   2 レースを規則で選ぶ(JV-Link は呼ばない)
  python scripts/phase185_rt_probe.py stage0 --date 2026-11-07   朝に 0B31 を 1 回だけ(rc と応答の形)
  python scripts/phase185_rt_probe.py run    --date 2026-11-07   各レースの P − 8 〜 P + 0 分の毎分 20 秒に 1 回
  python scripts/phase185_rt_probe.py report --date 2026-11-07   2 章の判定

守り: 1 日 20 回まで、呼び出しの間は 30 秒以上、窓の間は jvlink.lock を持つ、調教の取得の枠の後 15 分に窓を重ねない、
lock・JV-Link を使う他のプロセスがあれば始めない、STOP(data/rt_probe/STOP)で止まる。
要約に書くのは時刻・区分・rc・件数・票数の合計だけ(オッズの値・結果は書かない)。生の応答は data/rt_probe/<日>/ だけ。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import jra_live  # noqa: E402
import live_launcher  # noqa: E402
from jvodds import fetch, o1  # noqa: E402

SPEC = "0B31"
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


def plan_path(day: str) -> Path:
    return LOGS / f"plan_{day}.json"


def calls_path(day: str) -> Path:
    return LOGS / f"calls_{day}.jsonl"


def at(day: str, hhmm: str) -> datetime:
    return datetime.fromisoformat(f"{day}T{hhmm}:00").replace(tzinfo=JST)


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
    """始めてはいけない理由(空なら始めてよい)。プロセスが読めなければ始めない側。"""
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


# ---- 呼び出し ------------------------------------------------------------------------
def run_ps(key: str, raw: Path, summary: Path, spec: str = SPEC, run=subprocess.run) -> dict:
    if RAW_DIR.resolve() not in raw.resolve().parents or RAW_DIR.resolve() not in summary.resolve().parents:
        raise SystemExit(f"書き先が data/rt_probe の外: {raw}")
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


def n_calls(day: str) -> int:
    p = calls_path(day)
    return len([x for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]) if p.exists() else 0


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
    if n_calls(day) >= DAY_CAP:
        raise SystemExit(f"1 日 {DAY_CAP} 回の上限に達した")
    t = now()
    stem = f"{race['race_id']}_{stage}_{'' if offset is None else f'm{-offset}'}_{t:%H%M%S}"
    raw, summ = RAW_DIR / day / f"{stem}.txt", RAW_DIR / day / f"{stem}.summary.json"
    s = run_ps(race["key"], raw, summ, run=run)
    post = datetime.fromisoformat(race["post"])
    row = {"stage": stage, "race_id": race["race_id"], "key": race["key"], "post": race["post"], "offset": offset,
           "called_at": t.isoformat(timespec="seconds"), "init_rc": s.get("init_rc"), "open_rc": s.get("open_rc"),
           "read_rc": s.get("read_rc"), "exception": s.get("exception"), "raw": raw.relative_to(RAW_DIR).as_posix()} | summarize(raw, post)
    row["class"] = classify(row)
    LOGS.mkdir(parents=True, exist_ok=True)
    with calls_path(day).open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def sleep_until(t: datetime, now, sleep) -> None:
    d = (t - now()).total_seconds()
    if d > 0:
        sleep(d)


def run_race(day: str, race: dict, now=lambda: datetime.now(JST), sleep=time.sleep, run=subprocess.run,
             cmdlines=live_launcher.python_cmdlines) -> list[dict]:
    post = datetime.fromisoformat(race["post"])
    sleep_until(window(post)[0], now, sleep)
    if STOP.exists():
        raise SystemExit("STOP がある")
    why = conflicts(cmdlines())
    if why:
        raise SystemExit("始めない: " + " / ".join(why))
    rows, last = [], None
    with fetch.Lock(LOCK):
        for off in OFFSETS:
            target = post + timedelta(minutes=off, seconds=CALL_SEC)
            if now() > target + timedelta(seconds=40):
                continue  # その分を過ぎた(遅れて始まった)。呼び直さない
            sleep_until(target, now, sleep)
            if last is not None and (now() - last).total_seconds() < MIN_GAP_SEC:
                sleep(MIN_GAP_SEC - (now() - last).total_seconds())
            if STOP.exists():
                raise SystemExit("STOP がある")
            last = now()
            row = one_call(day, race, off, "run", now=now, run=run)
            rows.append(row)
            if row["class"] == "stop":
                raise SystemExit(f"恒久的な失敗で止めた: init {row['init_rc']} open {row['open_rc']} {row['exception']}")
    return rows


# ---- 判定 ---------------------------------------------------------------------------
def judge_race(rows: list[dict]) -> dict:
    """P − 5 〜 P − 2 の呼び出しで返った最新の発表が、P − 6 より新しいか。"""
    mid = [r for r in rows if r["stage"] == "run" and r["offset"] is not None and -5 <= r["offset"] <= -2]
    run_rows = [r for r in rows if r["stage"] == "run"]
    ok = [r for r in mid if r["class"] == "ok" and r.get("latest_minus_post_min") is not None]
    failed = sum(1 for r in run_rows if r["class"] != "ok")
    if not run_rows or failed * 2 > len(run_rows) or not ok:
        verdict = "確認できない"
    elif any(-5 <= r["latest_minus_post_min"] <= -2 for r in ok):
        verdict = "あり"
    else:
        verdict = "なし"
    p1 = [r["offset"] for r in run_rows if r.get("latest_minus_post_min") is not None and r["latest_minus_post_min"] > -2]
    return {"verdict": verdict, "n_calls": len(run_rows), "failed": failed,
            "latest_by_offset": {str(r["offset"]): r.get("latest_minus_post_min") for r in run_rows},
            "win_sold_by_offset": {str(r["offset"]): r.get("win_sold_latest") for r in run_rows},
            "first_offset_with_p1": min(p1) if p1 else None}


def judge(rows: list[dict]) -> dict:
    by = {}
    for r in rows:
        by.setdefault(r["race_id"], []).append(r)
    races = {rid: judge_race(v) for rid, v in by.items() if any(x["stage"] == "run" for x in v)}
    vs = [v["verdict"] for v in races.values()]
    if any(v == "あり" for v in vs):
        overall = "配信あり(締切の前に 6 分前より新しい発表が返った)"
    elif len(vs) == N_RACES and all(v == "なし" for v in vs):
        overall = "JV-Link では、今回の 2 レースで 6 分前より新しい発表を確認できない(JRA 公式・即PAT の画面は確かめていない)"
    else:
        overall = "確認できない"
    return {"overall": overall, "races": races}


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


def cmd_stage0(day: str) -> None:
    races = load_plan(day)
    t = datetime.now(JST)
    if not (at(day, STAGE0_FROM) <= t <= at(day, STAGE0_TO)):
        raise SystemExit(f"段 0 は {STAGE0_FROM}〜{STAGE0_TO} だけ")
    if any(json.loads(x)["stage"] == "0" for x in (calls_path(day).read_text(encoding="utf-8").splitlines() if calls_path(day).exists() else []) if x.strip()):
        raise SystemExit("段 0 はもう済み(1 回だけ)")
    why = conflicts(live_launcher.python_cmdlines())
    if why or STOP.exists():
        raise SystemExit("始めない: " + " / ".join(why or ["STOP がある"]))
    with fetch.Lock(LOCK):
        row = one_call(day, races[0], None, "0")
    print(json.dumps(row, ensure_ascii=False, indent=1))


def cmd_run(day: str) -> None:
    rows = calls_path(day).read_text(encoding="utf-8").splitlines() if calls_path(day).exists() else []
    s0 = [json.loads(x) for x in rows if x.strip() and json.loads(x)["stage"] == "0"]
    if not s0 or s0[-1]["class"] != "ok":
        raise SystemExit("段 0 が rc 0 で済んでいない(本番に進まない)")
    done = {json.loads(x)["race_id"] for x in rows if x.strip() and json.loads(x)["stage"] == "run"}
    for race in load_plan(day):
        if race["race_id"] in done:
            continue
        for r in run_race(day, race):
            print(r["race_id"], r["offset"], r["class"], r.get("latest_minus_post_min"))


def cmd_report(day: str) -> None:
    rows = [json.loads(x) for x in calls_path(day).read_text(encoding="utf-8").splitlines() if x.strip()]
    obj = {"date": day, "n_calls": len(rows)} | judge(rows)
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
