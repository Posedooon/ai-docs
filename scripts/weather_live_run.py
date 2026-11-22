"""phase288 の開催日の常駐(設計 reports/phase288_weather_live_design.md D2・D5〜D9)。入口は scripts/weather_live.py の
run・catchup・status・counts。設定は config/weather_live.json(登録し直さずに直してよい)。

- 呼ぶ時刻(D6): 1 日の最初は、発走時刻が手元にある・朝の 0B15(phase287)の写しが ok か締め切りを過ぎた・07:00 より後、の
  すべてを満たしてから。その後は間隔おき(予定の時刻 = 最初の時刻 + k × 間隔)に、最後のレースの発走 + 15 分まで。予定の時刻が
  守る窓にかかる・lock が取れないときは、次の予定の時刻まで待って呼ぶ(空かなければその回は飛ばしの行)。最後に 1 日分の写しを
  発走 + 30 分に(3 回まで)。
- 予定は calls_<日>.jsonl の行と発走時刻だけから決まる(途中で起こし直しても、最初の時刻・最後の写し・上限・止める数を引き継ぐ)。
- 守り(D7): lock は jvlink_lock.hold(1 秒おきに見る)、時間割は blocked_short、TARGET、STOP。守る窓は phase240 の各回と
  phase242 の TL・送り(hour_move_run.windows を hour_move_ops.json のまま)と phase246 の発走の 540〜295 秒前(そのレースで
  ok の行が出るか 2 回を使い切るまで)。かかるかは、この係の最長(worst_call_sec)で判定する。lock を持っていた間に他の係の回が
  始まったら記録し、phase240 の各回と phase242 の TL が同じ日に 3 回になったらその日は止める。時間切れ 2 回続き・恒久的な失敗・
  1 回の秒数が slow_call_sec を越えた・1 日の上限でも止める。
- phase329(設計 reports/phase329_weather_slot_design.md): phase240 の各回と phase242 の TL の始まりの行から
  interfere_margin_sec + start_row_margin_sec 秒は守る窓(案 2)。1 日の最初の時刻の秒は slot_second にそろえる(案 1)。
- 写し(D2): 今の状態は最後に取れた写しだけから作る(前の回にあって今回に無い行は消えたもの)。取れた = jf.classify が ok。
  open_rc −1(no_data)は、その日まだ一度も行が出ていなければ「まだ発表なし」(失敗でも写しでもない)、一度行が出た後なら
  空の写しとして差し替えて印を付ける。WE が前の回より減った回も印。時刻 t の値は t より前に取れた最後の写し(D5。catchup は使わない)。
- 間隔: 最初の開催日は first_every_min。その後は、前の開催日に止めた・困る待たせ方・時間切れ・恒久的な失敗・遅い呼び出しが
  無ければ every_min、あれば first_every_min のまま(設計 4 章 段 2「問題が無ければ」)。その日の間隔は最初の時刻の行に残す。
"""
from __future__ import annotations

import hashlib
import json
import statistics
import subprocess
import sys
import time
from collections import Counter
from datetime import date as _date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import hour_move_run as hmr  # noqa: E402  phase240・242 の窓と待たせ方の分け方(読むだけ。値は hour_move_ops.json のまま)
import jvlink_lock  # noqa: E402
import jvlink_slots  # noqa: E402
import late_odds as lo  # noqa: E402  発走時刻(読むだけ)
import weather_live as wl  # noqa: E402  WE の読み・たたみ方・呼び出しの子
import weather_live_common as wc  # noqa: E402
from jvodds import fetch as jf  # noqa: E402

CONFIG = ROOT / "config" / "weather_live.json"
BASE = wc.DATA_DIR
JV_DB = ROOT / "keiba_jv.db"
JST = wc.JST
WHO = wl.WHO


def load_config(path: Path = CONFIG) -> dict:
    raw = Path(path).read_bytes()
    cfg = json.loads(raw.decode("utf-8"))
    cfg["_sha256"] = hashlib.sha256(raw).hexdigest()
    return cfg


def sec(x) -> timedelta:
    return timedelta(seconds=float(x))


