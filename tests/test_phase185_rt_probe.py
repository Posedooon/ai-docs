"""phase185 JV-Link 0B31・JRA 公式のページの試し。JV-Link・JRA の呼び出しと時計は差し替え(実データ・通信なし)。"""
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import phase185_rt_probe as m  # noqa: E402

DAY = "2026-11-07"
JRA_URL = "https://www.jra.go.jp/JRADB/accessO.html"
POST = datetime(2026, 11, 7, 12, 30, tzinfo=m.JST)
RACE = {"race_id": "202605050605", "post": POST.isoformat(), "key": "2026110705050605"}


def _rec(kind, mmddhhmm, sold):
    body = "".join(["O1", kind, "20261107", "2026", "1107", "05", "05", "06", "05", mmddhhmm, "16", "15", "7", "7", "7", "3"])
    win = "".join(f"{n:02d}{o}{p}" for n, o, p in ((1, "0034", "01"), (2, "0123", "02")))
    rec = body + win.ljust(224) + " " * 336 + " " * 324 + f"{sold:011d}" + "00000000000" + "00000000000"
    assert len(rec) == 960
    return rec


class Clock:
    def __init__(self, t):
        self.t = t

    def now(self):
        return self.t

    def sleep(self, d):
        self.t += timedelta(seconds=d)


def fake_jv(clock, cadence, rc=lambda i: 0):
    """cadence(分) ごとの発表を返す 0B31 の代わり。i 回目の open_rc を rc(i) で決める。"""
    calls = []

    def run(cmd, **kw):
        a = {cmd[i]: cmd[i + 1] for i in range(len(cmd) - 1) if cmd[i].startswith("-")}
        calls.append(a)
        code = rc(len(calls) - 1)
        if code == 0:
            mins = [k for k in range(-30, 1) if (POST + timedelta(minutes=k)) <= clock.now() and k % cadence == (-1 % cadence)]
            lines = [f"0B31x.jvd\t{_rec('1', (POST + timedelta(minutes=k)).strftime('%m%d%H%M'), 1000 + k)}" for k in mins[-1:]]
            Path(a["-RawPath"]).write_text("\n".join(lines) + "\n", encoding="cp932")
        Path(a["-SummaryPath"]).write_text(json.dumps({"init_rc": 0, "open_rc": code, "read_rc": 0, "exception": None}), encoding="utf-8")

    return run, calls


def fake_jra(clock, lag_sec=65, reason=lambda i: None):
    """JRA 公式のページの代わり: 受け取りの lag_sec 前の分を「現在」として返す。reason(i) が文字列なら失敗。"""
    calls = []

    def snap(race_id, race_date, fetcher, now):
        calls.append({"now": now, "lock": m.LOCK.exists()})
        why = reason(len(calls) - 1)
        if why:
            return SimpleNamespace(status=SimpleNamespace(value="unavailable"), reason=why, odds_as_of=None, quotes=())
        a = (clock.now() - timedelta(seconds=lag_sec)).replace(second=0)
        q = [SimpleNamespace(bet_type="win", usable=True)] * 3 + [SimpleNamespace(bet_type="place", usable=True)] * 3
        return SimpleNamespace(status=SimpleNamespace(value="interim"), reason=None, odds_as_of=a.isoformat(), quotes=q)

    return m.Jra(fetch_snapshot=snap), calls


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(m, "RAW_DIR", tmp_path / "data" / "rt_probe")
    monkeypatch.setattr(m, "STOP", tmp_path / "data" / "rt_probe" / "STOP")
    monkeypatch.setattr(m, "LOGS", tmp_path / "logs")
    monkeypatch.setattr(m, "LOCK", tmp_path / "jvlink.lock")
    monkeypatch.setattr(m, "jra_stopped", lambda t: False)
    return tmp_path


def _idle():
    return ["python.exe scripts\\training\\trial_launcher.py --start 2026-10-10"]


def test_select_races_rule():
    posts = {"202605050601": "2026-11-07T12:10:00+09:00", "202605050602": "2026-11-07T12:25:00+09:00",
             "202608030603": "2026-11-07T12:30:00+09:00", "202605050604": "2026-11-07T12:55:00+09:00",
             "202608030605": "2026-11-07T13:00:00+09:00", "202608030606": "2026-11-07T13:30:00+09:00"}
    got = m.select_races(posts, DAY)
    assert [r["race_id"] for r in got] == ["202605050602", "202608030605"]  # 窓が重なる・同じ場は飛ばす
    assert got[0]["key"] == "2026110705050602" and len(got[0]["key"]) == 16
    assert [r["race_id"] for r in m.select_races(posts, DAY, slots=("12:20",))][0] == "202605050604"  # 枠の後 15 分に重なる


