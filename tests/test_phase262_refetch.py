"""地方の当日の結果ページの取り直し(phase262)のテスト。合成のページを使う。ネットワークにはアクセスしない。"""

import gzip
import json
import sqlite3
import zlib
from datetime import datetime

import pytest

import live_launcher as ll
import nar_bias_live as nbl
import nar_predict as npd
import site_corner as sc
import track_bias_live as tbl
from keiba_ai import nar

JST = npd.JST
DAY = "2026-10-10"
CORNER = '<table class="Corner_Num"><tr><th>3コーナー</th><td>1,2,3</td></tr><tr><th>4コーナー</th><td>1,2,3</td></tr></table>'
ORDER = "1:1,2:2,3:3"


def _page(status="confirmed", order=ORDER, table=True) -> str:
    """テスト専用の合成のページ: 「状態|馬番:着順,…|コーナーの表」。"""
    return f"{status}|{order}|{CORNER if table else ''}"


def _at(h: int, m: int) -> datetime:
    return datetime(2026, 10, 10, h, m, tzinfo=JST)


def _rid(track: str, r: int) -> str:
    return f"2026{track}1010{r:02d}"


@pytest.fixture
def fake_pages(monkeypatch):
    def parse(html, rid):  # 馬番:着順 の形でない並び(_page(order="broken"))は ValueError = 読めないページ
        ents =[{"horse_number": int(a), "finish_position": int(b)} for a, b in (x.split(":") for x in html.split("|")[1].split(","))]
        return {"race": {}, "entries": ents}
    monkeypatch.setattr(nar, "parse_nar_race_result", parse)
    monkeypatch.setattr(nbl, "page_status", lambda html, rid: html.split("|")[0])


def _conn(tmp_path, rows):
    """rows = [(race_id, 最初に取った時刻, status, ページ)]"""
    conn = sqlite3.connect(tmp_path / "r.db")
    conn.executescript(nbl.SCHEMA)
    for rid, at, st, html in rows:
        conn.execute("INSERT INTO nar_live_results VALUES (?,?,?,?,?,?)", (rid, DAY, at.isoformat(timespec="seconds"), st, "s",
                                                                           zlib.compress(html.encode("utf-8"))))
    conn.commit()
    return conn


class _Runner:
    """race_id → 返すページ(例外なら投げる)。取りにいった時点の回数の記録も残す。"""

    def __init__(self, pages: dict, state_path=None):
        self.pages = {nar.NAR_RESULT_URL.format(race_id=k): v for k, v in pages.items()}
        self.urls, self.state_seen, self.state_path = [], [], state_path

    def get(self, url, cache):
        assert cache is False
        self.urls.append(url[-12:])
        if self.state_path is not None:
            self.state_seen.append(json.loads(self.state_path.read_text(encoding="utf-8")))
        v = self.pages[url]
        if isinstance(v, Exception):
            raise v
        return v


def _budget(cache_dir, limit=nbl.DAILY_PAGES, used=0):
    b = nbl.Budget(DAY, limit=limit, cache_dir=cache_dir)
    for _ in range(used):
        b.take()
    return b


def _state(tmp_path) -> dict:
    return json.loads((tmp_path / f"refetch_{DAY}.json").read_text(encoding="utf-8"))


def test_has_corner4_reads_like_display(fake_pages):
    """取り直すかの判定は、表示(site_corner)が 4 コーナーを読めるかと同じ(設計 決定 2)。"""
    only3 = '<table class="Corner_Num"><tr><th>3コーナー</th><td>1,2,3</td></tr></table>'
    empty4 = '<table class="Corner_Num"><tr><th>4コーナー</th><td></td></tr></table>'
    for tail, want in ((CORNER, True), (only3, False), (empty4, False), ("", False)):
        html = f"confirmed|{ORDER}|{tail}"
        assert nbl.has_corner4(html) is want
        assert ("4" in sc._parse_live(html, _rid("44", 1))["strs"]) is want


