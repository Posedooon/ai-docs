"""JRA 公式オッズ(phase17)のテスト。実ページは 2026-10-03 11:34〜11:44 の取得(tests/fixtures/odds_candidates、手元のテスト専用)。
ネットワークにはアクセスしない(取得は偽の fetcher で差し替える)。"""

from datetime import datetime
from pathlib import Path

import pytest

from keiba_ai import jra_odds, odds_fetcher
from keiba_ai.odds import JST, SOURCE_JRA, OddsQuote, OddsSnapshot, OddsStatus

CAP = Path(__file__).parent / "fixtures" / "odds_candidates" / "20261003_1134"
RID = "202605040111"  # 2026-10-03 東京11R
TOP = (CAP / "jra_odds_top.html").read_text(encoding="utf-8")  # 日本語は化けているが、リンクのコードは無傷
DAY = (CAP / "jra_day_tokyo1_20261003_recovered.html").read_text(encoding="utf-8")
RACE = (CAP / "jra_tanpuku_tokyo11R.html").read_text(encoding="utf-8")
NOW = datetime(2026, 10, 3, 11, 44, tzinfo=JST)


def test_find_links_exact():
    assert jra_odds.find_day_cname(TOP, RID, "20261003") == ("pw15orl00052026040120261003/66", None)
    assert jra_odds.find_tanpuku_cname(DAY, RID, "20261003") == ("pw151ouS305202604011120261003Z/38", None)
    # トップにある 10/4 メインレースの直リンクを、開催日の一覧と取り違えない
    assert jra_odds.find_day_cname(TOP, "202605040211", "20261004")[0] == "pw15orl00052026040220261004/54"
    assert jra_odds.find_day_cname(TOP, "202609040111", "20261003") == (None, "jra_no_link")


def test_ambiguous_link_is_rejected():
    html = ("doAction('/JRADB/accessO.html', 'pw151ouS305202604011120261003Z/38')"
            "doAction('/JRADB/accessO.html', 'pw151ouS305202604011120261003Z/39')")
    assert jra_odds.find_tanpuku_cname(html, RID, "20261003") == (None, "jra_ambiguous_link")


def test_parse_real_tanpuku_page():
    snap = jra_odds.parse_tanpuku(RACE, RID, "2026-10-03T11:44:10+09:00", "2026-10-03")
    wins = [q for q in snap.quotes if q.bet_type == "win"]
    places = {q.horse_number: q for q in snap.quotes if q.bet_type == "place"}
    n_rows = RACE.count('<td class="num">')  # 表の行を機械的に数える(15頭)
    assert snap.status == OddsStatus.INTERIM and snap.source == SOURCE_JRA and len(wins) == n_rows == 15
    assert snap.odds_as_of == "2026-10-03T11:42:00+09:00" and snap.post_time == "2026-10-03T15:45:00+09:00"
    hg = next(q for q in wins if q.horse_name == "ヘニーガイスト")
    assert hg.horse_number == 4 and hg.odds_low == 2.6
    assert (places[4].odds_low, places[4].odds_high) == (1.3, 1.5)
    assert next(q for q in wins if q.horse_number == 1).odds_low == 8.9  # <strong class="red"> の値も読む


def test_parse_without_time_or_table_is_unavailable():
    assert jra_odds.parse_tanpuku(RACE.replace("現在オッズ", ""), RID, "2026-10-03T11:44:10+09:00", "2026-10-03").reason == "jra_time_not_found"
    assert jra_odds.parse_tanpuku("<html></html>", RID, "2026-10-03T11:44:10+09:00", "2026-10-03").reason == "jra_table_not_found"


def test_clock_skew_within_tolerance_keeps_same_day():
    # 端末の時計が JRA より5分遅れていても、値の時点を前日にしない
    snap = jra_odds.parse_tanpuku(RACE, RID, "2026-10-03T11:37:00+09:00", "2026-10-03")
    assert snap.odds_as_of == "2026-10-03T11:42:00+09:00"


class _Resp:
    def __init__(self, text):
        self.content = text.encode("cp932", errors="replace")


class _FakeFetcher:
    """POST の cname → ページ(cp932 の bytes で返す。本番と同じ読み方の経路)。"""

    def __init__(self, pages, error=None):
        self.pages, self.error, self.calls = pages, error, []

    def post(self, url, data):
        self.calls.append(data["cname"])
        if self.error is not None:
            raise self.error
        return _Resp(self.pages[data["cname"]])


def _pages():
    return {jra_odds.TOP_CNAME: TOP, "pw15orl00052026040120261003/66": DAY, "pw151ouS305202604011120261003Z/38": RACE}


def test_fetch_three_posts_and_reuse_pages():
    br = jra_odds.JraBreaker()
    f = _FakeFetcher(_pages())
    snap = jra_odds.fetch_jra_snapshot(RID, "2026-10-03", f, breaker=br, now=NOW)
    assert snap.status == OddsStatus.INTERIM and len(f.calls) == 3
    jra_odds.fetch_jra_snapshot(RID, "2026-10-03", f, breaker=br, now=NOW)
    assert len(f.calls) == 4  # 2回目はトップ・一覧を使い回し、レースのページだけ


