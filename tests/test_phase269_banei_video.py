"""phase269 ばんえいの過去映像の取得(scripts/banei_video/fetch.py)の守り。設計 3 章・5 章。"""

from __future__ import annotations

import importlib.util
import json
from argparse import Namespace
from datetime import datetime
from pathlib import Path

import requests

from keiba_ai.fetcher import RateLimiter

_spec = importlib.util.spec_from_file_location(
    "phase269_fetch", Path(__file__).resolve().parents[1] / "scripts" / "banei_video" / "fetch.py")
fetch = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fetch)

NOW = datetime(2026, 11, 12, 9, 0)
VHOST = "https://moviex-hlsvod.keiba-racing.jp/202510/obihiro"


def _page(race: int, hls5: str) -> str:
    urls = {"status": "1", "hls2": "x", "hls5": hls5}
    return f"<script>var urls = {json.dumps(urls)}; var raceInfo = {{}};</script> R{race}"


def _site(m, races, hls_for=lambda r: f"{VHOST}/r{r}/D2000K.mp4.m3u8", seg_status=lambda r: 200):
    m.get("https://keiba-lv-st.jp/robots.txt", status_code=404)
    m.get("https://moviex-hlsvod.keiba-racing.jp/robots.txt", status_code=404)
    for r in races:
        m.get(fetch.PLAYER.format(ymd="20251019", race=r), text=_page(r, hls_for(r)))
        m.get(f"{VHOST}/r{r}/D2000K.mp4.m3u8", text="#EXTM3U\n#EXTINF:8,\na.ts\n#EXTINF:8,\nb.ts\n")
        for s in ("a", "b"):
            m.get(f"{VHOST}/r{r}/{s}.ts", content=b"TS" * 10, status_code=seg_status(r))


def _run(tmp_path, races, max_videos):
    (tmp_path / "D").mkdir()
    args = Namespace(date="2025-10-19", races=races, max_videos=max_videos)
    return fetch.cmd_fetch(args, session=requests.Session(), data=tmp_path / "data",
                           video_dir=tmp_path / "D" / "video", now=NOW,
                           limiter=RateLimiter(3.0, sleep=lambda s: None))


def test_403_sets_stop_and_sends_nothing_more(tmp_path, requests_mock):
    """403 を受けても止めの印を立てずに次の要求を出すようにしたら落ちる。"""
    _site(requests_mock, [1, 2, 3], seg_status=lambda r: 403 if r == 2 else 200)
    code = _run(tmp_path, "1,2,3", 3)
    assert code == fetch.EXIT_STOP
    assert (tmp_path / "data" / "STOP").exists()
    urls = [h.url for h in requests_mock.request_history]
    assert urls[-1].endswith("/r2/a.ts")  # 403 の後に何も出していない
    assert not any("race=3" in u for u in urls)
    assert not list((tmp_path / "D" / "video").glob("*_02_*"))  # 途中の 2R は残さない


def test_never_fetches_more_videos_than_cap(tmp_path, requests_mock):
    """--max-videos を越えて次のレースの再生ページを開くようにしたら落ちる。"""
    _site(requests_mock, [1, 2, 3])
    assert _run(tmp_path, "1,2,3", 1) == fetch.EXIT_OK
    urls = [h.url for h in requests_mock.request_history]
    assert not any("race=2" in u or "race=3" in u for u in urls)


def test_refuses_held_out_and_forward_dates(tmp_path, requests_mock):
    """取り置き(2026-01〜06)や前向きの記録(2026-11-04 以降)の境の日を取るようにしたら落ちる。"""
    (tmp_path / "D").mkdir()
    for d in ("2026-01-01", "2026-06-30", "2026-11-04"):
        args = Namespace(date=d, races="1", max_videos=1)
        assert fetch.cmd_fetch(args, session=requests.Session(), data=tmp_path / "data",
                               video_dir=tmp_path / "D" / "video", now=NOW) == fetch.EXIT_DATE
    assert not requests_mock.request_history
    assert not fetch.date_blocked("2026-11-03") and not fetch.date_blocked("2025-12-31")


def test_no_request_to_unexpected_video_host(tmp_path, requests_mock):
    """再生ページの hls5 のホストを確かめずに要求を出すようにしたら落ちる。"""
    _site(requests_mock, [1], hls_for=lambda r: "https://evil.example.com/r1/D2000K.mp4.m3u8")
    assert _run(tmp_path, "1", 1) == fetch.EXIT_OK
    assert not any("example.com" in h.url for h in requests_mock.request_history)
    row = json.loads((tmp_path / "data" / "manifest.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert row["status"] == "bad_host"
