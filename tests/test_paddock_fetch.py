import json
import sqlite3
import struct
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
from paddock import fetch  # noqa: E402
from keiba_ai.fetcher import RateLimiter  # noqa: E402

D = "20261101"
RID = "202611010501"
LIST = f"/api/races?from={D}&to={D}&page=1&per_page=40"


def box(t: bytes, body: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(body), t) + body


def mp4(seconds=10.5, w=1280, h=720, tag=b"x") -> bytes:
    mvhd = b"\x00" * 12 + struct.pack(">II", 1000, int(seconds * 1000)) + b"\x00" * 80
    tkhd = b"\x00" * 76 + struct.pack(">II", w << 16, h << 16)
    moov = box(b"mvhd", mvhd) + box(b"trak", box(b"tkhd", tkhd))
    return box(b"ftyp", b"isom\x00\x00\x00\x00") + box(b"moov", moov) + box(b"mdat", tag * 100_000)


MP4 = {"content-type": "video/mp4"}


class Resp:
    def __init__(self, status, payload=None, body=b"", headers=None):
        self.status, self._p, self._b, self.headers = status, payload, body, headers or {}
        self.disposed = 0

    def json(self):
        return self._p

    def body(self):
        return self._b

    def dispose(self):
        self.disposed += 1


class FakeRequest:
    def __init__(self, routes):
        self.routes, self.calls, self.headers = routes, [], {}

    def get(self, url, timeout=None, headers=None):
        path = url.removeprefix(fetch.BASE)
        self.calls.append(path)
        self.headers[path] = headers
        r = self.routes[path]
        item = r.pop(0) if isinstance(r, list) else r
        if isinstance(item, Exception):  # 通信の切れ・タイムアウトの代わり
            raise item
        return item


