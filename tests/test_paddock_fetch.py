import json
import sqlite3
import struct
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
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

    def json(self):
        return self._p

    def body(self):
        return self._b


class FakeRequest:
    def __init__(self, routes):
        self.routes, self.calls, self.headers = routes, [], {}

    def get(self, url, timeout=None, headers=None):
        path = url.removeprefix(fetch.BASE)
        self.calls.append(path)
        self.headers[path] = headers
        r = self.routes[path]
        return r.pop(0) if isinstance(r, list) else r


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
