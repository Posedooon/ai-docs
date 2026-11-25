"""予想サイト(viz/site)の閲覧のサーバー(phase63 2.2)。127.0.0.1 だけで待ち受ける。

標準の http.server との違い: 全部の応答に Cache-Control: no-cache と ETag(サイズ + 更新時刻 ns)を付ける。
ブラウザは毎回確かめ、変わっていなければ 304 を受け取る(作り直した後に古いページを出し続けない)。
phase126: 自分の馬券の記録の口(/api/bets)。書き込みは data/bets/bets.jsonl に追記だけ。本文は 8KB まで、JSON 以外は 400。
phase148: 合言葉は外した(ユーザーの決め 2026-10-28)。Funnel の URL を知る人は誰でも書けるので、量だけを抑える。
phase149: 攻撃を想定した守り(reports/phase149_bets_api_hardening_design.md)。
- POST は送り主ごとに 2 秒に 1 回・1 日 300 行、全体で 1 日 1,000 行まで(429)。数えるのは追記できた POST だけ。
  送り主は tailscaled が付ける見出し(Tailscale-Funnel-Request・X-Forwarded-For・Tailscale-User-Login)で分ける。
- POST は Content-Type が application/json だけ(415)。Origin・Sec-Fetch-Site が他のサイトなら 403(ブラウザ経由の他サイトからの書き込み)。
- Host は 127.0.0.1・localhost・[::1]・*.ts.net だけ(421。DNS リバインディング)。
- 取り消しは、まだ取り消されていない・精算前の記録だけ(400)。GET は rid が要る(全件を一度に返さない)。
- 1 回の送受信の時間切れ、同時の接続の上限、例外は 1 行だけログに出す、ドットファイル・ディレクトリの一覧・まぎらわしいパスは 404。
phase154: 読みのボタンの口(/api/reads)。守り・本文の上限・数える枠は /api/bets と同じ物を使う(枠は共有)。書き込みは data/reads/reads.jsonl に追記だけ。
使い方: python scripts/site_server.py [ポート]   (live_launcher が常駐の子として起動する)
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import sys
import threading
import time
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "viz" / "site"
BETS = ROOT / "data" / "bets" / "bets.jsonl"
READS = ROOT / "data" / "reads" / "reads.jsonl"
MAX_BODY = 8 * 1024
API = "/api/bets"
READS_API = "/api/reads"  # phase154
REVIEW_API = "/api/review"  # phase159: 結果の後の見返しのタグ(reads.jsonl の隣の review.jsonl)
APIS = (API, READS_API, REVIEW_API)
JST = timezone(timedelta(hours=9))
POST_MIN_SEC = 2.0  # 送り主ごとの、追記できた POST の間隔の下限
POST_DAY_LIMIT = 300  # 送り主ごとの、1 日(JST)に追記する行の上限(取り消しの行も数える)
POST_DAY_TOTAL = 1000  # 全体の、1 日に追記する行の上限(送り主の見出しが偽られてもファイルを膨らませない)
MAX_SENDERS = 4096  # 送り主の数え方を持つ数の上限(古い物から捨てる)
TIMEOUT_SEC = 10  # 1 回の送受信の時間切れ
BODY_SEC = 10  # 本文を読み終えるまでの時間切れ(少しずつ送る要求でスレッドを止めさせない)
DRAIN_MAX = 64 * 1024  # 断る前に読み捨てる本文の上限(読まずに閉じると Windows が接続を切り、返事が届かない。11/25)
DRAIN_SEC = 2
MAX_CONN = 64  # 同時に処理する接続の上限(超えた接続はすぐ閉じる)
MAX_PATH = 1024
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
BAD_SEGMENT = re.compile(r"^\.|[.\s]$")  # ドットファイル・末尾の点や空白(Windows の別名)


def host_allowed(host: str) -> bool:
    """Host・Origin のホスト部(ポートは除く)が手元か ts.net の名前か。空(HTTP/1.0 の手元の道具)は通す。"""
    h = (host or "").strip().lower()
    if not h:
        return True
    h = h.split("]")[0] + "]" if h.startswith("[") else h.rsplit(":", 1)[0]
    return h in LOCAL_HOSTS or (h.endswith(".ts.net") and re.fullmatch(r"[a-z0-9.-]+", h) is not None)


def _net(ip: str) -> str:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return "?" + ip[:64]
    return str(ipaddress.ip_network(f"{a}/64", strict=False)) if a.version == 6 else str(a)


def sender_key(headers) -> str:
    """送り主の鍵。tailscaled は Funnel の要求に Tailscale-Funnel-Request を付け、X-Forwarded-For を送り元の IP で上書きし、
    tailnet の利用者には Tailscale-User-Login を付ける(どれもクライアントが送った同名の見出しは消してから付ける)。
    見出しの無い要求は同じ PC のプロセス(127.0.0.1 にしかつながらない)。"""
    xff = (headers.get("X-Forwarded-For") or "").split(",")[-1].strip()
    if headers.get("Tailscale-Funnel-Request"):
        return "funnel:" + _net(xff)
    login = headers.get("Tailscale-User-Login")
    if login:
        return "tailnet:" + login[:128]
    return "proxy:" + _net(xff) if xff else "local"


class Limiter:
    """POST の量の上限。断った POST・書かなかった POST では数を進めない(壊れた要求の連打で持ち主を締め出させない)。"""

    def __init__(self, min_sec: float = POST_MIN_SEC, day_limit: int = POST_DAY_LIMIT, day_total: int = POST_DAY_TOTAL,
                 max_senders: int = MAX_SENDERS):
        self.min_sec, self.day_limit, self.day_total, self.max_senders = min_sec, day_limit, day_total, max_senders
        self.lock = threading.Lock()
        self.day = ""
        self.total = 0
        self.senders: OrderedDict[str, list] = OrderedDict()  # 鍵 → [最後に追記した時刻(monotonic), その日の行数]

    def _roll(self) -> None:
        today = datetime.now(JST).date().isoformat()
        if self.day != today:
            self.day, self.total = today, 0
            self.senders.clear()

    def check(self, key: str) -> str | None:
        """断る理由(通すなら None)。"""
        with self.lock:
            self._roll()
            last, n = self.senders.get(key, (float("-inf"), 0))
            if time.monotonic() - last < self.min_sec:
                return f"記録は {self.min_sec:g} 秒に 1 回まで。少し待ってからもう一度"
            if n >= self.day_limit:
                return f"今日の記録が上限({self.day_limit} 件)に達した"
            if self.total >= self.day_total:
                return "今日の記録が全体の上限に達した"
            return None

    def done(self, key: str) -> None:
        with self.lock:
            self._roll()
            _, n = self.senders.pop(key, (0.0, 0))
            self.senders[key] = [time.monotonic(), n + 1]
            self.total += 1
            while len(self.senders) > self.max_senders:
                self.senders.popitem(last=False)


class NoCacheHandler(SimpleHTTPRequestHandler):
    bets_path: Path = BETS
    reads_path: Path = READS
    review_path: Path = READS.with_name("review.jsonl")  # phase159
    limiter: Limiter = Limiter()
    timeout = TIMEOUT_SEC
    server_version = "site"
    sys_version = ""
    _write_lock = threading.Lock()

    def _etag(self) -> str | None:
        try:
            st = os.stat(self.translate_path(self.path))
        except (OSError, ValueError):
            return None
        return f'"{st.st_size:x}-{st.st_mtime_ns:x}"'

    def _path_ok(self) -> bool:
        """配ってよいパスか。ヌル文字・\\・:(Windows の別名)・ドットファイル・末尾の点や空白・長すぎるパスは断る。"""
        p = unquote(urlsplit(self.path).path)
        if len(self.path) > MAX_PATH or any(c in p for c in ("\x00", "\\", ":")):
            return False
        return not any(BAD_SEGMENT.search(s) for s in p.split("/") if s)

    def send_head(self):
        if not self._path_ok():
            self.send_error(404)
            return None
        tag = self._etag()
        if tag and self.headers.get("If-None-Match") == tag:
            self.send_response(304)
            self.send_header("ETag", tag)
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            return None
        self._tag = tag
        return super().send_head()

    def list_directory(self, path):  # ディレクトリの一覧は出さない(phase149)
        self.send_error(404)
        return None

    def end_headers(self):
        if getattr(self, "_tag", None):
            self.send_header("ETag", self._tag)
            self._tag = None
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        if getattr(self, "_api", False):
            self.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        else:
            self.send_header("Content-Security-Policy", "frame-ancestors 'self'")  # 展開の srcdoc の iframe があるので 'self'
        super().end_headers()

    def log_message(self, fmt, *args):  # API の行は出さない(考察・読みを残さない)。ほかも 300 文字まで
        if getattr(self, "path", "").startswith(APIS):
            return
        super().log_message("%s", (fmt % args)[:300])

    def _host_ok(self) -> bool:
        if host_allowed(self.headers.get("Host", "")):
            return True
        self._discard_body()
        self.send_error(421, "Misdirected Request")
        return False

    # ---- API(phase126) ----
    def _json(self, code: int, obj) -> None:
        body = json.dumps(obj, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_HEAD(self):
        if self._host_ok():
            super().do_HEAD()

    def do_GET(self):
        if not self._host_ok():
            return
        path = urlsplit(self.path).path
        if path not in APIS:
            return super().do_GET()
        self._api = True
        from keiba_ai import user_bets
        q = parse_qs(urlsplit(self.path).query)
        rid = (q.get("rid") or [""])[0]
        if not re.fullmatch(r"[0-9]{12}", rid):
            self._json(400, {"error": "rid(12 桁)が要る"})
            return
        if path == READS_API:  # そのレースの最後の読み(カードを開いたときに出す)
            from keiba_ai import user_reads
            self._json(200, {"read": user_reads.last(self.reads_path, rid)})
            return
        if path == REVIEW_API:  # そのレースの最後の見返しのタグ(phase159)
            from keiba_ai import user_reads
            self._json(200, {"review": user_reads.last(self.review_path, rid)})
            return
        recs = user_bets.load(self.bets_path, rid)
        settled = _settled(self.bets_path.parent / "settled.json")
        self._json(200, {"bets": [{**r, "result": settled.get(r["id"])} for r in recs], "tags": list(user_bets.TAGS)})

    def _cross_site(self) -> str | None:
        """ブラウザ経由の他サイトからの書き込みを断る理由(持ち主のフォームは同じオリジンから application/json で送る)。"""
        if self.headers.get_content_type() != "application/json":
            return "415"
        origin = self.headers.get("Origin")
        if origin is not None and not host_allowed(urlsplit(origin).netloc or "-"):
            return "403"
        site = self.headers.get("Sec-Fetch-Site")
        if site is not None and site not in ("same-origin", "none"):
            return "403"
        return None

    def _discard_body(self) -> None:
        """断る前に、届いている本文を DRAIN_MAX バイト・DRAIN_SEC 秒まで読み捨てる。読めなくても断る返事は出す。
        超える分が残る送信は close_connection にする(次の要求と取り違えない)。"""
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return
        if n > DRAIN_MAX:
            self.close_connection = True
        try:
            got = self._read_body(min(n, DRAIN_MAX), DRAIN_SEC)
        except (TimeoutError, OSError):
            self.close_connection = True
            return
        if len(got) < n:
            self.close_connection = True

    def _read_body(self, n: int, sec: float | None = None) -> bytes:
        """本文を sec(既定は BODY_SEC)秒以内に読み切る(少しずつ送る要求でスレッドを止めさせない)。"""
        deadline = time.monotonic() + (BODY_SEC if sec is None else sec)
        buf = bytearray()
        try:
            while len(buf) < n:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError
                self.connection.settimeout(left)
                chunk = self.rfile.read1(n - len(buf))
                if not chunk:
                    break
                buf += chunk
        finally:
            self.connection.settimeout(self.timeout)
        return bytes(buf)

    def do_POST(self):
        if not self._host_ok():
            return
        path = urlsplit(self.path).path
        if path not in APIS:
            self._discard_body()
            self.send_error(404)
            return
        self._api = True
        why = self._cross_site()
        if why:
            self._discard_body()
            self._json(int(why), {"error": "このサイトのフォームから application/json で送る"})
            return
        key = sender_key(self.headers)
        err = self.limiter.check(key)
        if err:
            self._discard_body()
            self._json(429, {"error": err})
            return
        from keiba_ai import user_bets, user_formation
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0 or n > MAX_BODY:
            self._discard_body()
            self._json(413 if n > MAX_BODY else 400, {"error": "本文が無いか大きすぎる"})
            return
        try:
            raw = self._read_body(n)
        except (TimeoutError, OSError):
            self.close_connection = True
            self._json(408, {"error": "本文が時間内に届かない"})
            return
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError, RecursionError):
            self._json(400, {"error": "JSON でない"})
            return
        try:
            with self._write_lock:
                if path == READS_API:  # 読み(phase154)。user_reads.ReadError は BetError の子なので下で 400 になる
                    from keiba_ai import user_reads
                    now = datetime.now(JST)
                    rec, dest = mark_late(user_reads.validate(payload, now), now), self.reads_path
                elif path == REVIEW_API:  # 見返しのタグ(phase159)。結果の後に付けるので late は付けない
                    from keiba_ai import user_reads
                    rec, dest = user_reads.validate_review(payload, datetime.now(JST)), self.review_path
                elif isinstance(payload, dict) and payload.get("void_of"):
                    rec, dest = user_bets.void_record(payload["void_of"]), self.bets_path
                    void_target_check(self.bets_path, rec["void_of"])
                else:
                    now = datetime.now(user_bets.JST)
                    # フォーメーションだけ user_formation が受ける(phase261)。ほかの方式は user_bets.validate のまま
                    rec, dest = mark_late(user_formation.validate(payload, now), now), self.bets_path
                user_bets.append(dest, rec)
                self.limiter.done(key)
        except user_bets.BetError as exc:
            self._json(400, {"error": str(exc)})
            return
        except Exception as exc:  # noqa: BLE001 - 想定外の値でも接続を切らずに 1 行だけ残す
            sys.stderr.write(f"[{datetime.now(JST):%Y-%m-%d %H:%M:%S}] {path} の POST で例外: {type(exc).__name__}\n")
            self._json(500, {"error": "記録できなかった"})
            return
        self._json(200, {"ok": True, {READS_API: "read", REVIEW_API: "review"}.get(path, "bet"): rec})


def void_target_check(bets_path: Path, bet_id: str) -> None:
    """取り消せるのは、まだ取り消されていない・精算前の記録だけ(無い id や取り消しの行で枠と行を使わせない、精算済みの成績を消させない)。"""
    from keiba_ai import user_bets
    if not any(r.get("id") == bet_id for r in user_bets.load(bets_path)):
        raise user_bets.BetError("取り消す記録が無い(取り消し済みか、id が違う)")
    if _settled(bets_path.parent / "settled.json").get(bet_id, {}).get("settled"):
        raise user_bets.BetError("精算済みの記録は取り消せない")


NAR_DB = ROOT / "keiba_nar.db"


def server_post_time(kind: str, rid: str, day: str) -> str | None:
    """サーバーの手元の記録から発走時刻(JST ISO)。中央 = jra_live の記録(posts・journal)、地方 = nar_predictions の最後の行。
    クライアントが送る post_time を信じない(phase132 O-6)。分からなければ None。"""
    try:
        if kind == "jra":
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day or ""):
                return None  # 日付の形でなければファイルを探さない(phase149: パスの横断・UNC)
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
    """発走の後に記録した買い目に late を付ける(集計の回収率から外す)。発走時刻が分からなければ late は付けず、その旨を残す。
    精算の時にも、サーバーの記録で確かめ直す(bets_settle の late_server、phase149)。"""
    pt = lookup(rec.get("kind", "jra"), rec["rid"], rec.get("date") or "")
    try:
        t = datetime.fromisoformat(pt) if isinstance(pt, str) else None
    except ValueError:
        t = None
    if t is None:
        return {**rec, "post_time_server": None}
    rec = {**rec, "post_time_server": pt}
    rec["late"] = now >= (t if t.tzinfo else t.replace(tzinfo=JST))
    return rec


def _settled(p: Path) -> dict:
    """bets_settle.py の出力(無ければ空)。"""
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


class Server(ThreadingHTTPServer):
    """同時の接続を MAX_CONN までに抑え、例外はトレースバックでなく 1 行だけ出す(ログを膨らませない)。"""

    def __init__(self, addr, handler, max_conn: int = MAX_CONN):
        self._slots = threading.BoundedSemaphore(max_conn)
        super().__init__(addr, handler)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def handle_error(self, request, client_address):
        sys.stderr.write(f"[{datetime.now(JST):%Y-%m-%d %H:%M:%S}] 要求の処理で例外: {(sys.exc_info()[0] or Exception).__name__}\n")


def make_server(port: int, directory: Path = SITE, bets_path: Path = BETS, post_min_sec: float = POST_MIN_SEC,
                post_day_limit: int = POST_DAY_LIMIT, post_day_total: int = POST_DAY_TOTAL, max_conn: int = MAX_CONN,
                reads_path: Path | None = None) -> Server:
    """reads_path を渡さなければ bets_path の隣(…/reads/reads.jsonl。本物は data/reads。テストの一時の置き場所が本物に書かないため)。"""
    reads_path = reads_path or bets_path.parent.parent / "reads" / "reads.jsonl"
    handler = type("Handler", (NoCacheHandler,), {"bets_path": bets_path, "reads_path": reads_path,
                                                  "review_path": reads_path.with_name("review.jsonl"),  # phase159: 読みの隣
                                                  "limiter": Limiter(post_min_sec, post_day_limit, post_day_total)})
    return Server(("127.0.0.1", port), partial(handler, directory=str(directory)), max_conn=max_conn)


def main(argv: list[str]) -> int:
    port = int(argv[0]) if argv else 8765
    make_server(port).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
