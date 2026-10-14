"""予想サイト(viz/site)の閲覧のサーバー(phase63 2.2)。127.0.0.1 だけで待ち受ける、読み取りだけ。

標準の http.server との違い: 全部の応答に Cache-Control: no-cache と ETag(サイズ + 更新時刻 ns)を付ける。
ブラウザは毎回確かめ、変わっていなければ 304 を受け取る(作り直した後に古いページを出し続けない)。
使い方: python scripts/site_server.py [ポート]   (live_launcher が常駐の子として起動する)
"""
from __future__ import annotations

import os
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "viz" / "site"


class NoCacheHandler(SimpleHTTPRequestHandler):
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


def make_server(port: int, directory: Path = SITE) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(("127.0.0.1", port), partial(NoCacheHandler, directory=str(directory)))


def main(argv: list[str]) -> int:
    port = int(argv[0]) if argv else 8765
    make_server(port).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
