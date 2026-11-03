"""phase208 ばんえいの発走前の単勝オッズの記録(scripts/banei_odds.py と live_launcher の 2 行)。ネットワークなし。

出馬表は 2026-11-02 の帯広 1R(発走 14:30、9 頭、取得 2026-11-04)の実物を tests/phase208_data に置いた(手元のテスト専用)。
"""
import json
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import banei_odds as bo  # noqa: E402
import live_launcher as ll  # noqa: E402
from keiba_ai.odds import JST  # noqa: E402

RID = "202665110201"
FLAT = "202644110201"  # 大井(一覧に混ざっても計画に入らない)
DAY = "2026-11-02"
HTML = (Path(__file__).resolve().parent / "phase208_data" / f"shutuba_banei_{RID}.html").read_text(encoding="utf-8")
LIST = f'<a href="/race/shutuba.html?race_id={RID}">1R</a><a href="/race/shutuba.html?race_id={FLAT}">1R</a>'


def at(h, m):
    return datetime(2026, 11, 2, h, m, tzinfo=JST)


class FakeRunner:
    """LiveRunner の代わり。get の URL を記録し、出馬表は pages の順に返す。"""

    net_retries = dns_wait = None

    def __init__(self, pages=None, exc=None):
        self.urls, self.pages, self.exc = [], list(pages or []), exc

    def __call__(self, conn):
        return self

    def get(self, url, cache):
        assert cache is False
        self.urls.append(url)
        if self.exc:
            raise self.exc
        return LIST if "race_list" in url else (self.pages.pop(0) if self.pages else HTML)


@pytest.fixture
def env(tmp_path):
    return {"db": tmp_path / "b.db", "log_dir": tmp_path / "logs"}


def _plan(env, clock=at(10, 0), runner=None):
    return bo.run_plan(DAY, runner_factory=runner or FakeRunner(), clock=lambda: clock, **env)


def _snap(env, clock, runner=None):
    return bo.run_snap(DAY, runner_factory=runner or FakeRunner(), clock=lambda: clock, **env)


def _rows(env, q):
    c = sqlite3.connect(env["db"])
    try:
        return c.execute(q).fetchall()
    finally:
        c.close()


def test_parse_page_real_banei():
    p = bo.parse_page(HTML, RID)
    assert p["post"] == "14:30" and p["error"] is None and p["sale_state"] == "不明"
    assert len(p["rows"]) == 9
    assert p["rows"][2]["win_odds"] == 1.4 and p["rows"][2]["popularity"] == 1  # 1 番人気の欄(BgYellow)も読む
    assert p["rows"][1] == {"win_odds": 73.5, "popularity": 7, "body_weight": 980, "body_weight_diff": -13, "scratched": False}


def test_parse_page_empty_and_no_odds():
    p = bo.parse_page("<html><body>まだ出馬表がない</body></html>", RID)
    assert p["rows"] == {} and p["error"] and p["post"] is None
    no_odds = bo.parse_page(HTML.replace("Popular Txt_R", "Popular_x"), RID)
    assert no_odds["sale_state"] == "オッズなし"


