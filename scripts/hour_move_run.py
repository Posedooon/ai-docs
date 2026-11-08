"""phase246 の運用: 当日に 0B41 を 1 レース 1 回呼んで記録する(設計 reports/phase246_hour_move_tag_design.md 1 章「運用」)。

入口は `scripts/hour_move.py run`。値の定義(judge)は hour_move.py。ここと config/hour_move_ops.json は登録し直さずに直してよい。
守り: phase240(late_odds)と同じ(jvlink_lock.hold・時間割の blocked_short・TARGET・STOP・時間切れ 2 回・恒久的な失敗でその日止める)。
順を譲る: そのレースの phase242 の T10 が済むまで待つ(−450 秒まで)。この呼び出し(最長 35 秒)が phase240 の各回・phase242 の TL と送りの
窓にかかるなら lock を取りに行かない。lock を持っていた間に phase240・242 の回が始まったら(待たせた)記録する。止めるのは、
困る待たせ方(phase240 の各回・phase242 の TL)が同じ日に 3 回になったときだけ(11/09 ユーザー「その日はもう呼ばないはやりすぎ」)。
phase240・242 のコード・設定・データは変えない。置き場は config/hour_move_ops.json の others(このファイルに phase242 の名前を書かない)。
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import hour_move as hm  # noqa: E402  定義(judge)と記録の読み書き
import jvlink_lock  # noqa: E402
import jvlink_slots  # noqa: E402
import late_odds as lo  # noqa: E402  phase240: 発走時刻・戻り値の分類・その日止めたか(書かない)
from jvodds import fetch as jf  # noqa: E402
from jvodds import o1  # noqa: E402

OPS = ROOT / "config" / "hour_move_ops.json"
BASE = hm.BASE
WHO = "hour_move(phase246)"
JST = hm.JST
RETRY_CLASSES = ("temp", "skipped", "timeout")


def sec(x: float) -> timedelta:
    return timedelta(seconds=float(x))


def load_ops(path: Path = OPS) -> dict:
    raw = path.read_bytes()
    ops = json.loads(raw.decode("utf-8"))
    ops["_sha256"] = hashlib.sha256(raw).hexdigest()
    return ops


def _dt(x) -> datetime | None:
    try:
        return datetime.fromisoformat(str(x))
    except ValueError:
        return None


# ---- phase240・242 の行(読むだけ) --------------------------------------------------------------------
def others_state(day: str, ops: dict | None = None) -> dict:
    """phase240・242 の行と、その日に動いているか(STOP・その日止めたなら動いていない)。値は使わない。"""
    ops = ops or load_ops()
    late_base, drop_base = ROOT / ops["others"]["phase240_dir"], ROOT / ops["others"]["phase242_dir"]

    def active(b: Path) -> bool:
        return not (b / "STOP").exists() and not lo.stopped_today(day, b)
    return {"late": hm.read_jsonl(late_base / f"calls_{day}.jsonl"), "late_active": active(late_base),
            "drop": hm.read_jsonl(drop_base / f"calls_{day}.jsonl"), "drop_active": active(drop_base)}


def _results(rows: list[dict], key=("race_id", "slot")) -> dict:
    out: dict = {}
    for r in rows:
        if r.get("kind") == "result":
            out.setdefault(tuple(str(r.get(k)) for k in key), []).append(r)
    return out


def drop_t10_done(res: list[dict], ops: dict) -> bool:
    """phase242 のそのレースの T10 が済んだか(ok・partial の行か、取り直しまで使い切った)。"""
    return any(r.get("class") in ("ok", "partial") for r in res) or len(res) >= int(ops["call"]["drop_t10_tries"])


def needs_retry(r: dict) -> bool:
    """1 回目の結果の後に呼び直すか: 一時的な失敗・呼べなかった・時間切れ、または 10 分前の発表がまだ載っていない。"""
    return r.get("class") in RETRY_CLASSES or (r.get("class") == "ok" and r.get("invalid_why") == "10 分前の発表が無い")


# ---- 予定と守る窓 ---------------------------------------------------------------------------------
def plan(posts: dict[str, datetime], rows: list[dict], others: dict, ops: dict, now: datetime) -> list[dict]:
    """まだの回(始められる最後の早い順)。start が now より後なら待つ。until を過ぎた回は missed。"""
    c = ops["call"]
    mine = _results(rows, ("race_id",))
    drop10 = _results(others["drop"])
    left_first = sum(1 for rid, p in posts.items() if (rid,) not in mine and now <= p + sec(c["until_sec"]))
    called = sum(1 for r in rows if r.get("kind") == "result" and r.get("called"))
    out = []
    for rid, post in posts.items():
        res = mine.get((rid,), [])
        until = post + sec(c["until_sec"])
        if not res:
            start = post + sec(c["earliest_sec"])
            if others["drop_active"] and not drop_t10_done(drop10.get((rid, "T10"), []), ops):
                start = max(start, post + sec(c["wait_drop_t10_until_sec"]))  # phase242 の T10 を先に(−450 秒まで待つ)
            out.append({"race_id": rid, "attempt": 1, "post": post, "start": start, "until": until, "missed": now > until})
            continue
        if len(res) >= int(c["tries"]) or not needs_retry(res[-1]):
            continue
        if called + left_first >= int(ops["day_cap"]):
            continue  # 呼び直しは、残りのレースの 1 回目の分を上限から取っておいてから
        start = max(post + sec(c["earliest_sec"]), (_dt(res[-1].get("at")) or now) + sec(c["retry_after_sec"]))
        if start > until:
            continue
        out.append({"race_id": rid, "attempt": len(res) + 1, "post": post, "start": start, "until": until, "missed": now > until})
    out.sort(key=lambda a: (a["until"], a["start"]))
    return out


def windows(posts: dict[str, datetime], others: dict, ops: dict) -> list[tuple[datetime, datetime, str]]:
    """lock を持ってはいけない窓: phase240 の各回の 1 回目(その行が出たら外す)と取り直し(1 回目が ok でなく 2 回目がまだのとき)、
    phase242 の TL と送り。その日止まっている方の分は外す。"""
    g = ops["guard"]
    lidx = _results(others["late"])
    out = []
    for rid, post in posts.items():
        if others["late_active"]:
            for name, slot in (("late_t10", "T10"), ("late_t2", "T2")):
                res = lidx.get((rid, slot), [])
                if not res:
                    lo_s, hi_s, what = *g[name], "1 回目"
                elif res[0].get("class") != "ok" and len(res) < 2:
                    lo_s, hi_s, what = *g[name + "_retry"], "取り直し"
                else:
                    continue
                out.append((post + sec(lo_s), post + sec(hi_s), f"{rid} の phase240 {slot} の{what}"))
        if others["drop_active"]:
            lo_s, hi_s = g["drop_tl"]
            out.append((post + sec(lo_s), post + sec(hi_s), f"{rid} の phase242 の TL と送り"))
    return out


def conflict(t: datetime, wins, ops: dict) -> str | None:
    """今始めた呼び出しが最長(worst_call_sec)続いたとき、どれかの窓にかかるか。"""
    end = t + sec(ops["worst_call_sec"])
    for a, b, why in wins:
        if t < b and end > a:
            return why
    return None


def make_blocked(day: str, posts: dict[str, datetime], ops: dict, now, state=None, short=jvlink_slots.blocked_short):
    """jvlink_lock.hold に渡す判定。lock を待つ 1 秒ごとに、時間割と守る窓を見直す。"""
    state = state or (lambda d: others_state(d, ops))

    def blocked(t_local):
        why = short(t_local)
        if why:
            return why
        w = conflict(now(), windows(posts, state(day), ops), ops)
        return f"守る窓: {w}" if w else None
    return blocked


def waited_on_me(others: dict, held_from: datetime, held_to: datetime, ops: dict) -> tuple[list[str], list[str]]:
    """lock を持っていた間 [取った − margin, 放した] に始まった phase240・242 の回 → (困る待たせ方, 困らない待たせ方)。
    困る = phase240 の各回(窓が 20〜30 秒で lock を 30 秒おきにしか見ない)と phase242 の hard_slots(TL)。
    困らない = phase242 の T10(窓が 125 秒あり lock を 1 秒おきに見る。数秒待っても値は同じ発表)。"""
    lo_t = held_from - sec(ops["interfere_margin_sec"])
    hard_242 = set(ops["interfere"]["phase242_hard_slots"])
    hard, soft = [], []
    for name, rows in (("phase240", others["late"]), ("phase242", others["drop"])):
        for r in rows:
            t = _dt(r.get("at")) if r.get("kind") == "start" else None
            if t is not None and lo_t <= t <= held_to:
                what = f"{name} {r.get('race_id')} {r.get('slot')} {r.get('at')}"
                (hard if name == "phase240" or r.get("slot") in hard_242 else soft).append(what)
    return hard, soft


# ---- 1 回の呼び出し ---------------------------------------------------------------------------
def popen_ps(key: str, raw: Path, summary: Path, spec: str = "0B41"):
    return subprocess.Popen([jf.PS32, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(jf.PS_SCRIPT),
                             "-Key", key, "-RawPath", str(raw), "-SummaryPath", str(summary), "-DataSpec", spec],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def gzip_raw(raw: Path) -> Path | None:
    """生の応答を gzip にして元を消す(読み戻して同じか確かめる)。できなければ元のまま None。"""
    if not raw.exists():
        return None
    gz = raw.with_name(raw.name + ".gz")
    try:
        data = raw.read_bytes()
        with gzip.open(gz, "wb") as f:
            f.write(data)
        with gzip.open(gz, "rb") as f:
            if f.read() != data:
                raise OSError("読み戻しが違う")
        raw.unlink()
        return gz
    except OSError:
        return None


def write_mark(row: dict, base: Path = BASE) -> None:
    """サイトの作り直しの合図(launcher のサイトの入力)。書けなくても呼び出しは続ける。"""
    try:
        base.mkdir(parents=True, exist_ok=True)
        tmp = base / "latest.json.tmp"
        tmp.write_text(json.dumps({"at": row.get("at"), "race_id": row.get("race_id"), "valid": bool(row.get("valid"))},
                                  ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, base / "latest.json")
    except OSError:
        pass


def call_once(day: str, a: dict, cfg: dict, ops: dict, posts: dict[str, datetime], base: Path = BASE,
              now=lambda: datetime.now(JST), popen=popen_ps, hold=jvlink_lock.hold, blocked=None, target=None,
              sleep=time.sleep) -> dict:
    """1 回分。開始の行 → (TARGET・lock・時間割と守る窓)→ 0B41 → 結果の行。結果の行を返す(held_from・held_to つき)。"""
    if target is None:
        from jvhist.target_src import target_running as target
    if blocked is None:
        blocked = make_blocked(day, posts, ops, now)
    rid, post = a["race_id"], a["post"]
    key = o1.rt_key(rid, day)
    base_row = {"race_id": rid, "attempt": a["attempt"], "post": post.isoformat()}
    hm.append_row(day, {"kind": "start", **base_row, "at": hm._iso(now())}, base)

    def result(cls: str, why: str | None = None, **kw) -> dict:
        row = {"kind": "result", **base_row, "at": hm._iso(now()), "class": cls, "why": why, "called": False,
               "config_sha": cfg.get("_sha256"), "ops_sha": ops.get("_sha256"), **kw}
        hm.append_row(day, row, base)
        write_mark(row, base)
        return row
    tr = target()
    if tr is None or tr:
        return result("skipped", "TARGET が動いている" if tr else "TARGET が動いているか確かめられない")
    t0 = now()
    stem = f"{rid}_{a['attempt']}_{t0:%H%M%S}"
    raw, summ = base / "raw" / day / f"{stem}.txt", base / "raw" / day / f"{stem}.summary.json"
    raw.parent.mkdir(parents=True, exist_ok=True)
    step = float(ops["lock_poll_sec"])
    held: dict = {}
    try:
        with hold(WHO, until=lo._local_naive(a["until"]), blocked=blocked, sleep=lambda s: sleep(max(0.0, min(step, s)))) as h:
            called_at = held["from"] = now()
            try:
                if called_at > a["until"]:
                    return result("skipped", "lock を待つ間に始められる時刻を過ぎた")
                p = popen(key, raw, summ)
                try:
                    h.note_child(p.pid)
                except Exception:  # noqa: BLE001 - pid を書けなくても呼び出しは続ける
                    pass
                try:
                    p.wait(timeout=ops["call_timeout_sec"])
                except subprocess.TimeoutExpired:
                    p.kill()
                    held["to"] = now()
                    return result("timeout", f"{ops['call_timeout_sec']} 秒で終わらない", called=True, called_at=hm._iso(called_at),
                                  held_from=hm._iso(held["from"]), held_to=hm._iso(held["to"]))
            finally:
                held.setdefault("to", now())
    except jvlink_lock.LockBusy as exc:
        return result("skipped", str(exc)[:200])
    s = json.loads(summ.read_text(encoding="utf-8")) if summ.exists() else {"exception": "summary が無い(PowerShell が落ちた)"}
    cls = lo.classify(s)
    lines = raw.read_text(encoding="cp932", errors="replace").splitlines() if (cls == "ok" and raw.exists()) else []
    snaps = hm.snaps_of(lines)
    why = None
    if cls == "ok" and not snaps:
        cls, why = "temp", "中間の発表のレコードが無い"
    j = hm.judge(snaps, post, cfg) if snaps else {}
    latest = snaps[-1][0] if snaps else None
    gz = gzip_raw(raw)
    kept = gz or (raw if raw.exists() else None)
    return result(cls, why, called=True, called_at=hm._iso(called_at), held_from=hm._iso(held["from"]), held_to=hm._iso(held["to"]),
                  sec_to_post=round((post - called_at).total_seconds()),
                  init_rc=s.get("init_rc"), open_rc=s.get("open_rc"), read_rc=s.get("read_rc"), exception=s.get("exception"),
                  raw=kept.relative_to(base).as_posix() if kept else None, n_snaps=len(snaps),
                  latest=hm._iso(latest) if latest else None,
                  latest_minus_post_min=round((latest - post).total_seconds() / 60, 1) if latest else None, **j)


# ---- 常駐 -----------------------------------------------------------------------------------
def check_waited(day: str, row: dict, ops: dict, base: Path = BASE, state=None, now=lambda: datetime.now(JST)) -> bool:
    """呼び出しの後: lock を持っていた間に始まった phase240・242 の回を記録する(設計 1 章「待たせたら記録」)。止めない。
    困る待たせ方がその日 stop_count 回になったときだけ、その日はもう呼ばない(何かがおかしいときの歯止め)。止めたら True。"""
    hf, ht = _dt(row.get("held_from")), _dt(row.get("held_to"))
    if hf is None or ht is None:
        return False
    hard, soft = waited_on_me((state or (lambda d: others_state(d, ops)))(day), hf, ht, ops)
    if not hard and not soft:
        return False
    hm.append_row(day, {"kind": "interfere", "race_id": row.get("race_id"), "at": hm._iso(now()), "held_from": row.get("held_from"),
                        "held_to": row.get("held_to"), "hard": hard, "soft": soft}, base)
    n_hard = sum(1 for r in hm.read_rows(day, base) if r.get("kind") == "interfere" and r.get("hard"))
    k = int(ops["interfere"]["stop_count"])
    if hard and n_hard >= k:
        lo.stop_day(day, f"phase240・242 の回を待たせたのが {k} 回になった(最後は {hard[0]})", base, now)
        return True
    return False


def run(day: str, cfg: dict | None = None, ops: dict | None = None, base: Path = BASE, now=lambda: datetime.now(JST),
        sleep=time.sleep, post_times=None, call=call_once, state=None, max_loops: int | None = None) -> dict:
    cfg = cfg or hm.load_config()
    ops = ops or load_ops()
    state = state or (lambda d: others_state(d, ops))
    summary = {"day": day, "calls": 0, "ok": 0, "valid": 0, "skipped": 0, "end": None}
    hh, mm = map(int, ops["wait_posts_until"].split(":"))
    loops = 0
    last_end: datetime | None = None
    while True:
        loops += 1
        if max_loops is not None and loops > max_loops:
            summary["end"] = "max_loops"
            return summary
        if (base / "STOP").exists():
            summary["end"] = "STOP"
            return summary
        why = lo.stopped_today(day, base)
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
        rows = hm.read_rows(day, base)
        todo = plan(posts, rows, state(day), ops, t)
        for a in [a for a in todo if a["missed"]]:
            row = {"kind": "result", "race_id": a["race_id"], "attempt": a["attempt"], "post": a["post"].isoformat(), "at": hm._iso(t),
                   "class": "skipped", "why": "始められる時刻を過ぎた", "called": False, "config_sha": cfg.get("_sha256"),
                   "ops_sha": ops.get("_sha256")}
            hm.append_row(day, row, base)
            write_mark(row, base)
            summary["skipped"] += 1
        todo = [a for a in todo if not a["missed"]]
        if not todo:
            summary["end"] = "その日の回は全部済み"
            return summary
        if sum(1 for r in rows if r.get("kind") == "result" and r.get("called")) >= ops["day_cap"]:
            summary["end"] = f"1 日 {ops['day_cap']} 回の上限"
            return summary
        a = min((x for x in todo if x["start"] <= t), key=lambda x: x["until"], default=None)
        if a is None:
            wait = (min(x["start"] for x in todo) - t).total_seconds()
            sleep(max(1.0, min(wait, 30.0)))  # 発走時刻の遅れ・phase242 の行に追いつくため 30 秒ごとに読み直す
            continue
        if last_end is not None and (t - last_end).total_seconds() < ops["min_gap_sec"]:
            sleep(ops["min_gap_sec"] - (t - last_end).total_seconds())
            continue
        row = call(day, a, cfg, ops, posts, base=base, now=now)
        last_end = now()
        summary["calls"] += bool(row.get("called"))
        summary["ok"] += row["class"] == "ok"
        summary["valid"] += bool(row.get("valid"))
        summary["skipped"] += row["class"] == "skipped"
        if row.get("called") and check_waited(day, row, ops, base, state, now):
            continue  # 次の周回で「その日は止めた」で終わる
        if row["class"] == "perm":
            lo.stop_day(day, f"恒久的な失敗(init {row.get('init_rc')}・open {row.get('open_rc')}・{row.get('exception')})", base, now)
        elif row["class"] == "timeout":
            called = [r for r in hm.read_rows(day, base) if r.get("kind") == "result" and r.get("called")]
            k = ops["timeouts_to_stop"]
            if len(called) >= k and all(r["class"] == "timeout" for r in called[-k:]):
                lo.stop_day(day, f"時間切れが {k} 回続いた", base, now)