def test_targets_wait_tries_and_exclusions(tmp_path, fake_pages):
    a, b, c, d, e, f = (_rid("44", i) for i in range(1, 7))
    banei = _rid("65", 1)
    conn = _conn(tmp_path, [
        (b, _at(15, 10), "confirmed", _page(table=False)), (a, _at(15, 0), "confirmed", _page(table=False)),
        (c, _at(15, 0), "confirmed", _page()),                      # 表があるページは対象外
        (d, _at(15, 0), "partial", _page(table=False)),             # 確定でないページは対象外
        (e, _at(15, 0), "cancelled", _page(table=False)),
        (banei, _at(15, 0), "confirmed", _page(table=False)),       # ばんえいは対象外
        (f, _at(15, 0), "confirmed", _page(table=False)),
    ])

    def ids(now, races=None):
        return [x[0] for x in nbl.refetch_targets(conn, DAY, races or {}, now)]
    assert ids(_at(15, 24)) == []                                   # 最初の取得から 25 分たつまで取らない
    assert ids(_at(15, 25)) == [a, f]                               # 古い順
    assert ids(_at(15, 35)) == [a, f, b]
    races = {a: {"tries": 1, "last": _at(15, 30).isoformat()}, f: {"tries": 2, "last": _at(15, 30).isoformat()},
             b: {"tries": 1, "last": _at(15, 40).isoformat(), "got": True}}
    assert ids(_at(15, 54), races) == []                            # 1 回目から 25 分たつまで 2 回目を取らない
    assert ids(_at(15, 55), races) == [a]                           # 2 回取ったレース・取れたレースはもう取らない
    assert ids(_at(23, 0), races) == [a]


def test_refetch_saves_only_good_pages(tmp_path, fake_pages):
    ok, none, diff, pend, bad = (_rid("44", i) for i in range(1, 6))
    conn = _conn(tmp_path, [(r, _at(15, i), "confirmed", _page(table=False)) for i, r in enumerate((ok, none, diff, pend, bad))])
    before = conn.execute("SELECT race_id, fetched_at, status, sha256, html_zlib FROM nar_live_results ORDER BY race_id").fetchall()
    out = tmp_path / "ref"
    pages = {ok: _page(), none: _page(table=False), diff: _page(order="1:2,2:1,3:3"), pend: _page(status="pending"),
             bad: _page(order="broken")}
    r = _Runner(pages, tmp_path / f"refetch_{DAY}.json")
    b = _budget(tmp_path)
    log = nbl.refetch_corners(conn, DAY, r, b, _at(16, 0), cache_dir=tmp_path, out_dir=out)
    assert r.urls == [ok, none, diff, pend] and log == {"tried": 4, "got": 1, "pages_day": 4} and b.used == 4  # 1 回の実行は 4 ページまで
    assert [s["pages"] for s in r.state_seen] == [1, 2, 3, 4]       # 回数は取る前に書いてある
    assert r.state_seen[0]["races"][ok]["tries"] == 1
    assert sorted(p.name for p in out.iterdir()) == [f"{ok}.html.gz", "latest.json"]
    assert gzip.decompress((out / f"{ok}.html.gz").read_bytes()).decode("utf-8") == pages[ok]
    assert json.loads((out / "latest.json").read_text(encoding="utf-8"))["race_id"] == ok
    st = _state(tmp_path)["races"]
    assert st[ok]["got"] is True and st[none]["why"] == "表がまだ無い" and st[diff]["why"] == "馬番・着順が元と違う"
    assert st[pend]["why"] == "確定でない"
    assert conn.execute("SELECT race_id, fetched_at, status, sha256, html_zlib FROM nar_live_results ORDER BY race_id").fetchall() == before

    r2 = _Runner(pages)
    log2 = nbl.refetch_corners(conn, DAY, r2, b, _at(16, 15), cache_dir=tmp_path, out_dir=out)
    assert r2.urls == [bad] and log2["got"] == 0                    # 残りの 1 レース。前の 4 つは 25 分たっていない
    assert _state(tmp_path)["races"][bad]["why"].startswith("読めない")  # 読めないページはそのレースだけ飛ばす(回数に数える)
    r3 = _Runner({**pages, none: _page()})
    nbl.refetch_corners(conn, DAY, r3, b, _at(16, 25), cache_dir=tmp_path, out_dir=out)
    assert r3.urls == [none, diff, pend]                            # 2 回目(取れた ok は取らない)
    assert (out / f"{none}.html.gz").exists()
    r4 = _Runner(pages)
    nbl.refetch_corners(conn, DAY, r4, b, _at(17, 30), cache_dir=tmp_path, out_dir=out)
    assert r4.urls == [bad]                                         # bad の 2 回目だけ
    r5 = _Runner(pages)
    assert nbl.refetch_corners(conn, DAY, r5, b, _at(21, 0), cache_dir=tmp_path, out_dir=out)["tried"] == 0  # 1 レース 2 回まで
    assert r5.urls == [] and b.used == 9 and _state(tmp_path)["pages"] == 9