def test_conflicts(tmp_path):
    lock = tmp_path / "jvlink.lock"
    assert m.conflicts(_idle(), lock) == []
    assert m.conflicts(None, lock) and m.conflicts(["python.exe -u scripts\\jvodds\\fetch.py backfill"], lock)
    assert m.conflicts(["python scripts/training/daily.py"], lock)
    lock.write_text("x")
    assert m.conflicts(_idle(), lock)


def test_run_five_minute_cadence_is_not_met(env):
    clock = Clock(POST - timedelta(hours=1))
    run, calls = fake_jv(clock, cadence=5)
    rows = m.run_race(DAY, RACE, {"0B31"}, now=clock.now, sleep=clock.sleep, run=run, cmdlines=_idle)
    assert [r["offset"] for r in rows] == list(range(-8, 1)) and len(calls) == 9
    assert all(c["-DataSpec"] == "0B31" and c["-Key"] == RACE["key"] for c in calls)
    assert all(m.RAW_DIR in Path(c["-RawPath"]).parents for c in calls)  # 書き先は data/rt_probe の下だけ
    assert {r["offset"]: r["latest_minus_post_min"] for r in rows}[-3] == -6.0
    assert {r["offset"]: r["sec_to_close"] for r in rows}[-2] == 40  # offset −2 の呼び出し(発走 1 分 40 秒前)は締切の 40 秒前
    assert not m.LOCK.exists()  # 窓の後に lock を返す
    j = m.judge(rows)["0B31"]
    assert j["races"][RACE["race_id"]]["verdict"] == "不成立" and j["overall"] == "確認できない"  # 2 レースそろうまで「なし」と言わない
    row = json.loads(m.calls_path(DAY).read_text(encoding="utf-8").splitlines()[0])
    assert "win" not in row and not any(isinstance(v, float) and v > 1.0 and k != "latest_minus_post_min" for k, v in row.items())


def test_run_minute_cadence_is_met_and_temp_error_continues(env):
    clock = Clock(POST - timedelta(hours=1))
    run, calls = fake_jv(clock, cadence=1, rc=lambda i: -413 if i == 0 else 0)
    rows = m.run_race(DAY, RACE, {"0B31"}, now=clock.now, sleep=clock.sleep, run=run, cmdlines=_idle)
    assert rows[0]["class"] == "retry_next_minute" and len(rows) == 9
    j = m.judge_race(rows)
    assert j["verdict"] == "成立" and j["failed"] == 1 and j["first_offset_with_p1"] == -1 and j["every_minute"]


def test_permanent_error_stop_and_cap(env):
    clock = Clock(POST - timedelta(hours=1))
    run, calls = fake_jv(clock, cadence=5, rc=lambda i: -201)
    with pytest.raises(SystemExit):
        m.run_race(DAY, RACE, {"0B31"}, now=clock.now, sleep=clock.sleep, run=run, cmdlines=_idle)
    assert len(calls) == 1 and not m.LOCK.exists()
    m.calls_path(DAY).write_text("{}\n" * m.DAY_CAP, encoding="utf-8")
    with pytest.raises(SystemExit):
        m.one_call(DAY, RACE, -3, "run", now=clock.now, run=run)
    assert len(calls) == 1


def test_stop_file_and_conflict_block_start(env):
    clock = Clock(POST - timedelta(hours=1))
    run, calls = fake_jv(clock, cadence=5)
    m.STOP.parent.mkdir(parents=True)
    m.STOP.write_text("")
    with pytest.raises(SystemExit):
        m.run_race(DAY, RACE, {"0B31", "jra"}, now=clock.now, sleep=clock.sleep, run=run, cmdlines=_idle)
    m.STOP.unlink()
    with pytest.raises(SystemExit):
        m.run_race(DAY, RACE, {"0B31"}, now=clock.now, sleep=clock.sleep, run=run, cmdlines=lambda: None)
    assert calls == []


def test_run_ps_refuses_outside(env, tmp_path):
    with pytest.raises(SystemExit):
        m.run_ps(RACE["key"], tmp_path / "x.txt", tmp_path / "x.json", run=lambda *a, **k: None)


def test_judge_too_few_ok_is_not_judged():
    rows = [{"stage": "run", "race_id": "r", "offset": k, "class": "ok" if k < -4 else "retry_next_minute",
             "latest_minus_post_min": -6.0 if k < -4 else None} for k in range(-8, 1)]
    assert m.judge_race(rows)["verdict"] == "判定しない"


