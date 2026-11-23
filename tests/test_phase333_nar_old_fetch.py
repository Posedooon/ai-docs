"""phase333 地方の成績を 2020 年から取り足す道具(設計 6 章のテスト 8 本)。外部へは行かない(取得は偽物)・tmp_path だけに書く。"""
from __future__ import annotations

import json
import os
import random
import sqlite3
from collections import Counter

import pytest
import requests

import backfill_nar as bf
import phase333_nar_old_fetch as p333
from keiba_ai import nar, storage
from keiba_ai.cache import TwoStageCache
from keiba_ai.fetcher import BotBlockedError

D = "20200107"
R1, R2, R3, R4 = "202044010701", "202044010702", "202044010703", "202044010704"  # 大井 2020-01-07 の 1〜4R(形だけ)
URL1, URL2, URL3, URL4 = (nar.NAR_RESULT_URL.format(race_id=r) for r in (R1, R2, R3, R4))
RESULT_PREFIX = nar.NAR_RESULT_URL.split("{")[0]


@pytest.fixture(autouse=True)
def _restore_bf(monkeypatch):
    """open_runner が backfill_nar の定数を替えるので、テストの後に元へ戻す。"""
    for name in ("ROOT", "DB_PATH", "STOP_FILE", "PAUSE_FILE", "SITE_TROUBLE_DIR"):
        monkeypatch.setattr(bf, name, getattr(bf, name))


class _Resp:
    def __init__(self, text: str = "", status: int = 200):
        self.text, self.content, self.status_code, self.headers = text, text.encode(), status, {}


class _Fetcher:
    """URL → 返す物の並び(文字 = 本文・数 = その HTTP エラー・例外 = それを投げる。最後の 1 つは繰り返す)。カレンダーは既定で空。"""

    def __init__(self, pages: dict):
        self.pages = {k: list(v) if isinstance(v, list) else [v] for k, v in pages.items()}
        self.calls: list[str] = []

    def get(self, url: str):
        self.calls.append(url)
        seq = self.pages.get(url)
        if seq is None:
            if url.startswith(nar.NAR_CALENDAR_URL.split("?")[0]):
                return _Resp("")
            raise AssertionError(f"想定外の取得: {url}")
        v = seq.pop(0) if len(seq) > 1 else seq[0]
        if isinstance(v, BaseException):
            raise v
        if isinstance(v, int):
            raise requests.HTTPError(response=_Resp(status=v))
        return _Resp(v)


def _pages(r1="OK", r2="OK") -> dict:
    return {nar.NAR_CALENDAR_URL.format(y=2020, m=1): f"kaisai_date={D}",
            nar.NAR_RACE_LIST_URL.format(date=D): f"race_id={R1} race_id={R2}", URL1: r1, URL2: r2}


def _fake_store(rid, fetcher, cache, conn, known_date):
    """nar.fetch_and_store_nar_race の代わり。nar と同じく控えを先に読み、無ければ Runner を通して取る。本文が FAIL なら壊れたページ
    として失敗、NORESULT なら結果なし(nar.py 280 行と同じ NarPageError)、CANCELLED なら中止(nar と同じく控えに置く)。"""
    url = nar.NAR_RESULT_URL.format(race_id=rid)
    html = cache.get(url)
    if html is None:
        html = fetcher.get(url).text
    if html == "FAIL":
        raise ValueError("壊れたページ")
    if html == "NORESULT":
        raise nar.NarPageError(f"race_id={rid}: 出走馬・着順を確認できない(保存しない)")
    if html == "CANCELLED":
        cache.put_provisional(url, html)
        return {"status": "cancelled", "entries": 0, "notes": []}
    conn.execute("INSERT OR REPLACE INTO races (race_id, date, track_code) VALUES (?, ?, ?)", (rid, known_date, rid[4:6]))
    conn.execute("INSERT OR REPLACE INTO entries (race_id, horse_number, horse_id) VALUES (?, 1, 'h1')", (rid,))
    conn.execute("INSERT OR REPLACE INTO payouts (race_id, bet_type, combination) VALUES (?, 'win', '1')", (rid,))
    conn.commit()
    return {"status": "stored", "entries": 1, "notes": []}