def test_targets_and_due():
    assert bo.targets(DAY, "14:30") == [["m60", "2026-11-02T13:30:00+09:00"], ["m30", "2026-11-02T14:00:00+09:00"],
                                       ["m20", "2026-11-02T14:10:00+09:00"], ["m10", "2026-11-02T14:20:00+09:00"],
                                       ["m5", "2026-11-02T14:25:00+09:00"]]
    assert bo.targets(DAY, None) == []
    plan = {"date": DAY, "races": {RID: {"post": "14:30", "targets": bo.targets(DAY, "14:30")},
                                   "x": {"post": None, "targets": []}}}
    take, late = bo.due(plan, set(), at(14, 21))
    assert take == [(RID, "m10", "2026-11-02T14:20:00+09:00")]
    assert {k[1] for k in late} == {"m60", "m30", "m20"}  # 4 分を超えた
    take, late = bo.due(plan, set(), at(14, 28))
    assert take == [(RID, "m5", "2026-11-02T14:25:00+09:00")]  # 5 分前はちょうど 3 分の遅れまで取る
    take, late = bo.due(plan, set(), at(14, 29))
    assert (RID, "m5", "2026-11-02T14:25:00+09:00") in late
    assert bo.due(plan, set(), at(14, 30)) == ([], [])  # 発走を過ぎたら対象外
    keep, drop = bo.one_per_race([(RID, "m30", "a2"), (RID, "m20", "a3"), ("r2", "m60", "a1")])
    assert keep == [(RID, "m20", "a3"), ("r2", "m60", "a1")] and drop == [(RID, "m30", "a2")]


def test_plan_banei_only(env):
    r = FakeRunner()
    code, s = _plan(env, runner=r)
    assert code == bo.EXIT_OK and s["races"] == 1 and s["stored"] == 1
    assert len(r.urls) == 2 and FLAT not in "".join(r.urls)  # 一覧 + ばんえいの出馬表 1 つ
    plan = bo.load_plan(DAY, env["log_dir"])
    assert list(plan["races"]) == [RID] and plan["races"][RID]["post"] == "14:30" and len(plan["races"][RID]["targets"]) == 5
    assert _rows(env, "SELECT race_id, label, page_post_time, sale_state FROM snap") == [(RID, "morning", "14:30", "不明")]
    assert _rows(env, "SELECT count(*) FROM snap_win")[0][0] == 9
    assert json.loads((env["log_dir"] / f"budget_{DAY}.json").read_text(encoding="utf-8")) == {"pages": 2}


def test_plan_no_banei_day(env):
    r = FakeRunner()
    r.get = lambda url, cache: '<a href="/race/shutuba.html?race_id=202644110201">1R</a>'
    code, s = _plan(env, runner=r)
    assert code == bo.EXIT_OK and s["races"] == 0
    assert bo.load_plan(DAY, env["log_dir"])["races"] == {}
    assert _snap(env, at(13, 31))[1].get("note")  # 計画が 0 件なら snap は何もしない


def test_snap_takes_each_target_once(env):
    _plan(env)
    code, s = _snap(env, at(13, 31))
    assert code == bo.EXIT_OK and s["taken"] == 1
    r = FakeRunner()
    assert _snap(env, at(13, 32), r)[1]["taken"] == 0 and r.urls == []  # 同じ時点は取り直さない
    assert _snap(env, at(13, 50), r)[1]["taken"] == 0 and r.urls == []  # 次の目標の前
    code, s = _snap(env, at(14, 11))  # 30 分前は 11 分遅れ → 諦め、20 分前を取る
    assert s["taken"] == 1 and s["late"] == 1
    assert _rows(env, "SELECT label FROM snap ORDER BY id") == [("morning",), ("m60",), ("m20",)]
    assert _rows(env, "SELECT label, why FROM miss") == [("m30", "遅れ")]


def test_snap_overlap_takes_latest_only(env):
    _plan(env)
    r = FakeRunner()
    code, s = _snap(env, at(14, 12), r)  # m20(14:10)だけが 4 分以内。m60・m30 は遅れ
    assert s["taken"] == 1 and len(r.urls) == 1
    plan = {"date": DAY, "races": {RID: {"post": "14:30", "targets": [["m10", "2026-11-02T14:20:00+09:00"], ["m5", "2026-11-02T14:22:00+09:00"]]}}}
    take, _late = bo.due(plan, set(), at(14, 23))
    keep, drop = bo.one_per_race(take)
    assert [k[1] for k in keep] == ["m5"] and [k[1] for k in drop] == ["m10"]