def test_refetch_caps(tmp_path, fake_pages):
    rids = [_rid("44", i) for i in range(1, 4)]
    conn = _conn(tmp_path, [(r, _at(15, 0), "confirmed", _page(table=False)) for r in rids])
    pages = {r: _page() for r in rids}
    out = tmp_path / "ref"
    # 1 日の取り直しは 40 ページまで
    (tmp_path / f"refetch_{DAY}.json").write_text(json.dumps({"pages": nbl.REFETCH_DAILY, "races": {}}), encoding="utf-8")
    r = _Runner(pages)
    assert nbl.refetch_corners(conn, DAY, r, _budget(tmp_path / "b1"), _at(16, 0), cache_dir=tmp_path, out_dir=out)["tried"] == 0
    assert r.urls == []
    (tmp_path / f"refetch_{DAY}.json").write_text(json.dumps({"pages": nbl.REFETCH_DAILY - 1, "races": {}}), encoding="utf-8")
    r = _Runner(pages)
    assert nbl.refetch_corners(conn, DAY, r, _budget(tmp_path / "b1"), _at(16, 0), cache_dir=tmp_path, out_dir=out)["tried"] == 1
    # 全体の 1 日 200 ページの中で数え、残りが 20 を切ったら取り直さない(本処理の分を残す)
    (tmp_path / f"refetch_{DAY}.json").unlink()
    b = _budget(tmp_path / "b2", used=nbl.DAILY_PAGES - nbl.REFETCH_RESERVE - 1)
    r = _Runner(pages)
    assert nbl.refetch_corners(conn, DAY, r, b, _at(17, 0), cache_dir=tmp_path, out_dir=out)["tried"] == 1
    assert b.used == nbl.DAILY_PAGES - nbl.REFETCH_RESERVE and nbl.Budget(DAY, cache_dir=tmp_path / "b2").used == b.used
    r = _Runner(pages)
    assert nbl.refetch_corners(conn, DAY, r, b, _at(18, 0), cache_dir=tmp_path, out_dir=out)["tried"] == 0 and r.urls == []
    assert nbl.DAILY_PAGES == 200 and nbl.REFETCH_DAILY == 40 and nbl.REFETCH_PER_RUN == 4 and nbl.REFETCH_TRIES == 2


def test_refetch_skips_when_count_file_unreadable(tmp_path, fake_pages):
    rid = _rid("44", 1)
    conn = _conn(tmp_path, [(rid, _at(15, 0), "confirmed", _page(table=False))])
    (tmp_path / f"refetch_{DAY}.json").write_text("{こわれた", encoding="utf-8")
    r = _Runner({rid: _page()})
    b = _budget(tmp_path)
    assert "skip" in nbl.refetch_corners(conn, DAY, r, b, _at(16, 0), cache_dir=tmp_path, out_dir=tmp_path / "ref")
    assert r.urls == [] and b.used == 0                             # 回数が分からない日は取りにいかない


def test_refetch_stop_keeps_the_count(tmp_path, fake_pages):
    rid = _rid("44", 1)
    conn = _conn(tmp_path, [(rid, _at(15, 0), "confirmed", _page(table=False))])
    r = _Runner({rid: npd.bf.Stop(2, "Bot 対策の画面")})
    with pytest.raises(npd.bf.Stop):
        nbl.refetch_corners(conn, DAY, r, _budget(tmp_path), _at(16, 0), cache_dir=tmp_path, out_dir=tmp_path / "ref")
    assert _state(tmp_path) == {"pages": 1, "races": {rid: {"tries": 1, "last": _at(16, 0).isoformat(timespec="seconds")}}}
    assert not (tmp_path / "ref").exists()


