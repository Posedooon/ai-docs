"""phase132 O-3・O-4・O-5: 常駐の停止の分け方、中央の 30 分前の版の欠けの記録、T3 の事後の区分の子。ネットワークなし。"""
import json
from datetime import datetime, timedelta

import backfill_nar as bf
import jra_live as jl
import live_launcher as ll
from keiba_ai.odds import JST


def test_o3_nar_network_stop_is_day_stop_and_escalates(tmp_path):
    assert ll.action("nar_bias", 28) == ll.TICK_SKIP and ll.action("nar_pre", 28) == ll.TICK_SKIP  # phase225 v1.1: 刻みを飛ばすだけ
    assert ll.action("nar_pre", 22) == ll.ALL_STOP and ll.action("nar_bias", 25) == ll.ALL_STOP and ll.action("nar_pre", 20) == ll.ALL_STOP
    p = tmp_path / "net.json"
    assert not ll.net_stop_escalates("2026-10-25", p)          # 1 日目
    assert not ll.net_stop_escalates("2026-10-25", p)          # 同じ日をもう一度
    assert ll.net_stop_escalates("2026-10-26", p)              # 翌日も → 続いたとみなす(phase192 から印と警告だけ)
    assert not ll.net_stop_escalates("2026-11-05", p)          # 間が空けば上げない
    assert json.loads(p.read_text(encoding="utf-8")) == ["2026-10-25", "2026-10-26", "2026-11-05"]


def test_o3_live_runner_retries_are_short():
    # phase225 v1.1: 通信の不調の取り直しは PoliteFetcher(常駐は 5 分まで)。Runner は届いた時点で即 8(種類つき)
    assert bf.LIVE_NET_MAX_WAIT == 300 and bf.Runner.net_max_wait is None
    calls = {"n": 0}

    class R(bf.Runner):
        def __init__(self):
            self.net_max_wait = bf.LIVE_NET_MAX_WAIT

    import requests

    def boom():
        calls["n"] += 1
        raise requests.ConnectionError("dns")  # 文字の dns だけなので conn
    try:
        R()._with_network_retry(boom)
    except bf.Stop as exc:
        assert exc.code == 8 and exc.kind == "conn" and "5 分" in str(exc)
    assert calls["n"] == 1


def test_o4_missed_window_and_post_retries(tmp_path, monkeypatch):
    day = "2026-10-25"
    now = datetime(2026, 10, 25, 12, 0, tzinfo=JST)
    posts = {"a": "2026-10-25T12:05:00+09:00", "b": "2026-10-25T12:30:00+09:00", "c": "2026-10-25T11:50:00+09:00", "d": ""}
    assert jl.missed_pre_window(list(posts), posts, set(), now) == ["a", "c"]  # 10 分前を過ぎた a・c、b はまだ、d は時刻なし
    assert jl.missed_pre_window(list(posts), posts, {"c"}, now) == ["a"]
    # 発走時刻が読めないレースは 3 回まで取り直し、諦めたら journal に 1 回書く
    pages = []

    class F:
        def get(self, url):
            pages.append(url)
            return type("R", (), {"text": "<html>発走時刻なし</html>"})()

    class B:
        def take(self, n=1):
            pass
    for _ in range(5):
        jl.fill_post_times(["x"], day, F(), B(), tmp_path)
    assert len(pages) == 3
    rows = jl.journal(day, tmp_path)
    assert [r["result"] for r in rows] == ["no_post_time"] and "x" in jl.done(day, "pre30", tmp_path)


def test_o7_dated_child_logs(tmp_path):
    assert ll.dated_log(tmp_path / "build_site.log", "2026-10-27").name == "build_site_2026-10-27.log"
    assert ll.dated_log(tmp_path / "server_2026-10-27.log", "2026-10-28").name == "server_2026-10-27.log"  # 日付があればそのまま


def test_o5_odds_eval_scheduled_after_batch(tmp_path):
    st = ll.DayState("2026-10-25", tmp_path / "s.json", {"jra_races": 36, "weekend_batch_done": True})
    names = [j[0] for j in ll.due_jobs(datetime(2026, 10, 25, 21, 30, tzinfo=JST), st)]
    assert "odds_eval" in names
    st2 = ll.DayState("2026-10-25", tmp_path / "s2.json", {"jra_races": 36})
    assert "odds_eval" not in [j[0] for j in ll.due_jobs(datetime(2026, 10, 25, 21, 30, tzinfo=JST), st2)]
    assert ll.action("odds_eval", 1) == ll.DAY_STOP