def _factory(fetcher, sleep=lambda s: None, seen=None):
    def make(paths):
        runner = p333.open_runner(paths)
        runner.fetcher, runner._sleep = fetcher, sleep
        if seen is not None:
            seen.append(runner)
        return runner
    return make


def _refuse(paths):
    raise AssertionError("始めてはいけない回で Runner を作った")


FREE = {"disk_free": lambda p: 10**13}


def test_swaps_keep_off_operational_files(tmp_path, monkeypatch):
    """保存先・止めの印・一時停止・validate の出力先・HTTP エラーの経路の差し替えを 1 つでも外すと、keiba_nar.db・backfill_nar.stop/pause・
    reports/phase14_logs・logs/site_trouble のどれかに触って落ちる。"""
    decoy = tmp_path / "ops"
    (decoy / "logs").mkdir(parents=True)
    monkeypatch.setattr(bf, "ROOT", decoy)
    monkeypatch.setattr(bf, "DB_PATH", decoy / "keiba_nar.db")
    monkeypatch.setattr(bf, "STOP_FILE", decoy / "logs" / "backfill_nar.stop")
    monkeypatch.setattr(bf, "PAUSE_FILE", decoy / "logs" / "backfill_nar.pause")
    monkeypatch.setattr(bf, "SITE_TROUBLE_DIR", decoy / "logs" / "site_trouble")
    bf.STOP_FILE.touch()
    bf.PAUSE_FILE.touch()

    def no_sleep(s):
        raise AssertionError("元の一時停止で待った")
    monkeypatch.setattr(bf.time, "sleep", no_sleep)
    opened = []
    real_connect = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda p, *a, **k: (opened.append(str(p)), real_connect(p, *a, **k))[1])
    monkeypatch.setattr(nar, "fetch_and_store_nar_race", _fake_store)
    paths = p333.Paths(tmp_path / "root")
    fetcher = _Fetcher({**_pages(r1=[503, "OK"], r2=404), nar.NAR_DB_RACE_URL.format(race_id=R1): [503, "<html></html>"]})

    assert p333.run(paths, "2020-01-07", "2020-01-07", make_runner=_factory(fetcher), **FREE) == 0
    assert p333.run_validate(paths, make_runner=_factory(fetcher)) == 10  # 照らす馬が 0 頭なので通らない(出力先だけを見る)

    assert set(opened) == {str(paths.db)}
    assert real_connect(paths.db).execute("SELECT count(*) FROM races WHERE race_id = ?", (R1,)).fetchone()[0] == 1
    assert [m["race_id"] for m in p333.read_missing(paths)] == [R2]
    assert paths.validation.exists()
    assert (bf.STOP_FILE, bf.PAUSE_FILE, bf.DB_PATH) == (paths.stop, paths.pause, paths.db)
    assert sorted(p.name for p in (decoy / "logs").iterdir()) == ["backfill_nar.pause", "backfill_nar.stop"]
    assert sorted(p.name for p in decoy.iterdir()) == ["logs"]