def _dt(x) -> datetime | None:
    try:
        return datetime.fromisoformat(str(x))
    except (TypeError, ValueError):
        return None


def _iso(t: datetime) -> str:
    return t.isoformat(timespec="seconds")


# ---- 行の読み書き ----------------------------------------------------------------------------------
def calls_path(day: str, base: Path = BASE) -> Path:
    return Path(base) / f"calls_{day}.jsonl"


def read_rows(day: str, base: Path = BASE) -> list[dict]:
    p = calls_path(day, base)
    if not p.exists():
        return []
    out = []
    for ln in p.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out


def append_row(day: str, row: dict, base: Path = BASE) -> None:
    wc.append_jsonl(calls_path(day, base), row)


def results(rows: list[dict]) -> list[dict]:
    return [r for r in rows if r.get("kind") == "result"]


def stopped(rows: list[dict]) -> str | None:
    return next((r.get("why") for r in rows if r.get("kind") == "stop"), None)


def set_status(day: str, state: str, why: str | None, base: Path = BASE) -> None:
    wc.write_json(Path(base) / "status.json", {"day": day, "state": state, "why": why, "at": wc.now_iso()})


def stop_day(day: str, why: str, base: Path = BASE, now=lambda: datetime.now(JST)) -> None:
    append_row(day, {"kind": "stop", "at": _iso(now()), "why": why}, base)
    set_status(day, "stopped", why, base)


def anchor_of(rows: list[dict]) -> tuple[datetime, int] | None:
    r = next((r for r in rows if r.get("kind") == "anchor"), None)
    return (_dt(r["slot0_at"]), int(r["every_min"])) if r else None


def raw_path(rel: str | None, base: Path = BASE) -> Path | None:
    """行の raw(日の終わりに gzip した後は .gz)。無ければ None。"""
    if not rel:
        return None
    p = Path(base) / rel
    for q in (p, p.with_name(p.name + ".gz")):
        if q.exists():
            return q
    return None


# ---- 間隔と予定(行と発走時刻だけから) ----------------------------------------------------------------
def interval_for(day: str, base: Path, cfg: dict) -> int:
    """その日の間隔(分)。最初の開催日は first_every_min。その後は前の開催日(最初の時刻の行がある日)が問題なく終わっていれば every_min。"""
    first, after = int(cfg["first_every_min"]), int(cfg["every_min"])
    if day <= str(cfg["first_day"]):
        return first
    for d in sorted((p.name[6:16] for p in Path(base).glob("calls_*.jsonl") if p.name[6:16] < day), reverse=True):
        rows = read_rows(d, base)
        if anchor_of(rows) is None:
            continue
        res = [r for r in results(rows) if r.get("called")]
        bad = (stopped(rows) or any(r.get("kind") == "interfere" and r.get("hard") for r in rows)
               or any(r.get("class") in ("timeout", "perm") for r in res)
               or any((r.get("seconds") or 0) > float(cfg["slow_call_sec"]) for r in res))
        return first if bad else after
    return first


def slot0_from(t: datetime, cfg: dict) -> datetime:
    """phase329 案 1: 1 日の最初の時刻 = t 以降で秒が slot_second になる最初の時刻(phase240 の回は分の 00 秒に始まるので、
    空きの帯の中の秒にそろえて待つ回そのものを減らす)。"""
    c = t.replace(second=int(cfg["slot_second"]), microsecond=0)
    return c if c >= t else c + timedelta(minutes=1)


def plan(posts: dict[str, datetime], rows: list[dict], cfg: dict, now: datetime) -> dict:
    """{todo: まだの普通の回, missed: 次の予定の時刻を過ぎた回, final: 最後の写しの回か None}。回 = {slot, at, until}。"""
    last = max(posts.values())
    end = last + timedelta(minutes=cfg["after_last_post_min"])
    final_at = last + timedelta(minutes=cfg["final_after_last_post_min"])
    out: dict = {"todo": [], "missed": [], "final": None, "end": end}
    anc = anchor_of(rows)
    if anc is None:
        return out
    t0, every = anc
    step = timedelta(minutes=every)
    done = {r.get("slot") for r in results(rows)}
    k = 0
    while t0 + k * step <= end:
        s = {"slot": k, "at": t0 + k * step, "until": t0 + (k + 1) * step}
        if k not in done:
            (out["missed"] if now >= s["until"] else out["todo"]).append(s)
        k += 1
    fin = [r for r in results(rows) if r.get("slot") == "final"]
    if not any(r.get("snapshot") for r in fin) and len(fin) < int(cfg["final_tries"]):
        last_at = max((_dt(r.get("at")) for r in fin), default=None)
        start = final_at if last_at is None else max(final_at, last_at + timedelta(minutes=cfg["final_retry_min"]))
        out["final"] = {"slot": "final", "at": start, "until": start + timedelta(minutes=cfg["final_retry_min"])}
    return out


