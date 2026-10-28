"""予想サイト(viz/site)の閲覧のサーバー(phase63 2.2)。127.0.0.1 だけで待ち受ける。

標準の http.server との違い: 全部の応答に Cache-Control: no-cache と ETag(サイズ + 更新時刻 ns)を付ける。
ブラウザは毎回確かめ、変わっていなければ 304 を受け取る(作り直した後に古いページを出し続けない)。
phase126: 自分の馬券の記録の口(/api/bets)。書き込みは data/bets/bets.jsonl に追記だけ。本文は 8KB まで、JSON 以外は 400。
phase148: 合言葉は外した(ユーザーの決め 2026-10-28)。Funnel の URL を知る人は誰でも書けるので、量だけを抑える:
POST は 2 秒に 1 回・1 日 300 件まで(超えたら 429)。
使い方: python scripts/site_server.py [ポート]   (live_launcher が常駐の子として起動する)
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "viz" / "site"
BETS = ROOT / "data" / "bets" / "bets.jsonl"
MAX_BODY = 8 * 1024
API = "/api/bets"
JST = timezone(timedelta(hours=9))
POST_MIN_SEC = 2.0  # phase148: POST の間隔の下限(受け付けた POST から数える)
POST_DAY_LIMIT = 300  # phase148: 1 日(JST)に追記する行の上限(取り消しの行も数える)


class NoCacheHandler(SimpleHTTPRequestHandler):
    bets_path: Path = BETS
    post_min_sec: float = POST_MIN_SEC
    post_day_limit: int = POST_DAY_LIMIT
    _post_lock = threading.Lock()
    _last_post = float("-inf")
    _day = ""
    _day_count = 0

    def _etag(self) -> str | None:
        try:
            st = os.stat(self.translate_path(self.path))
        except OSError:
            return None
        return f'"{st.st_size:x}-{st.st_mtime_ns:x}"'

    def send_head(self):
        tag = self._etag()
        if tag and self.headers.get("If-None-Match") == tag:
            self.send_response(304)
            self.send_header("ETag", tag)
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            return None
        self._tag = tag
        return super().send_head()

    def end_headers(self):
        if getattr(self, "_tag", None):
            self.send_header("ETag", self._tag)
            self._tag = None
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def log_message(self, fmt, *args):  # 本文は出さない(考察を残さない)
        if self.path.startswith(API):
            return
        super().log_message(fmt, *args)

    # ---- API(phase126) ----
    def _json(self, code: int, obj) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _post_allowed(self) -> bool:
        """POST の量の上限(phase148)。間隔は受け付けた POST から数え、断った POST では進めない。"""
        cls = type(self)
        with cls._post_lock:
            now = time.monotonic()
            today = datetime.now(JST).date().isoformat()
            if cls._day != today:
                cls._day, cls._day_count = today, 0
            if now - cls._last_post < self.post_min_sec:
                err = f"記録は {self.post_min_sec:g} 秒に 1 回まで。少し待ってからもう一度"
            elif cls._day_count >= self.post_day_limit:
                err = f"今日の記録が上限({self.post_day_limit} 件)に達した"
            else:
                cls._last_post = now
                return True
        self._json(429, {"error": err})
        return False

    def _count_appended(self) -> None:
        cls = type(self)
        with cls._post_lock:
            cls._day_count += 1

    def do_GET(self):
        if urlsplit(self.path).path != API:
            return super().do_GET()
        from keiba_ai import user_bets
        q = parse_qs(urlsplit(self.path).query)
        rid = (q.get("rid") or [None])[0]
        recs = user_bets.load(self.bets_path, rid)
        settled = _settled(self.bets_path.parent / "settled.json")
        self._json(200, {"bets": [{**r, "result": settled.get(r["id"])} for r in recs], "tags": list(user_bets.TAGS)})

    def do_POST(self):
        if urlsplit(self.path).path != API:
            self.send_error(404)
            return
        if not self._post_allowed():
            return
        from keiba_ai import user_bets
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0 or n > MAX_BODY:
            self._json(413 if n > MAX_BODY else 400, {"error": "本文が無いか大きすぎる"})
            return
        try:
            payload = json.loads(self.rfile.read(n).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"error": "JSON でない"})
            return
        try:
            if isinstance(payload, dict) and payload.get("void_of"):
                rec = user_bets.void_record(payload["void_of"])
            else:
                from datetime import datetime
                now = datetime.now(user_bets.JST)
                rec = mark_late(user_bets.validate(payload, now), now)
        except user_bets.BetError as exc:
            self._json(400, {"error": str(exc)})
            return
        user_bets.append(self.bets_path, rec)
        self._count_appended()
        self._json(200, {"ok": True, "bet": rec})


NAR_DB = ROOT / "keiba_nar.db"


def server_post_time(kind: str, rid: str, day: str) -> str | None:
    """サーバーの手元の記録から発走時刻(JST ISO)。中央 = jra_live の記録(posts・journal)、地方 = nar_predictions の最後の行。
    クライアントが送る post_time を信じない(phase132 O-6)。分からなければ None。"""
    try:
        if kind == "jra":
            sys.path.insert(0, str(ROOT / "scripts"))
            import jra_live
            return jra_live.post_times(day).get(rid) or None
        import sqlite3
        if not NAR_DB.exists():
            return None
        c = sqlite3.connect(f"file:{NAR_DB.as_posix()}?mode=ro", uri=True, timeout=5)
        try:
            row = c.execute("SELECT post_time FROM nar_predictions WHERE race_id=? AND post_time IS NOT NULL "
                            "ORDER BY prediction_id DESC LIMIT 1", (rid,)).fetchone()
        finally:
            c.close()
        return row[0] if row else None
    except Exception:  # noqa: BLE001 - 発走時刻が分からないだけ(記録は止めない)
        return None


def mark_late(rec: dict, now, lookup=server_post_time) -> dict:
    """発走の後に記録した買い目に late を付ける(集計の回収率から外す)。発走時刻が分からなければ late は付けず、その旨を残す。"""
    pt = lookup(rec.get("kind", "jra"), rec["rid"], rec.get("date") or "")
    rec = {**rec, "post_time_server": pt}
    if pt:
        from datetime import datetime
        rec["late"] = now >= datetime.fromisoformat(pt)
    return rec


def _settled(p: Path) -> dict:
    """bets_settle.py の出力(無ければ空)。"""
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def make_server(port: int, directory: Path = SITE, bets_path: Path = BETS, post_min_sec: float = POST_MIN_SEC,
                post_day_limit: int = POST_DAY_LIMIT) -> ThreadingHTTPServer:
    handler = type("Handler", (NoCacheHandler,), {"bets_path": bets_path, "post_min_sec": post_min_sec, "post_day_limit": post_day_limit})
    return ThreadingHTTPServer(("127.0.0.1", port), partial(handler, directory=str(directory)))


def main(argv: list[str]) -> int:
    port = int(argv[0]) if argv else 8765
    make_server(port).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