class Clock:
    def __init__(self):
        self.t, self.slept = 0.0, []

    def clock(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


def client(routes, tmp_path, free=10**12):
    ck = Clock()
    lim = RateLimiter(min_interval=3.0, clock=ck.clock, sleep=ck.sleep)
    return fetch.Client(FakeRequest(routes), data=tmp_path, limiter=lim, sleep=ck.sleep,
                        free_bytes=lambda: free), ck


def day_routes():
    race = {"race_id": RID, "racing_horse_list": [
        {"horse_number": "01", "horse_name": "インサイドエッジ", "rank": 1, "anomaly_code": "0",
         "anomaly_name": "", "movie_display_flag": True},
        {"horse_number": "02", "horse_name": "シュネーバレン", "rank": None, "anomaly_code": "1",
         "anomaly_name": "取消", "movie_display_flag": False},
    ]}
    return {
        LIST: Resp(200, {"total": 1, "per_page": 40, "items": [
            {"race_id": RID, "rank": None, "winner_horse_name": "インサイドエッジ"}]}),
        f"/api/races/{RID}": Resp(200, race),
        f"/api/races/{RID}/horses/01/movie": Resp(200, {"url": "/movies/2654b1_p_eye/2654b1_01_p_eye_u.mp4"}),
        "/movies/2654b1_p_eye/2654b1_01_p_eye_u.mp4": Resp(200, body=mp4(), headers=MP4),
    }


def test_holdout_rejected_before_any_request(tmp_path):
    c, _ = client({}, tmp_path)
    with pytest.raises(ValueError):
        fetch.fetch_day(c, "20260501", 10, data=tmp_path)
    with pytest.raises(ValueError):
        fetch.check_dates("20251201", "20260105")
    fetch.check_dates("20251201", "20251231")
    fetch.check_dates("20261001", "20261101")
    assert c.request.calls == []


def test_race_id_in_holdout_from_list_is_rejected(tmp_path):
    c, _ = client({LIST: Resp(200, {"total": 1, "per_page": 40, "items": [{"race_id": "202605010501"}]})},
                  tmp_path)
    with pytest.raises(ValueError):
        fetch.fetch_day(c, D, 10, data=tmp_path)


def test_scrub_drops_rank_and_winner():
    out = fetch.scrub({"rank": 1, "a": [{"rank": 2, "winner_horse_name": "x", "b": 3}]})
    assert out == {"a": [{"b": 3}]}


def test_interval_and_auth_stop(tmp_path):
    c, ck = client({"/a": Resp(200, {}), "/b": Resp(200, {}), "/x": Resp(403)}, tmp_path)
    c.get("/a")
    c.get("/b")
    assert ck.slept == [3.0]
    with pytest.raises(fetch.StopFetch):
        c.get("/x")


def test_retry_after_then_stop(tmp_path):
    c, ck = client({"/r": [Resp(429, headers={"retry-after": "45"}), Resp(200, {})],
                    "/s": [Resp(503), Resp(503), Resp(503)]}, tmp_path)
    assert c.get("/r").status == 200
    assert 45.0 in ck.slept
    with pytest.raises(fetch.StopFetch):
        c.get("/s")
    assert c.codes[503] == 3


def test_stop_file_and_disk(tmp_path):
    (tmp_path / "STOP").write_text("")
    c, _ = client({"/a": Resp(200, {})}, tmp_path)
    with pytest.raises(fetch.StopFetch):
        c.get("/a")
    (tmp_path / "STOP").unlink()
    c2, _ = client({"/a": Resp(200, {})}, tmp_path, free=1)
    with pytest.raises(fetch.StopFetch):
        c2.get("/a")
    assert c.request.calls == [] and c2.request.calls == []


def test_fetch_day_saves_scrubbed_and_resumes(tmp_path):
    c, _ = client(day_routes(), tmp_path)
    res = fetch.fetch_day(c, D, 10, data=tmp_path)
    assert res["clips"] == 1 and res["stopped"] is None
    saved = json.loads((tmp_path / "raw" / D / f"{RID}.json").read_text(encoding="utf-8"))
    assert "rank" not in json.dumps(saved)
    rows = fetch.load_manifest(tmp_path)
    assert rows[(RID, "01")]["status"] == "ok" and rows[(RID, "02")]["status"] == "no_movie"
    assert (tmp_path / "raw" / D / f"{RID}_01.mp4").exists()
    n = len(c.request.calls)
    fetch.fetch_day(c, D, 10, data=tmp_path)
    assert c.request.calls[n:] == [LIST]


def test_movie_sent_with_referer_and_404_is_retried(tmp_path):
    routes = day_routes()
    movie = "/movies/2654b1_p_eye/2654b1_01_p_eye_u.mp4"
    routes[movie] = [Resp(404), Resp(200, body=mp4(), headers=MP4)]
    c, _ = client(routes, tmp_path)
    fetch.fetch_day(c, D, 10, data=tmp_path)
    assert c.request.headers[movie] == {"Referer": f"{fetch.BASE}/races/{RID}/horses"}
    row = fetch.load_manifest(tmp_path)[(RID, "01")]
    assert row["status"] == "no_movie" and "url" in row
    fetch.fetch_day(c, D, 10, data=tmp_path)
    assert fetch.load_manifest(tmp_path)[(RID, "01")]["status"] == "ok"
    assert fetch.load_manifest(tmp_path)[(RID, "02")]["status"] == "no_movie"


def test_max_clips_and_foreign_url(tmp_path):
    routes = day_routes()
    c, _ = client(routes, tmp_path)
    res = fetch.fetch_day(c, D, 0, data=tmp_path)
    assert res["stopped"].startswith("上限") and res["clips"] == 0
    routes[f"/api/races/{RID}/horses/01/movie"] = Resp(200, {"url": "https://example.com/movies/a.mp4"})
    c2, _ = client(routes, tmp_path)
    fetch.fetch_day(c2, D, 10, data=tmp_path)
    assert fetch.load_manifest(tmp_path)[(RID, "01")]["status"] == "bad_url"
    assert not any("example.com" in p for p in c2.request.calls)


def test_html_page_with_200_stops_without_saving(tmp_path):
    routes = day_routes()
    routes["/movies/2654b1_p_eye/2654b1_01_p_eye_u.mp4"] = Resp(200, body=b"<html>login</html>",
                                                              headers={"content-type": "text/html"})
    c, _ = client(routes, tmp_path)
    res = fetch.fetch_day(c, D, 10, data=tmp_path)
    assert "動画でない応答" in res["stopped"]
    assert not list((tmp_path / "raw" / D).glob("*.mp4"))
    assert (RID, "01") not in fetch.load_manifest(tmp_path)


def test_targets_only_listed_horses_and_not_found(tmp_path):
    from datetime import datetime

    c, _ = client(day_routes(), tmp_path)
    targets = [{"pid": RID, "nn": "01"}, {"pid": RID, "nn": "09"}]
    bulk = tmp_path / "bulk"
    res = fetch.fetch_targets(c, targets, 10, data=tmp_path, cfg={"bulk_dir": str(bulk)},
                              clock=lambda: datetime(2026, 11, 4, 22, 0))
    assert res == {"clips": 1, "stopped": None}
    rows = fetch.load_manifest(tmp_path)
    assert rows[(RID, "01")]["status"] == "ok" and rows[(RID, "09")]["status"] == "not_found"
    assert (RID, "02") not in rows  # 対象でない馬は取らない
    assert (bulk / "raw" / D / f"{RID}_01.mp4").exists()  # C に無い日は D の置き場
    n = len(c.request.calls)
    fetch.fetch_targets(c, targets, 10, data=tmp_path, cfg={"bulk_dir": str(bulk)})
    assert len(c.request.calls) == n  # 全部済んだ日は一覧も読まない


def test_cap_counts_last_24_hours(tmp_path):
    from datetime import datetime

    for i in range(3):
        fetch._append(tmp_path / "manifest.jsonl", {"race_id": "202510040501", "horse_number": f"0{i}",
                                                    "status": "ok", "at": "2026-11-04T23:00:00"})
    c, _ = client(day_routes(), tmp_path)
    res = fetch.fetch_targets(c, [{"pid": RID, "nn": "01"}], 3, data=tmp_path, cfg=None,
                              clock=lambda: datetime(2026, 11, 5, 1, 0))
    assert res["stopped"].startswith("上限") and c.request.calls == []
    res = fetch.fetch_targets(c, [{"pid": RID, "nn": "01"}], 3, data=tmp_path, cfg=None,
                              clock=lambda: datetime(2026, 11, 6, 1, 0))  # 24 時間を過ぎれば取れる
    assert res["clips"] == 1


def test_probe_mp4(tmp_path):
    p = tmp_path / "a.mp4"
    p.write_bytes(mp4(9.25, 1280, 720))
    assert fetch.probe_mp4(p) == (9.25, 1280, 720)


def test_check_day_passes_on_matching_db(tmp_path):
    c, _ = client(day_routes(), tmp_path)
    fetch.fetch_day(c, D, 10, data=tmp_path)
    fetch._append(tmp_path / "runs.jsonl", {"date": D, "codes": {"200": 4}})
    db = tmp_path / "k.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE races (race_id TEXT, date TEXT, track_code TEXT)")
    con.execute("CREATE TABLE entries (race_id TEXT, horse_number INTEGER, horse_name TEXT)")
    con.execute("INSERT INTO races VALUES ('202605041101', '2026-11-01', '05')")
    con.executemany("INSERT INTO entries VALUES ('202605041101', ?, ?)",
                    [(1, "インサイドエッジ"), (2, "シュネーバレン")])
    con.commit()
    con.close()
    res = fetch.check_day(D, data=tmp_path, db=db)
    assert res["denominator"] == 1 and res["scratched"] == 1
    assert all(res["pass"].values()), res


