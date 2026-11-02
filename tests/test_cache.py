import sqlite3

import pytest

from keiba_ai.cache import TwoStageCache


class _FakeClock:
    def __init__(self) -> None:
        self._now = 0.0

    def __call__(self) -> float:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += seconds


@pytest.fixture
def conn():
    connection = sqlite3.connect(":memory:")
    yield connection
    connection.close()


def test_get_returns_none_for_missing_key_and_counts_miss(conn):
    cache = TwoStageCache(conn)
    assert cache.get("race:R1") is None
    assert cache.hit_rate == 0.0


def test_put_provisional_then_get_returns_content(conn):
    cache = TwoStageCache(conn)
    cache.put_provisional("race:R1", "<html>result</html>")

    assert cache.get("race:R1") == "<html>result</html>"
    assert cache.status("race:R1") == "provisional"


def test_hit_rate_reflects_hits_and_misses(conn):
    cache = TwoStageCache(conn)
    cache.put_provisional("race:R1", "content")

    cache.get("race:R1")  # hit
    cache.get("race:R2")  # miss
    cache.get("race:R1")  # hit

    assert cache.hit_rate == pytest.approx(2 / 3)


def test_needs_reconfirmation_false_immediately_after_store(conn):
    clock = _FakeClock()
    cache = TwoStageCache(conn, clock=clock, reconfirm_after=100.0)
    cache.put_provisional("race:R1", "content")

    assert cache.needs_reconfirmation("race:R1") is False


def test_needs_reconfirmation_true_after_threshold_elapsed(conn):
    clock = _FakeClock()
    cache = TwoStageCache(conn, clock=clock, reconfirm_after=100.0)
    cache.put_provisional("race:R1", "content")

    clock.advance(150.0)

    assert cache.needs_reconfirmation("race:R1") is True


def test_confirm_promotes_to_confirmed_when_content_matches(conn):
    cache = TwoStageCache(conn)
    cache.put_provisional("race:R1", "content")

    new_status = cache.confirm("race:R1", "content")

    assert new_status == "confirmed"
    assert cache.status("race:R1") == "confirmed"


def test_confirm_updates_content_and_stays_provisional_when_content_differs(conn):
    clock = _FakeClock()
    cache = TwoStageCache(conn, clock=clock, reconfirm_after=100.0)
    cache.put_provisional("race:R1", "old content (着順未確定)")
    clock.advance(50.0)

    new_status = cache.confirm("race:R1", "new content (降着により着順変更)")

    assert new_status == "provisional"
    assert cache.get("race:R1") == "new content (降着により着順変更)"
    # 差分があった場合は再取得タイマーがリセットされる
    assert cache.needs_reconfirmation("race:R1") is False


def test_confirmed_entries_never_need_reconfirmation(conn):
    clock = _FakeClock()
    cache = TwoStageCache(conn, clock=clock, reconfirm_after=100.0)
    cache.put_provisional("race:R1", "content")
    cache.confirm("race:R1", "content")

    clock.advance(1000.0)

    assert cache.needs_reconfirmation("race:R1") is False


def test_confirm_raises_key_error_for_unknown_key(conn):
    cache = TwoStageCache(conn)
    with pytest.raises(KeyError):
        cache.confirm("race:unknown", "content")


def test_cache_persists_across_instances_sharing_connection(conn):
    cache1 = TwoStageCache(conn)
    cache1.put_provisional("race:R1", "content")

    cache2 = TwoStageCache(conn)
    assert cache2.get("race:R1") == "content"