def blinker_state(day: str, post_times=None) -> tuple[bool, datetime | None]:
    """朝の 0B15(phase287)の写しが ok か、と締め切り(読むだけ。phase287 の関数を呼ぶ)。"""
    import blinker_today as bt
    import site_blinker

    if site_blinker.load_copy(day, bt.BASE) is not None:
        return True, None
    first = bt.first_post(day, post_times)
    return False, (bt.deadline_for(day, first) if first else None)


def not_ready(day: str, t: datetime, cfg: dict, blinker=None) -> str | None:
    """1 日の最初の呼び出しをまだしない理由(発走時刻があることは呼ぶ側で見る)。"""
    hh, mm = map(int, str(cfg["not_before"]).split(":"))
    if (t.hour, t.minute) < (hh, mm):
        return f"{cfg['not_before']} より前"
    ok, deadline = (blinker or blinker_state)(day)
    if not ok and deadline is not None and t < deadline:
        return f"朝の 0B15(phase287)の写しを待つ({deadline:%H:%M} まで)"
    return None


# ---- 守る窓(テストあり) -------------------------------------------------------------------------
def load_hm_ops(cfg: dict) -> dict:
    return hmr.load_ops(ROOT / cfg["others"]["hour_move_ops"])


def p246_rows(day: str, cfg: dict) -> tuple[list[dict], bool]:
    """phase246 の行と、その日に動いているか(STOP・その日止めたなら動いていない)。"""
    b = ROOT / cfg["others"]["phase246_dir"]
    return hmr.hm.read_jsonl(b / f"calls_{day}.jsonl"), not (b / "STOP").exists() and not lo.stopped_today(day, b)


def guard_windows(posts: dict[str, datetime], others: dict, rows246: list[dict], active246: bool, cfg: dict, hm_ops: dict,
                  start_rows: bool = True) -> list:
    """lock を持ってはいけない窓: phase240・242 は hour_move_run.windows のまま、phase246 は ok の行か tries 回まで。
    phase329 案 2: phase240 の各回と phase242 の hard_slots(TL)の始まりの行から interfere_margin_sec + start_row_margin_sec 秒
    (済んだ回の始まりの行が、取った margin 秒前からの数えに入らないように)。start_rows=False は再生で今のコードの形を作るときだけ。"""
    wins = list(hmr.windows(posts, others, hm_ops))
    if start_rows:
        span = sec(float(hm_ops["interfere_margin_sec"]) + float(cfg["start_row_margin_sec"]))
        hard242 = set(hm_ops["interfere"]["phase242_hard_slots"])
        for name, rows, keep in (("phase240", others.get("late") or [], None), ("phase242", others.get("drop") or [], hard242)):
            for r in rows:
                t = _dt(r.get("at")) if r.get("kind") == "start" else None
                if t is not None and t.tzinfo is not None and (keep is None or r.get("slot") in keep):
                    wins.append((t, t + span, f"{name} {r.get('race_id')} {r.get('slot')} の始まりの直後"))
    if active246:
        res: dict = {}
        for r in rows246:
            if r.get("kind") == "result":
                res.setdefault(str(r.get("race_id")), []).append(r)
        a, b = cfg["phase246_guard_sec"]
        for rid, post in posts.items():
            rr = res.get(rid, [])
            if any(r.get("class") == "ok" for r in rr) or len(rr) >= int(cfg["phase246_tries"]):
                continue
            wins.append((post + sec(a), post + sec(b), f"{rid} の phase246 の{'取り直し' if rr else '1 回目'}"))
    return wins


