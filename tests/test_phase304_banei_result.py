"""phase304 ばんえい(帯広)の当日の結果ページの取得(scripts/banei_result_live.py と nar_bias_live.run の最後)のテスト 6 本。

ネットワークにはアクセスしない(偽の取得)。本物の DB・logs/・config/ は読み書きしない(一時の置き場)。帯広の実物の結果ページは
tests/phase304_data/(2026-11-06 帯広 12R。翌朝の取り込みが keiba_nar.db の page_cache に残した物。出馬表は phase229_data の同じレース)。
"""
from __future__ import annotations

import gzip
import json
import sqlite3
import zlib
from datetime import datetime
from pathlib import Path

import banei_odds as bo
import banei_result_live as brl
import build_site
import horse_aptitude as ha
import nar_bias_live as nbl
import nar_predict as npd
import site_banei as sb
import track_bias_live as tbl
from keiba_ai import nar
from keiba_ai.payouts import parse_payouts

JST = npd.JST
DAY = "2026-10-10"
HERE = Path(__file__).parent
RID = "202665110612"
RESULT = gzip.decompress((HERE / "phase304_data" / f"result_{RID}.html.gz").read_bytes()).decode("utf-8")
SHUTUBA = (HERE / "phase229_data" / f"shutuba_{RID}.html").read_text(encoding="utf-8")
SIX = {1: "14:00", 2: "14:30", 3: "15:00", 4: "15:30", 5: "16:00", 6: "16:30"}
MARKET = {"lam2": 0.8, "lam3": 0.7, "calib_top3": [0, 1], "calib_win": [0, 1]}


def _at(h: int, m: int) -> datetime:
    return datetime(2026, 10, 10, h, m, tzinfo=JST)


def _brid(r: int) -> str:
    return f"202665{DAY[5:7]}{DAY[8:10]}{r:02d}"


def _status(html: str, rid: str) -> str:
    """テスト専用の判定: ページの中身がそのまま判定。"broken" は読めないページ(例外)。"""
    if html == "broken":
        raise ValueError("読めない")
    return html


class _Runner:
    """race_id → 返すページ(例外なら投げる)。取りにいった時点の回数の記録・待ちの上限も残す。"""

    def __init__(self, pages: dict, state_path: Path | None = None):
        self.pages = {nar.NAR_RESULT_URL.format(race_id=k): v for k, v in pages.items()}
        self.urls, self.seen, self.waits, self.state_path = [], [], [], state_path
        self.net_max_wait = npd.bf.LIVE_NET_MAX_WAIT

    def get(self, url, cache):
        assert cache is False
        self.urls.append(url[-12:])
        self.waits.append(self.net_max_wait)
        if self.state_path is not None:
            self.seen.append(json.loads(self.state_path.read_text(encoding="utf-8"))["pages"])
        v = self.pages[url]
        if isinstance(v, Exception):
            raise v
        return v


def _place(d: Path, posts: dict, start: str = "2026-01-01") -> dict:
    """一時の置き場: 設定(start)・計画(R → 発走 HH:MM。None は発走時刻なし)・停止ファイルの場所。fetch の置き場の引数。"""
    d.mkdir(parents=True, exist_ok=True)
    (d / "cfg.json").write_text(json.dumps({"start": start}), encoding="utf-8")
    plan = {"date": DAY, "races": {_brid(r): {"post": p} for r, p in posts.items()}}
    (d / f"plan_{DAY}.json").write_text(json.dumps(plan), encoding="utf-8")
    return {"config": d / "cfg.json", "plan_dir": d, "stop_file": d / "banei_odds.stop"}


def _live(d: Path):
    conn = sqlite3.connect(d / "live.db")
    conn.executescript(nbl.SCHEMA)
    return conn


def _budget(d: Path, used: int = 0):
    b = nbl.Budget(DAY, cache_dir=d)
    for _ in range(used):
        b.take()
    return b


def _saved(conn) -> dict:
    return dict(conn.execute("SELECT race_id, status FROM nar_live_results"))


