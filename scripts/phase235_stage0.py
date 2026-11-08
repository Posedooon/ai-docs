"""phase235 段 0: 地方(nar.netkeiba.com)のオッズのページを 1 レース 1 回だけ描画して、中央と同じ読み取りが通るかを確かめる。

設計 reports/phase235_nar_place_odds_design.md 5 章。ユーザーの承認(2026-11-08「進む」)の後に 1 回だけ起動する。
- 対象: --date の地方の朝の予想(nar_pre.morning_rows)のうち、発走が今から 15 分より後で最も早いレース。発走 30 分前まで待つ(上限 --wait-max-min)。
- 守り: logs/backfill_nar.pause・.stop・logs/nar_pre/ODDS_STOP があれば呼ばない。要約のファイルがあれば 2 回目は呼ばない。robots を先に確かめる。
  Bot 対策・403・429・503 なら記録して終わる(回避・取り直しはしない)。
- 記録: 生の HTML は data/rt_probe/phase235/<日>/<race_id>.html(git の外)。要約 reports/phase235_logs/stage0_<日>.json には
  API の名前(URL のパス)と status、読めた単勝・複勝の頭数、発表時刻の有無だけ(**オッズの値は書かない**)。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from keiba_ai import odds as ko  # noqa: E402
from keiba_ai.odds import JST  # noqa: E402

NAR_ODDS_URL = "https://nar.netkeiba.com/odds/index.html?race_id={race_id}&type=b1"
USER_AGENT = "keiba-ai-research/0.1 (personal, non-commercial)"  # keiba_ai.cli.DEFAULT_USER_AGENT と同じ(cli は重いので写し)
NAR_DB = ROOT / "keiba_nar.db"
RAW = ROOT / "data" / "rt_probe" / "phase235"
LOGS = ROOT / "reports" / "phase235_logs"
STOPS = (ROOT / "logs" / "backfill_nar.pause", ROOT / "logs" / "backfill_nar.stop", ROOT / "logs" / "nar_pre" / "ODDS_STOP")
BEFORE = timedelta(minutes=30)
MIN_AHEAD = timedelta(minutes=15)
RENDER_WAIT, NAV_TIMEOUT_MS = 8.0, 20000
BLOCKED = frozenset({"image", "font", "media"})
ALLOWED_HOSTS = ("netkeiba.com", "ajax.googleapis.com")


def summary_path(day: str) -> Path:
    return LOGS / f"stage0_{day}.json"


def note(day: str, why: str) -> None:
    """呼ばずに終わった理由(pythonw は標準出力が残らないので)。要約とは別のファイルで、2 回目の起動を妨げない。"""
    LOGS.mkdir(parents=True, exist_ok=True)
    with open(LOGS / f"stage0_{day}.note.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": ko.now_jst_iso(), "why": why}, ensure_ascii=False) + "\n")


def pick_race(conn, day: str, now: datetime) -> tuple[str, datetime] | None:
    import nar_pre
    rows = nar_pre.morning_rows(conn, day)
    cands = []
    for rid, r in rows.items():
        if not r["post_time"]:
            continue
        p = datetime.fromisoformat(r["post_time"])
        if p - now >= MIN_AHEAD:
            cands.append((p, rid))
    if not cands:
        return None
    p, rid = min(cands)
    return rid, p


def render(url: str, user_agent: str = USER_AGENT, render_wait: float = RENDER_WAIT) -> dict:
    """描画して HTML・HTTP の状態・netkeiba の API の応答(URL のパスと status)を返す。中央の _render_with_playwright と同じ遮断。"""
    from playwright.sync_api import sync_playwright

    apis: list[dict] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page(user_agent=user_agent)

            def _route(route) -> None:
                req = route.request
                host = (urlsplit(req.url).hostname or "").lower()
                ok = any(host == s or host.endswith("." + s) for s in ALLOWED_HOSTS)
                if req.resource_type in BLOCKED or not ok:
                    route.abort()
                else:
                    route.continue_()

            def _on_response(resp) -> None:
                u = urlsplit(resp.url)
                if "netkeiba.com" in (u.hostname or "") and "api" in u.path.lower():
                    try:
                        st = ko.parse_jsonp_status(resp.text())
                    except Exception:  # noqa: BLE001
                        st = None
                    apis.append({"path": u.path, "status": st, "http": resp.status})

            page.route("**/*", _route)
            page.on("response", _on_response)
            resp = page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
            deadline = time.monotonic() + render_wait
            while not apis and time.monotonic() < deadline:
                page.wait_for_timeout(250)
            page.wait_for_timeout(1500)
            html = page.content()
            http = resp.status if resp is not None else None
        finally:
            browser.close()
    return {"html": html, "http": http, "apis": apis}


def summarize(rid: str, url: str, rendered: dict, fetched_at: str) -> dict:
    block = ko.detect_bot_block(rendered["html"], rendered["http"])
    apis = rendered["apis"]
    marker = [a for a in apis if "api_get_jra_odds" in a["path"]]
    raw = (marker[-1]["status"] if marker else (apis[-1]["status"] if apis else None))
    snap = ko.build_snapshot(rid, rendered["html"], raw, url, fetched_at)
    win = [q for q in snap.quotes if q.bet_type == ko.BET_TYPE_WIN]
    place = [q for q in snap.quotes if q.bet_type == ko.BET_TYPE_PLACE]
    return {"race_id": rid, "url": url, "fetched_at": fetched_at, "http": rendered["http"], "block": block,
            "apis": [{"path": a["path"], "status": a["status"], "http": a["http"]} for a in apis],
            "jra_marker_seen": bool(marker), "raw_status": raw, "status": snap.status.value, "reason": snap.reason,
            "odds_as_of_read": snap.odds_as_of is not None, "win_rows": len(win), "win_usable": sum(q.usable for q in win),
            "place_rows": len(place), "place_usable": sum(q.usable for q in place),
            "place_has_range": sum(1 for q in place if q.odds_low is not None and q.odds_high is not None and q.odds_low != q.odds_high),
            "html_len": len(rendered["html"])}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True)
    ap.add_argument("--race", help="レースを指定(無ければ発走の近い 1 つ)")
    ap.add_argument("--wait-max-min", type=int, default=240)
    ap.add_argument("--now-fetch", action="store_true", help="発走 30 分前まで待たず今すぐ(確かめ用)")
    a = ap.parse_args(argv)
    LOGS.mkdir(parents=True, exist_ok=True)
    out = summary_path(a.date)
    if out.exists():
        print(f"段 0 はもう済み: {out}")
        return 0
    for s in STOPS:
        if s.exists():
            note(a.date, f"停止の印がある: {s}")
            return 2
    now = datetime.now(JST)
    if a.race:
        rid, post = a.race, None
    else:
        pick, waited = None, 0.0
        while pick is None:  # 朝の予想がまだ無ければ 10 分おきに待つ(上限 --wait-max-min)
            conn = sqlite3.connect(f"file:{NAR_DB.as_posix()}?mode=ro", uri=True)
            try:
                pick = pick_race(conn, a.date, datetime.now(JST))
            finally:
                conn.close()
            if pick is None:
                if waited >= a.wait_max_min * 60:
                    note(a.date, "対象のレースが無い(朝の予想がまだか、発走 15 分前を過ぎた)")
                    return 3
                print("朝の予想がまだ無い。10 分待つ")
                time.sleep(600)
                waited += 600
        rid, post = pick
        now = datetime.now(JST)
    if post is not None and not a.now_fetch:
        target = post - BEFORE
        wait = (target - now).total_seconds()
        if wait > a.wait_max_min * 60:
            note(a.date, f"待ちが長すぎる({wait / 60:.0f} 分)")
            return 4
        if wait > 0:
            print(f"{rid} 発走 {post.isoformat()} の 30 分前 {target.isoformat()} まで待つ({wait / 60:.0f} 分)")
            time.sleep(wait)
    for s in STOPS:
        if s.exists():
            note(a.date, f"停止の印がある(待ちの後): {s}")
            return 2
    url = NAR_ODDS_URL.format(race_id=rid)
    import requests
    from keiba_ai.fetcher import RobotsChecker
    if not RobotsChecker(session=requests.Session()).is_allowed(url):
        rec = {"race_id": rid, "url": url, "fetched_at": ko.now_jst_iso(), "robots": "disallow"}
        out.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
        print("robots が不許可。呼ばない")
        return 5
    time.sleep(3)
    fetched_at = ko.now_jst_iso()
    try:
        rendered = render(url)
    except Exception as exc:  # noqa: BLE001
        rec = {"race_id": rid, "url": url, "fetched_at": fetched_at, "error": f"{type(exc).__name__}: {exc}"[:300]}
        out.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps(rec, ensure_ascii=False))
        return 6
    raw_dir = RAW / a.date
    raw_dir.mkdir(parents=True, exist_ok=True)
    (raw_dir / f"{rid}.html").write_text(rendered["html"], encoding="utf-8")
    rec = summarize(rid, url, rendered, fetched_at)
    out.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(rec, ensure_ascii=False, indent=1))
    return 0 if rec["block"] is None else 7


if __name__ == "__main__":
    import no_window  # 画面なし(pythonw)のこのプロセスから起こす子に黒い画面を出さない(11/08)
    no_window.install()
    sys.exit(main())