def conflict(t: datetime, wins, cfg: dict) -> str | None:
    """今始めた呼び出しがこの係の最長(worst_call_sec)続いたとき、どれかの窓にかかるか。"""
    end = t + sec(cfg["worst_call_sec"])
    for a, b, why in wins:
        if t < b and end > a:
            return why
    return None


def make_blocked(day: str, posts: dict[str, datetime], cfg: dict, hm_ops: dict, now, state=None, short=jvlink_slots.blocked_short):
    """jvlink_lock.hold に渡す判定。lock を待つ 1 秒ごとに、時間割と守る窓を見直す。state(day) → (others, rows246, active246)。"""
    state = state or (lambda d: (hmr.others_state(d, hm_ops), *p246_rows(d, cfg)))

    def blocked(t_local):
        why = short(t_local)
        if why:
            return why
        others, rows246, active246 = state(day)
        w = conflict(now(), guard_windows(posts, others, rows246, active246, cfg, hm_ops), cfg)
        return f"守る窓: {w}" if w else None
    return blocked


# ---- 1 回の呼び出し ---------------------------------------------------------------------------
def last_snapshot(rows: list[dict]) -> dict | None:
    snaps = [r for r in results(rows) if r.get("snapshot") and r.get("slot") != "catchup"]
    return snaps[-1] if snaps else None


def call_once(day: str, s: dict, posts: dict[str, datetime], cfg: dict, base: Path = BASE, now=lambda: datetime.now(JST),
              popen=wl.popen_ps, hold=jvlink_lock.hold, blocked=None, target=None, sleep=time.sleep, hm_ops=None) -> dict:
    """1 回分。開始の行 → (TARGET・lock・時間割と守る窓。待つのは s["until"] まで)→ 0B14 → 結果の行(写しの印つき)。"""
    if target is None:
        from jvhist.target_src import target_running as target
    if blocked is None:
        blocked = make_blocked(day, posts, cfg, hm_ops or load_hm_ops(cfg), now)
    rows = read_rows(day, base)
    prior = last_snapshot(rows)
    had_rows = any((r.get("we_rows") or 0) > 0 for r in results(rows) if r.get("snapshot"))
    base_row = {"slot": s["slot"], "slot_at": _iso(s["at"])}
    append_row(day, {"kind": "start", **base_row, "at": _iso(now())}, base)

    def result(cls: str, why: str | None = None, **kw) -> dict:
        row = {"kind": "result", **base_row, "at": _iso(now()), "class": cls, "why": why, "called": False, "snapshot": False,
               "config_sha": cfg.get("_sha256"), **kw}
        append_row(day, row, base)
        return row
    tr = target()
    if tr is None or tr:
        return result("skipped", "TARGET が動いている" if tr else "TARGET が動いているか確かめられない")
    t0 = now()
    stem = f"{wl.SPEC}_{t0:%H%M%S}"
    raw, summ = Path(base) / "raw" / day / f"{stem}.txt", Path(base) / "raw" / day / f"{stem}.summary.json"
    raw.parent.mkdir(parents=True, exist_ok=True)
    step = float(cfg["lock_poll_sec"])
    held: dict = {}
    seconds = None
    try:
        with hold(WHO, until=lo._local_naive(s["until"]), blocked=blocked, sleep=lambda x: sleep(max(0.0, min(step, x)))) as h:
            called_at = held["from"] = now()
            try:
                if called_at > s["until"]:
                    return result("skipped", "lock を待つ間に次の予定の時刻を過ぎた")
                started = time.perf_counter()
                p = popen(day.replace("-", ""), raw, summ)
                try:
                    h.note_child(p.pid)
                except Exception:  # noqa: BLE001 - pid を書けなくても呼び出しは続ける
                    pass
                try:
                    p.wait(timeout=cfg["call_timeout_sec"])
                except subprocess.TimeoutExpired:
                    p.kill()
                    held["to"] = now()
                    return result("timeout", f"{cfg['call_timeout_sec']} 秒で終わらない", called=True, called_at=_iso(called_at),
                                  held_from=_iso(held["from"]), held_to=_iso(held["to"]), seconds=round(time.perf_counter() - started, 1))
                seconds = round(time.perf_counter() - started, 1)
            finally:
                held.setdefault("to", now())
    except jvlink_lock.LockBusy as exc:
        return result("skipped", str(exc)[:200])
    summary = json.loads(summ.read_text(encoding="utf-8")) if summ.exists() else {"exception": "summary が無い(PowerShell が落ちた)"}
    cls = jf.classify(summary)
    kinds, we = wl.read_raw(raw) if (cls == "ok" and raw.exists()) else (Counter(), [])
    marks: list[str] = []
    snapshot, why = False, None
    if cls == "ok":
        snapshot = True
        if prior is not None and len(we) < int(prior.get("we_rows") or 0):
            marks.append(f"WE が前の回より減った({prior.get('we_rows')} → {len(we)})")
    elif cls == "no_data":
        if had_rows:
            snapshot = True
            marks.append("行が出た後の −1(空の写しとして差し替えた)")
        else:
            why = "まだ発表なし"
    state, flags = wl.fold(we, day) if snapshot else ({}, [])
    return result(cls, why, called=True, called_at=_iso(called_at), held_from=_iso(held["from"]), held_to=_iso(held["to"]),
                  seconds=seconds, init_rc=summary.get("init_rc"), open_rc=summary.get("open_rc"), read_rc=summary.get("read_rc"),
                  records=summary.get("records"), exception=summary.get("exception"),
                  raw=raw.relative_to(base).as_posix() if raw.exists() else None, kinds=dict(kinds), we_rows=len(we),
                  snapshot=snapshot, marks=marks, flags=flags[:20], state=state)


