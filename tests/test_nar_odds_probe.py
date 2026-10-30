"""phase162 の試しの取得(scripts/nar_odds_probe.py)。通信と描画は差し替え、実際には取らない。"""
from __future__ import annotations

import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import nar_odds_probe as nop  # noqa: E402

JST = nop.JST


def _shutuba_html(odds: dict[int, float]) -> str:
    rows = "".join(f'<tr class="HorseList"><td class="Umaban1">{n}</td><td class="Popular Txt_R"><span>{o}</span></td></tr>'
                   for n, o in odds.items())
    return f"<table>{rows}</table>"


class FakeFetcher:
    def __init__(self, shutuba=None, page=None, block_at=None):
        self.calls = []
        self.shutuba = shutuba or {1: 2.0, 2: 3.5, 3: 8.0, 4: 20.0}
        self.page = page
        self.block_at = block_at

    def _go(self, kind, url):
        self.calls.append((kind, url))
        if self.block_at == len(self.calls):
            raise nop.Blocked("http_429: x")

    def static(self, url):
        self._go("static", url)
        return 200, _shutuba_html(self.shutuba), 1

    def render(self, url):
        self._go("render", url)
        return 200, "<html>odds</html>", 7


@pytest.fixture()
def tmp_env(tmp_path, monkeypatch):
    monkeypatch.setattr(nop, "STOP_FILE", tmp_path / "odds_probe.stop")
    monkeypatch.setattr(nop, "NAR_STOP_FILE", tmp_path / "backfill_nar.stop")
    return tmp_path


def test_matched_uses_the_range_of_before_and_after():
    s = {1: 2.0, 2: 3.5, 3: 8.0, 4: 20.0}
    assert nop.matched(s, s, s) is True
    # 取る間に動いた分(前 7.6・後 8.4 の間の 8.0)は遅れに数えない
    assert nop.matched(s, {**s, 3: 7.6}, {**s, 3: 8.4}) is True
    assert nop.matched(s, {**s, 4: 20.1}, {**s, 4: 19.9}) is True  # ±0.1 の丸め
    assert nop.matched(s, {**s, 1: 3.0}, {**s, 1: 3.1}) is False  # 前後とも離れている = 遅れ
    assert nop.matched(s, {1: 2.0, 2: 3.5, 3: 8.0}, s) is None  # 馬の集合が違う
    assert nop.matched({1: 2.0, 2: 3.0}, {1: 2.0, 2: 3.0}, {1: 2.0, 2: 3.0}) is None  # 4 頭未満


def test_verdict_thresholds_are_fixed():
    assert nop.verdict(0.9).startswith("遅れていない") and nop.verdict(0.49).startswith("遅れている")
    assert nop.verdict(0.5).startswith("確認できない") and nop.verdict(None).startswith("確認できない")


def test_tv_and_shutuba_reader():
    assert nop.tv({1: 2.0, 2: 4.0, 3: 8.0, 4: 8.0}, {1: 2.0, 2: 4.0, 3: 8.0, 4: 8.0}) == pytest.approx(0.0)
    assert nop.odds_from_shutuba(_shutuba_html({1: 2.4, 2: 5.0})) == {1: 2.4, 2: 5.0}


def test_take_pair_order_and_storage(tmp_env):
    c = nop.open_db(tmp_env / "p.db")
    f = FakeFetcher()
    assert nop.take_pair(c, f, "202648103001", "T30", "2026-10-30T12:15:00+09:00", "x", "2026-10-30", sleep=lambda s: None)
    assert [k for k, _u in f.calls] == ["render", "static", "render"]  # オッズ(前)→ 出馬表 → オッズ(後)
    assert "odds/index.html" in f.calls[0][1] and "race/shutuba.html" in f.calls[1][1]
    kinds = [r[0] for r in c.execute("SELECT kind FROM pages ORDER BY rowid")]
    assert kinds == list(nop.KINDS) and nop.pairs_done(c) == 1
    assert nop.used_on(c, nop.now().date().isoformat()) == (3, 15)  # 描画の中の要求も数える


def test_blocked_stops_without_retry_and_writes_stop_file(tmp_env):
    c = nop.open_db(tmp_env / "p.db")
    f = FakeFetcher(block_at=2)
    t0 = datetime(2026, 10, 30, 11, 0, tzinfo=JST)
    races = [("202648103001", "2026-10-30T11:30:00+09:00"), ("202648103002", "2026-10-30T12:00:00+09:00")]
    code = nop.run("2026-10-30", c=c, f=f, races=races, clock=lambda: t0, sleep=lambda s: None)
    assert code == 2 and nop.STOP_FILE.exists() and len(f.calls) == 2  # 2 ページ目で止まり、次へ進まない
    assert nop.run("2026-10-30", c=c, f=FakeFetcher(), races=races, clock=lambda: t0) == 3  # 停止ファイルがあれば始めない


