"""phase225: 名前解決の失敗(DNS)は失敗に数えず取り直す。中央の子(jra_live・track_bias_fetch)と JRA 公式のオッズの区分。ネットワークなし。"""
import json
from datetime import datetime

import requests
from urllib3.exceptions import MaxRetryError, NameResolutionError

from keiba_ai import jra_odds
from keiba_ai.fetcher import NET_FAIL_ENV
from keiba_ai.odds import JST, OddsStatus

DAY = "2026-11-06"
NOW = datetime(2026, 11, 6, 9, 0, tzinfo=JST)


def _dns():
    return requests.ConnectionError(MaxRetryError(None, "/x", reason=NameResolutionError("race.netkeiba.com", None, OSError(11001, "getaddrinfo failed"))))


def _raise(exc):
    def f(*a, **k):
        raise exc
    return f


def _jl(tmp_path, monkeypatch):
    import jra_live as jl
    from keiba_ai import cli

    d = tmp_path / "jl"
    monkeypatch.setattr(jl, "LOG_DIR", d)
    monkeypatch.setattr(jl, "LOCK", d / "jra_live.lock")
    monkeypatch.setattr(jl, "ROOT", tmp_path)  # keiba.db は一時フォルダに
    monkeypatch.setattr(jl, "Budget", lambda day, limit=jl.DAILY_PAGES, log_dir=None: _Budget())
    monkeypatch.setenv(NET_FAIL_ENV, str(tmp_path / "nf.json"))

    class F:
        net_max_wait = None
    monkeypatch.setattr(cli, "build_default_fetcher", lambda **kw: F())
    return jl


class _Budget:
    used = 0

    def take(self, n=1):
        pass


def test_jra_live_races_dns_exits_28_and_releases_lock(tmp_path, monkeypatch):
    jl = _jl(tmp_path, monkeypatch)
    monkeypatch.setattr(jl, "race_ids_for", _raise(_dns()))
    code, out = jl.run("races", DAY, now_fn=lambda: NOW)
    assert code == jl.EXIT_NET == 28 and "通信の不調(dns)" in out["error"] and not jl.LOCK.exists()
    assert json.loads((tmp_path / "nf.json").read_text(encoding="utf-8"))["kind"] == "dns"
    monkeypatch.setattr(jl, "race_ids_for", _raise(requests.ConnectionError("[WinError 10061] 接続できませんでした")))
    code, out = jl.run("races", DAY, now_fn=lambda: NOW)  # 接続断も同じ(v1.1)
    assert code == 28 and "(conn)" in out["error"] and json.loads((tmp_path / "nf.json").read_text(encoding="utf-8"))["kind"] == "conn"
    monkeypatch.setattr(jl, "race_ids_for", _raise(requests.ReadTimeout("read timed out")))
    assert jl.run("races", DAY, now_fn=lambda: NOW)[0] == 28
    monkeypatch.setattr(jl, "race_ids_for", _raise(requests.exceptions.SSLError("certificate verify failed")))
    try:
        jl.run("races", DAY, now_fn=lambda: NOW)
    except requests.exceptions.SSLError:
        pass  # 通信の不調でない失敗は今までどおり外へ(終了コード 1)
    else:
        raise AssertionError("通信の不調でない失敗が握りつぶされた")


def test_jra_live_pre_dns_is_skipped_not_failed(tmp_path, monkeypatch):
    jl = _jl(tmp_path, monkeypatch)
    monkeypatch.setattr(jl, "race_ids_for", lambda day, fetcher, budget: ["r1", "r2", "r3"])
    monkeypatch.setattr(jl, "fill_post_times", lambda rids, day, fetcher, budget: {})
    monkeypatch.setattr(jl, "due_for_pre", lambda rids, posts, already, now: list(rids))
    monkeypatch.setattr(jl, "missed_pre_window", lambda *a: [])
    journal = []
    monkeypatch.setattr(jl, "write_journal", lambda day, rec, log_dir=None: journal.append(rec))
    monkeypatch.setattr(jl, "fail_streak", lambda day, log_dir=None: 4)  # 連続の失敗が 4 でも
    monkeypatch.setattr(jl, "done", lambda day, version, log_dir=None: set())
    monkeypatch.setattr(jl, "predict_and_record", _raise(requests.ConnectionError("[WinError 10054] 既存の接続はリモート ホストに強制的に切断されました")))
    code, out = jl.run("pre", DAY, now_fn=lambda: NOW)
    assert code == 28 and out["skipped"] == 1 and out["failed"] == 0  # 5 回目にならない(15 にしない)
    assert journal == [{"race_id": "r1", "version": "pre30", "result": "skipped", "why": "通信の不調(次の起動で取り直す)"}]


def test_jra_live_sets_live_dns_cap(tmp_path, monkeypatch):
    jl = _jl(tmp_path, monkeypatch)
    seen = {}

    def ids(day, fetcher, budget):
        seen["cap"] = fetcher.net_max_wait
        return []
    monkeypatch.setattr(jl, "race_ids_for", ids)
    assert jl.run("races", DAY, now_fn=lambda: NOW)[0] == 0 and seen["cap"] == 300


def test_track_bias_dns_exits_28_and_releases_lock_and_pause(tmp_path, monkeypatch):
    import track_bias_fetch as tbf

    monkeypatch.setattr(tbf.tbl, "LOCK", tmp_path / "wb.lock")
    monkeypatch.setattr(tbf.tbl, "NAR_PAUSE", tmp_path / "nar.pause")
    monkeypatch.setattr(tbf.tbl, "CACHE_DIR", tmp_path / "cache")
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / f"baseline_{DAY}.json").write_text("{}", encoding="utf-8")  # 本物の keiba.db を開かない
    cfg = tmp_path / "cfg.json"
    cfg.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(tbf.tbl, "CONFIG", cfg)
    monkeypatch.setattr(tbf, "ROOT", tmp_path)
    monkeypatch.setattr(tbf, "prev_day_missing", lambda *a: None)
    monkeypatch.setattr(tbf.time, "sleep", lambda s: None)
    monkeypatch.setenv(NET_FAIL_ENV, str(tmp_path / "nf.json"))
    for exc, kind in [(_dns(), "dns"), (requests.ReadTimeout("t"), "timeout"), (ConnectionResetError(10054, "reset"), "conn")]:
        monkeypatch.setattr(tbf, "fetch_day", _raise(exc))
        code, out = tbf.run(DAY, True, now=NOW, fetcher=object())
        assert code == tbf.EXIT_NET == 28 and f"通信の不調({kind})" in out["error"]
        assert not (tmp_path / "wb.lock").exists() and not (tmp_path / "nar.pause").exists()
        assert json.loads((tmp_path / "nf.json").read_text(encoding="utf-8"))["kind"] == kind


def test_jra_odds_dns_reason(monkeypatch):
    class F:
        def post(self, url, data):
            raise _dns()
    snap = jra_odds.fetch_jra_snapshot("202605040101", DAY, F(), breaker=jra_odds.JraBreaker(), now=NOW)
    assert snap.status == OddsStatus.UNAVAILABLE and snap.reason == "jra_error:dns"

    class G:
        def post(self, url, data):
            raise requests.ConnectionError("[WinError 10061] 接続できませんでした")
    snap = jra_odds.fetch_jra_snapshot("202605040101", DAY, G(), breaker=jra_odds.JraBreaker(), now=NOW)
    assert snap.reason == "jra_error:ConnectionError"