# ---- 写しの選び方(テストあり)と今の状態 ---------------------------------------------------------------
def state_at(rows: list[dict], t: datetime) -> tuple[dict, dict | None]:
    """時刻 t の値: t より前に取れた最後の写しの回(catchup を除く)の state だけ(前の回の行は残さない)。→ (state, その回の行)。"""
    snaps = [r for r in results(rows) if r.get("snapshot") and r.get("slot") != "catchup"
             and _dt(r.get("called_at")) is not None and _dt(r.get("called_at")) < t]
    if not snaps:
        return {}, None
    r = max(snaps, key=lambda x: _dt(x["called_at"]))
    return r.get("state") or {}, r


def race_value(state: dict, rid: str, surface: str | None) -> dict:
    """そのレースの天候と馬場(芝は芝・ダートはダート・障害は芝の値。D5)。値の無い項目は None(確認できない)。"""
    st = state.get(rid[4:6]) or {}
    return {"weather": st.get("weather"), "going": st.get("dirt") if surface == "ダート" else st.get("turf")}


def write_day(day: str, base: Path = BASE, every: int | None = None) -> dict:
    """<日>.json(今の状態 = 最後に取れた写し・その発表の並び・写しの一覧と印)。"""
    rows = read_rows(day, base)
    snaps = [r for r in results(rows) if r.get("snapshot") and r.get("slot") != "catchup"]
    last = snaps[-1] if snaps else None
    hist: dict = {}
    rp = raw_path((last or {}).get("raw"), base)
    if rp is not None:
        _k, we = wl.read_raw(rp)
        hist = wl.history(we, day)
    anc = anchor_of(rows)
    out = {"day": day, "built_at": wc.now_iso(), "every_min": anc[1] if anc else every, "fetched_at": (last or {}).get("called_at"),
           "slot": (last or {}).get("slot"), "state": (last or {}).get("state") or {}, "history": hist,
           "snapshots": [{"at": r.get("called_at"), "slot": r.get("slot"), "we_rows": r.get("we_rows"), "marks": r.get("marks") or []}
                         for r in snaps], "stopped": stopped(rows)}
    wc.write_json(Path(base) / f"{day}.json", out)
    return out


def finish_day(day: str, base: Path = BASE) -> int:
    """日の終わり: 生の応答を gzip にする(読み戻して同じか確かめてから元を消す)。gzip にした数。"""
    n = 0
    for p in sorted((Path(base) / "raw" / day).glob("*.txt")):
        n += hmr.gzip_raw(p) is not None
    return n


