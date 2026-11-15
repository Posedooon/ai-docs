"""phase289: 地方の当日の天候・馬場を、今の取得が残すページから読んで記録する(設計 reports/phase289_nar_weather_live_design.md)。

  python scripts/weather_live_nar.py read [--date D]     タスク keiba-weather-nar(毎日 09:40〜22:10 の 10 分おき)が起こす。
                                                         その日のページを全部読み直し、data/weather_live/nar_<日>.json を作り直す。
  python scripts/weather_live_nar.py status [--date D]   その日の場ごとの今の値と、読んだ回の数を見るだけ
  python scripts/weather_live_nar.py counts [--from D] [--to D]
                                                         レースごとに、発走の時点の値と結果ページの値の違い・発走前の値が無い・読めない語の数

読むだけ: keiba_nar.db の nar_shutuba(朝の nar_predict・発走前の nar_pre の出馬表)と nar_live_results(nar_bias_live の結果ページ)。
取得はしない。nar_predict・nar_pre・nar_bias_live・parser.py・nar.py は変えない。ばんえいは外す(当日のページが残らない)。
ページごとに 知った時刻(取れた時刻)と 値の時刻(出馬表 = 取れた時刻、結果ページ = そのレースの発走)を持つ。
時刻 t の値 = t までに取れたページのうち、項目ごとに値の時刻が一番新しい物(値の無い項目は数えない)。
天候は場ごと、馬場は場 × 芝・ダート。値が無ければ「確認できない」(良・晴にしない)。記録だけで予想にはつながない。
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import time
import zlib
from collections import Counter
from datetime import date as _date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import weather_live_common as wc  # noqa: E402

NAR_DB = ROOT / "keiba_nar.db"
DEF_VERSION = "phase289-v1"
BANEI = "65"
JRA = frozenset(f"{i:02d}" for i in range(1, 11))
OPEN_TIMEOUT_SEC = 2
RESERVED = ("2026-07-01", "2026-09-30")  # 地方の取り置き(過去走として読むだけ。この道具は読まない)
WEATHER = {"晴": "晴", "曇": "曇", "雨": "雨", "小雨": "小雨", "雪": "雪", "小雪": "小雪"}
GOING = {"良": "良", "稍": "稍重", "稍重": "稍重", "重": "重", "不": "不良", "不良": "不良"}
NOT_YET = {"−", "-", "ー", "―", "‐", "－", ""}
PAGE_NAME = {"shutuba": "出馬表", "result": "結果"}
_W = re.compile(r"天候[:：]\s*(\S+?)(?:\s|/|$)")
_G = re.compile(r"馬場[:：]\s*(\S+?)(?:\s|/|$)")
_POST = re.compile(r"(\d{1,2}):(\d{2})発走")
_SURF = re.compile(r"(芝|ダ|障)\s*\d+m")


def day_path(day: str, base: Path = wc.DATA_DIR) -> Path:
    return base / f"nar_{day}.json"


def reads_path(day: str, base: Path = wc.DATA_DIR) -> Path:
    return base / f"nar_reads_{day}.jsonl"


# ---- ページの読み(テストあり) ---------------------------------------------------------------------
def parse_data01(text: str) -> dict:
    """RaceData01 の文字 → 天候・馬場・面・発走。「−」や欄が無い項目は None(確認できない)。
    知らない語は値にせず unknown に入れる。「予報」とあれば、読んだ値は forecast に入れて発表の値にはしない。"""
    out: dict = {"weather": None, "going": None, "surface": None, "post": None, "forecast": None, "unknown": []}
    m = _SURF.search(text)
    out["surface"] = m.group(1) if m else None
    p = _POST.search(text)
    out["post"] = f"{int(p.group(1)):02d}:{p.group(2)}" if p else None
    vals = {}
    for key, rx, table in (("weather", _W, WEATHER), ("going", _G, GOING)):
        mm = rx.search(text)
        raw = mm.group(1) if mm else ""
        if raw in NOT_YET:
            continue
        if raw in table:
            vals[key] = table[raw]
        else:
            out["unknown"].append(f"{key}:{raw}")
    if "予報" in text:
        out["forecast"] = vals or None
    else:
        out.update(vals)
    return out


_D01 = re.compile(r'<div[^>]*class="RaceData01"[^>]*>(.*?)</div>', re.S)
_TAG = re.compile(r"<[^>]+>")


def data01_text(html: str) -> str:
    """RaceData01 の文字。ページ全体を組み立てずに正規表現で切り出す(1 ページ 35 ms → 1 ms 未満)。
    切り出せないときだけ BeautifulSoup で読む(どちらも無ければ空)。"""
    import html as _html

    m = _D01.search(html)
    if m is not None and "<div" not in m.group(1):
        return " ".join(_html.unescape(_TAG.sub(" ", m.group(1))).split())
    from bs4 import BeautifulSoup

    d = BeautifulSoup(html, "lxml").find(class_="RaceData01")
    return d.get_text(" ", strip=True) if d is not None else ""


def observe(day: str, race_id: str, kind: str, fetched_at: str, html: str) -> dict:
    """1 ページ → 1 つの観測。kind は "shutuba" か "result"。値の時刻は 出馬表 = 取れた時刻・結果 = 発走(読めなければ None)。"""
    v = parse_data01(data01_text(html))
    known = datetime.fromisoformat(fetched_at)
    post_at = datetime.fromisoformat(f"{day}T{v['post']}:00+09:00") if v["post"] else None
    return {"race_id": race_id, "track": race_id[4:6], "kind": kind, "known_at": known,
            "value_at": known if kind == "shutuba" else post_at, "post_at": post_at, "surface": v["surface"],
            "weather": v["weather"], "going": v["going"], "forecast": v["forecast"], "unknown": v["unknown"]}


def pick(obs: list[dict], t: datetime, key: str, track: str, surface: str | None = None) -> dict | None:
    """時刻 t の値: t までに取れた観測のうち、key の値があり値の時刻が一番新しい物(同じなら後に取れた物)。
    馬場は同じ面(芝・ダート)の観測だけを見る。無ければ None(確認できない)。"""
    best = None
    for o in obs:
        if o["track"] != track or o[key] is None or o["value_at"] is None or o["known_at"] > t:
            continue
        if key == "going" and o["surface"] != surface:
            continue
        if best is None or (o["value_at"], o["known_at"]) > (best["value_at"], best["known_at"]):
            best = o
    return best


# ---- その日の見え方 -----------------------------------------------------------------------------
def _iso(t: datetime | None) -> str | None:
    return t.isoformat(timespec="seconds") if t is not None else None


def brief(o: dict | None, key: str) -> dict | None:
    if o is None:
        return None
    return {"value": o[key], "value_at": _iso(o["value_at"]), "known_at": _iso(o["known_at"]),
            "page": PAGE_NAME[o["kind"]], "race_id": o["race_id"]}


def history(mine: list[dict], key: str, surface: str | None = None) -> list[dict]:
    """値の時刻の順に並べたときの変わり目。変わった時刻は「前の値の時刻と今の値の時刻の間」(発表時刻はページに無い)。"""
    seq = sorted((o for o in mine if o[key] is not None and o["value_at"] is not None
                  and (key != "going" or o["surface"] == surface)), key=lambda o: (o["value_at"], o["known_at"]))
    out = []
    for a, b in zip(seq, seq[1:]):
        if a[key] != b[key]:
            out.append({"from": a[key], "to": b[key], "after": _iso(a["value_at"]), "by": _iso(b["value_at"]),
                        "page": PAGE_NAME[b["kind"]], "race_id": b["race_id"]})
    return out


def observations(day: str, shutuba_rows, result_rows) -> list[dict]:
    obs = []
    for rid, at, body in shutuba_rows:
        obs.append(observe(day, rid, "shutuba", at, zlib.decompress(body).decode("utf-8", "replace")))
    for rid, at, body in result_rows:
        obs.append(observe(day, rid, "result", at, zlib.decompress(body).decode("utf-8", "replace")))
    return obs


def build_view(day: str, obs: list[dict], now: datetime) -> dict:
    tracks: dict = {}
    for tr in sorted({o["track"] for o in obs}):
        mine = [o for o in obs if o["track"] == tr]
        surfaces = sorted({o["surface"] for o in mine if o["surface"]})
        tracks[tr] = {"weather": brief(pick(mine, now, "weather", tr), "weather"),
                      "going": {s: brief(pick(mine, now, "going", tr, s), "going") for s in surfaces},
                      "history": {"天候": history(mine, "weather"), **{f"馬場 {s}": history(mine, "going", s) for s in surfaces}}}
    races: dict = {}
    for rid in sorted({o["race_id"] for o in obs}):
        ro = [o for o in obs if o["race_id"] == rid]
        post_at = next((o["post_at"] for o in ro if o["post_at"]), None)
        surface = next((o["surface"] for o in ro if o["surface"]), None)
        mine = [o for o in obs if o["track"] == rid[4:6]]
        before = None
        if post_at is not None:
            before = {"weather": brief(pick(mine, post_at, "weather", rid[4:6]), "weather"),
                      "going": brief(pick(mine, post_at, "going", rid[4:6], surface), "going")}
        res = [o for o in ro if o["kind"] == "result"]
        r = max(res, key=lambda o: o["known_at"]) if res else None
        races[rid] = {"post_at": _iso(post_at), "surface": surface, "before_post": before,
                      "result": {"weather": r["weather"], "going": r["going"], "known_at": _iso(r["known_at"])} if r else None}
    return {"day": day, "def": DEF_VERSION, "built_at": _iso(now), "unknown_value": wc.UNKNOWN,
            "source": "keiba_nar.db の nar_shutuba・nar_live_results(読むだけ)", "tracks": tracks, "races": races,
            "flags": {"unknown": [f"{o['race_id']} {PAGE_NAME[o['kind']]} {u}" for o in obs for u in o["unknown"]],
                      "forecast_pages": sum(1 for o in obs if o["forecast"]),
                      "no_post_time": sum(1 for o in obs if o["kind"] == "result" and o["value_at"] is None)}}


# ---- 読む ----------------------------------------------------------------------------------------
def _reserved(day: str) -> bool:
    return RESERVED[0] <= day <= RESERVED[1]


def load_pages(day: str, db: Path = NAR_DB) -> tuple[list, list]:
    """その日の地方(ばんえい・中央を除く)のページ。1 回の読みで取り出して閉じる(書く側は 30 秒まで待つ)。"""
    if _reserved(day):
        raise ValueError(f"取り置きの窓({RESERVED[0]}〜{RESERVED[1]})の日は読まない: {day}")
    ymd = day.replace("-", "")
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=OPEN_TIMEOUT_SEC)
    try:
        sh = conn.execute("SELECT race_id, fetched_at, body FROM nar_shutuba WHERE substr(race_id,1,4)=? AND substr(race_id,7,4)=?",
                          (ymd[:4], ymd[4:])).fetchall()
        rs = conn.execute("SELECT race_id, fetched_at, html_zlib FROM nar_live_results WHERE date=?", (day,)).fetchall()
    finally:
        conn.close()

    def keep(rid: str) -> bool:
        return len(rid) == 12 and rid[4:6] not in JRA and rid[4:6] != BANEI
    return [r for r in sh if keep(r[0])], [r for r in rs if keep(r[0])]


def read(day: str, db: Path = NAR_DB, base: Path = wc.DATA_DIR, now=lambda: datetime.now(wc.JST)) -> dict:
    t0 = time.perf_counter()
    row: dict = {"at": wc.now_iso(), "day": day}
    try:
        sh, rs = load_pages(day, db)
    except sqlite3.Error as exc:
        row.update(result="skipped", why=f"keiba_nar.db を開けない・読めない: {exc}")
        wc.append_jsonl(reads_path(day, base), row)
        return row
    row.update(shutuba_rows=len(sh), result_rows=len(rs), read_ms=round((time.perf_counter() - t0) * 1000))
    if not sh and not rs:
        row.update(result="no_pages", why="その日の地方のページが無い(地方の予想が無い日か、まだ朝の取得の前)")
        wc.append_jsonl(reads_path(day, base), row)
        return row
    view = build_view(day, observations(day, sh, rs), now())
    wc.write_json(day_path(day, base), view)
    row.update(result="ok", tracks=len(view["tracks"]), races=len(view["races"]), unknown=len(view["flags"]["unknown"]),
               ms=round((time.perf_counter() - t0) * 1000))
    wc.append_jsonl(reads_path(day, base), row)
    return row


def status(day: str, base: Path = wc.DATA_DIR) -> dict:
    view = wc.read_json(day_path(day, base))
    rows = []
    if reads_path(day, base).exists():
        rows = [json.loads(x) for x in reads_path(day, base).read_text(encoding="utf-8").splitlines() if x.strip()]
    res = Counter(r.get("result") for r in rows)

    def show(b):
        return b["value"] if b else wc.UNKNOWN
    tracks = {}
    for tr, v in ((view or {}).get("tracks") or {}).items():
        tracks[tr] = {"天候": show(v["weather"]), **{f"馬場 {s}": show(g) for s, g in v["going"].items()},
                      "変化": sum(len(h) for h in v["history"].values())}
    return {"day": day, "reads": dict(res), "last_read": rows[-1] if rows else None,
            "built_at": (view or {}).get("built_at"), "tracks": tracks}


def counts(d_from: str, d_to: str, db: Path = NAR_DB) -> dict:
    """日ごとに、レースの発走の時点の値と結果ページの値の違い。違い = 発走前に変わったか出馬表の遅れ(分けられない)。"""
    if d_from <= RESERVED[1] and d_to >= RESERVED[0]:
        raise SystemExit(f"取り置きの窓({RESERVED[0]}〜{RESERVED[1]})にかかる期間は数えない")
    out: dict = {"days": {}, "total": Counter()}
    d = _date.fromisoformat(d_from)
    while d <= _date.fromisoformat(d_to):
        day = d.isoformat()
        d += timedelta(days=1)
        sh, rs = load_pages(day, db)
        if not sh and not rs:
            continue
        view = build_view(day, observations(day, sh, rs), datetime.fromisoformat(f"{day}T23:59:59+09:00"))
        c: Counter = Counter()
        for r in view["races"].values():
            c["races"] += 1
            for item in ("weather", "going"):
                bv = ((r["before_post"] or {}).get(item) or {}).get("value")
                rv = (r["result"] or {}).get(item)
                if bv is None:
                    c[f"{item}_before_missing"] += 1
                if rv is None:
                    c[f"{item}_result_missing"] += 1
                if bv is not None and rv is not None:
                    c[f"{item}_{'same' if bv == rv else 'diff'}"] += 1
        c["changes"] = sum(len(h) for v in view["tracks"].values() for h in v["history"].values())
        c["unknown_words"] = len(view["flags"]["unknown"])
        c["forecast_pages"] = view["flags"]["forecast_pages"]
        c["no_post_time"] = view["flags"]["no_post_time"]
        out["days"][day] = dict(c)
        out["total"].update(c)
    out["total"] = dict(out["total"])
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="phase289 地方の当日の天候・馬場の記録(読むだけ)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("read", "status"):
        sub.add_parser(name).add_argument("--date", default=None)
    pc = sub.add_parser("counts")
    pc.add_argument("--from", dest="d_from", default=None)
    pc.add_argument("--to", dest="d_to", default=None)
    a = ap.parse_args(argv)
    today = datetime.now(wc.JST).date()
    if a.cmd == "read":
        out = read(a.date or today.isoformat())
    elif a.cmd == "status":
        out = status(a.date or today.isoformat())
    else:
        out = counts(a.d_from or (today - timedelta(days=7)).isoformat(), a.d_to or today.isoformat())
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    import no_window  # タスク(pythonw)の入口。黒い画面を出さない(11/08)

    no_window.install()
    raise SystemExit(main())