def test_snap_post_time_moved(env):
    _plan(env)
    moved = HTML.replace("14:30発走", "14:45発走")
    code, s = _snap(env, at(13, 31), FakeRunner([moved]))
    assert s["moved"] == 1 and s["taken"] == 0
    plan = bo.load_plan(DAY, env["log_dir"])
    assert plan["races"][RID]["post"] == "14:45" and plan["races"][RID]["targets"][0] == ["m60", "2026-11-02T13:45:00+09:00"]
    assert _rows(env, "SELECT label, page_post_time FROM snap ORDER BY id") == [("morning", "14:30"), ("moved", "14:45")]
    code, s = _snap(env, at(13, 46), FakeRunner([moved]))  # 新しい発走時刻の 60 分前
    assert s["taken"] == 1
    assert _rows(env, "SELECT label, page_post_time FROM snap ORDER BY id")[-1] == ("m60", "14:45")


def test_budget_date_and_stop(env):
    code, s = bo.run_plan(DAY, runner_factory=FakeRunner(), clock=lambda: at(10, 0),
                          budget=bo.Budget(DAY, limit=1, log_dir=env["log_dir"]), **env)
    assert code == bo.EXIT_BUDGET
    assert bo.run_plan(DAY, runner_factory=FakeRunner(), clock=lambda: at(10, 0) + timedelta(days=1), **env)[0] == bo.EXIT_DATE
    code, s = bo.run_plan(DAY, runner_factory=FakeRunner(exc=bo.npd.bf.Stop(2, "bot")), clock=lambda: at(10, 0), **env)
    assert code == 22


def test_only_own_db_is_opened(env, monkeypatch):
    opened = []
    real = sqlite3.connect
    monkeypatch.setattr(bo.sqlite3, "connect", lambda p, *a, **k: (opened.append(str(p)), real(p, *a, **k))[1])
    _plan(env)
    _snap(env, at(13, 31))
    assert opened and all(p == str(env["db"]) for p in opened)  # keiba_nar.db は開かない


def test_counts(env):
    _plan(env)
    _snap(env, at(13, 31))
    c = bo.counts(env["db"], log_dir=env["log_dir"])
    assert c["sale_state"] == {"不明": 2} and c["miss"] == {} and list(c["delay_median_sec"]) == ["m60"]


# ---- launcher -------------------------------------------------------------------------------------
def _write_plan(d: Path, day="2026-11-07", post="14:30"):
    d.mkdir(parents=True, exist_ok=True)
    (d / f"plan_{day}.json").write_text(json.dumps({"date": day, "races": {"r1": {"post": post, "targets": bo.targets(day, post)}}}),
                                       encoding="utf-8")


def test_banei_snap_key(tmp_path):
    _write_plan(tmp_path)
    t = lambda h, m: datetime(2026, 11, 7, h, m, tzinfo=JST)  # noqa: E731
    assert ll.banei_snap_key("2026-11-07", t(13, 29), tmp_path) is None
    assert ll.banei_snap_key("2026-11-07", t(13, 30), tmp_path) == "13:30"
    assert ll.banei_snap_key("2026-11-07", t(13, 34), tmp_path) == "13:30"
    assert ll.banei_snap_key("2026-11-07", t(13, 35), tmp_path) is None
    assert ll.banei_snap_key("2026-11-08", t(13, 30), tmp_path) is None  # 計画が無い日