# ---- 呼び出しの後の決まり -------------------------------------------------------------------------
def after_call(day: str, row: dict, cfg: dict, base: Path = BASE, now=lambda: datetime.now(JST), state=None, hm_ops=None) -> None:
    if row.get("called"):
        hf, ht = _dt(row.get("held_from")), _dt(row.get("held_to"))
        if hf is not None and ht is not None:
            hm_ops = hm_ops or load_hm_ops(cfg)
            others, rows246, _active = (state or (lambda d: (hmr.others_state(d, hm_ops), *p246_rows(d, cfg))))(day)
            hard, soft = hmr.waited_on_me(others, hf, ht, hm_ops)
            lo_t = hf - sec(hm_ops["interfere_margin_sec"])
            soft += [f"phase246 {r.get('race_id')} {r.get('at')}" for r in rows246
                     if r.get("kind") == "start" and _dt(r.get("at")) is not None and lo_t <= _dt(r.get("at")) <= ht]
            if hard or soft:
                append_row(day, {"kind": "interfere", "slot": row.get("slot"), "at": _iso(now()), "held_from": row.get("held_from"),
                                 "held_to": row.get("held_to"), "hard": hard, "soft": soft}, base)
                k = int(cfg["interfere_stop_count"])
                n_hard = sum(1 for r in read_rows(day, base) if r.get("kind") == "interfere" and r.get("hard"))
                if hard and n_hard >= k:
                    stop_day(day, f"phase240・242 の回を待たせたのが {k} 回になった(最後は {hard[0]})", base, now)
    cls = row.get("class")
    if cls == "perm":
        stop_day(day, f"恒久的な失敗(init {row.get('init_rc')}・open {row.get('open_rc')}・{row.get('exception')})", base, now)
    elif cls == "timeout":
        called = [r for r in results(read_rows(day, base)) if r.get("called")]
        k = int(cfg["timeouts_to_stop"])
        if len(called) >= k and all(r.get("class") == "timeout" for r in called[-k:]):
            stop_day(day, f"時間切れが {k} 回続いた", base, now)
    if row.get("called") and (row.get("seconds") or 0) > float(cfg["slow_call_sec"]):
        stop_day(day, f"1 回の秒数 {row.get('seconds')} 秒が {cfg['slow_call_sec']} 秒を越えた", base, now)
    write_day(day, base)


# ---- 常駐 -----------------------------------------------------------------------------------
def run(day: str, cfg: dict | None = None, base: Path = BASE, now=lambda: datetime.now(JST), sleep=time.sleep, post_times=None,
        call=None, blinker=None, max_loops: int | None = None) -> dict:
    cfg = cfg or load_config()
    call = call or call_once
    summary = {"day": day, "calls": 0, "ok": 0, "skipped": 0, "end": None}
    if day < str(cfg["start"]):
        summary["end"] = f"始める日 {cfg['start']} より前"
        return summary
    hh, mm = map(int, str(cfg["wait_posts_until"]).split(":"))
    loops = 0
    while True:
        loops += 1
        if max_loops is not None and loops > max_loops:
            summary["end"] = "max_loops"
            return summary
        if (Path(base) / "STOP").exists():
            summary["end"] = "STOP"
            return summary
        rows = read_rows(day, base)
        why = stopped(rows)
        if why:
            summary["end"] = f"その日は止めた: {why}"
            return summary
        posts = lo.jra_posts(day, post_times)
        t = now()
        if not posts:
            if t >= t.replace(hour=hh, minute=mm, second=0, microsecond=0):
                summary["end"] = "中央の開催が無い(発走時刻の記録が無い)"
                return summary
            sleep(300)
            continue
        if anchor_of(rows) is None:
            w = not_ready(day, t, cfg, blinker)
            if w:
                sleep(60)
                continue
            append_row(day, {"kind": "anchor", "at": _iso(t), "slot0_at": _iso(slot0_from(t, cfg)), "every_min": interval_for(day, base, cfg),
                             "config_sha": cfg.get("_sha256")}, base)
            set_status(day, "running", None, base)
            continue
        p = plan(posts, rows, cfg, t)
        for s in p["missed"]:
            append_row(day, {"kind": "result", "slot": s["slot"], "slot_at": _iso(s["at"]), "at": _iso(t), "class": "skipped",
                             "why": "次の予定の時刻まで呼べなかった", "called": False, "snapshot": False}, base)
            summary["skipped"] += 1
        if p["missed"]:
            continue
        if sum(1 for r in results(rows) if r.get("called")) >= int(cfg["day_cap"]):
            stop_day(day, f"1 日 {cfg['day_cap']} 回の上限", base, now)
            continue
        due = [s for s in p["todo"] if s["at"] <= t]
        if not due and not p["todo"] and p["final"] is not None and p["final"]["at"] <= t:
            due = [p["final"]]
        if due:
            row = call(day, due[0], posts, cfg, base=base, now=now, sleep=sleep)
            summary["calls"] += bool(row.get("called"))
            summary["ok"] += row.get("class") == "ok"
            summary["skipped"] += row.get("class") == "skipped"
            after_call(day, row, cfg, base, now)
            continue
        if not p["todo"] and p["final"] is None:
            finish_day(day, base)
            write_day(day, base)
            set_status(day, "done", None, base)
            summary["end"] = "その日の回は全部済み"
            return summary
        nxt = min(s["at"] for s in p["todo"]) if p["todo"] else p["final"]["at"]
        sleep(max(1.0, min((nxt - t).total_seconds(), 30.0)))  # 発走時刻の変更に追いつくため 30 秒ごとに読み直す


