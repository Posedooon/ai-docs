"""phase240: 中央の締切前の最後のオッズの記録(設計 reports/phase240_late_odds_record_design.md)。記録だけ。

  python scripts/late_odds.py run [--date D]   常駐。その日の中央の全レースで 0B31 を 発走 10 分前(T10)と 2 分前(T2)に呼ぶ。
                                               タスク keiba-late-odds(09:00〜16:30 の 30 分おき)が起こす。呼んだ記録を読んで続きから。
  python scripts/late_odds.py counts           大きく売れた馬と比べの頭数・欠けの数だけ(結果は読まない)
  python scripts/late_odds.py report           大きく売れた馬(結果つき)が 10 頭・20 頭に届いたときだけ表を作る(実行を report_runs.jsonl に)

守り: 呼ぶ間は jvlink_lock.hold(時間割は短い呼び出しの blocked_short、7 章 Q2 案 B)で囲み、子の pid を書く。TARGET が動いていれば呼ばない。
1 日 120 回・間隔 20 秒・時間切れ 60 秒(2 回続けばその日止める)・恒久的な失敗でその日止める・data/late_odds/STOP。
記録は data/late_odds/calls_<日>.jsonl(追記だけ。1 回に開始と結果の 2 行)と生の応答 data/late_odds/raw/<日>/。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import jvlink_lock  # noqa: E402
import jvlink_slots  # noqa: E402
from jvodds import fetch as jf  # noqa: E402
from jvodds import o1  # noqa: E402

CONFIG = ROOT / "config" / "late_odds.json"
BASE = ROOT / "data" / "late_odds"
LOGS = ROOT / "reports" / "phase240_logs"
SPEC = "0B31"
WHO = "late_odds(phase240)"
JST = jf.JST
CLOSE_BEFORE = timedelta(minutes=1)


def load_config(path: Path = CONFIG) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def calls_path(day: str, base: Path = BASE) -> Path:
    return base / f"calls_{day}.jsonl"


def read_rows(day: str, base: Path = BASE) -> list[dict]:
    p = calls_path(day, base)
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def append_row(day: str, row: dict, base: Path = BASE) -> None:
    base.mkdir(parents=True, exist_ok=True)
    with open(calls_path(day, base), "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def jra_posts(day: str, post_times=None) -> dict[str, datetime]:
    """{race_id: 発走}(中央の場・その日だけ)。jra_live の手元の記録を読むだけ(取得しない)。"""
    if post_times is None:
        import jra_live
        post_times = jra_live.post_times
    out = {}
    for rid, iso in (post_times(day) or {}).items():
        if len(rid) != 12 or rid[4:6] not in jf.JRA_TRACKS or not iso:
            continue
        try:
            p = datetime.fromisoformat(iso)
        except ValueError:
            continue
        if p.date().isoformat() == day:
            out[rid] = p
    return out


# ---- 予定 -----------------------------------------------------------------------------------
def attempts_done(rows: list[dict]) -> dict[tuple[str, str], list[dict]]:
    """{(race_id, slot): [結果の行]}。"""
    out: dict = {}
    for r in rows:
        if r.get("kind") == "result":
            out.setdefault((r["race_id"], r["slot"]), []).append(r)
    return out


def next_attempts(posts: dict[str, datetime], rows: list[dict], cfg: dict, now: datetime) -> list[dict]:
    """まだの回の一覧(始められる最後の時刻の早い順)。1 つの回(レース × T10/T2)は ok か 2 回の結果で終わり。
    until を過ぎた回は missed として返す(呼び手が記録する)。"""
    done = attempts_done(rows)
    out = []
    for rid, post in posts.items():
        for slot, tries in cfg["slots"].items():
            res = done.get((rid, slot), [])
            if any(r["class"] == "ok" for r in res) or len(res) >= len(tries):
                continue
            t = tries[len(res)]
            at, until = post + timedelta(seconds=t["at_sec"]), post + timedelta(seconds=t["until_sec"])
            out.append({"race_id": rid, "slot": slot, "attempt": len(res) + 1, "post": post, "at": at, "until": until,
                        "missed": now > until})
    out.sort(key=lambda a: (a["until"], a["at"]))
    return out


# ---- 1 回の呼び出し ---------------------------------------------------------------------------
def classify(s: dict) -> str:
    """要約 → ok / temp / perm(phase185 の classify と同じ表)。"""
    if s.get("exception") or s.get("init_rc") != 0:
        return "perm"
    rc = s.get("open_rc")
    if rc == 0:
        return "ok"
    if rc in jf.OPEN_TEMP or rc in jf.NO_DATA:
        return "temp"
    return "perm"


def parse_raw(raw: Path, post: datetime) -> dict:
    """最新の中間の発表(区分 1)の単勝・複勝・票数。読めなければ空。"""
    if not raw.exists():
        return {}
    best = None
    for line in raw.read_text(encoding="cp932", errors="replace").splitlines():
        if "\t" not in line:
            continue
        try:
            r = o1.parse_o1(line.split("\t", 1)[1])
        except o1.ParseError:
            continue
        if r.data_kind == "1" and r.announced_at and (best is None or r.announced_at > best.announced_at):
            best = r
    if best is None:
        return {}
    ok = ("ok", "cap")
    return {"latest": best.announced_at,
            "latest_minus_post_min": round((datetime.fromisoformat(best.announced_at) - post).total_seconds() / 60, 1),
            "win": {str(n): v.value for n, v, _p in best.win if v.flag in ok},
            "place": {str(n): [lo.value, hi.value] for n, lo, hi, _p in best.place if lo.flag in ok and hi.flag in ok},
            "win_sold": best.win_sold}


def popen_ps(key: str, raw: Path, summary: Path):
    return subprocess.Popen([jf.PS32, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(jf.PS_SCRIPT),
                             "-Key", key, "-RawPath", str(raw), "-SummaryPath", str(summary), "-DataSpec", SPEC],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _local_naive(t: datetime) -> datetime:
    return t.astimezone().replace(tzinfo=None)  # jvlink_lock・jvlink_slots は端末の時刻(naive)で比べる


def call_once(day: str, a: dict, cfg: dict, base: Path = BASE, now=lambda: datetime.now(JST), popen=popen_ps,
              hold=jvlink_lock.hold, blocked=jvlink_slots.blocked_short, target=None) -> dict:
    """1 回分。開始の行 → (TARGET・lock・時間割)→ 0B31 → 結果の行。結果の行を返す。"""
    if target is None:
        from jvhist.target_src import target_running as target
    rid, slot, post = a["race_id"], a["slot"], a["post"]
    key = o1.rt_key(rid, day)
    base_row = {"race_id": rid, "slot": slot, "attempt": a["attempt"], "post": post.isoformat()}
    append_row(day, {"kind": "start", **base_row, "at": now().isoformat(timespec="seconds")}, base)

    def result(cls: str, why: str | None = None, **kw) -> dict:
        row = {"kind": "result", **base_row, "at": now().isoformat(timespec="seconds"), "class": cls, "why": why, "called": False, **kw}
        append_row(day, row, base)
        return row
    tr = target()
    if tr is None or tr:
        return result("skipped", "TARGET が動いている" if tr else "TARGET が動いているか確かめられない")
    t0 = now()
    stem = f"{rid}_{slot}_{a['attempt']}_{t0:%H%M%S}"
    raw, summ = base / "raw" / day / f"{stem}.txt", base / "raw" / day / f"{stem}.summary.json"
    raw.parent.mkdir(parents=True, exist_ok=True)
    try:
        with hold(WHO, until=_local_naive(a["until"]), blocked=blocked) as h:
            called_at = now()
            if called_at > a["until"]:
                return result("skipped", "lock を待つ間に始められる時刻を過ぎた")
            p = popen(key, raw, summ)
            try:
                h.note_child(p.pid)
            except Exception:  # noqa: BLE001 - pid を書けなくても呼び出しは続ける(lock の片付けは親の pid で足りる)
                pass
            try:
                p.wait(timeout=cfg["call_timeout_sec"])
            except subprocess.TimeoutExpired:
                p.kill()
                return result("timeout", f"{cfg['call_timeout_sec']} 秒で終わらない", called=True, called_at=called_at.isoformat(timespec="seconds"))
    except jvlink_lock.LockBusy as exc:
        return result("skipped", str(exc)[:200])
    s = json.loads(summ.read_text(encoding="utf-8")) if summ.exists() else {"exception": "summary が無い(PowerShell が落ちた)"}
    cls = classify(s)
    parsed = parse_raw(raw, post) if cls == "ok" else {}
    if cls == "ok" and not parsed:
        cls = "temp"
        why = "中間の発表のレコードが無い"
    else:
        why = None
    return result(cls, why, called=True, called_at=called_at.isoformat(timespec="seconds"),
                  sec_to_close=round((post - CLOSE_BEFORE - called_at).total_seconds()),
                  init_rc=s.get("init_rc"), open_rc=s.get("open_rc"), read_rc=s.get("read_rc"), exception=s.get("exception"),
                  raw=raw.relative_to(base).as_posix(), **parsed)


# ---- 常駐 -----------------------------------------------------------------------------------
def status_path(base: Path = BASE) -> Path:
    return base / "status.json"


def stopped_today(day: str, base: Path = BASE) -> str | None:
    p = status_path(base)
    if not p.exists():
        return None
    try:
        s = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        return None
    return s.get("why") if s.get("day") == day and s.get("state") == "stopped" else None


def stop_day(day: str, why: str, base: Path = BASE, now=lambda: datetime.now(JST)) -> None:
    base.mkdir(parents=True, exist_ok=True)
    status_path(base).write_text(json.dumps({"day": day, "state": "stopped", "why": why, "at": now().isoformat(timespec="seconds")},
                                            ensure_ascii=False), encoding="utf-8")


def run(day: str, cfg: dict | None = None, base: Path = BASE, now=lambda: datetime.now(JST), sleep=time.sleep,
        post_times=None, call=call_once, max_loops: int | None = None) -> dict:
    cfg = cfg or load_config()
    summary = {"day": day, "calls": 0, "ok": 0, "skipped": 0, "end": None}
    hh, mm = map(int, cfg["wait_posts_until"].split(":"))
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
        why = stopped_today(day, base)
        if why:
            summary["end"] = f"その日は止めた: {why}"
            return summary
        posts = jra_posts(day, post_times)
        t = now()
        if not posts:
            if t >= t.replace(hour=hh, minute=mm, second=0, microsecond=0):
                summary["end"] = "中央の開催が無い(発走時刻の記録が無い)"
                return summary
            sleep(300)
            continue
        rows = read_rows(day, base)
        todo = next_attempts(posts, rows, cfg, t)
        for a in [a for a in todo if a["missed"]]:  # 始められる時刻を過ぎた回(遅れて起きた・前の呼び出しが長かった)
            append_row(day, {"kind": "result", "race_id": a["race_id"], "slot": a["slot"], "attempt": a["attempt"], "post": a["post"].isoformat(),
                             "at": t.isoformat(timespec="seconds"), "class": "skipped", "why": "始められる時刻を過ぎた", "called": False}, base)
            summary["skipped"] += 1
        todo = [a for a in todo if not a["missed"]]
        if not todo:
            summary["end"] = "その日の回は全部済み"
            return summary
        if sum(1 for r in rows if r.get("kind") == "result" and r.get("called")) >= cfg["day_cap"]:
            summary["end"] = f"1 日 {cfg['day_cap']} 回の上限"
            return summary
        a = min((x for x in todo if x["at"] <= t), key=lambda x: x["until"], default=None)
        if a is None:
            wait = (min(x["at"] for x in todo) - t).total_seconds()
            sleep(max(1.0, min(wait, 60.0)))  # 発走時刻の遅れに追いつくため 60 秒ごとに読み直す
            continue
        if last_end is not None and (t - last_end).total_seconds() < cfg["min_gap_sec"]:
            sleep(cfg["min_gap_sec"] - (t - last_end).total_seconds())
            continue
        row = call(day, a, cfg, base=base, now=now)
        last_end = now()
        summary["calls"] += bool(row.get("called"))
        summary["ok"] += row["class"] == "ok"
        summary["skipped"] += row["class"] == "skipped"
        if row["class"] == "perm":
            stop_day(day, f"恒久的な失敗(init {row.get('init_rc')}・open {row.get('open_rc')}・{row.get('exception')})", base, now)
        elif row["class"] == "timeout":
            called = [r for r in read_rows(day, base) if r.get("kind") == "result" and r.get("called")]
            k = cfg["timeouts_to_stop"]
            if len(called) >= k and all(r["class"] == "timeout" for r in called[-k:]):
                stop_day(day, f"時間切れが {k} 回続いた", base, now)


# ---- 数える・表 -------------------------------------------------------------------------------
def band_of(x: float, bands) -> str | None:
    for lo, hi in bands:
        if x >= lo and (hi is None or x < hi):
            return f"{lo}倍〜" if hi is None else f"{lo}〜{hi}倍"
    return None


def race_view(rows: list[dict], cfg: dict) -> dict:
    """{race_id: {"post", "T10": 行, "T2": 行, "valid": bool, "why"}}(ok の結果の行だけ)。"""
    out: dict = {}
    for r in rows:
        if r.get("kind") == "result" and r.get("class") == "ok":
            out.setdefault(r["race_id"], {"post": r["post"]})[r["slot"]] = r
    v = cfg["valid"]
    for rid, x in out.items():
        post = datetime.fromisoformat(x["post"])
        t10, t2 = x.get("T10"), x.get("T2")
        why = None
        if not t10 or not t2:
            why = "T10 か T2 が無い"
        else:
            m10 = (datetime.fromisoformat(t10["latest"]) - post).total_seconds() / 60
            m2 = (datetime.fromisoformat(t2["latest"]) - post).total_seconds() / 60
            if not (v["t10_announced_min"][0] <= m10 <= v["t10_announced_min"][1]):
                why = "T10 の発表が 12〜8 分前でない"
            elif m2 < v["t2_announced_min_from"] or t2["latest"] <= t10["latest"]:
                why = "T2 の発表が 4 分前より古いか T10 より新しくない"
        x["valid"], x["why"] = why is None, why
    return out


def horses(view: dict, cfg: dict) -> list[dict]:
    """有効なレースの馬ごとの (T10, T2, 比, 帯, 大きく売れたか)。どちらかの値が欠けた馬は入れない。"""
    num, den = cfg["drop"]["num"], cfg["drop"]["den"]
    out = []
    for rid, x in view.items():
        if not x["valid"]:
            continue
        w10, w2 = x["T10"].get("win") or {}, x["T2"].get("win") or {}
        for n, a in w10.items():
            b = w2.get(n)
            if not a or not b:
                continue
            out.append({"race_id": rid, "num": int(n), "t10": a, "t2": b, "band": band_of(a, cfg["bands"]), "big": den * b <= num * a})
    return out


def all_rows(base: Path, cfg: dict) -> list[dict]:
    rows = []
    for p in sorted(base.glob("calls_*.jsonl")):
        if p.stem.split("_", 1)[1] >= cfg["count_from"]:
            rows += [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
    return rows


def counts(base: Path = BASE, cfg: dict | None = None) -> dict:
    """頭数と欠けだけ(結果は読まない)。"""
    cfg = cfg or load_config()
    view = race_view(all_rows(base, cfg), cfg)
    hs = horses(view, cfg)
    why: dict = {}
    for x in view.values():
        if not x["valid"]:
            why[x["why"]] = why.get(x["why"], 0) + 1
    return {"count_from": cfg["count_from"], "races": len(view), "valid_races": sum(1 for x in view.values() if x["valid"]),
            "missing": why, "big": sum(1 for h in hs if h["big"]), "compare": sum(1 for h in hs if not h["big"])}


def report(base: Path = BASE, cfg: dict | None = None, db: Path = ROOT / "keiba.db", logs: Path = LOGS,
           now=lambda: datetime.now(JST)) -> dict:
    """結果つきの大きく売れた馬が looks(10・20)に届いたときだけ表を作り、実行を記録する。届かなければ頭数だけ。"""
    import sqlite3
    cfg = cfg or load_config()
    hs = horses(race_view(all_rows(base, cfg), cfg), cfg)
    runs_p = base / "report_runs.jsonl"
    runs = [json.loads(x) for x in runs_p.read_text(encoding="utf-8").splitlines() if x.strip()] if runs_p.exists() else []
    done_looks = {r["look"] for r in runs}
    rids = sorted({h["race_id"] for h in hs})
    if not rids or not db.exists():
        return {"ran": False, "big_with_results": 0, "looks_done": sorted(done_looks)}
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        q = ",".join("?" * len(rids))
        have = {r[0] for r in conn.execute(f"SELECT DISTINCT race_id FROM payouts WHERE race_id IN ({q})", rids)}  # 結果の有無だけ
        n_big = sum(1 for h in hs if h["big"] and h["race_id"] in have)
        look = next((k for k in cfg["looks"] if k not in done_looks and n_big >= k), None)
        if look is None:
            return {"ran": False, "big_with_results": n_big, "looks_done": sorted(done_looks)}
        fin = {(rid, n): (f, o) for rid, n, f, o in conn.execute(
            f"SELECT race_id, horse_number, finish_position, win_odds FROM entries WHERE race_id IN ({q})", rids)}
        pays: dict = {}
        for rid, bt, c, y in conn.execute(f"SELECT race_id, bet_type, combination, payout_yen FROM payouts WHERE race_id IN ({q}) "
                                          "AND bet_type IN ('単勝','複勝')", rids):
            if str(c).strip().isdigit():
                pays[(rid, bt, int(c))] = pays.get((rid, bt, int(c)), 0) + (y or 0)
    finally:
        conn.close()
    table: dict = {}
    for h in hs:
        if h["race_id"] not in have:
            continue
        f, o = fin.get((h["race_id"], h["num"]), (None, None))
        if f is None and o is None:
            continue  # 取消・除外(着順も確定の単勝も無い)は数えない。競走中止(着順なし・単勝あり)は外れとして数える
        a = table.setdefault(h["band"], {}).setdefault("big" if h["big"] else "compare", {"n": 0, "win": 0, "win_pay": 0, "top3": 0, "place_pay": 0})
        a["n"] += 1
        a["win"] += f == 1
        a["win_pay"] += pays.get((h["race_id"], "単勝", h["num"]), 0) if f == 1 else 0
        a["top3"] += f is not None and f <= 3
        a["place_pay"] += pays.get((h["race_id"], "複勝", h["num"]), 0) if (f is not None and f <= 3) else 0
    out = {"look": look, "at": now().isoformat(timespec="seconds"), "big_with_results": n_big, "table": table,
           "note": "配当は確定のオッズ。検定はしない(phase185 設計 7 章)。10〜20 頭は高配当 1 頭で見え方が大きく変わる"}
    logs.mkdir(parents=True, exist_ok=True)
    (logs / f"report_{look}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    base.mkdir(parents=True, exist_ok=True)
    with open(runs_p, "a", encoding="utf-8") as fp:
        fp.write(json.dumps({"look": look, "at": out["at"], "big_with_results": n_big, "file": f"reports/phase240_logs/report_{look}.json"},
                            ensure_ascii=False) + "\n")
    return {"ran": True, **out}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="phase240 中央の締切前の最後のオッズの記録")
    ap.add_argument("cmd", choices=("run", "counts", "report"))
    ap.add_argument("--date", default=None)
    a = ap.parse_args(argv)
    if a.cmd == "run":
        day = a.date or datetime.now(JST).date().isoformat()
        print(json.dumps(run(day), ensure_ascii=False, default=str))
    elif a.cmd == "counts":
        print(json.dumps(counts(), ensure_ascii=False, indent=1))
    else:
        print(json.dumps(report(), ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    import no_window  # 0B31 の 32 bit PowerShell・tasklist に黒い画面を出さない(11/08)
    no_window.install()
    sys.exit(main())