def test_period_and_validation_window(tmp_path):
    """期間の外の日付を断る判定か、確かめの窓(〜2022-09-30・年ごとに 10)を変えて、取り置きの 2022-10 以降から引くか年が偏ると落ちる。"""
    paths = p333.Paths(tmp_path)
    assert p333.run(paths, "2019-12-31", "2020-01-31", make_runner=_refuse, **FREE) == 1
    assert p333.run(paths, "2023-09-01", "2023-10-01", make_runner=_refuse, **FREE) == 1
    assert not paths.db.exists()

    tracks = ["30", "35", "36", "42", "43", "44", "45", "46", "47", "48", "50", "51", "54", "55"]
    days = [f"{y}{m:02d}{d:02d}" for y in (2020, 2021) for m in range(1, 13) for d in (5, 20)]
    days += ["20220105", "20220920"] + [f"2022{m:02d}{d:02d}" for m in (10, 11, 12) for d in (3, 10, 17, 24)]
    days += [f"2023{m:02d}05" for m in range(1, 10)]

    class _Cal:
        def nar_days(self, start, end):
            return [d for d in days if start.replace("-", "") <= d <= end.replace("-", "")]

        def race_list(self, d):
            k = days.index(d)
            trs = ["65"] + [tracks[(k * 5 + i) % len(tracks)] for i in range(5)]
            if d == "20220920":
                trs = ["65"] + tracks[5:10]
            if d == "20220105":
                trs = ["65"] + tracks[:5]
            return " ".join(f"race_id={d[:4]}{t}{d[4:]}{r:02d}" for t in trs for r in (1, 2))

    chosen, _ = p333.pick_validation_races(_Cal(), random.Random(1))
    assert all(d <= "20220930" for _, _, d in chosen)
    assert Counter(d[:4] for _, _, d in chosen) == {"2020": 10, "2021": 10, "2022": 10}
    assert "65" not in {tr for tr, _, _ in chosen}


def test_locks_hold_fetching(tmp_path, monkeypatch):
    """運用の子の lock の待ちか自分の lock の判定を外すと、運用の取得と重ねて取るか 2 つ目の回が取って落ちる。持ち主の居ない lock は取り直す。"""
    paths = p333.Paths(tmp_path)
    fetcher = _Fetcher(_pages())

    def sleep_then_stop(s):
        paths.stop.touch()
    runner = _factory(fetcher, sleep=sleep_then_stop)(paths)
    for lock in paths.ops_locks:
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.touch()
        with pytest.raises(bf.Stop) as ei:
            runner.get(URL1, cache=False)
        assert ei.value.code == 0 and fetcher.calls == [], lock
        lock.unlink()
        paths.stop.unlink()
    runner.conn.close()

    paths.lock.write_text(json.dumps({"pid": os.getpid(), "at": 0}), encoding="utf-8")
    assert p333.run(paths, "2020-01-07", "2020-01-07", make_runner=_refuse, **FREE) == 0
    assert paths.lock.exists()

    paths.lock.write_text(json.dumps({"pid": 999999999, "at": 0}), encoding="utf-8")  # 書いたプロセスが居ない
    seen: list = []
    assert p333.run(paths, "2020-01-07", "2020-01-07", make_runner=_factory(fetcher, seen=seen),
                    run_all_fn=lambda r, s, e: 0, **FREE) == 0
    assert len(seen) == 1 and not paths.lock.exists()


def test_block_marks(tmp_path):
    """403 で自分の印を書くか、自分の印・運用の全体の止めの印で始めない判定を外すと、弾かれた後も取り続けるか運用の印を書いて落ちる。"""
    paths = p333.Paths(tmp_path)
    fetcher = _Fetcher({URL1: BotBlockedError("403")})
    runner = _factory(fetcher)(paths)
    with pytest.raises(bf.Stop) as ei:
        runner.get(URL1, cache=False)
    runner.conn.close()
    assert ei.value.code == 2 and paths.blocked.exists() and not paths.ops_blocked.exists()

    assert p333.run(paths, make_runner=_refuse, **FREE) == 2
    paths.blocked.unlink()
    paths.ops_blocked.write_text("", encoding="utf-8")
    assert p333.run(paths, make_runner=_refuse, **FREE) == 9


