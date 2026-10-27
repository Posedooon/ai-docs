"""予想サイト(viz/site)の閲覧のサーバー(phase63 2.2)。127.0.0.1 だけで待ち受ける。

標準の http.server との違い: 全部の応答に Cache-Control: no-cache と ETag(サイズ + 更新時刻 ns)を付ける。
ブラウザは毎回確かめ、変わっていなければ 304 を受け取る(作り直した後に古いページを出し続けない)。
phase126: 自分の馬券の記録の口(/api/bets)。GET も POST も合言葉(config/site_token.txt、X-Bet-Token ヘッダ)が要る。
本文は 8KB まで、JSON 以外は 400、合言葉の誤りは 403(1 秒に 1 回まで、超えたら 429)。書き込みは data/bets/bets.jsonl に追記だけ。
使い方: python scripts/site_server.py [ポート]   (live_launcher が常駐の子として起動する)
"""
from __future__ import annotations

import hmac
import json
import os
import sys
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "viz" / "site"
BETS = ROOT / "data" / "bets" / "bets.jsonl"
TOKEN_FILE = ROOT / "config" / "site_token.txt"
MAX_BODY = 8 * 1024
API = "/api/bets"


def read_token(path: Path = TOKEN_FILE) -> str:
    """合言葉(無い・空なら書き込みの口を閉じる)。"""
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


class NoCacheHandler(SimpleHTTPRequestHandler):
    token: str = ""
    bets_path: Path = BETS
    _bad_lock = threading.Lock()
    _last_bad = 0.0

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

    def log_message(self, fmt, *args):  # 本文・ヘッダは出さない(合言葉・考察を残さない)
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

    def _authed(self) -> bool:
        given = self.headers.get("X-Bet-Token", "")
        if self.token and hmac.compare_digest(given, self.token):
            return True
        cls = type(self)
        with cls._bad_lock:
            now = time.monotonic()
            too_fast = now - cls._last_bad < 1.0
            cls._last_bad = now
        self._json(429 if too_fast else 403, {"error": "合言葉が違う" if self.token else "合言葉が設定されていない(config/site_token.txt)"})
        return False

    def do_GET(self):
        if urlsplit(self.path).path != API:
            return super().do_GET()
        if not self._authed():
            return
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
        if not self._authed():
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


def make_server(port: int, directory: Path = SITE, token: str | None = None, bets_path: Path = BETS) -> ThreadingHTTPServer:
    handler = type("Handler", (NoCacheHandler,), {"token": read_token() if token is None else token, "bets_path": bets_path})
    return ThreadingHTTPServer(("127.0.0.1", port), partial(handler, directory=str(directory)))


def main(argv: list[str]) -> int:
    port = int(argv[0]) if argv else 8765
    make_server(port).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
