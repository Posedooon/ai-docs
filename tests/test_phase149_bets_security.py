"""phase149 /api/bets(合言葉なし・Funnel で公開)への攻撃を想定した守りのテスト。一時のサーバーと一時のファイルだけ(ネットワーク・DB なし)。"""
import json
import socket
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

import pytest

from keiba_ai import user_bets as ub

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import bets_settle  # noqa: E402
import jra_live  # noqa: E402
import site_server  # noqa: E402

RID = "202605040812"


def _payload(**kw):
    base = {"rid": RID, "kind": "jra", "date": "2026-10-25", "track": "東京", "r": 12, "bet_type": "単勝", "method": "通常",
            "nums": [3], "unit_yen": 100, "tags": [], "note": "", "post_time": "2026-10-25 15:45", "context": {}}
    base.update(kw)
    return base


@pytest.fixture()
def srv(tmp_path, monkeypatch):
    monkeypatch.setattr(site_server, "mark_late", lambda rec, now, lookup=None: {**rec, "post_time_server": None})
    servers = []

    def start(**kw):
        site = tmp_path / f"site{len(servers)}"
        (site / "sub").mkdir(parents=True)
        (site / "index.html").write_text("hi", encoding="utf-8")
        (site / ".env").write_text("SECRET=1", encoding="utf-8")
        (site / "sub" / "a.html").write_text("a", encoding="utf-8")
        bets = tmp_path / f"bets{len(servers)}" / "bets.jsonl"
        kw.setdefault("post_min_sec", 0)
        s = site_server.make_server(0, site, bets_path=bets, **kw)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        servers.append(s)
        return f"http://127.0.0.1:{s.server_address[1]}", bets

    yield start
    for s in servers:
        s.shutdown()
        s.server_close()