def test_profile_and_session_are_git_ignored():
    for p in ("data/paddock/profile/Default/Preferences", "data/paddock/session.bin"):
        assert subprocess.run(["git", "check-ignore", "-q", p], cwd=ROOT).returncode == 0


def test_dpapi_roundtrip():
    enc = fetch._dpapi(b'[{"name": "x"}]', protect=True)
    assert b"name" not in enc
    assert fetch._dpapi(enc, protect=False) == b'[{"name": "x"}]'


# --- 上限なし・途中の入り直し(設計 reports/phase201_nocap_design.md、11/05) ---

MOVIE = "/movies/2654b1_p_eye/2654b1_01_p_eye_u.mp4"
TARGET = [{"pid": RID, "nn": "01"}]


def _cfg(tmp_path, **kw):
    return {"bulk_dir": str(tmp_path / "bulk"), "cap_per_24h": None, "relogin_max": 3,
            "relogin_min_session_min": 15, "relogin_min_clips": 10, **kw}


def test_no_cap_ignores_recent_clips(tmp_path):
    from datetime import datetime

    for i in range(500):
        fetch._append(tmp_path / "manifest.jsonl", {"race_id": "202510040501", "horse_number": f"{i:03d}",
                                                    "status": "ok", "at": "2026-11-05T01:00:00"})
    c, _ = client(day_routes(), tmp_path)
    res = fetch.fetch_targets(c, TARGET, None, data=tmp_path, cfg=_cfg(tmp_path),
                              clock=lambda: datetime(2026, 11, 5, 2, 0))
    assert res == {"clips": 1, "stopped": None}