def catchup(day: str, cfg: dict | None = None, base: Path = BASE, now=lambda: datetime.now(JST), post_times=None, call=None) -> dict:
    """後から 1 日分の写しを 1 回(提供期間 1 週間の内。開催日は最後のレースの発走 + 30 分の後だけ)。as-of には使わない(D5)。"""
    cfg = cfg or load_config()
    t = now()
    if (t.date() - _date.fromisoformat(day)).days > wl.KEEP_DAYS:
        return {"skip": f"提供期間(1 週間)の外: {day}"}
    why = wl.why_not_call(t.date(), base, post_times=post_times, now=now)
    if why:
        return {"skip": why}
    if any(r.get("slot") == "catchup" and r.get("snapshot") for r in results(read_rows(day, base))):
        return {"skip": "もう取れた"}
    s = {"slot": "catchup", "at": t, "until": t + timedelta(minutes=10)}
    row = (call or call_once)(day, s, {}, cfg, base=base, now=now, blocked=jvlink_slots.blocked_short)
    write_day(day, base)
    return {"call": {k: row.get(k) for k in ("class", "why", "seconds", "we_rows")}}


# ---- 状態と数え ------------------------------------------------------------------------------------
def status(day: str, base: Path = BASE) -> dict:
    rows = read_rows(day, base)
    res = results(rows)
    anc = anchor_of(rows)
    c = Counter(r.get("class") for r in res)
    d = wc.read_json(Path(base) / f"{day}.json") or {}
    return {"day": day, "first_at": _iso(anc[0]) if anc else None, "every_min": anc[1] if anc else None,
            "called": sum(1 for r in res if r.get("called")), "classes": dict(c),
            "interfere": {"hard": sum(1 for r in rows if r.get("kind") == "interfere" and r.get("hard")),
                          "soft_only": sum(1 for r in rows if r.get("kind") == "interfere" and not r.get("hard"))},
            "seconds_max": max((r.get("seconds") or 0 for r in res if r.get("called")), default=None),
            "marks": [m for r in res for m in (r.get("marks") or [])], "stopped": stopped(rows),
            "last_fetch": d.get("fetched_at"), "state": d.get("state"), "status_file": wc.read_json(Path(base) / "status.json")}


def jv_reference(days: list[str], jv_db: Path = JV_DB) -> dict:
    """JRA-VAN のレースの記録(keiba_jv.db、月 21:00 の取り込み)の天候・馬場。{race_id: (芝ダ, 天候, 馬場)}。"""
    if not days or not Path(jv_db).exists():
        return {}
    import sqlite3
    c = sqlite3.connect(f"file:{Path(jv_db).as_posix()}?mode=ro", uri=True, timeout=10)
    try:
        q = (f"SELECT race_id, surface, weather, track_condition FROM races WHERE date IN ({','.join('?' * len(days))}) "
             "AND track_code BETWEEN '01' AND '10'")
        return {rid: (sf, w, g) for rid, sf, w, g in c.execute(q, days)}
    finally:
        c.close()


