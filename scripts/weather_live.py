"""phase288: 当日の中央の天候・馬場を JRA-VAN の速報開催情報 0B14 から取る(設計 reports/phase288_weather_live_design.md)。

  python scripts/weather_live.py probe [--dates D1,D2]   段 0: 平日の昼に 0B14 を日ごとに 1 回(既定は直近の中央の開催日 2 日)。
                                                          形・発表時刻・1 回の秒数を見て、keiba.db の結果ページ由来の天候・馬場と突き合わせる。
  python scripts/weather_live.py run [--date D]          開催日の常駐(タスク keiba-weather-live。中身は weather_live_run.py)
  python scripts/weather_live.py catchup|status [--date D] / counts

守り: 呼ぶ間は jvlink_lock.hold(時間割は短い呼び出しの blocked_short)。TARGET が動いている・確かめられないときは呼ばない。
中央の開催日と data/weather_live/STOP があれば呼ばない。時間切れ 30 秒で子を止める。設定を変える JV-Link のメソッドは呼ばない
(jv_rt_fetch.ps1 を -DataSpec 0B14 で呼ぶだけ)。
WE(1 行 40 バイト + 改行、仕様 102): 変更識別 1 初期(3 項目有効)・2 天候変更(馬場は 0)・3 馬場変更(天候は 0)。場ごとに発表時刻の順に、
0 でない項目だけ上書きする。最後まで 0 の項目は「確認できない」。データ区分が 1 でない行・その日でない行は読まずに印を付ける。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import subprocess
import sys
import time
from collections import Counter
from datetime import date as _date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import jvlink_lock  # noqa: E402
import jvlink_slots  # noqa: E402
import weather_live_common as wc  # noqa: E402
from jvodds import fetch as jf  # noqa: E402

BASE = wc.DATA_DIR
SPEC = "0B14"
WHO = "weather_live(phase288)"
CALL_TIMEOUT_SEC = 30
LOCK_WAIT = timedelta(minutes=10)
KEEP_DAYS = 6  # 0B14 の提供期間は 1 週間。それより古い日は呼ばない
MAIN_DB = ROOT / "keiba.db"
WEATHER_CODE = {"1": "晴", "2": "曇", "3": "雨", "4": "小雨", "5": "雪", "6": "小雪"}
GOING_CODE = {"1": "良", "2": "稍重", "3": "重", "4": "不良"}
ITEMS = (("weather", 34, WEATHER_CODE), ("turf", 35, GOING_CODE), ("dirt", 36, GOING_CODE))  # 0 始まりの位置(仕様の 35・36・37 バイト目)
CHANGE_KIND = {"1": "初めの状態", "2": "天候の変更", "3": "馬場の変更"}


# ---- WE の読みとたたみ方(テストあり) --------------------------------------------------------------
def parse_we(rec: bytes, order: int = 0) -> dict:
    """WE の 1 行(改行なし)→ dict。位置は JV-Data 仕様 102(docs/jravan/JV-Data4901.xlsx のフォーマット)。"""
    s = rec.decode("ascii", "replace")
    return {"order": order, "kubun": s[2:3], "made": s[3:11], "day": f"{s[11:15]}-{s[15:17]}-{s[17:19]}", "jyo": s[19:21],
            "kai": s[21:23], "nichi": s[23:25], "announced": s[25:33], "kind": s[33:34],
            "now": {k: s[p:p + 1] for k, p, _ in ITEMS}, "before": {k: s[p + 3:p + 4] for k, p, _ in ITEMS}, "len": len(rec)}


def announced_at(r: dict) -> datetime | None:
    """発表月日時分(MMDDhhmm)+ 開催年 → 時刻(JST)。「初めの状態」の行は前の日に作られ、発表時刻が 00000000(11/15 に実データで確かめた)
    → None(時刻なし。その日のいちばん初めに効かせる)。"""
    a = r["announced"]
    if a == "00000000":
        return None
    return datetime(int(r["day"][:4]), int(a[0:2]), int(a[2:4]), int(a[4:6]), int(a[6:8]), tzinfo=wc.JST)


def _order_key(r: dict) -> tuple:
    """時刻なし(初めの状態)を先に、あとは発表時刻の順、同じ時刻は応答の中の順。"""
    return (r["announced"] != "00000000", r["announced"], r["order"])


def fold(we: list[dict], day: str, until: datetime | None = None) -> tuple[dict, list[str]]:
    """場ごとに、発表時刻の順(同じ時刻は応答の中の順)に、0 でない項目だけ上書きする。until があればそれまでの発表だけ。
    戻り = ({場: {weather・turf・dirt: {value, code, announced_at} か None(確認できない)}}, 読まなかった行の印)。"""
    flags: list[str] = []
    good = []
    for r in we:
        if r["len"] < 40:
            flags.append(f"短い行({r['len']} バイト)")
        elif r["kubun"] != "1":
            flags.append(f"{r['jyo']} データ区分 {r['kubun']}")
        elif r["day"] != day:
            flags.append(f"{r['jyo']} 別の日 {r['day']}")
        else:
            good.append(r)
    out: dict = {}
    for r in sorted(good, key=_order_key):
        at = announced_at(r)
        if until is not None and at is not None and at > until:
            continue
        st = out.setdefault(r["jyo"], {k: None for k, _, _ in ITEMS})
        for k, _, table in ITEMS:
            code = r["now"][k]
            if code == "0":
                continue
            if code not in table:
                flags.append(f"{r['jyo']} {k} の知らないコード {code}")
                continue
            st[k] = {"value": table[code], "code": code, "announced_at": at.isoformat(timespec="minutes") if at else None,
                     "made": r["made"]}
    return out, flags


def history(we: list[dict], day: str) -> dict:
    """場ごとの発表の並び(初めの状態と変更)。変更前の値が前の状態とつながるかも見る(段 0 で確かめる)。"""
    out: dict = {}
    state: dict = {}
    for r in sorted((r for r in we if r["kubun"] == "1" and r["day"] == day and r["len"] >= 40), key=_order_key):
        prev = state.setdefault(r["jyo"], {k: "0" for k, _, _ in ITEMS})
        joined = all(r["before"][k] in ("0", prev[k]) or prev[k] == "0" for k, _, _ in ITEMS) if r["kind"] != "1" else None
        at = announced_at(r)
        out.setdefault(r["jyo"], []).append({"at": at.isoformat(timespec="minutes") if at else None, "made": r["made"],
                                             "kind": CHANGE_KIND.get(r["kind"], r["kind"]),
                                             "now": {k: r["now"][k] for k, _, _ in ITEMS}, "before": {k: r["before"][k] for k, _, _ in ITEMS},
                                             "joins_previous": joined})
        for k, _, _ in ITEMS:
            if r["now"][k] != "0":
                prev[k] = r["now"][k]
    return out


def read_raw(raw: Path) -> tuple[Counter, list[dict]]:
    """生(1 行 = ファイル名<TAB>レコード、cp932。日の終わりに gzip した .gz も)→ (レコードの種類ごとの数, WE の行)。"""
    import gzip

    data = gzip.decompress(raw.read_bytes()) if raw.suffix == ".gz" else raw.read_bytes()
    kinds: Counter = Counter()
    we = []
    for i, ln in enumerate(data.split(b"\n")):
        if b"\t" not in ln:
            continue
        rec = ln.split(b"\t", 1)[1].rstrip(b"\r")
        kinds[rec[:2].decode("ascii", "replace")] += 1
        if rec.startswith(b"WE"):
            we.append(parse_we(rec, i))
    return kinds, we


# ---- 段 0 の試し -------------------------------------------------------------------------------
def popen_ps(key: str, raw: Path, summary: Path):
    return subprocess.Popen([jf.PS32, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(jf.PS_SCRIPT),
                             "-Key", key, "-RawPath", str(raw), "-SummaryPath", str(summary), "-DataSpec", SPEC, "-BufSize", "2048"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


AFTER_LAST_POST = timedelta(minutes=30)


def race_day_busy(day: str, now: datetime, post_times=None) -> str | None:
    """中央の開催日の最後のレースの発走 + 30 分より前なら理由(開催日の他の係 phase240・242・246 を待たせない)。
    開催日でない日・最後のレースの後は None(ユーザー 11/15「今から取ってみて欲しい」で、開催日の夜も呼べるようにした)。"""
    if post_times is None:
        import jra_live
        post_times = jra_live.post_times
    posts = [datetime.fromisoformat(v) for k, v in (post_times(day) or {}).items() if len(k) == 12 and k[4:6] in jf.JRA_TRACKS and v]
    if posts and now < max(posts) + AFTER_LAST_POST:
        return f"中央の開催日は最後のレースの発走 + 30 分({max(posts) + AFTER_LAST_POST:%H:%M})より前は呼ばない"
    return None


def recent_race_days(today: _date, db: Path = MAIN_DB, n: int = 2) -> list[str]:
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=5)
    try:
        rows = conn.execute("SELECT DISTINCT date FROM races WHERE substr(race_id,5,2) BETWEEN '01' AND '10' AND date < ? AND date >= ? "
                            "ORDER BY date DESC LIMIT ?", (today.isoformat(), (today - timedelta(days=KEEP_DAYS)).isoformat(), n)).fetchall()
    finally:
        conn.close()
    return sorted(r[0] for r in rows)


def why_not_call(today: _date, base: Path = BASE, target=None, now=lambda: datetime.now(wc.JST), post_times=None) -> str | None:
    if (base / "STOP").exists():
        return "STOP がある"
    busy = race_day_busy(today.isoformat(), now(), post_times)
    if busy:
        return busy
    if target is None:
        from jvhist.target_src import target_running as target
    tr = target()
    if tr is None or tr:
        return "TARGET が動いている" if tr else "TARGET が動いているか確かめられない"
    return None


def call_once(day: str, base: Path = BASE, now=lambda: datetime.now(wc.JST), popen=popen_ps,
              hold=jvlink_lock.hold, blocked=jvlink_slots.blocked_short) -> tuple[dict, Path]:
    """0B14 をキー = その日で 1 回。開始の行 → lock(10 分まで待つ)→ 呼ぶ(30 秒で止める)→ 結果の行。(結果の行, 生のパス)。"""
    calls = base / "probe" / "calls.jsonl"
    t0 = now()
    wc.append_jsonl(calls, {"kind": "start", "day": day, "at": t0.isoformat(timespec="seconds")})
    stem = f"{SPEC}_{t0:%Y%m%d_%H%M%S}"
    raw, summ = base / "raw" / day / f"{stem}.txt", base / "raw" / day / f"{stem}.summary.json"
    raw.parent.mkdir(parents=True, exist_ok=True)

    def result(cls: str, why: str | None = None, **kw) -> tuple[dict, Path]:
        row = {"kind": "result", "day": day, "at": now().isoformat(timespec="seconds"), "class": cls, "why": why, **kw}
        wc.append_jsonl(calls, row)
        return row, raw
    try:
        with hold(WHO, until=(t0 + LOCK_WAIT).astimezone().replace(tzinfo=None), blocked=blocked) as h:
            called_at = now()
            started = time.perf_counter()
            p = popen(day.replace("-", ""), raw, summ)
            try:
                h.note_child(p.pid)
            except Exception:  # noqa: BLE001 - pid を書けなくても続ける
                pass
            try:
                p.wait(timeout=CALL_TIMEOUT_SEC)
            except subprocess.TimeoutExpired:
                p.kill()
                return result("timeout", f"{CALL_TIMEOUT_SEC} 秒で終わらない", called_at=called_at.isoformat(timespec="seconds"))
            seconds = round(time.perf_counter() - started, 1)
    except jvlink_lock.LockBusy as exc:
        return result("skipped", str(exc)[:200])
    s = json.loads(summ.read_text(encoding="utf-8")) if summ.exists() else {"exception": "summary が無い(PowerShell が落ちた)"}
    return result(jf.classify(s), None, called_at=called_at.isoformat(timespec="seconds"), seconds=seconds, init_rc=s.get("init_rc"),
                  open_rc=s.get("open_rc"), read_rc=s.get("read_rc"), records=s.get("records"), exception=s.get("exception"))


def db_races(day: str, db: Path = MAIN_DB) -> list[tuple]:
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=5)
    try:
        return conn.execute("SELECT race_id, surface, weather, track_condition FROM races WHERE date=? AND substr(race_id,5,2) BETWEEN '01' AND '10'",
                            (day,)).fetchall()
    finally:
        conn.close()


def compare(day: str, we: list[dict], races: list[tuple], posts: dict) -> dict:
    """発走の時点(発表時刻でたたむ)の値と、結果ページ由来の keiba.db の値の突き合わせ(読み違いの列。後取りなので遅れは見えない)。"""
    c: Counter = Counter()
    diffs = []
    for rid, surface, weather, going in races:
        post = posts.get(rid)
        if post is None:
            c["no_post_time"] += 1
            continue
        state, _ = fold(we, day, until=datetime.fromisoformat(post))
        st = state.get(rid[4:6]) or {}
        g_key = "dirt" if surface == "ダート" else "turf"  # 障害(surface なし)は芝の値(設計 D5、ここで確かめる)
        for item, jv, dbv in (("weather", st.get("weather"), weather), ("going", st.get(g_key), going)):
            if jv is None:
                c[f"{item}_jv_missing"] += 1
            elif not dbv:
                c[f"{item}_db_missing"] += 1
            elif jv["value"] == dbv:
                c[f"{item}_same"] += 1
            else:
                c[f"{item}_diff"] += 1
                diffs.append({"race_id": rid, "item": item, "surface": surface, "jv": jv["value"], "db": dbv, "post": post})
    return {"counts": dict(c), "diffs": diffs[:40]}


def analyze(day: str, raw: Path, db: Path = MAIN_DB, posts: dict | None = None) -> dict:
    """生の応答 → 種類ごとの行数・WE・日の終わりの値・発表の並び・結果ページとの突き合わせ。"""
    if posts is None:
        import jra_live
        posts = jra_live.post_times(day) or {}
    posts = {k: v for k, v in posts.items() if len(k) == 12 and k[4:6] in jf.JRA_TRACKS and v}
    kinds, we = read_raw(raw)
    final, flags = fold(we, day)
    hist = history(we, day)
    return {"kinds": dict(kinds), "we_rows": len(we), "flags": flags, "final": final, "history": hist,
            "initial": {j: next(({"made": h["made"], "now": h["now"]} for h in hs if h["kind"] == CHANGE_KIND["1"]), None)
                        for j, hs in hist.items()},
            "first_change": {j: min((h["at"] for h in hs if h["at"]), default=None) for j, hs in hist.items()},
            "all_joined": all(h["joins_previous"] is not False for hs in hist.values() for h in hs),
            "compare": compare(day, we, db_races(day, db), posts)}


def reanalyze(days: list[str], base: Path = BASE) -> dict:
    """呼び直さずに、残っている生の応答から probe_<日>.json の解析を書き直す(呼んだ行は残す)。"""
    out = {}
    for day in days:
        p = base / "probe" / f"probe_{day}.json"
        prev = wc.read_json(p)
        if not prev or not prev.get("raw"):
            out[day] = {"skip": "probe の結果か生の応答が無い"}
            continue
        keep = {k: prev[k] for k in ("day", "call", "raw", "raw_sha256") if k in prev}
        res = {**keep, "at": wc.now_iso(), "reanalyzed": True, **analyze(day, base / prev["raw"])}
        wc.write_json(p, res)
        out[day] = res
    return out


def probe(days: list[str], base: Path = BASE, today: _date | None = None) -> dict:
    today = today or datetime.now(wc.JST).date()
    why = why_not_call(today, base)
    if why:
        return {"skip": why}
    out = {}
    for day in days:
        if (today - _date.fromisoformat(day)).days > KEEP_DAYS:
            out[day] = {"skip": f"提供期間(1 週間)の外: {day}"}
            continue
        prev = wc.read_json(base / "probe" / f"probe_{day}.json")
        if prev and (prev.get("call") or {}).get("class") in ("ok", "no_data"):
            out[day] = {"skip": f"もう取れた({prev['call'].get('at')}、{prev['call'].get('class')})"}  # 予約の 2 回目・3 回目は呼ばない
            continue
        row, raw = call_once(day, base)
        res: dict = {"call": row}
        if row["class"] in ("ok", "no_data") and raw.exists():
            res.update(raw=raw.relative_to(base).as_posix(), raw_sha256=hashlib.sha256(raw.read_bytes()).hexdigest())
            try:
                res.update(analyze(day, raw))
            except Exception as exc:  # noqa: BLE001 - 無人の予約で落ちて同じ日を呼び直さないように、結果のファイルは必ず書く(生は残る)
                res["analysis_error"] = f"{type(exc).__name__}: {exc}"[:300]
        out[day] = res
        wc.write_json(base / "probe" / f"probe_{day}.json", {"day": day, "at": wc.now_iso(), **res})
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="phase288 当日の中央の天候・馬場(0B14)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("probe", "reanalyze"):
        sub.add_parser(name).add_argument("--dates", default=None, help="カンマ区切り。既定は直近の中央の開催日 2 日")
    for name in ("run", "catchup", "status"):
        sub.add_parser(name).add_argument("--date", default=None, help="既定は今日")
    sub.add_parser("counts")
    a = ap.parse_args(argv)
    today = datetime.now(wc.JST).date()
    if a.cmd in ("run", "catchup", "status", "counts"):  # 開催日の常駐とその読み(設計 3 章)
        import weather_live_run as wr

        day = getattr(a, "date", None) or today.isoformat()
        out = {"run": lambda: wr.run(day), "catchup": lambda: wr.catchup(day), "status": lambda: wr.status(day),
               "counts": wr.counts}[a.cmd]()
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return 0
    days = a.dates.split(",") if a.dates else recent_race_days(today)
    out = probe(days, today=today) if a.cmd == "probe" else reanalyze(days)
    summary = {d: ({"call": {k: v.get("call", {}).get(k) for k in ("class", "why", "seconds", "open_rc", "records")},
                    "kinds": v.get("kinds"), "we_rows": v.get("we_rows"), "first_change": v.get("first_change"),
                    "all_joined": v.get("all_joined"), "analysis_error": v.get("analysis_error"),
                    "compare": (v.get("compare") or {}).get("counts")} if isinstance(v, dict) and "call" in v else v)
               for d, v in out.items()} if "skip" not in out else out
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    import no_window  # 32 bit PowerShell に黒い画面を出さない(11/08)

    no_window.install()
    raise SystemExit(main())