def test_relogin_after_403_takes_the_clip_once_and_leaves_no_part(tmp_path):
    routes = day_routes()
    routes[MOVIE] = [Resp(403), Resp(200, body=mp4(), headers=MP4)]
    c, ck = client(routes, tmp_path)
    calls = []
    res = fetch.run_targets(c, TARGET, _cfg(tmp_path), relogin=lambda: calls.append(1) or "auto",
                            data=tmp_path, fresh_at=None, clock=ck.clock)
    assert res["clips"] == 1 and res["stopped"] is None and len(calls) == 1
    assert res["relogins"][0]["how"] == "auto" and res["relogins"][0]["after"] == "403"
    out = tmp_path / "bulk" / "raw" / D
    assert [f.name for f in out.glob("*.mp4")] == [f"{RID}_01.mp4"]
    assert not list(out.glob("*.part"))
    rows = [json.loads(s) for s in (tmp_path / "manifest.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [r["status"] for r in rows if r["horse_number"] == "01"] == ["ok"]  # 二重に書かない
    assert c.request.calls.count(f"/api/races/{RID}/horses/01/movie") == 2  # 動画の場所は入り直しの後に呼び直す
    assert not (tmp_path / fetch.FETCH_STOP).exists()


def test_403_while_still_logged_in_holds_without_relogin(tmp_path):
    routes = day_routes()
    routes[MOVIE] = Resp(403)
    c, ck = client(routes, tmp_path)
    res = fetch.run_targets(c, TARGET, _cfg(tmp_path), relogin=lambda: "still", data=tmp_path, clock=ck.clock)
    assert res["clips"] == 0 and "量の制限" in res["stopped"] and "入り直さずに止めた" in res["stopped"]
    assert "量の制限" in json.loads((tmp_path / fetch.FETCH_STOP).read_text(encoding="utf-8"))["why"]


def test_403_right_after_a_fresh_login_stops_and_holds(tmp_path):
    routes = day_routes()
    routes[MOVIE] = Resp(403)
    c, ck = client(routes, tmp_path)
    res = fetch.run_targets(c, TARGET, _cfg(tmp_path), relogin=lambda: pytest.fail("入り直さない"),
                            data=tmp_path, fresh_at=ck.clock(), clock=ck.clock)
    assert "分たたずに" in res["stopped"] and (tmp_path / fetch.FETCH_STOP).exists()


def test_403_again_after_relogin_stops_without_a_second_login(tmp_path):
    routes = day_routes()
    routes[MOVIE] = Resp(403)
    c, ck = client(routes, tmp_path)
    calls = []
    res = fetch.run_targets(c, TARGET, _cfg(tmp_path), relogin=lambda: calls.append(1) or "auto",
                            data=tmp_path, fresh_at=None, clock=ck.clock)
    assert len(calls) == 1 and "入り直さずに止めた" in res["stopped"]
    assert (tmp_path / fetch.FETCH_STOP).exists()


def test_relogin_refusal_rules():
    cfg = {"relogin_max": 3, "relogin_min_session_min": 15, "relogin_min_clips": 10}
    assert fetch._relogin_refusal(0, 0, None, 100.0, cfg) is None  # cookie を戻しただけの起動の後の 1 回目
    assert "分たたずに" in fetch._relogin_refusal(0, 50, 0.0, 600.0, cfg)
    assert "本しか" in fetch._relogin_refusal(1, 5, 0.0, 3600.0, cfg)
    assert fetch._relogin_refusal(1, 50, 0.0, 3600.0, cfg) is None
    assert "3 回" in fetch._relogin_refusal(3, 500, 0.0, 99999.0, cfg)


def test_repeated_429_holds_in_task_runs_only(tmp_path):
    for relogin, held in ((lambda: pytest.fail("入り直さない"), True), (None, False)):
        d = tmp_path / ("task" if held else "manual")
        d.mkdir()
        routes = day_routes()
        routes[MOVIE] = [Resp(429), Resp(429), Resp(429)]
        c, ck = client(routes, d)
        res = fetch.run_targets(c, TARGET, _cfg(d), relogin=relogin, data=d, clock=ck.clock)
        assert res["stopped"].startswith("429") and (d / fetch.FETCH_STOP).exists() is held


def test_without_relogin_403_just_stops(tmp_path):
    routes = day_routes()
    routes[MOVIE] = Resp(403)
    c, ck = client(routes, tmp_path)
    res = fetch.run_targets(c, TARGET, _cfg(tmp_path), relogin=None, data=tmp_path, clock=ck.clock)
    assert res["stopped"].startswith("403") and "relogins" not in res
    assert not (tmp_path / fetch.FETCH_STOP).exists()


def test_failed_relogin_stops_without_hold(tmp_path):
    routes = day_routes()
    routes[MOVIE] = Resp(403)
    c, ck = client(routes, tmp_path)
    res = fetch.run_targets(c, TARGET, _cfg(tmp_path), relogin=lambda: "failed", data=tmp_path, clock=ck.clock)
    assert res["stopped"].endswith("入り直しに失敗") and res["relogins"][0]["how"] == "failed"
    assert not (tmp_path / fetch.FETCH_STOP).exists()  # 自動ログインの失敗の印のほうで止まる


class _Req:
    def __init__(self, statuses):
        self.statuses = list(statuses)

    def get(self, url):
        return Resp(self.statuses.pop(0))


class _Ctx:
    def __init__(self, statuses):
        self.request, self.pages = _Req(statuses), []

    def new_page(self):
        return type("P", (), {"goto": lambda *a, **k: None, "close": lambda *a: None})()


def test_relogin_checks_api_first_and_logs_in_only_when_logged_out(monkeypatch):
    from types import SimpleNamespace

    lim = SimpleNamespace(wait=lambda host: None)
    monkeypatch.setattr(fetch, "_save_cookies", lambda ctx: None)
    no = lambda c, l: pytest.fail("ID を送らない")  # noqa: E731
    assert fetch._relogin(_Ctx([200]), lim, auto=no) == "still"
    assert fetch._relogin(_Ctx([403, 200]), lim, auto=no) == "background"
    assert fetch._relogin(_Ctx([403, 403]), lim, auto=lambda c, l: True) == "auto"
    assert fetch._relogin(_Ctx([401, 401]), lim, auto=lambda c, l: False) == "failed"
    assert fetch._relogin(_Ctx([429]), lim, auto=no) == "refused"  # 量の制限・メンテナンスでは送らない
    assert fetch._relogin(_Ctx([403, 503]), lim, auto=no) == "refused"


def test_refused_api_on_relogin_holds(tmp_path):
    routes = day_routes()
    routes[MOVIE] = Resp(403)
    c, ck = client(routes, tmp_path)
    res = fetch.run_targets(c, TARGET, _cfg(tmp_path), relogin=lambda: "refused", data=tmp_path, clock=ck.clock)
    assert "メンテナンス" in res["stopped"] and (tmp_path / fetch.FETCH_STOP).exists()


def test_responses_are_disposed(tmp_path):
    routes = day_routes()
    c, _ = client(routes, tmp_path)
    fetch.fetch_day(c, D, 10, data=tmp_path)
    assert routes[MOVIE].disposed == 1 and routes[f"/api/races/{RID}/horses/01/movie"].disposed == 1
    assert routes[LIST].disposed == 1 and routes[f"/api/races/{RID}"].disposed == 1


def test_other_error_waits_and_continues_then_gives_up(tmp_path):
    # 通信の不調でない例外(読み取りの失敗など)は今までどおり error_wait_sec あけて error_retries 回まで
    routes = day_routes()
    routes[MOVIE] = [RuntimeError("bad body"), Resp(200, body=mp4(), headers=MP4)]
    c, ck = client(routes, tmp_path)
    res = fetch.run_targets(c, TARGET, _cfg(tmp_path), relogin=None, data=tmp_path, clock=ck.clock, sleep=ck.sleep)
    assert res["clips"] == 1 and res["stopped"] is None and len(res["errors"]) == 1
    assert "RuntimeError" in res["errors"][0]["what"] and 60 in ck.slept

    d = tmp_path / "again"
    d.mkdir()
    routes = day_routes()
    routes[MOVIE] = [RuntimeError("x")] * 4
    c, ck = client(routes, d)
    res = fetch.run_targets(c, TARGET, _cfg(d), relogin=lambda: pytest.fail("入り直さない"), data=d,
                            clock=ck.clock, sleep=ck.sleep)
    assert res["stopped"].startswith("例外 RuntimeError") and len(res["errors"]) == 3
    assert not (d / fetch.FETCH_STOP).exists()

    # やり直しの回数が多くても、1 本も取れないまま error_streak_max 回を越えたら止める(印は立てない)
    d = tmp_path / "streak"
    d.mkdir()
    routes = day_routes()
    routes[MOVIE] = [RuntimeError("x")] * 6
    c, ck = client(routes, d)
    res = fetch.run_targets(c, TARGET, {**_cfg(d), "error_retries": 20, "error_streak_max": 2}, relogin=None,
                            data=d, clock=ck.clock, sleep=ck.sleep)
    assert "3 回続いた" in res["stopped"] and len(res["errors"]) == 2
    assert not (d / fetch.FETCH_STOP).exists()


def test_net_failure_waits_without_counting(tmp_path):
    # 通信の不調(名前解決・接続断・タイムアウト)は errors・streak に数えず、60 秒あけて上限なしで続ける(phase225 v1.1)
    routes = day_routes()
    routes[MOVIE] = [Exception("Page.goto: net::ERR_NAME_NOT_RESOLVED at https://x/"), TimeoutError("timed out"),
                     Exception("net::ERR_CONNECTION_RESET"), ConnectionResetError(10054, "reset"), Resp(200, body=mp4(), headers=MP4)]
    c, ck = client(routes, tmp_path)
    res = fetch.run_targets(c, TARGET, {**_cfg(tmp_path), "error_retries": 0, "error_streak_max": 0}, relogin=None,
                            data=tmp_path, clock=ck.clock, sleep=ck.sleep)
    assert res["clips"] == 1 and res["stopped"] is None and "errors" not in res and res["net_waits"] == 4
    assert ck.slept.count(60) == 4 and not (tmp_path / fetch.FETCH_STOP).exists()

    d = tmp_path / "held"  # FETCH_STOP があれば待たずに止める
    d.mkdir()
    routes = day_routes()
    routes[MOVIE] = [Exception("net::ERR_NAME_NOT_RESOLVED")] * 3
    (d / fetch.FETCH_STOP).write_text("{}", encoding="utf-8")
    c, ck = client(routes, d)
    res = fetch.run_targets(c, TARGET, _cfg(d), relogin=None, data=d, clock=ck.clock, sleep=ck.sleep)
    assert fetch.FETCH_STOP in res["stopped"] and res["clips"] == 0 and 60 not in ck.slept


def test_fetch_stop_file_blocks_before_any_request(tmp_path, monkeypatch):
    (tmp_path / fetch.FETCH_STOP).write_text('{"why": "テスト"}', encoding="utf-8")
    tg = tmp_path / "t.json"
    tg.write_text(json.dumps({"clips": TARGET}), encoding="utf-8")
    monkeypatch.setattr(fetch, "DATA", tmp_path)
    monkeypatch.setattr(fetch.guard, "ops", lambda: _cfg(tmp_path, window=["00:00", "23:59"]))
    monkeypatch.setattr(fetch.guard, "check", lambda cfg: None)
    monkeypatch.setattr(fetch.guard, "lower_priority", lambda: None)
    monkeypatch.setattr(fetch, "_session", lambda *a, **k: pytest.fail("ログインもしない"))
    assert fetch.main(["fetch", "--targets", str(tg)]) == 1
    run = json.loads((tmp_path / "runs.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert fetch.FETCH_STOP in run["stopped"] and run["codes"] == {}
    assert not (tmp_path / "fetch.lock").exists()


def test_config_caps_4000_per_24h_and_relogin_limits():
    cfg = json.loads((ROOT / "config" / "paddock.json").read_text(encoding="utf-8"))
    assert cfg["cap_per_24h"] == 4000 and cfg["cap_max_wait_min"] == 60  # 11/06 ユーザー「続けて 4000 件」
    assert cfg["error_retries"] == 20 and cfg["error_streak_max"] == 5
    assert cfg["relogin_max"] == 3 and cfg["relogin_min_session_min"] == 15 and cfg["relogin_min_clips"] == 10


# --- 直近 24 時間で 1,000 本(1 本ごとに数え直して待つ。設計 7 章) ---

class DClock:
    """datetime で進む偽の時計(sleep で進む)。"""

    def __init__(self, t):
        self.t, self.slept = t, []

    def now(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += timedelta(seconds=s)


def test_quota_nights_do_not_alternate_and_never_exceed_cap_in_24h():
    y = datetime(2026, 11, 5, 21, 30, 25)
    yesterday = [y + timedelta(seconds=7 * i) for i in range(5)]  # 前の晩に 5 本
    ck = DClock(datetime(2026, 11, 6, 21, 30, 0))  # 次の晩の 21:30 に起動
    q = fetch.Quota(5, yesterday, clock=ck.now, sleep=ck.sleep, max_wait_min=60)
    today = []
    for _ in range(5):
        assert q.before_clip() is None
        today.append(ck.now())
        q.add()
        ck.t += timedelta(seconds=6)  # 1 本の取得
    assert len(today) == 5  # 前の晩と同じ 5 本(881・119 のように交互にならない)
    every = yesterday + today
    for t in today:  # どの時点でも直近 24 時間は 5 本以下
        assert sum(1 for s in every if t - timedelta(hours=24) < s <= t) <= 5
    assert sum(ck.slept) < 60  # 待ちは前の晩の分が外れる間だけ


def test_quota_stops_instead_of_long_wait_or_past_window():
    t = datetime(2026, 11, 6, 21, 30)
    late = [datetime(2026, 11, 6, 6, 0)] * 3  # 開始が遅れた朝に 3 本(外れるのは 11/07 06:00)
    q = fetch.Quota(3, late, clock=lambda: t, sleep=lambda s: pytest.fail("待たない"), max_wait_min=60)
    why = q.before_clip()
    assert why.startswith("上限 24 時間で 3 本") and "11/07 06:00" in why
    soon = [t - timedelta(hours=24) + timedelta(minutes=30)] * 3  # 30 分待てば外れるが、時間帯の残りは 10 分
    q = fetch.Quota(3, soon, clock=lambda: t, sleep=lambda s: pytest.fail("待たない"), max_wait_min=60,
                    minutes_left=lambda now: 10)
    assert q.before_clip().startswith("上限")


def test_unreadable_time_is_counted_as_now():
    now_ = datetime(2026, 11, 6, 22, 0)
    done = {("a", "01"): {"status": "ok", "at": "壊れた"}, ("a", "02"): {"status": "ok"},
            ("a", "03"): {"status": "ok", "at": "2026-11-04T22:00:00"}, ("a", "04"): {"status": "no_movie", "at": "x"}}
    assert fetch.ok_times(done, now_) == [now_, now_]


def test_fetch_targets_waits_for_an_old_clip_then_takes_it(tmp_path):
    ck = DClock(datetime(2026, 11, 6, 21, 30, 0))
    fetch._append(tmp_path / "manifest.jsonl", {"race_id": "202510040501", "horse_number": "01", "status": "ok",
                                                "at": "2026-11-05T21:30:30"})  # 30 秒後に 24 時間から外れる
    c, _ = client(day_routes(), tmp_path)
    res = fetch.fetch_targets(c, TARGET, 1, data=tmp_path, cfg=_cfg(tmp_path, cap_max_wait_min=60),
                              clock=ck.now, sleep=ck.sleep)
    assert res == {"clips": 1, "stopped": None} and 30 < sum(ck.slept) < 40


@pytest.mark.parametrize("cfg_cap", [{}, {"cap_per_24h": "1000"}, {"cap_per_24h": 0}, {"cap_per_24h": True}])
def test_bad_cap_config_stops_before_login(tmp_path, monkeypatch, cfg_cap):
    tg = tmp_path / "t.json"
    tg.write_text(json.dumps({"clips": TARGET}), encoding="utf-8")
    cfg = {k: v for k, v in _cfg(tmp_path, window=["00:00", "23:59"]).items() if k != "cap_per_24h"}
    monkeypatch.setattr(fetch, "DATA", tmp_path)
    monkeypatch.setattr(fetch.guard, "ops", lambda: {**cfg, **cfg_cap})
    monkeypatch.setattr(fetch.guard, "check", lambda cfg: None)
    monkeypatch.setattr(fetch.guard, "lower_priority", lambda: None)
    monkeypatch.setattr(fetch, "_session", lambda *a, **k: pytest.fail("ログインもしない"))
    assert fetch.main(["fetch", "--targets", str(tg)]) == 1
    run = json.loads((tmp_path / "runs.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert "cap_per_24h" in run["stopped"] and run["codes"] == {}


def test_day_order_old_first_or_shuffled_by_seed():
    days = ["20240106", "20241228", "20240707", "20240302"]
    assert fetch.day_order(days, None) == sorted(days)
    a, b = fetch.day_order(days, 2024), fetch.day_order(days, 2024)
    assert a == b and sorted(a) == sorted(days) and a != sorted(days)