def test_fetch_403_trips_breaker_without_raising():
    from keiba_ai.fetcher import BotBlockedError

    br = jra_odds.JraBreaker()
    snap = jra_odds.fetch_jra_snapshot(RID, "2026-10-03", _FakeFetcher({}, BotBlockedError("x")), breaker=br, now=NOW)
    assert snap.status == OddsStatus.UNAVAILABLE and snap.reason == "jra_http_403" and br.tripped
    f = _FakeFetcher(_pages())
    assert jra_odds.fetch_jra_snapshot(RID, "2026-10-03", f, breaker=br, now=NOW).reason.startswith("jra_breaker")
    assert f.calls == []  # 遮断中はアクセスしない


def test_after_post_time_goes_to_netkeiba():
    late = datetime(2026, 10, 3, 15, 50, tzinfo=JST)
    snap = jra_odds.fetch_jra_snapshot(RID, "2026-10-03", _FakeFetcher(_pages()), breaker=jra_odds.JraBreaker(), now=late)
    assert snap.reason == "jra_after_post_time"


def _entries():
    snap = jra_odds.parse_tanpuku(RACE, RID, "2026-10-03T11:44:10+09:00", "2026-10-03")
    return [{"horse_number": q.horse_number, "horse_name": q.horse_name} for q in snap.quotes if q.bet_type == "win"]


def _nk(status=OddsStatus.INTERIM):
    return OddsSnapshot(race_id=RID, status=status, source="netkeiba", source_url="u", fetched_at="2026-10-03T11:44:00+09:00",
                        raw_status="middle", quotes=(OddsQuote("win", "x", 1, 2.0, 2.0),), odds_as_of="2026-10-03T10:42:00+09:00")


def test_best_odds_prefers_jra_and_skips_netkeiba():
    calls = []
    jra = jra_odds.parse_tanpuku(RACE, RID, "2026-10-03T11:44:10+09:00", "2026-10-03")
    snap = odds_fetcher.fetch_best_odds(RID, "2026-10-03", _entries(), "ua", now=NOW, jra_fetch=lambda: jra,
                                        netkeiba_fetch=lambda r: calls.append(r) or _nk(), breaker=jra_odds.JraBreaker())
    assert snap.source == SOURCE_JRA and snap.attempts == ("jra:interim",) and calls == []


def test_best_odds_falls_back_with_reason():
    snap = odds_fetcher.fetch_best_odds(RID, "2026-10-03", _entries(), "ua", now=NOW,
                                        jra_fetch=lambda: jra_odds._unavailable(RID, "jra_no_link"),
                                        netkeiba_fetch=lambda r: _nk(), breaker=jra_odds.JraBreaker())
    assert snap.source == "netkeiba" and snap.attempts == ("jra:jra_no_link", "netkeiba:interim")


def test_best_odds_mismatch_and_exception_fall_back():
    jra = jra_odds.parse_tanpuku(RACE, RID, "2026-10-03T11:44:10+09:00", "2026-10-03")
    wrong = _entries()[:-1] + [{"horse_number": 15, "horse_name": "別の馬"}]
    snap = odds_fetcher.fetch_best_odds(RID, "2026-10-03", wrong, "ua", now=NOW, jra_fetch=lambda: jra,
                                        netkeiba_fetch=lambda r: _nk(), breaker=jra_odds.JraBreaker())
    assert snap.attempts[0] == "jra:jra_mismatch" and snap.source == "netkeiba"

    def boom():
        raise RuntimeError("x")

    snap = odds_fetcher.fetch_best_odds(RID, "2026-10-03", _entries(), "ua", now=NOW, jra_fetch=boom,
                                        netkeiba_fetch=lambda r: _nk(), breaker=jra_odds.JraBreaker())
    assert snap.attempts[0] == "jra:jra_error:RuntimeError"


@pytest.mark.parametrize("race_id, date, why", [("202630092901", "2026-10-03", "not_jra_track"),
                                                ("202605040111", None, "date_unknown"),
                                                ("202605040111", "2026-09-27", "not_today_or_tomorrow")])
def test_best_odds_skips_jra_when_not_applicable(race_id, date, why):
    called = []
    snap = odds_fetcher.fetch_best_odds(race_id, date, [], "ua", now=NOW, jra_fetch=lambda: called.append(1),
                                        netkeiba_fetch=lambda r: _nk(), breaker=jra_odds.JraBreaker())
    assert snap.attempts[0] == f"jra:skipped:{why}" and called == []


def test_predict_race_with_jra_snapshot_keeps_probabilities_and_does_not_drop_scratches():
    import test_cli as tc

    names = {"馬A": 2.0, "馬B": 3.0, "馬C": 8.0, "馬D": 20.0, "馬E": 40.0}
    quotes = tuple(OddsQuote("win", n, i + 1, o, o) for i, (n, o) in enumerate(names.items()))
    quotes += (OddsQuote("win", "馬E", 5, None, None, is_scratched=True),)
    jra = OddsSnapshot(race_id="202605040211", status=OddsStatus.INTERIM, source=SOURCE_JRA, source_url="u",
                       fetched_at="2026-10-04T11:44:00+09:00", raw_status=None, quotes=quotes[:4] + quotes[5:],
                       odds_as_of="2026-10-04T11:42:00+09:00", attempts=("jra:interim",))
    _, base = tc._predict_with(html=tc._shutuba_html(5), rules=tc._rules())
    result, p = tc._predict_with(odds_fetcher=lambda _r: jra, html=tc._shutuba_html(5), rules=tc._rules())
    assert p.finish.win == base.finish.win  # JRA の取消の表示では確率から外さない(未検証のため)
    assert p.odds_source == SOURCE_JRA and any("JRA 公式 11:42 現在" in n for n in p.notices)
    assert any("確率の計算からは外していません" in n for n in p.notices)