def test_done_only_when_all_taken(tmp_path, monkeypatch):
    """「済み」を書く条件(全期間を回り終え・残り 0)を緩めると、失敗が残る回か途中で止まった回に済みを書いて落ちる。回り終えたのに
    失敗が残る回に相談の印を書かないと、次の回から 30 分ごとに取り直し続けて落ちる。"""
    monkeypatch.setattr(nar, "fetch_and_store_nar_race", _fake_store)
    paths = p333.Paths(tmp_path)

    def stopped(runner, start, end):
        raise bf.Stop(3, "連続10件失敗")
    assert p333.run(paths, make_runner=_factory(_Fetcher(_pages())), run_all_fn=stopped, **FREE) == 3
    assert not paths.done.exists()

    assert p333.run(paths, make_runner=_factory(_Fetcher(_pages(r2="FAIL"))), **FREE) == 11
    assert not paths.done.exists() and paths.hold.exists()  # 2R が取れずに残る → 相談の印
    assert p333.run(paths, make_runner=_refuse, **FREE) == 11  # 印がある間は始めない

    paths.hold.unlink()  # 消すのはユーザー
    assert p333.run(paths, make_runner=_factory(_Fetcher(_pages())), **FREE) == 0
    assert paths.done.exists()


def _log_line(rid: str, msg: str = "出走馬・着順を確認できない(保存しない)") -> str:
    """古いコードの回のログの行(11/23 の本物の行と同じ形。backfill_nar.run_all の「結果なし(保存しない): <例外>」)。"""
    return f"2026-11-23 01:48:32,823 WARNING backfill_nar 結果なし(保存しない): race_id={rid}: {msg}"


def _result_calls(fetcher) -> Counter:
    return Counter(u for u in fetcher.calls if u.startswith(RESULT_PREFIX))


def test_no_result_refetched_once_then_never(tmp_path, monkeypatch):
    """結果なしのレースは、ログの分も新しい回の分も、済みの前の確かめで 1 回だけ取り直し、その後の回は 1 枚も取らない。確かめで取れたら
    保存する(ログの読み方・一覧を見る判定・確かめの行のどれかを外すと、同じページを 30 分ごとに取り直すか済みにならずに落ちる)。"""
    monkeypatch.setattr(nar, "fetch_and_store_nar_race", _fake_store)
    paths = p333.Paths(tmp_path)
    paths.logs.mkdir(parents=True)
    paths.log.write_text(_log_line(R2) + "\n", encoding="utf-8")  # 古いコードの回で 2R が結果なし
    fetcher = _Fetcher({nar.NAR_CALENDAR_URL.format(y=2020, m=1): f"kaisai_date={D}",
                        nar.NAR_RACE_LIST_URL.format(date=D): " ".join(f"race_id={r}" for r in (R1, R2, R3, R4)),
                        URL1: "OK", URL2: "OK", URL3: "NORESULT", URL4: "OK"})

    assert p333.run(paths, make_runner=_factory(fetcher), **FREE) == 0  # 1 回目: 3R が一覧に入る。確かめは次の回
    assert _result_calls(fetcher) == {URL1: 1, URL3: 1, URL4: 1} and not paths.done.exists()

    fetcher.calls.clear()
    assert p333.run(paths, make_runner=_factory(fetcher), **FREE) == 0  # 2 回目: 見本(1R)を前後に 2 回、2R・3R を 1 回ずつ
    assert _result_calls(fetcher) == {URL1: 2, URL2: 1, URL3: 1}
    assert json.loads(paths.done.read_text(encoding="utf-8"))["no_result_recheck"] == {"stored": 1, "no_result": 1}

    paths.done.unlink()
    fetcher.calls.clear()
    assert p333.run(paths, make_runner=_factory(fetcher), **FREE) == 0  # 3 回目: もう 1 枚も取らない
    assert fetcher.calls == [] and paths.done.exists()