def end_of_day_we(day: str, rows: list[dict], base: Path = BASE) -> list | None:
    """日の終わりの写しの WE(最後の写しの回 → catchup → その日の最後の写し)。読み違いの列に使う。"""
    res = [r for r in results(rows) if r.get("snapshot")]
    for pick in ([r for r in res if r.get("slot") == "final"], [r for r in res if r.get("slot") == "catchup"], res):
        if pick:
            rp = raw_path(pick[-1].get("raw"), base)
            if rp is not None:
                return wl.read_raw(rp)[1]
    return None


def _cmp(c: Counter, diffs: list, col: str, rid: str, v: dict, ref: tuple) -> None:
    for item, mine, theirs in (("weather", v["weather"], ref[1]), ("going", v["going"], ref[2])):
        if mine is None:
            c[f"{item}_unknown"] += 1
        elif not theirs:
            c[f"{item}_no_ref"] += 1
        elif mine["value"] == theirs:
            c[f"{item}_same"] += 1
        else:
            c[f"{item}_diff"] += 1
            diffs.append({"col": col, "race_id": rid, "item": item, "mine": mine["value"], "ref": theirs})


def counts(base: Path = BASE, jv_db: Path = JV_DB, post_times=None, days: list[str] | None = None) -> dict:
    """日ごとの呼んだ数・結果・待たせた数・印・発走 10 分前の時点の写しの古さ・JRA-VAN のレースの記録との不一致
    (読み違い = 日の終わりの写しを発表時刻でたたんだ値、遅れ = 発走の時点で取れていた写しの値)。"""
    days = days or sorted(p.name[6:16] for p in Path(base).glob("calls_*.jsonl"))
    ref = jv_reference(days, jv_db)
    out = {}
    for day in days:
        rows = read_rows(day, base)
        res = results(rows)
        posts = lo.jra_posts(day, post_times)
        anc = anchor_of(rows)
        stale, none10 = [], 0
        mis, dly, diffs = Counter(), Counter(), []
        end_we = end_of_day_we(day, rows, base)
        for rid, post in sorted(posts.items()):
            _s, r10 = state_at(rows, post - timedelta(minutes=10))
            if r10 is None:
                none10 += 1
            else:
                stale.append(round((post - timedelta(minutes=10) - _dt(r10["called_at"])).total_seconds() / 60, 1))
            rf = ref.get(rid)
            if rf is None:
                mis["no_ref_race"] += 1
                continue
            if end_we is not None:
                _cmp(mis, diffs, "読み違い", rid, race_value(wl.fold(end_we, day, until=post)[0], rid, rf[0]), rf)
            _cmp(dly, diffs, "遅れ", rid, race_value(state_at(rows, post)[0], rid, rf[0]), rf)
        hist = wl.history(end_we, day) if end_we is not None else {}
        out[day] = {"first_at": _iso(anc[0]) if anc else None, "every_min": anc[1] if anc else None,
                    "called": sum(1 for r in res if r.get("called")), "classes": dict(Counter(r.get("class") for r in res)),
                    "interfere_hard": sum(1 for r in rows if r.get("kind") == "interfere" and r.get("hard")),
                    "interfere_soft_only": sum(1 for r in rows if r.get("kind") == "interfere" and not r.get("hard")),
                    "marks": sum(len(r.get("marks") or []) for r in res), "stopped": stopped(rows),
                    "seconds_max": max((r.get("seconds") or 0 for r in res if r.get("called")), default=None),
                    "stale_t10_min": {"median": statistics.median(stale) if stale else None, "max": max(stale) if stale else None,
                                      "races": len(stale), "none": none10},
                    "announced": {j: sum(1 for h in hs if h.get("at")) for j, hs in hist.items()},
                    "misread": dict(mis), "delay": dict(dly), "diffs": diffs[:30]}
    return out