# ---- run(nar_bias_live)を偽の取得で回す ---------------------------------------------------------
def _run_db(d: Path) -> Path:
    db = d / "n.db"
    conn = sqlite3.connect(db)
    npd.ensure_schema(conn)
    conn.execute("INSERT INTO nar_predictions (race_id, race_date, track_code, race_number, post_time, predicted_at, status, post_hoc,"
                 " model_sha256, model_status, code_sha256, features_sha256) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                 ("202644101001", DAY, "44", 1, f"{DAY}T15:00:00+09:00", f"{DAY}T08:00:00+09:00", "ok", 0, "m", "provisional", "c", "f"))
    conn.commit()
    conn.close()
    return db


def _row(i: int) -> dict:
    return {"race_id": f"2026441010{i:02d}", "date": DAY, "track": "44", "surface": "ダート", "post_time": f"{DAY}T20:00:00+09:00",
            "stage": "summary", "b_day": -0.05, "n_prior": 3, "prior_race_ids": [], "lean": "内", "strong": False, "excluded": None,
            "gamma": None, "horses": None}


def _run(d: Path, monkeypatch, runner, banei, refetch=None):
    """平地の取得・計算は差し替え、偏りの記録(2 行)は一時の DB に書く。(終了コード, 要約, 記録の行数)。"""
    d.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(nbl, "fetch_results", lambda *a, **k: {"44": 1})
    monkeypatch.setattr(nbl, "baseline", lambda *a, **k: tbl.PastBaseline())
    monkeypatch.setattr(nbl, "compute", lambda *a, **k: [_row(1), _row(2)])
    monkeypatch.setattr(npd, "git_state", lambda: ("c", 0))
    monkeypatch.setattr(nbl, "refetch_corners", refetch or (lambda *a, **k: {"tried": 0, "got": 0, "pages_day": 0}))
    db = _run_db(d)
    code, out = nbl.run(DAY, None, db=db, runner_factory=lambda conn: runner, now=_at(17, 0),
                        stage={"stage": "summary", "market": MARKET}, budget=_budget(d / "b"), refetch_dir=d / "ref", banei=banei)
    json.dumps(out, ensure_ascii=False)  # main は要約を JSON にして出す(try の外。ここで落ちると記録の後に終了コード 1)
    n = sqlite3.connect(db).execute("SELECT COUNT(*) FROM nar_bias_live").fetchone()[0]
    return code, out, n


# ---- 1. 帯広の失敗と停止の分け方 -----------------------------------------------------------------
def test_banei_failure_keeps_record_and_exit_code(tmp_path, monkeypatch):
    """帯広の呼び出しを run の try/except の外に出す・停止の分け方(全体に返すのは 0・2・5・7 だけ)を変える・待ちの上限を
    戻し忘れる変更で、帯広の失敗が偏りの記録の行数か終了コードを変えたら落ちる(設計 決定 1・6・7)。"""
    monkeypatch.setattr(nbl, "page_status", _status)
    rid = _brid(1)

    def case(name, page, refetch=None):
        r = _Runner({rid: page})
        return (*_run(tmp_path / name, monkeypatch, r, _place(tmp_path / name, {1: "15:00"}), refetch), r)

    code, out, n = _run(tmp_path / "base", monkeypatch, _Runner({}), None)
    assert code == 0 and n == 2 and "banei" not in out                       # 帯広の入口が無ければ動かない(既定)
    code, out, n, r = case("net", npd.bf.Stop(8, "通信の不調"))
    assert code == 0 and n == 2 and out["banei"]["stop"] == 8                # 通信の不調は帯広だけ次の刻みへ
    assert r.waits == [brl.NET_MAX_WAIT] and r.net_max_wait == npd.bf.LIVE_NET_MAX_WAIT  # 帯広の間だけ 60 秒、後で戻す
    code, out, n, r = case("broken", "broken")
    assert code == 0 and n == 2 and out["banei"]["why"].startswith("読めない") and r.urls == [rid]
    code, out, n, r = case("bug", RuntimeError("壊れた"))
    assert code == 0 and n == 2 and out["banei"]["error"].startswith("RuntimeError")
    for c, want in ((0, 20), (2, 22), (5, 25), (7, 27), (4, 0), (6, 0), (8, 0)):
        code, out, n, r = case(f"stop{c}", npd.bf.Stop(c, f"停止 {c}"))
        assert (code, n) == (want, 2), c                                     # 0・2・5・7 は本処理と同じコード、ほかは飲み込む

    def refetch_stop(*a, **k):
        raise npd.bf.Stop(2, "Bot 対策の画面")
    code, out, n, r = case("refetch", "confirmed", refetch_stop)
    assert code == npd.EXIT_STOP_BASE + 2 and n == 2 and r.urls == [] and "banei" not in out  # 取り直しが停止した刻みは帯広を取らない


# ---- 2. 偏りの計算に混ざらない -------------------------------------------------------------------
def _shutuba(conn, rid: str) -> None:
    rows = "".join(f'<tr class="HorseList"><td class="Waku{i}">{i}</td><td class="Umaban{i}">{i}</td>'
                   f'<td class="HorseInfo"><span class="HorseName"><a href="https://db.netkeiba.com/horse/20221000{i:02d}">馬{i}</a></span></td>'
                   f'<td><span class="Age">牡4</span></td><td>56.0</td><td class="Jockey"><a href="/jockey/result/recent/0510{i}">j</a></td>'
                   f'<td class="Trainer"><a href="/trainer/result/recent/t{i}">t</a></td></tr>' for i in range(1, 9))
    html = ("<html><head><title>C1 出馬表 | 2026年10月10日 大井2R</title></head><body><div class='RaceName'>C1</div>"
            "<div class='RaceData01'>20:00発走 /<span> ダ1200m</span> (右)</div><div class='RaceData02'><span>C1</span></div>"
            f"<table class='ShutubaTable'>{rows}</table></body></html>")
    conn.execute("INSERT INTO nar_shutuba VALUES (?,?,?,?)", (rid, f"{DAY}T08:00:00+09:00", rid, zlib.compress(html.encode())))


def test_banei_pages_do_not_mix_into_flat_bias(tmp_path, monkeypatch):
    """偏りの計算を場をまたいで混ぜる変更(場と馬場ごとの分けをやめる等)で、控えに帯広の確定のページがあると平地の偏りの行が
    変わったら・帯広の行が出たら落ちる。帯広の馬場が読めないことには頼らない(読めてしまう場合を作る。設計 8 章の 1)。"""
    conn = sqlite3.connect(tmp_path / "n.db")
    npd.ensure_schema(conn)
    conn.executescript(nbl.SCHEMA)
    flat1, flat2 = "202644101001", "202644101002"
    for r, rid, pt in ((1, flat1, "15:00"), (2, flat2, "20:00")):
        conn.execute("INSERT INTO nar_predictions (race_id, race_date, track_code, race_number, post_time, predicted_at, status, post_hoc,"
                     " model_sha256, model_status, code_sha256, features_sha256) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                     (rid, DAY, "44", r, f"{DAY}T{pt}:00+09:00", f"{DAY}T08:00:00+09:00", "ok", 0, "m", "provisional", "c", f"f{r}"))
    conn.execute("INSERT INTO nar_live_results VALUES (?,?,?,?,?,?)", (flat1, DAY, "x", "confirmed", "s", zlib.compress(b"flat")))
    _shutuba(conn, flat2)
    read = []

    def rec(html, rid, day):  # 平地は内の馬が、帯広は外の馬が来た(帯広も馬場が読めて材料になってしまう場合)
        read.append(rid)
        nums = list(range(1, 9))
        order = nums if rid[4:6] == "44" else nums[::-1]
        return ha.RaceRec(rid, day, rid[4:6], "ダート", 1200, "良",
                          [ha.Runner(f"h{rid}{n}", n, order.index(n) + 1, None, None, None, 5.0) for n in nums])
    monkeypatch.setattr(nbl, "race_rec_from_html", rec)
    tg = nbl.targets(conn, DAY, None)
    stage = {"stage": "full", "market": MARKET, "gamma": 0.1, "strong_abs_b": 0.01}
    before = nbl.compute(conn, DAY, tg, stage, tbl.PastBaseline(), _at(17, 0))
    for r in (1, 2):
        brl.save_page(conn, _brid(r), DAY, "confirmed", f"banei{r}")       # 帯広の処理が保存するのと同じ形
    read.clear()
    after = nbl.compute(conn, DAY, tg, stage, tbl.PastBaseline(), _at(17, 0))
    assert sorted(read) == sorted([flat1, _brid(1), _brid(2)])              # 帯広のページも材料として読まれている(空振りでない)
    assert before[0]["b_day"] is not None and before[0]["horses"]          # 平地の 2R は 1R から偏りが出ている
    assert after == before and [x["race_id"] for x in after] == [flat2]    # 平地の行は同じ・帯広の行は出ない


# ---- 3. 上限と回数 ------------------------------------------------------------------------------
def test_caps_and_count_written_before_fetch(tmp_path):
    """1 日 36・1 回 4・枠の残り 40 の上限を外す・回数を書くのを取った後に回す・回数の記録が読めない日に取る変更で落ちる
    (設計 決定 4。枠の境目は取り直しと同じ書き方で、残りがちょうど 40 なら取らない)。"""
    pages = {_brid(r): "confirmed" for r in SIX}

    def fresh(name, pages_before=None, used=0):
        d = tmp_path / name
        place = _place(d, SIX)
        if pages_before is not None:
            (d / f"banei_{DAY}.json").write_text(json.dumps({"pages": pages_before, "races": {}}), encoding="utf-8")
        return d, place, _live(d), _budget(d / "b", used)

    d, place, conn, b = fresh("run")
    state = d / f"banei_{DAY}.json"
    r = _Runner(pages, state)
    log = brl.fetch(conn, DAY, r, b, _at(18, 0), _status, cache_dir=d, **place)
    assert r.urls == [_brid(i) for i in (1, 2, 3, 4)] and log["cap"] == "1 回 4" and b.used == 4  # 1 回の実行は 4 ページまで
    assert r.seen == [1, 2, 3, 4]                                            # 回数は取る前に書いてある
    r = _Runner(pages)
    brl.fetch(conn, DAY, r, b, _at(18, 15), _status, cache_dir=d, **place)
    assert r.urls == [_brid(5), _brid(6)] and json.loads(state.read_text(encoding="utf-8"))["pages"] == 6

    d, place, conn, b = fresh("day", pages_before=35)
    r = _Runner(pages)
    log = brl.fetch(conn, DAY, r, b, _at(18, 0), _status, cache_dir=d, **place)
    assert r.urls == [_brid(1)] and log["cap"] == "1 日 36" and log["pages_day"] == 36  # 1 日 36 ページまで
    r = _Runner(pages)
    assert brl.fetch(conn, DAY, r, b, _at(18, 15), _status, cache_dir=d, **place)["cap"] == "1 日 36" and r.urls == []

    d, place, conn, b = fresh("reserve", used=159)
    r = _Runner(pages)
    log = brl.fetch(conn, DAY, r, b, _at(18, 0), _status, cache_dir=d, **place)
    assert r.urls == [_brid(1)] and log["cap"] == "枠の残り 40" and b.used == 160  # 地方の 1 日 200 の残りが 40 を切るなら取らない
    assert nbl.Budget(DAY, cache_dir=d / "b").used == 160                    # 地方の 1 日の枠に数えてある

    d, place, conn, b = fresh("broken")
    (d / f"banei_{DAY}.json").write_text("{こわれた", encoding="utf-8")
    r = _Runner(pages)
    assert brl.fetch(conn, DAY, r, b, _at(18, 0), _status, cache_dir=d, **place) == {"skip": "回数の記録が読めない"}
    assert r.urls == [] and b.used == 0                                      # 回数が分からない日は取りにいかない


# ---- 4. 待ちと確定の判定 -------------------------------------------------------------------------
def test_wait_pending_and_partial(tmp_path):
    """発走から 10 分の待ち・まだのページを保存しないこと・60 分を過ぎたら partial で次へ、の判定を変えると落ちる
    (設計 決定 3。中止は保存して次へ。読めないページも「まだ」と同じ)。"""
    place = _place(tmp_path, {1: "15:00", 2: "15:30", 3: "16:00"})
    conn = _live(tmp_path)
    b = _budget(tmp_path / "b")
    pages = {_brid(1): "pending", _brid(2): "cancelled", _brid(3): "broken"}

    def go(h, m):
        r = _Runner(pages)
        log = brl.fetch(conn, DAY, r, b, _at(h, m), _status, cache_dir=tmp_path, **place)
        return r.urls, log, _saved(conn)

    assert go(15, 9)[0] == []                                                # 発走から 10 分たつまで取らない
    urls, log, saved = go(15, 10)
    assert urls == [_brid(1)] and saved == {} and log["wait"] == _brid(1)    # まだのページは保存しない
    urls, log, saved = go(15, 50)
    assert urls == [_brid(1)] and saved == {}                                # 2R は 10 分を過ぎたが、1R がまだなのでこの刻みは終わり
    urls, log, saved = go(16, 1)
    assert urls == [_brid(1), _brid(2)] and saved == {_brid(1): "partial", _brid(2): "cancelled"}  # 60 分を過ぎたら partial で次へ
    urls, log, saved = go(16, 30)
    assert urls == [_brid(3)] and _brid(3) not in saved and log["why"].startswith("読めない")  # 読めないページは「まだ」と同じ
    urls, log, saved = go(17, 1)
    assert urls == [_brid(3)] and saved[_brid(3)] == "partial"
    assert go(18, 0)[0] == []                                                # 保存したレースは取り直さない
    races = json.loads((tmp_path / f"banei_{DAY}.json").read_text(encoding="utf-8"))["races"]
    assert races[_brid(1)] == {"tries": 3, "last": _at(16, 1).isoformat(timespec="seconds"), "result": "partial"}
    assert races[_brid(3)]["tries"] == 2 and races[_brid(3)]["why"].startswith("読めない")


# ---- 5. 取らない日と発走時刻の無いレース ---------------------------------------------------------
def test_no_fetch_before_start_with_stop_or_without_plan(tmp_path, monkeypatch):
    """start・停止ファイル・計画・発走時刻の見方を変えて、取らない日に 1 ページでも取ったら・発走時刻の無いレースで帯広が
    止まったら落ちる(設計 決定 2・8)。本番と同じ run(banei={}) の経路で、置き場の既定を関数の中で読み、要約に「start の前」が
    出ることも見る(頼んだ会話が本番の刻みで見る 1 語)。"""
    posts = {1: None, 2: "15:00"}  # 1R は発走時刻なし

    def go(name, start="2026-01-01", stop=False, plan_text=None, cfg_text=None, plan=True, races=posts):
        d = tmp_path / name
        place = _place(d, races, start)
        if stop:
            place["stop_file"].write_text("", encoding="utf-8")
        if plan_text is not None:
            (d / f"plan_{DAY}.json").write_text(plan_text, encoding="utf-8")
        if not plan:
            (d / f"plan_{DAY}.json").unlink()
        if cfg_text is not None:
            place["config"].write_text(cfg_text, encoding="utf-8")
        r = _Runner({_brid(2): "confirmed"})
        log = brl.fetch(_live(d), DAY, r, _budget(d / "b"), _at(17, 0), _status, cache_dir=d, **place)
        return r.urls, log

    urls, log = go("ok", start=DAY)
    assert urls == [_brid(2)] and log["saved"] == 1                         # start の日から取る。発走時刻の無い 1R は取らずに 2R へ
    for name, kw, why in (("before", {"start": "2026-10-11"}, "start の前"), ("stop", {"stop": True}, "停止ファイル"),
                          ("noplan", {"plan": False}, "計画が無い"), ("badplan", {"plan_text": "{"}, "計画が読めない"),
                          ("empty", {"races": {}}, "計画が空"), ("badcfg", {"cfg_text": "{"}, "設定が読めない"),
                          ("nostart", {"cfg_text": json.dumps({"start": ""})}, "設定が読めない")):
        assert go(name, **kw) == ([], {"skip": why}), name

    assert brl.PLAN_DIR == bo.LOG_DIR and brl.STOP_FILE == bo.STOP_FILE      # 本物の計画・停止ファイルはばんえいの記録と同じ
    d = tmp_path / "run"
    place = _place(d, {2: "15:00"}, start="2099-01-01")
    monkeypatch.setattr(brl, "CONFIG", place["config"])
    monkeypatch.setattr(brl, "PLAN_DIR", place["plan_dir"])
    monkeypatch.setattr(brl, "STOP_FILE", place["stop_file"])
    r = _Runner({_brid(2): "confirmed"})
    code, out, n = _run(d, monkeypatch, r, {})                               # main と同じ渡し方(置き場の差し替えなし)
    assert code == 0 and n == 2 and out["banei"] == {"skip": "start の前"} and r.urls == []


# ---- 6. 画面(ばんえいのページを 2 回作る) --------------------------------------------------------
def _odds_db(path: Path, rows: dict) -> Path:
    """ばんえいの発走前の記録(test_site_banei._odds_db と同じ形): 60 分前と 5 分前の出馬表 1 ページと単勝。"""
    conn = sqlite3.connect(path)
    conn.executescript(bo.SCHEMA)
    for i, label in enumerate(("m60", "m5")):
        cur = conn.execute("INSERT INTO snap (race_id, label, target_at, fetched_at, page_post_time, sale_state, sha256, body) "
                           "VALUES (?,?,?,?,?,?,?,?)", (RID, label, None, f"2026-11-06T20:{35 if i else 0:02d}:00+09:00", f"20:4{i}",
                                                        "不明", "x", zlib.compress(SHUTUBA.encode("utf-8"))))
        conn.executemany("INSERT INTO snap_win VALUES (?,?,?,?,?,?,?)", [(cur.lastrowid, n, o, p, 1000 + n, 0, 0) for n, (o, p) in rows.items()])
    conn.commit()
    conn.close()
    return path


def test_site_shows_banei_live_result_then_official(tmp_path, monkeypatch):
    """帯広の速報の読み口・カードの枠の補い・前の版の使い回しを変えて、控えに結果を入れた後の画面が「結果あり」と 1〜3 着
    (出馬表の枠つき)・払戻に変わらなかったら、正式な取り込みの後にそちらが出なかったら落ちる(設計 決定 9)。"""
    nums = [e["horse_number"] for e in sb.parse_snap(SHUTUBA, RID)["entries"]]
    odds = _odds_db(tmp_path / "o.db", {n: (3.0 + n, n) for n in nums})
    ndb = tmp_path / "nar.db"
    c = sqlite3.connect(ndb)
    c.executescript("CREATE TABLE races (race_id TEXT, date TEXT, track_code TEXT);"
                    "CREATE TABLE entries (race_id TEXT, horse_id TEXT, horse_number INT, finish_position INT, post_position INT,"
                    " win_odds REAL, passing_order TEXT);"
                    "CREATE TABLE payouts (race_id TEXT, bet_type TEXT, combination TEXT, payout_yen INT, popularity_rank INT);" + nbl.SCHEMA)
    if getattr(build_site, "site_bets", None) is not None:
        monkeypatch.setattr(build_site.site_bets, "CACHE", ([], {}))     # 本物の自分の馬券の記録を読まない
    for k in ("linked", "written"):
        monkeypatch.setitem(build_site.PREV, k, 0)

    def build(name, prev):
        out = tmp_path / name
        out.mkdir()
        monkeypatch.setitem(build_site.PREV, "dir", prev)                 # 前の版(全体で 1 つ。テストの後に戻る)
        st = sb.build_banei(out, today="2026-11-06", odds_db=odds, nar_db=ndb, pass_db=tmp_path / "no_pass.db")
        assert st["races"] == 1 and st["error"] is None
        return (st["cards"][0], (out / f"banei_race_{RID}.html").read_text(encoding="utf-8"),
                (out / "banei_day_20261106.html").read_text(encoding="utf-8"))

    card, page, _ = build("s1", None)
    assert card["state_key"] == "結果待ち" and card["result"] == "" and "払戻(100円)" not in page
    assert nbl.page_status(RESULT, RID) == "confirmed"                      # 帯広の実物のページは今の判定で確定
    brl.save_page(c, RID, "2026-11-06", "confirmed", RESULT)
    card, page, day = build("s2", tmp_path / "s1")
    chip9 = "title='8枠'>9</span>"                                          # 1 着の 9 番に出馬表の 8 枠(速報には枠が無い)
    assert card["state_key"] == "結果あり" and chip9 in card["result"] and chip9 in day
    assert card["result"].index(">9</span>") < card["result"].index(">8</span>") < card["result"].index(">6</span>")  # 1〜3 着の順
    assert "払戻(100円)" in page and "速報" in page                          # 詳細に払戻と速報の注記(末尾の言葉は実行日で変わる)

    res = nar.parse_nar_race_result(RESULT, RID)
    c.executemany("INSERT INTO entries VALUES (?,?,?,?,?,?,?)", [(RID, e.get("horse_id"), e["horse_number"], e.get("finish_position"),
                                                                 e.get("post_position"), e.get("win_odds"), None) for e in res["entries"]])
    c.executemany("INSERT INTO payouts VALUES (?,?,?,?,?)", [(RID, p["bet_type"], p["combination"], p["payout_yen"], p["popularity_rank"])
                                                             for p in parse_payouts(RESULT, RID)])
    c.commit()
    card, page, _ = build("s3", tmp_path / "s2")
    assert card["state_key"] == "結果あり" and chip9 in card["result"]
    assert "結果の取り込み済み" in page and "速報" not in page                # 正式な取り込みがあればそちらが出る
    c.close()
