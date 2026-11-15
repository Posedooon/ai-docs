"""phase287: 当日の中央のブリンカーの着用を JRA-VAN 0B15 から 1 日 1 回取り、初ブリンカーを判定して残す(設計 reports/phase287_first_blinker_design.md)。

  python scripts/blinker_today.py run [--date D]   タスク keiba-blinker-today(毎日 07:50〜08:50、15 分おき)が起こす。
                                                   中央の開催日だけ 0B15 を 1 回呼び、写しと判定を書く。写しがあって判定が無ければ判定だけ。
  python scripts/blinker_today.py status [--date D]   その日の写し・判定・呼んだ回数を見るだけ

守り: 呼ぶ前に、中央の開催日(jra_live の手元の発走時刻)・写しが ok でない・data/blinker_today/STOP が無い・その日 3 回未満・
その日恒久的な失敗で止めていない・締め切りの前・TARGET が動いていない(確かめられないときも呼ばない)。
締め切り = その日の第 1 レースの発走の 67 分前(10:45 が上限)。呼び出しの時間切れ 90 秒を足しても、朝の直前の呼び出し
(0B31 の phase240・242、9 分前の 0B41 の phase246。どれも 09:00 からのタスク)より十分前に lock を返す(レビュー v1-1)。呼ぶ間は jvlink_lock.hold(時間割は短い呼び出しの blocked_short)。
設定を変える JV-Link のメソッドは呼ばない(jv_rt_fetch.ps1)。
記録: calls_<日>.jsonl(追記だけ)・生の応答 raw/<日>/・写し <日>.json・判定 <日>.first.json・status.json。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import jvlink_lock  # noqa: E402
import jvlink_slots  # noqa: E402
import site_blinker  # noqa: E402
from jvodds import fetch as jf  # noqa: E402

BASE = site_blinker.DATA_DIR
SPEC = "0B15"
WHO = "blinker_today(phase287)"
MAX_CALLS = 3
CALL_TIMEOUT_SEC = 90
DEADLINE = (10, 45)
BEFORE_FIRST_POST = timedelta(minutes=67)
JST = jf.JST


def calls_path(day: str, base: Path = BASE) -> Path:
    return base / f"calls_{day}.jsonl"


def read_calls(day: str, base: Path = BASE) -> list[dict]:
    p = calls_path(day, base)
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def append_call(day: str, row: dict, base: Path = BASE) -> None:
    base.mkdir(parents=True, exist_ok=True)
    with open(calls_path(day, base), "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def write_json(p: Path, obj: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def set_status(day: str, state: str, why: str | None, base: Path = BASE) -> None:
    write_json(base / "status.json", {"day": day, "state": state, "why": why, "at": datetime.now(JST).isoformat(timespec="seconds")})


def stopped_today(day: str, base: Path = BASE) -> str | None:
    try:
        s = json.loads((base / "status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return s.get("why") if s.get("day") == day and s.get("state") == "stopped" else None


def first_post(day: str, post_times=None) -> datetime | None:
    """その日の中央の第 1 レースの発走(jra_live の手元の発走時刻、場 01〜10。取得はしない)。中央の開催日でなければ None。"""
    if post_times is None:
        import jra_live
        post_times = jra_live.post_times
    out = []
    for rid, iso in (post_times(day) or {}).items():
        if len(rid) != 12 or rid[4:6] not in jf.JRA_TRACKS or not iso:
            continue
        try:
            p = datetime.fromisoformat(iso)
        except ValueError:
            continue
        if p.tzinfo is not None and p.date().isoformat() == day:
            out.append(p)
    return min(out) if out else None


def deadline_for(day: str, first: datetime) -> datetime:
    cap = datetime.fromisoformat(day).replace(hour=DEADLINE[0], minute=DEADLINE[1], tzinfo=JST)
    return min(cap, first - BEFORE_FIRST_POST)


# ---- 呼ぶ前の守り(テストあり) ------------------------------------------------------------------
def why_not_call(day: str, base: Path = BASE, post_times=None, target=None, now=lambda: datetime.now(JST)) -> str | None:
    """呼ばない理由(呼んでよければ None)。安い確かめから順に見る。"""
    if (base / "STOP").exists():
        return "STOP がある"
    if site_blinker.load_copy(day, base) is not None:
        return "写しはもう ok"
    if stopped_today(day, base):
        return "その日は止めた(" + str(stopped_today(day, base)) + ")"
    if sum(1 for r in read_calls(day, base) if r.get("kind") == "result" and r.get("called")) >= MAX_CALLS:
        return f"その日 {MAX_CALLS} 回呼んだ"
    first = first_post(day, post_times)
    if first is None:
        return "中央の開催日でない(手元の発走時刻が無い)"
    if now() >= deadline_for(day, first):
        return f"締め切り({deadline_for(day, first):%H:%M}、第 1 レースの発走の 67 分前)を過ぎた"
    if target is None:
        from jvhist.target_src import target_running as target
    tr = target()
    if tr is None or tr:
        return "TARGET が動いている" if tr else "TARGET が動いているか確かめられない"
    return None


# ---- 生の応答の読み ----------------------------------------------------------------------------
def parse_raw(raw: Path) -> dict:
    """0B15 の生(1 行 = ファイル名<TAB>レコード、cp932)→ {race_id: {馬番: {horse_id, name, blinker, kind}}}(中央の場だけ)。"""
    from keiba_ai import jvdata as J
    races: dict[str, dict] = {}
    for ln in raw.read_bytes().split(b"\n"):
        if b"\t" not in ln:
            continue
        rec = ln.split(b"\t", 1)[1].rstrip(b"\r")
        if not rec.startswith(b"SE"):
            continue
        se = J.parse_se(rec)
        if se["kind"] not in ("1", "2", "3", "4", "5", "6", "7") or se["race_id"][4:6] not in jf.JRA_TRACKS or not se["horse_number"]:
            continue
        races.setdefault(se["race_id"], {})[str(se["horse_number"])] = {
            "horse_id": se["horse_id"], "name": se["horse_name"], "blinker": int(bool(se["blinker"])), "kind": se["kind"]}
    return races


def popen_ps(key: str, raw: Path, summary: Path):
    return subprocess.Popen([jf.PS32, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(jf.PS_SCRIPT),
                             "-Key", key, "-RawPath", str(raw), "-SummaryPath", str(summary), "-DataSpec", SPEC, "-BufSize", "2048"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def call_once(day: str, deadline: datetime, base: Path = BASE, now=lambda: datetime.now(JST), popen=popen_ps,
              hold=jvlink_lock.hold, blocked=jvlink_slots.blocked_short) -> dict:
    """0B15 を 1 回。開始の行 → lock(締め切りまで待つ)→ 呼ぶ → 結果の行 → ok なら写し。結果の行を返す。"""
    t0 = now()
    append_call(day, {"kind": "start", "at": t0.isoformat(timespec="seconds")}, base)

    def result(cls: str, why: str | None = None, **kw) -> dict:
        row = {"kind": "result", "at": now().isoformat(timespec="seconds"), "class": cls, "why": why, "called": False, **kw}
        append_call(day, row, base)
        return row
    stem = f"{SPEC}_{t0:%H%M%S}"
    raw, summ = base / "raw" / day / f"{stem}.txt", base / "raw" / day / f"{stem}.summary.json"
    raw.parent.mkdir(parents=True, exist_ok=True)
    until = min(t0 + timedelta(minutes=20), deadline)
    if until <= t0:
        return result("skipped", "締め切りを過ぎた")
    try:
        with hold(WHO, until=until.astimezone().replace(tzinfo=None), blocked=blocked) as h:
            called_at = now()
            if called_at > until:
                return result("skipped", "lock を待つ間に締め切りを過ぎた")
            p = popen(day.replace("-", ""), raw, summ)
            try:
                h.note_child(p.pid)
            except Exception:  # noqa: BLE001 - pid を書けなくても続ける
                pass
            try:
                p.wait(timeout=CALL_TIMEOUT_SEC)
            except subprocess.TimeoutExpired:
                p.kill()
                return result("timeout", f"{CALL_TIMEOUT_SEC} 秒で終わらない", called=True, called_at=called_at.isoformat(timespec="seconds"))
    except jvlink_lock.LockBusy as exc:
        return result("skipped", str(exc)[:200])
    s = json.loads(summ.read_text(encoding="utf-8")) if summ.exists() else {"exception": "summary が無い(PowerShell が落ちた)"}
    cls, why = jf.classify(s), None
    races = parse_raw(raw) if cls == "ok" else {}
    if cls == "ok" and not races:
        cls, why = "temp", "中央の SE が 0 行"
    if cls == "ok":
        write_json(base / f"{day}.json", {"day": day, "status": "ok", "spec": SPEC, "fetched_at": called_at.isoformat(timespec="seconds"),
                                          "raw": raw.relative_to(base).as_posix(), "raw_sha256": hashlib.sha256(raw.read_bytes()).hexdigest(),
                                          "n_races": len(races), "n_horses": sum(len(v) for v in races.values()), "races": races})
    return result(cls, why, called=True, called_at=called_at.isoformat(timespec="seconds"), init_rc=s.get("init_rc"),
                  open_rc=s.get("open_rc"), read_rc=s.get("read_rc"), records=s.get("records"), exception=s.get("exception"),
                  n_races=len(races))


def judge(day: str, base: Path = BASE) -> dict:
    """写しから判定を作り <日>.first.json に書く(1 回だけ。もうあれば書かない)。"""
    p = site_blinker.judged_path(day, base)
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    res = site_blinker.judge_day(day, base)
    if res["status"] == "no_copy":
        return res
    out = {"day": day, "at": datetime.now(JST).isoformat(timespec="seconds"), **res,
           "n_first": sum(len(v) for v in res["first"].values())}
    write_json(p, out)
    return out


def run(day: str, base: Path = BASE) -> dict:
    why = why_not_call(day, base)
    out: dict = {"day": day}
    if why is None:
        r = call_once(day, deadline_for(day, first_post(day)), base)
        out["call"] = {k: r.get(k) for k in ("class", "why", "records", "n_races")}
        if r.get("class") == "perm":
            set_status(day, "stopped", f"恒久的な失敗(init {r.get('init_rc')}・open {r.get('open_rc')}・{r.get('exception')})", base)
    else:
        out["skip"] = why
    if site_blinker.load_copy(day, base) is not None:
        j = judge(day, base)
        out["judge"] = {k: j.get(k) for k in ("status", "n_first", "missing", "jv_last")}
        if not stopped_today(day, base):
            set_status(day, "ok" if j.get("status") == "ok" else j.get("status"), None, base)
    return out


def status(day: str, base: Path = BASE) -> dict:
    cp = site_blinker.load_copy(day, base)
    jd = site_blinker.load_judged(day, base)
    calls = [r for r in read_calls(day, base) if r.get("kind") == "result"]
    return {"day": day, "copy": bool(cp), "n_races": (cp or {}).get("n_races"), "n_horses": (cp or {}).get("n_horses"),
            "judged": (jd or {}).get("status"), "n_first": (jd or {}).get("n_first"), "missing": (jd or {}).get("missing"),
            "calls": [{k: r.get(k) for k in ("at", "class", "why")} for r in calls], "stopped": stopped_today(day, base),
            "STOP": (base / "STOP").exists()}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "status"])
    ap.add_argument("--date", default=None)
    a = ap.parse_args(argv)
    day = a.date or datetime.now(JST).date().isoformat()
    print(json.dumps(run(day) if a.cmd == "run" else status(day), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    import no_window  # 32 bit PowerShell・tasklist に黒い画面を出さない(11/08)
    no_window.install()
    sys.exit(main())