def _run_db(tmp_path):
    db = tmp_path / "n.db"
    conn = sqlite3.connect(db)
    npd.ensure_schema(conn)
    conn.execute("INSERT INTO nar_predictions (race_id, race_date, track_code, race_number, post_time, predicted_at, status, post_hoc,"
                 " model_sha256, model_status, code_sha256, features_sha256) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                 (_rid("44", 1), DAY, "44", 1, f"{DAY}T15:00:00+09:00", f"{DAY}T08:00:00+09:00", "ok", 0, "m", "provisional", "c", "f"))
    conn.commit()
    conn.close()
    return db


def _run(tmp_path, monkeypatch, refetch):
    monkeypatch.setattr(nbl, "fetch_results", lambda *a, **k: {"44": 1})
    monkeypatch.setattr(nbl, "baseline", lambda *a, **k: tbl.PastBaseline())
    monkeypatch.setattr(nbl, "compute", lambda *a, **k: [])
    monkeypatch.setattr(npd, "git_state", lambda: ("c", 0))
    monkeypatch.setattr(nbl, "refetch_corners", refetch)
    st = {"stage": "summary", "market": {"lam2": 0.8, "lam3": 0.7, "calib_top3": [0, 1], "calib_win": [0, 1]}}
    return nbl.run(DAY, None, db=_run_db(tmp_path), runner_factory=lambda conn: _Runner({}), now=_at(17, 0), stage=st,
                   budget=_budget(tmp_path), refetch_dir=tmp_path / "ref")


def test_run_calls_refetch_after_the_record(tmp_path, monkeypatch):
    seen = {}

    def refetch(conn, day, runner, budget, now, cache_dir, out_dir):
        seen.update(day=day, cache_dir=cache_dir, out_dir=out_dir, limit=budget.limit)
        return {"tried": 2, "got": 1, "pages_day": 2}
    code, out = _run(tmp_path, monkeypatch, refetch)
    assert code == 0 and out["rows"] == 0 and out["refetch"] == {"tried": 2, "got": 1, "pages_day": 2}
    assert seen == {"day": DAY, "cache_dir": tmp_path, "out_dir": tmp_path / "ref", "limit": nbl.DAILY_PAGES}  # 本処理と同じ上限の数え


def test_run_returns_stop_code_from_refetch(tmp_path, monkeypatch):
    """取り直しの中の取得の停止は、記録が済んだ後でも本処理と同じ終了コードで返す(設計 決定 6)。"""
    def refetch(*a, **k):
        raise npd.bf.Stop(2, "Bot 対策の画面")
    code, out = _run(tmp_path, monkeypatch, refetch)
    assert code == npd.EXIT_STOP_BASE + 2 and out["rows"] == 0 and "取り直し" in out["error"]


def test_run_survives_refetch_bug(tmp_path, monkeypatch):
    def refetch(*a, **k):
        raise OSError("書けない")
    code, out = _run(tmp_path, monkeypatch, refetch)
    assert code == 0 and out["refetch"]["error"].startswith("OSError")  # 取り直しの失敗で偏りの記録の実行を失敗にしない


def test_paths_are_shared_with_site_and_launcher():
    assert nbl.REFETCH_DIR == sc.MEMO_DIR / sc.REFETCH_SUB           # 置く場所と読む場所
    assert nbl.REFETCH_MARK == ll.CORNER_REFETCH_MARK and ll.CORNER_REFETCH_MARK in ll.SITE_INPUTS  # 置いたら次の刻みで作り直す


def test_launcher_stamp_changes_with_the_mark(tmp_path):
    mark = tmp_path / "latest.json"
    a = ll.site_inputs_stamp([mark])
    mark.write_text("{}", encoding="utf-8")
    assert ll.site_inputs_stamp([mark]) != a


def test_live_memo_reads_refetched_page(tmp_path, monkeypatch):
    rid = "202646111001"
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE nar_live_results (race_id TEXT PRIMARY KEY, date TEXT, fetched_at TEXT, status TEXT, sha256 TEXT, html_zlib BLOB)")
    c.execute("INSERT INTO nar_live_results VALUES (?,?,?,?,?,?)", (rid, "2026-11-10", "t", "confirmed", "s1", zlib.compress(b"orig")))
    calls = []

    def fake(html, r):
        calls.append(html)
        if html == "bad":
            raise ValueError("読めない")
        return {"v": sc.MEMO_V, "track": "46", "surface": "ダート", "distance": 1400, "conditions": "C1", "race_name": "", "direction": "右",
                "ents": [[f"h{i}", i, i, 2.0 + i, None, i, 1] for i in range(1, 7)], "strs": {"4": "1,2,3,4,5,6"} if html == "new" else {}}
    monkeypatch.setattr(sc, "_parse_live", fake)
    assert sc.live_memo(c, "2026-11-10", tmp_path)[rid]["strs"] == {}                  # 最初のページには表が無い
    (tmp_path / sc.REFETCH_SUB).mkdir()
    f = tmp_path / sc.REFETCH_SUB / f"{rid}.html.gz"
    f.write_bytes(gzip.compress(b"new"))
    assert sc.live_memo(c, "2026-11-10", tmp_path)[rid]["strs"] == {"4": "1,2,3,4,5,6"}  # 取り直したページを読む
    sc.live_memo(c, "2026-11-10", tmp_path)
    assert calls == ["orig", "new"]                                                    # 同じファイルは読み直さない
    f.write_bytes(gzip.compress(b"bad"))
    assert sc.live_memo(c, "2026-11-10", tmp_path)[rid]["strs"] == {} and calls[-2:] == ["bad", "orig"]  # 読めなければ元のページ
    f.write_bytes(b"not gzip")
    m = sc.live_memo(c, "2026-11-10", tmp_path)[rid]
    assert m["strs"] == {} and "skip" not in m and calls[-1] == "orig"