def _req(url, method="GET", body=None, headers=None, raw=None):
    data = raw if raw is not None else (json.dumps(body).encode("utf-8") if body is not None else None)
    h = {"Content-Type": "application/json", **(headers or {})}
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, data=data, method=method, headers=h), timeout=10)
        return r.status, r.read().decode("utf-8"), dict(r.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace"), dict(exc.headers)


def _lines(p: Path) -> int:
    return len(p.read_text(encoding="utf-8").splitlines()) if p.exists() else 0


# ---- 入力の検査 ----
@pytest.mark.parametrize("d", ["../x", "C:/Windows/system.ini", "//evil.example/share/x", "\\\\evil\\s\\x", "2026-13-40", "2026-1-5", 20261025])
def test_date_must_be_a_real_day(d):
    with pytest.raises(ub.BetError):
        ub.validate(_payload(date=d))


def test_date_empty_and_normal_pass():
    assert ub.validate(_payload(date=""))["date"] == "" and ub.validate(_payload(date="2026-10-28"))["date"] == "2026-10-28"


def test_post_times_never_opens_a_path_from_a_bad_day(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    (tmp_path / "x.jsonl").write_text(json.dumps({"race_id": RID, "post_time": "PLANTED"}) + "\n", encoding="utf-8")
    assert jra_live.post_times("../x", log_dir=logs) == {}
    assert jra_live.post_times("//evil.example/share/x", log_dir=logs) == {}


def test_server_post_time_skips_bad_day(monkeypatch):
    monkeypatch.setattr(jra_live, "post_times", lambda day, **kw: pytest.fail("bad day reached jra_live"))
    assert site_server.server_post_time("jra", RID, "//evil.example/share/x") is None


def test_rid_kind_and_void_id_are_ascii_and_consistent():
    for bad in ("２０２６０５０４０８１２", "20260504081a"):
        with pytest.raises(ub.BetError):
            ub.validate(_payload(rid=bad))
    with pytest.raises(ub.BetError):
        ub.validate(_payload(rid="202665102512", kind="jra"))  # 地方の場に中央
    with pytest.raises(ub.BetError):
        ub.validate(_payload(kind="nar"))  # 中央の場に地方
    for bad in ("../x", "ＡＢ", "abc", "zzzzzzzzzzzz", "ABCDEF123456"):
        with pytest.raises(ub.BetError):
            ub.void_record(bad)
    assert ub.void_record("0123456789ab")["void_of"] == "0123456789ab"


def test_fields_are_cleaned():
    rec = ub.validate(_payload(r={"x": 1}, track="東京\u202e\x07" + "あ" * 40, tags=["印", "印", "直感"],
                               note="a\u202eb\ud800c\nd", post_time="2026-10-25 15:45<script>",
                               context={"pop": float("inf"), "pick_num": float("nan"), "verdict": "買い" * 100, "pick": True, "odds_time": None}))
    assert rec["r"] == 12 and rec["track"].startswith("東京あ") and len(rec["track"]) == ub.MAX_TRACK
    assert rec["tags"] == ["印", "直感"] and rec["note"] == "abc\nd" and rec["post_time"] == "2026-10-25 15:45"
    assert rec["context"]["pop"] is None and rec["context"]["pick_num"] is None and rec["context"]["pick"] is None
    assert len(rec["context"]["verdict"]) == ub.MAX_CTX_STR
    json.loads(json.dumps(rec, ensure_ascii=False), parse_constant=lambda c: pytest.fail(c))  # 標準の JSON


def test_append_refuses_non_standard_json(tmp_path):
    p = tmp_path / "b.jsonl"
    with pytest.raises(ValueError):
        ub.append(p, {"id": "x", "v": float("nan")})
    assert not p.exists() or p.read_text(encoding="utf-8") == ""


# ---- サーバー: 解析・例外 ----
def test_deep_json_and_unexpected_errors_get_clean_answers(srv, monkeypatch):
    url, bets = srv()
    code, body, _ = _req(url + "/api/bets", "POST", raw=b"[" * 4000 + b"]" * 4000)
    assert code == 400 and "JSON" in body
    monkeypatch.setattr(ub, "validate", lambda p, now=None: (_ for _ in ()).throw(TypeError("x")))
    code, body, _ = _req(url + "/api/bets", "POST", _payload())
    assert code == 500 and json.loads(body)["error"]
    monkeypatch.undo()
    assert _req(url + f"/api/bets?rid={RID}")[0] == 200  # サーバーは生きている


def test_mark_late_ignores_unreadable_post_time():
    now = datetime(2026, 10, 25, 16, 0, tzinfo=ub.JST)
    out = site_server.mark_late({"rid": RID, "kind": "jra", "date": "2026-10-25"}, now, lookup=lambda k, r, d: "not-a-date")
    assert out["post_time_server"] is None and "late" not in out


# ---- サーバー: 他サイト・Host ----
def test_cross_site_posts_are_refused(srv):
    url, bets = srv()
    assert _req(url + "/api/bets", "POST", _payload(), headers={"Content-Type": "text/plain;charset=UTF-8"})[0] == 415
    assert _req(url + "/api/bets", "POST", _payload(), headers={"Content-Type": "application/x-www-form-urlencoded"})[0] == 415
    assert _req(url + "/api/bets", "POST", _payload(), headers={"Origin": "https://evil.example"})[0] == 403
    assert _req(url + "/api/bets", "POST", _payload(), headers={"Origin": "null"})[0] == 403
    assert _req(url + "/api/bets", "POST", _payload(), headers={"Sec-Fetch-Site": "cross-site"})[0] == 403
    assert _lines(bets) == 0
    own = {"Origin": "https://desktop-x.tail0.ts.net", "Sec-Fetch-Site": "same-origin"}
    assert _req(url + "/api/bets", "POST", _payload(), headers=own)[0] == 200 and _lines(bets) == 1


def test_host_allowlist():
    assert site_server.host_allowed("127.0.0.1:8765") and site_server.host_allowed("localhost") and site_server.host_allowed("[::1]:8765")
    assert site_server.host_allowed("desktop-x.tail0.ts.net") and site_server.host_allowed("")
    assert not site_server.host_allowed("evil.example:8765") and not site_server.host_allowed("ts.net.evil.example")


def test_dns_rebinding_host_is_refused(srv):
    url, bets = srv()
    port = url.rsplit(":", 1)[1]
    for path, method in (("/index.html", "GET"), ("/api/bets", "POST")):
        with socket.create_connection(("127.0.0.1", int(port)), timeout=5) as s:
            body = json.dumps(_payload()).encode()
            s.sendall(f"{method} {path} HTTP/1.1\r\nHost: rebind.evil.example:{port}\r\nContent-Type: application/json\r\n"
                      f"Content-Length: {len(body)}\r\n\r\n".encode() + (body if method == "POST" else b""))
            assert b" 421 " in s.recv(200)
    assert _lines(bets) == 0


# ---- サーバー: 量の上限 ----
def test_rejected_posts_do_not_lock_out_and_limits_are_per_sender(srv):
    url, bets = srv(post_min_sec=60)
    for _ in range(3):
        assert _req(url + "/api/bets", "POST", _payload(unit_yen=1))[0] == 400  # 書かなかった POST は間隔を進めない
    assert _req(url + "/api/bets", "POST", _payload())[0] == 200
    assert _req(url + "/api/bets", "POST", _payload())[0] == 429
    other = {"Tailscale-Funnel-Request": "?1", "X-Forwarded-For": "203.0.113.9"}
    assert _req(url + "/api/bets", "POST", _payload(), headers=other)[0] == 200  # 別の送り主は締め出されない
    assert _req(url + "/api/bets", "POST", _payload(), headers=other)[0] == 429
    v6a = {"Tailscale-Funnel-Request": "?1", "X-Forwarded-For": "2001:db8:1:2::5"}
    v6b = {"Tailscale-Funnel-Request": "?1", "X-Forwarded-For": "2001:db8:1:2::99"}
    assert _req(url + "/api/bets", "POST", _payload(), headers=v6a)[0] == 200
    assert _req(url + "/api/bets", "POST", _payload(), headers=v6b)[0] == 429  # IPv6 は /64 で 1 つ


def test_total_cap_bounds_the_file(srv):
    url, bets = srv(post_day_total=2)
    for i, code in enumerate((200, 200, 429)):
        h = {"Tailscale-Funnel-Request": "?1", "X-Forwarded-For": f"198.51.100.{i}"}
        assert _req(url + "/api/bets", "POST", _payload(), headers=h)[0] == code
    assert _lines(bets) == 2


def test_sender_key():
    assert site_server.sender_key({}) == "local"
    assert site_server.sender_key({"Tailscale-Funnel-Request": "?1", "X-Forwarded-For": "1.2.3.4"}) == "funnel:1.2.3.4"
    assert site_server.sender_key({"Tailscale-User-Login": "me@example.com", "X-Forwarded-For": "100.64.0.1"}) == "tailnet:me@example.com"


# ---- サーバー: 取り消し・一覧 ----
def test_void_only_live_unsettled_records(srv):
    url, bets = srv()
    code, body, _ = _req(url + "/api/bets", "POST", _payload())
    bid = json.loads(body)["bet"]["id"]
    assert _req(url + "/api/bets", "POST", {"void_of": "0123456789ab"})[0] == 400  # 無い id は書かない
    assert _lines(bets) == 1
    assert _req(url + "/api/bets", "POST", {"void_of": bid})[0] == 200
    assert _req(url + "/api/bets", "POST", {"void_of": bid})[0] == 400  # 2 回目
    code, body, _ = _req(url + "/api/bets", "POST", _payload())
    b2 = json.loads(body)["bet"]["id"]
    (bets.parent / "settled.json").write_text(json.dumps({b2: {"settled": True}}), encoding="utf-8")
    code, body, _ = _req(url + "/api/bets", "POST", {"void_of": b2})
    assert code == 400 and "精算済み" in body and _lines(bets) == 3


def test_get_needs_rid_and_answers_standard_json(srv):
    url, bets = srv()
    assert _req(url + "/api/bets")[0] == 400 and _req(url + "/api/bets?rid=../x")[0] == 400
    code, body, h = _req(url + f"/api/bets?rid={RID}")
    assert code == 200 and "default-src 'none'" in h["Content-Security-Policy"] and h["X-Content-Type-Options"] == "nosniff"


# ---- サーバー: 時間切れ・同時の接続 ----
def test_slow_body_times_out(srv, monkeypatch):
    monkeypatch.setattr(site_server, "BODY_SEC", 1)
    url, bets = srv()
    port = int(url.rsplit(":", 1)[1])
    with socket.create_connection(("127.0.0.1", port), timeout=10) as s:
        s.sendall(b"POST /api/bets HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\nContent-Length: 100\r\n\r\n{")
        t0 = time.monotonic()
        data = s.recv(200)
        assert b" 408 " in data and time.monotonic() - t0 < 5
    assert _req(url + f"/api/bets?rid={RID}")[0] == 200


def test_connection_cap(srv):
    url, bets = srv(max_conn=1)
    port = int(url.rsplit(":", 1)[1])
    hold = socket.create_connection(("127.0.0.1", port), timeout=5)  # 何も送らずに枠を 1 つ持つ
    time.sleep(0.3)
    with pytest.raises((urllib.error.URLError, ConnectionError, OSError)):
        urllib.request.urlopen(url + "/index.html", timeout=3).read()
    hold.close()
    time.sleep(0.5)
    assert urllib.request.urlopen(url + "/index.html", timeout=5).read() == b"hi"


# ---- サーバー: 静的配信・見出し ----
@pytest.mark.parametrize("path", ["/.env", "/sub/", "/sub", "/index.html::$DATA", "/index.html.", "/index.html%20", "/%00", "/a%5c..%5cindex.html",
                                  "/" + "a" * 2000])
def test_static_odd_paths_are_404(srv, path):
    url, bets = srv()
    assert _req(url + path)[0] == 404


def test_static_headers(srv):
    url, bets = srv()
    code, body, h = _req(url + "/index.html")
    assert code == 200 and body == "hi" and h["X-Content-Type-Options"] == "nosniff" and h["X-Frame-Options"] == "SAMEORIGIN"
    assert "frame-ancestors 'self'" in h["Content-Security-Policy"] and h["Server"].strip() == "site"
    assert _req(url + "/sub/a.html")[1] == "a"


# ---- 精算: サーバーの記録で発走の後を確かめ直す ----
def test_settle_marks_late_from_server_records(tmp_path):
    p = tmp_path / "bets.jsonl"
    before = datetime(2026, 10, 25, 15, 0, tzinfo=ub.JST)
    after = datetime(2026, 10, 25, 16, 0, tzinfo=ub.JST)
    a = ub.validate(_payload(), now=before)  # 発走前
    b = ub.validate(_payload(date="2026-10-24"), now=after)  # 日付を偽った発走後の記録
    c = ub.validate(_payload(rid="202665102512", kind="nar", date=""), now=datetime(2026, 10, 27, 9, 0, tzinfo=ub.JST))  # 開催日の後
    for r in (a, b, c):
        ub.append(p, r)
    jra, nar = tmp_path / "k.db", tmp_path / "n.db"
    k = sqlite3.connect(jra)
    k.execute("CREATE TABLE races (race_id TEXT, date TEXT)")
    k.execute("INSERT INTO races VALUES (?, ?)", (RID, "2026-10-25"))
    k.execute("CREATE TABLE payouts (race_id TEXT, bet_type TEXT, combination TEXT, payout_yen INTEGER)")
    k.execute("INSERT INTO payouts VALUES (?, '単勝', '3', 500)", (RID,))
    k.commit()
    k.close()
    sqlite3.connect(nar).close()
    seen = []

    def lookup(day):
        seen.append(day)
        return {RID: "2026-10-25T15:45:00+09:00"}

    bets_settle.run(p, {"jra": jra, "nar": nar}, tmp_path / "settled.json", jra_lookup=lookup)
    st = json.loads((tmp_path / "settled.json").read_text(encoding="utf-8"))
    assert seen == ["2026-10-25"]  # 送られた日付(10-24)ではなく keiba.db の開催日で引く
    assert st[a["id"]]["late_server"] is False and st[b["id"]]["late_server"] is True and st[c["id"]]["late_server"] is True
    s = ub.summarize([a, b, c], st)
    assert s["all"]["n"] == 1 and s["all"]["late"] == 2 and s["all"]["payout"] == 500


def test_settle_survives_a_broken_record(tmp_path):
    p = tmp_path / "bets.jsonl"
    good = ub.validate(_payload())
    ub.append(p, good)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"id": "bad", "rid": RID, "kind": "jra", "bet_type": "単勝", "method": "通常", "nums": "x"}) + "\n")
    out = bets_settle.run(p, {"jra": tmp_path / "none.db", "nar": tmp_path / "none2.db"}, tmp_path / "settled.json", jra_lookup=lambda d: {})
    st = json.loads((tmp_path / "settled.json").read_text(encoding="utf-8"))
    assert out["bets"] == 2 and "error" in st["bad"] and good["id"] in st