def test_suspect_no_result_not_listed(tmp_path, monkeypatch):
    """サイトの不調が疑われる時の結果なし(200 件続いた止まり・止まった回・控えから読んだ中止の後・見本が取れない確かめ)を一覧や
    確かめの行に書くと、取り直されないまま済みになって落ちる。ログの止まりの直前 200 件の中だけに出るレースも入れない。"""
    monkeypatch.setattr(nar, "fetch_and_store_nar_race", _fake_store)

    # ログ: 止まりの直前 200 件(404 を含む)の中だけに出るレースは入れない。止まりの外にも出るレースは入れる
    early = "202045082401"
    ids = [f"20214401{1 + i // 12:02d}{1 + i % 12:02d}" for i in range(199)]
    text = "\n".join([_log_line(early)] + [_log_line(r) for r in ids[:198]]
                     + [_log_line(ids[198], "HTTP 404(取れなかった一覧に書いた)"), _log_line(early),
                        "2026-11-24 02:00:00,000 ERROR phase333_nar_old 結果なしのページが200件続いたため停止します(サイトの構造変化の疑い)"])
    assert p333.no_result_from_log(text) == [early]

    # 200 件続いた止まり: 一覧に書かず相談の印
    days = [f"202001{d:02d}" for d in range(1, 18)]
    pages = {nar.NAR_CALENDAR_URL.format(y=2020, m=1): " ".join(f"kaisai_date={d}" for d in days)}
    for d in days:
        rids = [f"202044{d[4:]}{r:02d}" for r in range(1, 13)]
        pages[nar.NAR_RACE_LIST_URL.format(date=d)] = " ".join(f"race_id={r}" for r in rids)
        pages.update({nar.NAR_RESULT_URL.format(race_id=r): "NORESULT" for r in rids})
    pa, fa = p333.Paths(tmp_path / "a"), _Fetcher(pages)
    assert p333.run(pa, "2020-01-01", "2020-01-17", make_runner=_factory(fa), **FREE) == 11
    assert pa.hold.exists() and p333.read_no_result(pa) == [] and sum(_result_calls(fa).values()) == p333.NO_RESULT_STREAK

    # 止まった回: 結果なしの後に控えから読んだ中止が来ても書かず、サイトの不調(503 が 3 回)で止まったら捨てる
    pc = p333.Paths(tmp_path / "c")
    pc.root.mkdir(parents=True)
    conn = sqlite3.connect(pc.db)
    storage.init_db(conn)
    TwoStageCache(conn).put_provisional(URL2, "CANCELLED")
    conn.close()
    fc = _Fetcher({nar.NAR_CALENDAR_URL.format(y=2020, m=1): f"kaisai_date={D}",
                   nar.NAR_RACE_LIST_URL.format(date=D): f"race_id={R1} race_id={R2} race_id={R3}",
                   URL1: "NORESULT", URL3: 503})
    assert p333.run(pc, "2020-01-07", "2020-01-07", make_runner=_factory(fc), **FREE) == 7
    assert p333.read_no_result(pc) == [] and not pc.hold.exists() and URL2 not in fc.calls

    # 見本が取れない確かめ: 確かめの行を書かずに相談の印(一覧の 2R は取りに行かない)
    pd = p333.Paths(tmp_path / "d")
    pd.out.mkdir(parents=True)
    pd.no_result.write_text(json.dumps({"at": "2026-11-24T01:00:00+09:00", "race_id": R2, "date": "2020-01-07", "from": "run"})
                            + "\n", encoding="utf-8")
    fd = _Fetcher({nar.NAR_CALENDAR_URL.format(y=2020, m=1): f"kaisai_date={D}",
                   nar.NAR_RACE_LIST_URL.format(date=D): f"race_id={R1} race_id={R2}",
                   URL1: ["OK", "NORESULT"], URL2: "NORESULT"})
    assert p333.run(pd, make_runner=_factory(fd), **FREE) == 11
    assert pd.hold.exists() and URL2 not in fd.calls
    assert [r for r in p333.read_no_result(pd) if r.get("from") == "confirm"] == []


def test_db_page_utf8_is_read():
    """照らす相手のページを EUC-JP と決め打ちで読むように戻すと、UTF-8 のページの「通過」の列が見つからず照合が 0 頭になって落ちる。"""
    page = ("<table class='race_table_01'><tr><th>着順</th><th>馬番</th><th>通過</th></tr>"
            "<tr><td>1</td><td>9</td><td>1-1</td></tr></table>")
    assert bf._db_passing(p333.decode_db_page(page.encode("utf-8"))) == {9: "1-1"}
    assert bf._db_passing(p333.decode_db_page(page.encode("euc-jp"))) == {9: "1-1"}
