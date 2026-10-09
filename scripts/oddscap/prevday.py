"""前の開催日のレースの一覧(独立の情報源 = JRA 公式のレース結果。設計 7.7 条件6 の 1・5b・5c)。

JRA の「過去レース結果検索」の月のページ → 開催ごとのレース一覧(backfill_blinker と同じページの形)。
取得は GatedSession(kind = prev_day_list)を通す。結果は keiba_odds.db の prev_day_lists に記録し、
朝の予想の処理はその記録を読むだけ(朝の予想は JRA に触らない)。
"""
from __future__ import annotations

import json
import re
from datetime import date

from . import state

URL = "https://www.jra.go.jp/JRADB/accessS.html"
START_CNAME = "pw01skl00999999/B3"
_DOACTION = re.compile(r"doAction\('/JRADB/accessS\.html',\s*'([^']+)'\)")
_HREF = re.compile(r"accessS\.html\?CNAME=(pw01s[^\"'&\s]+)")
MONTH_RE = re.compile(r"pw01skl10(\d{6})/[0-9A-F]{2}")
KAISAI_RE = re.compile(r"pw01srl\d{2}(\d{2})(\d{4})(\d{2})(\d{2})(\d{8})/[0-9A-F]{2}")
RACE_RE = re.compile(r"pw01sde\d{2}(\d{2})(\d{4})(\d{2})(\d{2})(\d{2})(\d{8})/[0-9A-F]{2}")
JRA_TRACKS = {f"{i:02d}" for i in range(1, 11)}


def cnames_in(html: str) -> list[str]:
    return list(dict.fromkeys(_DOACTION.findall(html) + _HREF.findall(html)))


def kaisai_of(html: str) -> list[tuple[str, str, str]]:
    """月のページの開催: (日付 YYYY-MM-DD, 場, cname)。"""
    out = []
    for c in cnames_in(html):
        m = KAISAI_RE.fullmatch(c)
        if m and m.group(1) in JRA_TRACKS:
            ymd = m.group(5)
            out.append((f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:]}", m.group(1), c))
    return out


def races_of(html: str) -> list[dict]:
    """開催のページのレース: race_id(netkeiba の形 = 年+場+回+日+R)と R。中止の表示の読み取りは未確認なので持たない。"""
    out = {}
    for c in cnames_in(html):
        m = RACE_RE.fullmatch(c)
        if m:
            track, year, kai, day, r, _ymd = m.groups()
            out[f"{year}{track}{kai}{day}{r}"] = {"race_id": f"{year}{track}{kai}{day}{r}", "track": track, "r": int(r)}
    return sorted(out.values(), key=lambda x: x["race_id"])


def month_links(html: str) -> dict[str, str]:
    return {m.group(1): c for c in cnames_in(html) if (m := MONTH_RE.fullmatch(c))}


def previous_race_day(kaisai: list[tuple[str, str, str]], today: str) -> str | None:
    days = sorted({d for d, _t, _c in kaisai if d < today})
    return days[-1] if days else None


def fetch_prev_day_list(session, today: str) -> dict:
    """D_prev(今日より前の最後の中央の開催日)と、その日の場ごとのレースの一覧を取り、prev_day_lists に記録する。
    取れなければ status='unavailable'(正常と推定しない)。"""
    from .gate import GatedFetcher
    f = GatedFetcher(session)
    rec = {"for_date": today, "d_prev": None, "tracks": {}}
    status, reason = "ok", None
    try:
        session.current_race_id = None
        html = f.post(URL, {"cname": START_CNAME}).content.decode("cp932", errors="replace")
        kaisai = kaisai_of(html)
        d_prev = previous_race_day(kaisai, today)
        if d_prev is None:  # 月の初め: 前の月のページへ
            y, m = int(today[:4]), int(today[5:7])
            prev = f"{y}{m - 1:02d}" if m > 1 else f"{y - 1}12"
            link = month_links(html).get(prev)
            if link is None:
                raise ValueError(f"{prev} の月のリンクが無い")
            html = f.post(URL, {"cname": link}).content.decode("cp932", errors="replace")
            kaisai = kaisai_of(html)
            d_prev = previous_race_day(kaisai, today)
        if d_prev is None:
            raise ValueError("前の開催日を決められない")
        rec["d_prev"] = d_prev
        for d, track, cname in sorted(kaisai):
            if d != d_prev:
                continue
            page = f.post(URL, {"cname": cname}).content.decode("cp932", errors="replace")
            races = races_of(page)
            if not races:
                raise ValueError(f"開催 {cname} にレースのリンクが無い")
            rec["tracks"][track] = races
        if not rec["tracks"]:
            raise ValueError("前の開催日の開催が見つからない")
    except Exception as exc:  # noqa: BLE001 - 取れなければ記録して「未確認」
        status, reason = "unavailable", f"{type(exc).__name__}: {exc}"
    session.conn.execute(
        "INSERT INTO prev_day_lists (date, fetched_at, for_date, source, races_json, status, reason) VALUES (?,?,?,?,?,?,?)",
        (session.day, state.now_iso(), today, "jra", json.dumps(rec, ensure_ascii=False), status, reason))
    return {"status": status, "reason": reason, **rec}


def latest_record(conn, today: str) -> dict | None:
    row = conn.execute("SELECT races_json, status, reason FROM prev_day_lists WHERE for_date=? ORDER BY fetched_at DESC LIMIT 1",
                       (today,)).fetchone()
    if row is None:
        return None
    d = json.loads(row[0] or "{}")
    d.update(status=row[1], reason=row[2])
    return d


def _check(d: str) -> None:
    date.fromisoformat(d)