def test_network_error_retries_twice_then_records(tmp_env):
    c = nop.open_db(tmp_env / "p.db")

    class Flaky(FakeFetcher):
        def render(self, url):
            self.calls.append(("render", url))
            raise TimeoutError("x")
    f = Flaky()
    assert nop.take_pair(c, f, "202648103001", "T30", None, None, "2026-10-30", sleep=lambda s: None) is False
    assert len(f.calls) == 1 + nop.NET_RETRIES
    assert c.execute("SELECT what FROM events").fetchone()[0] == "failed"


def test_daily_limits(tmp_env, monkeypatch):
    c = nop.open_db(tmp_env / "p.db")
    monkeypatch.setattr(nop, "MAX_REQUESTS_DAY", 10)
    day = nop.now().date().isoformat()
    assert nop.take_pair(c, FakeFetcher(), "202648103001", "T30", None, None, day, sleep=lambda s: None)  # 各ページの前に確かめる
    assert nop.used_on(c, day)[1] == 15  # 7 + 1 + 7(最後の描画の分だけ上限を越えうる)
    f = FakeFetcher()
    with pytest.raises(nop.DailyLimit):
        nop.take_pair(c, f, "202648103002", "T30", None, None, day, sleep=lambda s: None)
    assert f.calls == []  # 上限を越えた後は 1 ページも取らない


def test_plan_skips_past_and_started_and_caps():
    t0 = datetime(2026, 10, 30, 12, 0, tzinfo=JST)
    races = [("a", "2026-10-30T12:20:00+09:00"),  # 30 分前 = 11:50 + 4 分 < 12:00 → 過ぎた
             ("b", "2026-10-30T12:32:00+09:00"),  # 12:02 → 取る
             ("c", "2026-10-30T13:00:00+09:00"), ("d", "2026-10-30T13:30:00+09:00")]
    ev = nop.plan(races, t0, {"c"}, 5)
    assert [r for _at, r, _pt in ev] == ["b", "d"] and ev[0][0] == datetime(2026, 10, 30, 12, 2, tzinfo=JST)
    assert len(nop.plan(races, t0, set(), 1)) == 1


def test_allow_request_blocks_extras_and_counts_only_origin():
    assert nop.allow_request("https://nar.netkeiba.com/odds/ajax_get_odds.html?x=1", "xhr") == (True, True)
    assert nop.allow_request("https://nar.netkeiba.com/odds/index.html", "document") == (True, True)
    assert nop.allow_request("https://cdnv2.netkeiba.com/img.nar/common/js/race/odds_tanfuku.js", "script") == (True, False)
    assert nop.allow_request("https://cdnv2.netkeiba.com/img.nar/common/css/race_pc_new.css", "stylesheet") == (False, False)
    assert nop.allow_request("https://nar.netkeiba.com/api/api_post_social_cart.html", "xhr") == (False, False)
    assert nop.allow_request("https://www.googletagmanager.com/gtm.js", "script") == (False, False)


def test_wait_nar_pre_quiet(tmp_path):
    p = tmp_path / "budget_2026-10-30.json"
    p.write_text("{}", encoding="utf-8")
    mt = p.stat().st_mtime
    slept = []
    clock = iter([mt + 2, mt + 12])
    nop.wait_nar_pre_quiet("2026-10-30", sleep=slept.append, clock=lambda: next(clock), log_dir=tmp_path)
    assert slept and slept[0] == pytest.approx(nop.NAR_PRE_QUIET - 2 + 0.5)
    nop.wait_nar_pre_quiet("2026-10-31", sleep=slept.append, clock=lambda: 0, log_dir=tmp_path)  # 記録が無ければ待たない
    assert len(slept) == 1


def test_report_on_stored_pages(tmp_env, monkeypatch):
    c = nop.open_db(tmp_env / "p.db")
    nar = tmp_env / "nar.db"
    n = sqlite3.connect(nar)
    n.execute("CREATE TABLE entries (race_id, horse_number, win_odds)")
    n.executemany("INSERT INTO entries VALUES ('r1', ?, ?)", [(1, 2.0), (2, 3.5), (3, 8.0), (4, 20.0)])
    n.commit()
    n.close()
    s = {1: 2.0, 2: 3.5, 3: 8.0, 4: 20.0}
    monkeypatch.setattr(nop, "odds_from_page", lambda html: dict(s))
    for kind in nop.KINDS:
        nop.save_page(c, "r1", "T30", kind, None, None, "2026-10-30T12:00:00+09:00", 200, 1,
                      _shutuba_html(s) if kind == "shutuba" else "<x>")
    out = nop.report(c, nar)
    assert out["pairs"] == 1 and out["matched"] == 1 and out["verdict"].startswith("遅れていない")
    assert out["tv_to_final_median"]["shutuba"] == pytest.approx(0.0)