def test_due_jobs_banei_last_and_others_unchanged(tmp_path, monkeypatch):
    monkeypatch.setattr(ll, "BANEI_DIR", tmp_path / "banei")
    monkeypatch.setattr(ll, "odds_capture_morning_done", lambda day, now, st: True)
    now = datetime(2026, 11, 7, 14, 0, 30, tzinfo=JST)
    base = {"jra_races": 24, "nar_predict_ok": True, "jra_morning_ok": True}
    without = ll.due_jobs(now, ll.DayState("2026-11-07", tmp_path / "s0.json", dict(base)))
    assert [j[0] for j in without][-1] == "banei_plan"
    _write_plan(tmp_path / "banei")
    st = ll.DayState("2026-11-07", tmp_path / "s1.json", {**base, "done:banei_plan:once": True})
    with_plan = ll.due_jobs(now, st)
    assert [j for j in with_plan if j[0] not in ll.BANEI_JOBS] == [j for j in without if j[0] not in ll.BANEI_JOBS]
    assert with_plan[-1] == ("banei_snap", ["scripts/banei_odds.py", "snap", "--date", "2026-11-07"], "14:00")
    st.set("done:banei_snap:14:00", True)
    assert "banei_snap" not in [j[0] for j in ll.due_jobs(now, st)]
    assert "banei_plan" not in [j[0] for j in ll.due_jobs(datetime(2026, 11, 7, 9, 59, tzinfo=JST), ll.DayState("2026-11-07", tmp_path / "s2.json", {}))]


@pytest.mark.parametrize("job, rc, act", [
    ("banei_plan", 0, ll.OK), ("banei_snap", 1, ll.OK), ("banei_snap", 13, ll.SKIP), ("banei_snap", 28, ll.TICK_SKIP),
    ("banei_plan", 28, ll.RETRY), ("banei_snap", 22, ll.ALL_STOP), ("banei_plan", 20, ll.ALL_STOP), ("banei_snap", 25, ll.ALL_STOP),
    ("banei_snap", 14, ll.DAY_STOP), ("banei_plan", 11, ll.DAY_STOP)])
def test_banei_action(job, rc, act):
    assert ll.action(job, rc) == act


class _P:
    def __init__(self, rc):
        self.rc, self.pid = rc, 99999

    def poll(self):
        return self.rc


@pytest.fixture
def la(tmp_path, monkeypatch):
    for k, v in {"DIR": tmp_path / "ll", "STATUS": tmp_path / "status.json", "BLOCKED": tmp_path / "blocked",
                 "STOP": tmp_path / "stop", "LOGS": tmp_path, "BATCH_LOCK": tmp_path / "wb.lock", "CHILD_LOCKS": [],
                 "TRAINING_DIR": tmp_path / "training", "BANEI_DIR": tmp_path / "banei",
                 "NET_STOP_DAYS": tmp_path / "ll" / "net_stop_days.json", "NAR_NET_MARK": tmp_path / "nar_net"}.items():
        monkeypatch.setattr(ll, k, v)
    return ll.Launcher(clock=lambda: datetime(2026, 11, 7, 14, 1, tzinfo=JST), spawn=lambda *a: None, cmdlines=lambda: [],
                       build_site=False, port_check=lambda: False, worktree_check=lambda: [], pin_check=lambda: [])


def _finish(la, st, name, rc, key="14:00"):
    la.need_build = False
    la.seq = (name, key, _P(rc), datetime(2026, 11, 7, 14, 0, tzinfo=JST), st)
    la.finish_seq(rc)


def test_banei_net_fail_does_not_touch_flat(la, tmp_path):
    st = ll.DayState("2026-11-07", tmp_path / "ll" / "s.json", {"nar_predict_ok": True})
    for i in range(4):
        _finish(la, st, "banei_snap", 28, key=f"14:0{i}")
        assert st.get(f"done:banei_snap:14:0{i}")
    assert not st.get("net28_other:nar") and not st.get("day_stopped") and not (tmp_path / "blocked").exists()
    assert not ll.NET_STOP_DAYS.exists() and not st.get("warnings")
    assert la.need_build is False  # サイトを作り直さない
    _finish(la, st, "banei_snap", 0, key="14:10")
    assert la.need_build is False
    _finish(la, st, "nar_pre", 0, key="14:10")
    assert la.need_build is True  # 平地の子は今のまま
    _finish(la, st, "banei_snap", 22, key="14:20")
    assert (tmp_path / "blocked").exists()  # Bot 対策は今と同じく全体の停止