def test_overall_needs_both_races():
    assert m.overall_of(["成立", "成立"], "jra").startswith("あり")
    assert m.overall_of(["不成立", "不成立"], "jra") == m.NONE_WORDING["jra"]
    assert m.overall_of(["成立", "不成立"], "jra").startswith("確認できない")
    assert m.overall_of(["成立", "判定しない"], "jra").startswith("一部")
    assert m.overall_of(["成立"], "jra").startswith("一部") and m.overall_of(["判定しない", "不成立"], "jra") == "確認できない"


def test_jra_minute_page_is_met_at_45s_without_lock_and_values(env):
    clock = Clock(POST - timedelta(hours=1))
    jra, calls = fake_jra(clock)
    rows = m.run_race(DAY, RACE, {"jra"}, now=clock.now, sleep=clock.sleep, cmdlines=_idle, jra=jra)
    assert [r["offset"] for r in rows] == list(range(-5, 0)) and all(c["now"].second == 45 for c in calls)
    assert not any(c["lock"] for c in calls)  # JRA だけなら jvlink.lock を取らない
    by = {r["offset"]: r for r in rows}
    assert by[-5]["latest_minus_post_min"] == -6.0 and by[-4]["latest_minus_post_min"] == -5.0  # 45 秒の呼び出しで 1 分前の表示
    assert by[-5]["lag_sec"] == 105 and by[-1]["sec_to_close"] == -45  # P − 1 の呼び出しは締切の後(判定に使わない)
    j = m.judge(rows)["jra"]["races"][RACE["race_id"]]
    assert j["verdict"] == "成立" and j["every_minute"] and j["judged"] == 4
    row = json.loads(m.calls_path(DAY).read_text(encoding="utf-8").splitlines()[0])
    assert row["source"] == "jra" and row["n_win"] == 3 and not ({"quotes", "odds", "win"} & set(row))


def test_jra_stop_persists_and_other_side_continues(env):
    clock = Clock(POST - timedelta(hours=1))
    run, jv_calls = fake_jv(clock, cadence=1)
    jra, calls = fake_jra(clock, reason=lambda i: "jra_http_403")
    sides = {"0B31", "jra"}
    rows = m.run_race(DAY, RACE, sides, now=clock.now, sleep=clock.sleep, run=run, cmdlines=_idle, jra=jra)
    assert len(calls) == 1 and len(jv_calls) == 9 and sides == {"0B31"}
    assert [r["source"] for r in rows].count("jra") == 1 and not m.LOCK.exists()
    assert m.stopped_sources(m.read_calls(DAY)) == {"jra"}  # 再起動しても calls_<日>.jsonl から引き継ぐ
    assert m.classify_jra({"status": None, "reason": "jra_time_budget"}) == "retry_next_minute"
    assert m.classify_jra({"status": "interim", "as_of": "x", "n_win": 1}) == "retry_next_minute"  # 単勝が 2 頭未満は ok にしない


def test_jra_day_cap_and_stop_file(env, monkeypatch):
    clock = Clock(POST - timedelta(minutes=3))
    jra, calls = fake_jra(clock)
    monkeypatch.setattr(m, "jra_stopped", lambda t: True)
    row = m.jra_call(DAY, RACE, -3, "run", jra, now=clock.now)
    assert row["reason"] == "stop_file" and row["class"] == "stop" and calls == [] and row["posts"] == 0
    m.calls_path(DAY).write_text((json.dumps({"source": "jra", "stage": "run"}) + "\n") * m.JRA_DAY_CAP, encoding="utf-8")
    with pytest.raises(SystemExit):
        m.jra_call(DAY, RACE, -2, "run", jra, now=clock.now)
    assert m.n_calls(DAY, "0B31") == 0  # 0B31 の上限とは別に数える


def test_guarded_fetcher_host_budget_and_raw(env):
    posted = []
    inner = SimpleNamespace(post=lambda url, data: posted.append(data) or SimpleNamespace(content=b"<html>x</html>"))
    raw = m.RAW_DIR / DAY / "jra" / "a.html"
    g = m.GuardedFetcher(inner, raw, budget=2)
    with pytest.raises(m.JraGuardError):
        g.post("https://example.com/JRADB/accessO.html", {"cname": "pw15oli00/6D"})
    g.post(JRA_URL, {"cname": "pw15oli00/6D"})
    assert not raw.exists()
    g.post(JRA_URL, {"cname": "pw151ou1005202605060520261107Z/AB"})
    assert raw.read_bytes() == b"<html>x</html>" and g.posts == 2 and len(posted) == 2
    with pytest.raises(m.JraGuardError):
        g.post(JRA_URL, {"cname": "pw15oli00/6D"})
    with pytest.raises(SystemExit):
        m.GuardedFetcher(inner, env / "outside.html", budget=3).post(JRA_URL, {"cname": "pw151ouXX"})
    assert len(posted) == 2  # 書き先が外なら送らない
