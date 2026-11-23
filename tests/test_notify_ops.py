"""phase212 運用の条件 N1〜N11(scripts/notify/ops.py)。tmp の root に合成したファイルだけで試す。
プロセスとディスクの空きは差し込み(本物の launcher・ディスクに左右されない)。本物の logs・data には触らない。"""
import builtins
import hashlib
import io
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from notify import ops, state, texts  # noqa: E402

SAT = datetime(2026, 11, 7, 14, 0)  # 土曜
TUE = datetime(2026, 11, 10, 14, 0)  # 火曜
CFG = {"disk_gb": {"C": {"info": 20, "warning": 15}, "D": {"info": 25}, "recover": 2},
       "intervals_sec": {"disk": 1800}, "extra_race_days": []}
PID_T = datetime(2026, 11, 7, 6, 0, tzinfo=ops.JST)


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    """既定: launcher は動いていて起動時刻も合う、ディスクは十分。"""
    st = {"proc": {4242: (True, PID_T.timestamp() - 3)}, "disk": {"C": 100.0, "D": 100.0}, "disk_calls": 0}

    def proc_info(pid):
        return st["proc"].get(int(pid), (False, None))

    def disk(letter):
        st["disk_calls"] += 1
        return st["disk"].get(letter)

    monkeypatch.setattr(ops, "proc_info", proc_info)
    monkeypatch.setattr(ops, "disk_free_gb", disk)
    return st


def mk(root: Path, rel: str, text: str = "") -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def mkjson(root: Path, rel: str, obj) -> Path:
    return mk(root, rel, json.dumps(obj, ensure_ascii=False))


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "root"
    mk(r, "logs/live_launcher.pid", f"4242 {PID_T.isoformat()}\n")
    mkjson(r, "logs/live_launcher_status.json", {"updated_at": "x", "jobs": {}, "warnings": []})
    return r


def run(root, now, mem, cfg=CFG):
    return {(e.cond, e.target): e for e in ops.check(root, now, cfg, mem)}


def warn(root, *ws):
    mkjson(root, "logs/live_launcher_status.json", {"updated_at": "x", "jobs": {}, "warnings": list(ws)})


def snapshot(root: Path) -> dict:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*")) if p.is_file()}


# ---- N1 --------------------------------------------------------------------------------------------
def test_n1_two_misses_then_recover(root, fakes):
    mem = {}
    assert run(root, SAT, mem)[("N1", "launcher")].bad is False
    fakes["proc"] = {}
    e1 = run(root, SAT, mem)[("N1", "launcher")]
    assert e1.bad is False  # 1 回目は数えるだけ
    e2 = run(root, SAT + timedelta(minutes=5), mem)[("N1", "launcher")]
    assert e2.bad is True and e2.level == "critical" and "止まっています" in e2.text
    fakes["proc"] = {4242: (True, PID_T.timestamp() - 3)}
    e3 = run(root, SAT + timedelta(minutes=10), mem)[("N1", "launcher")]
    assert e3.bad is False and e3.recover_text and mem["n1"]["miss"] == 0


def test_n1_pid_reuse_counts_as_stopped(root, fakes):
    fakes["proc"] = {4242: (True, PID_T.timestamp() + 3600)}  # 同じ番号の、後に始まった別のプロセス
    mem = {}
    run(root, SAT, mem)
    assert run(root, SAT + timedelta(minutes=5), mem)[("N1", "launcher")].bad is True
    fakes["proc"] = {4242: (True, None)}  # 起動時刻が読めなければ生きているとみなす
    assert run(root, SAT + timedelta(minutes=10), mem)[("N1", "launcher")].bad is False


def test_n1_missing_pidfile_and_stop_mark(root, fakes):
    (root / "logs" / "live_launcher.pid").unlink()
    mk(root, "logs/live_launcher.stop")
    mem = {}
    run(root, TUE, mem)
    e = run(root, TUE + timedelta(minutes=5), mem)[("N1", "launcher")]
    assert e.bad is True and e.level == "info" and "止めの印" in e.text


def test_n1_raceday_0630_once_only_when_down_before_night(root, fakes):
    fakes["proc"] = {}
    mem = {}
    run(root, datetime(2026, 11, 6, 21, 0), mem)
    run(root, datetime(2026, 11, 6, 21, 5), mem)  # 金曜の夜から止まっている
    got = run(root, datetime(2026, 11, 7, 6, 35), mem)
    assert ("N1", "0630:2026-11-07") in got and got[("N1", "0630:2026-11-07")].bad is None
    assert ("N1", "0630:2026-11-07") not in run(root, datetime(2026, 11, 7, 6, 40), mem)
    # 静かな時間に止まった分は state が 06:30 に送り直すので足さない
    mem2 = {}
    run(root, datetime(2026, 11, 8, 2, 0), mem2)
    run(root, datetime(2026, 11, 8, 2, 5), mem2)
    assert ("N1", "0630:2026-11-08") not in run(root, datetime(2026, 11, 8, 6, 35), mem2)
    # 平日は足さない
    mem3 = {}
    run(root, datetime(2026, 11, 9, 21, 0), mem3)
    run(root, datetime(2026, 11, 9, 21, 5), mem3)
    assert ("N1", "0630:2026-11-10") not in run(root, datetime(2026, 11, 10, 6, 35), mem3)


def test_launcher_up_with_real_process(tmp_path, monkeypatch):
    monkeypatch.undo()  # 本物の proc_info(読むだけ)
    p = tmp_path / "pid"
    p.write_text(f"{os.getpid()} {datetime.now(ops.JST).isoformat(timespec='seconds')}\n", encoding="utf-8")
    assert ops.launcher_up(p) is True
    p.write_text(f"{os.getpid()} 2020-01-01T00:00:00+09:00\n", encoding="utf-8")  # 書いた後に始まったプロセス = 使い回し
    assert ops.launcher_up(p) is False
    done = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, text=True)
    assert ops.proc_info(int(done.stdout.strip()))[0] is False
    alive, start = ops.proc_info(os.getpid())
    assert alive is True and (start is None or start <= datetime.now().timestamp())


# ---- N2・N3 ----------------------------------------------------------------------------------------
def test_n2_n3_marks(root):
    mem = {}
    got = run(root, TUE, mem)
    assert got[("N2", "blocked")].bad is False and got[("N3", "nar_net")].bad is False
    mk(root, "logs/live_launcher.blocked", "2026-11-10T10:00 nar_pre → 終了コード 13\n")
    mk(root, "logs/live_launcher.nar_net", "2026-11-10\n")
    got = run(root, TUE, mem)
    assert got[("N2", "blocked")].bad is True and got[("N2", "blocked")].level == "critical"
    assert got[("N3", "nar_net")].bad is True and "13" not in got[("N2", "blocked")].text


# ---- N4〜N7 警告 -----------------------------------------------------------------------------------
WARNS = ["12:10 固定が合わない: reports/x/fixed.json(記録・予想が黙って止まる。uv run python scripts/pin_guard.py check)",
         "影の記録が 0 件: 平場の影(固定は一致。logs/live_launcher/build_site_<日>.log を確かめる)",
         "13:20 jra_pre をその日は止めた(終了コード 15)",
         "13:30 nar_pre をその日は止めた(終了コード 28)",
         "残っている lock: odds_capture.lock(PID 123 は終わっている)(自動では消さない。確かめてから消す)",
         "全体を止めている(logs/live_launcher.blocked): x",
         "ほかの処理: 自動購入が止めの印で止まっている(phase186)(data/ipat/STOP)",
         "記録の書き込みに失敗したレース: 平場の影 2 レース(最後 12:00 r: ValueError)",
         "謎の警告 C:\\secret\\path 123",
         "もう一つの知らない警告 https://example.com/x"]


def test_warnings_map_skip_and_count_unknown(root):
    warn(root, *WARNS)
    got = run(root, TUE, {})
    n4 = got[("N4", texts.head(WARNS[0]))]
    assert n4.bad is True and n4.level == "warning" and "固定" in n4.text and n4.recover_text
    assert got[("N5", texts.head(WARNS[1]))].level == "critical"
    conds = {k[0] for k in got}
    assert "N7" in conds  # 日の状態は無いが、odds_stop の行は出る(bad=False)
    assert all(not (k[0] == "W" and "jra_pre" in k[1]) for k in got)  # jra の止めは N7 が日の状態から見る
    w = {k: e for k, e in got.items() if k[0] == "W"}
    assert any("地方の30分前の確かめ" in e.text for e in w.values())  # nar の止めは表の言葉で、まとめへ
    assert all(e.level == ("debug" if k[1] == "other" else "info") and e.recover_text is None for k, e in w.items())
    other = got[("W", "other")]
    assert "2 件" in other.text and "謎" not in other.text and "example" not in other.text
    for k, e in got.items():  # 別の条件が見る物(全体の停止・自動購入の止め・記録の失敗)は警告から出さない
        if k[0] in ("W", "N4", "N5") and k != ("N5", "record_errors"):
            assert "全体が止まって" not in e.text and "自動購入" not in e.text and "書き込みに失敗" not in e.text


def test_same_head_with_other_time_and_numbers_is_one(root):
    mem = {}
    warn(root, "12:10 jra_pre が 10 分を超えて動いている(12:00 開始。kill しない)", "残っている lock: a(PID 1 は終わっている)")
    a = {k for k, e in run(root, TUE, mem).items() if k[0] == "W" and e.bad}
    warn(root, "15:40 jra_pre が 10 分を超えて動いている(15:30 開始。kill しない)", "残っている lock: b(PID 99 は終わっている)")
    b = {k for k, e in run(root, TUE + timedelta(hours=1), mem).items() if k[0] == "W" and e.bad}
    assert a == b and len(a) == 2


def test_vanished_at_midnight_is_not_recovered(root):
    mem = {}
    warn(root, WARNS[0])
    tgt = ("N4", texts.head(WARNS[0]))
    assert run(root, datetime(2026, 11, 10, 23, 50), mem)[tgt].bad is True
    warn(root)  # 日付が替わって消えた
    assert run(root, datetime(2026, 11, 11, 0, 5), mem)[tgt].bad is True
    assert run(root, datetime(2026, 11, 11, 1, 55), mem)[tgt].bad is True
    e = run(root, datetime(2026, 11, 11, 2, 5), mem)[tgt]
    assert e.bad is False and e.recover_text is None  # 黙って戻す
    assert tgt not in run(root, datetime(2026, 11, 11, 2, 10), mem)
    # 0:00〜2:00 に消えてまた出た物は、ずっと同じ 1 件
    warn(root, WARNS[0])
    run(root, datetime(2026, 11, 11, 23, 50), mem)
    warn(root)
    run(root, datetime(2026, 11, 12, 0, 1), mem)
    warn(root, WARNS[0].replace("12:10", "00:30"))
    assert run(root, datetime(2026, 11, 12, 0, 35), mem)[tgt].bad is True and mem["warn"][tgt[1]]["gone"] is None


def test_vanished_by_day_is_recovered(root):
    mem = {}
    warn(root, WARNS[0])
    run(root, TUE, mem)
    warn(root)
    e = run(root, TUE + timedelta(minutes=5), mem)[("N4", texts.head(WARNS[0]))]
    assert e.bad is False and "直りました" in e.recover_text


def test_unreadable_status_keeps_state(root):
    mem = {}
    warn(root, WARNS[0])
    run(root, TUE, mem)
    mk(root, "logs/live_launcher_status.json", '{"warnings": [')  # 書きかけ
    got = run(root, TUE + timedelta(minutes=5), mem)
    assert not any(k[0] == "N4" for k in got) and texts.head(WARNS[0]) in mem["warn"]


def test_state_warnings_are_read_too(root):
    mkjson(root, "logs/live_launcher/state_2026-11-10.json",
           {"warnings": ["10:05 T3(odds_capture)が終了コード 3 で終わった(ログ logs/odds_capture.log を確かめる)"]})
    got = run(root, TUE, {})
    n7 = [e for k, e in got.items() if k[0] == "N7" and e.bad]
    assert len(n7) == 1 and n7[0].level == "critical" and "logs" not in n7[0].text


def test_n6_level_by_next_morning(root):
    w = "次の T3 の朝の予想が止まる未コミットの変更: src/keiba_ai/x.py(コミットか片づけを)"
    warn(root, w)
    tgt = ("N6", texts.head(w))
    assert run(root, datetime(2026, 11, 6, 22, 0), {})[tgt].level == "critical"  # 金曜の夜
    assert run(root, datetime(2026, 11, 7, 3, 0), {})[tgt].level == "critical"  # 土曜の朝
    assert run(root, datetime(2026, 11, 10, 22, 0), {})[tgt].level == "warning"  # 火曜の夜
    cfg = {**CFG, "extra_race_days": ["2026-11-11"]}
    assert run(root, datetime(2026, 11, 10, 22, 0), {}, cfg)[tgt].level == "critical"  # 追加の開催日の前夜
    assert tgt not in run(root, datetime(2026, 11, 10, 10, 0), {})  # 窓の外で初めて見た物は出さない
    mem = {}
    run(root, datetime(2026, 11, 10, 6, 50), mem)
    assert run(root, datetime(2026, 11, 10, 7, 30), mem)[tgt].bad is True  # 窓の外は前の状態のまま(直ったとしない)


def _n6(*paths):
    return f"次の T3 の朝の予想が止まる未コミットの変更: {', '.join(paths)}(コミットか片づけを)"


def _walk(root, start, end, step_min, mem, st):
    """start〜end を step ごとに ops → state で回し、送った Message を返す。"""
    out, t = [], start
    while t <= end:
        msgs, st = state.apply(ops.check(root, t, CFG, mem), st, t, {})
        out += [(t, m) for m in msgs]
        t += timedelta(minutes=step_min)
    return out, st


def test_n6_level_rises_from_thursday_to_friday_night(root):
    """木曜の夜は普通、同じ警告が続いたまま金曜の夜(翌朝が開催日)になれば至急をもう 1 回。"""
    warn(root, _n6("src/keiba_ai/x.py"))
    sent, _ = _walk(root, datetime(2026, 11, 5, 20, 0), datetime(2026, 11, 6, 22, 0), 30, {}, state.fresh())
    n6 = [(t, m.level) for t, m in sent if "朝の予想" in m.text]
    assert n6 == [(datetime(2026, 11, 5, 20, 0), "warning"), (datetime(2026, 11, 6, 18, 0), "critical")]


def test_n6_from_phase212_configs_only_is_not_reported(root):
    """launcher は config/ の下を全部警告するが、phase212 の設定だけなら朝の予想は止まらない。後の本当の変更は出す。"""
    mem, st = {}, state.fresh()
    warn(root, "22:00 " + _n6("config/notify.json"))
    got = run(root, datetime(2026, 11, 10, 22, 0), mem)
    assert not any(k[0] == "N6" for k in got) and not any(k[0] == "W" and k[1] == "other" for k in got)
    warn(root, _n6("config/notify.json", "config/spat4_selectors.json", "config/nar_bet.json", "config/notify_schedule.json"))
    assert not any(k[0] == "N6" for k in run(root, datetime(2026, 11, 10, 23, 0), mem))
    warn(root, _n6("config/notify.json", "src/keiba_ai/x.py"))
    sent, st = _walk(root, datetime(2026, 11, 13, 22, 0), datetime(2026, 11, 13, 22, 0), 5, mem, st)
    assert [m.level for _, m in sent if "朝の予想" in m.text] == ["critical"]
    # 止める変更が増えたら、もう 1 回(パスは文にも mem にも残さない)
    warn(root, _n6("config/notify.json", "src/keiba_ai/x.py", "src/keiba_ai/y.py"))
    sent, st = _walk(root, datetime(2026, 11, 13, 23, 0), datetime(2026, 11, 13, 23, 10), 5, mem, st)
    more = [m for _, m in sent if "増えました" in m.text]
    assert len(more) == 1 and "src" not in more[0].text and "src/keiba_ai" not in json.dumps(mem, ensure_ascii=False)
    # 本当の変更をコミットして phase212 の設定だけが残れば、直った知らせ
    warn(root, _n6("config/notify.json"))
    sent, st = _walk(root, datetime(2026, 11, 14, 19, 0), datetime(2026, 11, 14, 19, 0), 5, mem, st)
    assert any("直りました" in m.text and "朝の中央の予想" in m.text for _, m in sent)


def test_n6_paths_parser():
    assert ops.n6_paths("23:00 " + _n6("a.py", "config/x.json")) == ["a.py", "config/x.json"]
    assert ops.n6_paths("固定が合わない: x") is None
    assert ops.n6_paths("次の T3 の朝の予想が止まる未コミットの変更") is None


# ---- N5 の日のファイル・N7 ------------------------------------------------------------------------
def test_n5_record_errors_counts_only_and_day_change_is_silent(root):
    mkjson(root, "logs/record_errors_2026-11-10.json",
           {"平場の影": {"n": 2, "rids": ["r1", "r2"], "last": "12:00 r2: ValueError: C:\\secret\\x"},
            "地方の印": {"n": 1, "rids": ["n1"], "last": "x"}})
    mem = {}
    e = run(root, TUE, mem)[("N5", "record_errors")]
    assert e.bad is True and "3 レース" in e.text and "secret" not in e.text and "ValueError" not in e.text
    e2 = run(root, datetime(2026, 11, 11, 0, 10), mem)[("N5", "record_errors")]
    assert e2.bad is False and e2.recover_text is None  # 日が替わって消えただけ
    mkjson(root, "logs/record_errors_2026-11-11.json", {"平場の影": {"n": 1}})
    run(root, datetime(2026, 11, 11, 12, 0), mem)
    (root / "logs" / "record_errors_2026-11-11.json").unlink()
    assert run(root, datetime(2026, 11, 11, 13, 0), mem)[("N5", "record_errors")].recover_text  # 同じ日に消えたら直った


def test_n7_day_stop_and_odds_stop(root):
    mkjson(root, "logs/live_launcher/state_2026-11-07.json", {"jra_races": 24, "day_stopped": ["jra_pre", "nar_pre"]})
    mkjson(root, "logs/odds_capture_stop_20261107.json", {"stop_kind": "failure_streak", "reason": "transient"})
    got = run(root, SAT, {})
    ds = got[("N7", "day_stop")]
    assert ds.bad is True and ds.level == "critical" and "中央の30分前の版" in ds.text and "nar" not in ds.text
    assert got[("N7", "odds_stop")].bad is True and "transient" not in got[("N7", "odds_stop")].text
    mkjson(root, "logs/live_launcher/state_2026-11-10.json", {"jra_races": 0, "day_stopped": ["jra_races"]})
    assert run(root, TUE, {})[("N7", "day_stop")].level == "info"  # 開催の無い平日


# ---- N8 ディスク -----------------------------------------------------------------------------------
def test_n8_stages_hysteresis_and_interval(root, fakes):
    mem = {}
    t = TUE

    def step(c, d=100.0):
        nonlocal t
        fakes["disk"] = {"C": c, "D": d}
        t += timedelta(minutes=31)
        return run(root, t, mem)

    e = step(18.0)[("N8", "C")]
    assert e.bad is True and e.level == "info"
    assert step(14.0)[("N8", "C")].level == "warning"
    assert step(16.0)[("N8", "C")].level == "warning"  # 15 + 2 に戻るまで段を保つ
    e = step(18.0)[("N8", "C")]
    assert e.bad is True and e.level == "info"
    assert step(21.0)[("N8", "C")].bad is True  # 20 + 2 にまだ届かない
    e = step(22.5)[("N8", "C")]
    assert e.bad is False and "22" in e.recover_text
    got = step(30.0, None)
    assert got[("N8", "D:missing")].bad is True and got[("N8", "D:missing")].level == "warning"
    calls = fakes["disk_calls"]
    run(root, t + timedelta(minutes=5), mem)  # 30 分の間は測り直さない
    assert fakes["disk_calls"] == calls


# ---- N9 調教の取得 ---------------------------------------------------------------------------------
def end_row(stuck=False, exc=None):
    return json.dumps({"type": "end", "stuck": stuck, "summary": {"exception": exc}, "raw": "x.txt"}) + "\n"


def test_n9_stopped_process_and_last_run(root):
    d = "data/raw/jravan/daily"
    mkjson(root, f"{d}/status.json", {"state": "stopped", "reason": "x"})
    mem = {}
    assert run(root, TUE, mem)[("N9", "stopped")].bad is True
    mkjson(root, f"{d}/status.json", {"state": "running"})
    mkjson(root, "logs/live_launcher_status.json",
           {"jobs": {"調教の取得": {"last_ok": None, "last_result": "status.json: running(プロセスが見当たらない)"}},
            "warnings": []})
    assert run(root, TUE, mem)[("N9", "no_process")].bad is False  # 1 回目
    assert run(root, TUE, mem)[("N9", "no_process")].bad is True
    log = mk(root, f"{d}/fetch_log.jsonl", end_row() + end_row(stuck=True) + '{"type": "end", "stu')
    assert run(root, TUE, mem)[("N9", "last_run")].bad is True  # 半端な最後の行は次の回へ
    with open(log, "ab") as f:
        f.write(b'ck": false, "summary": {"exception": null}}\n')
    assert run(root, TUE, mem)[("N9", "last_run")].bad is False
    with open(log, "ab") as f:
        f.write(end_row(exc="RuntimeError").encode())
    assert run(root, TUE, mem)[("N9", "last_run")].bad is True


def test_n9_first_read_uses_tail(root):
    d = "data/raw/jravan/daily"
    big = "".join(json.dumps({"type": "start", "pad": "x" * 200}) + "\n" for _ in range(600))  # 64KB を超える
    mk(root, f"{d}/fetch_log.jsonl", big + end_row(stuck=True))
    mem = {}
    assert run(root, TUE, mem)[("N9", "last_run")].bad is True
    assert mem["pos"]["fetch_log"]["at"] == (root / d / "fetch_log.jsonl").stat().st_size


# ---- N10 パドック ----------------------------------------------------------------------------------
def test_n10_runs_reasons_without_raw_text(root):
    now = datetime(2026, 11, 10, 7, 40)
    rows = [{"started": "2026-11-10T01:00:00", "ended": "2026-11-10T07:30:00", "clips": 400, "stopped": "上限 24 時間で 1000 本"},
            {"started": "2026-11-10T02:00:00", "ended": "2026-11-10T03:00:00", "clips": 12, "stopped": "data/paddock/STOP がある"},
            {"started": "2026-11-10T03:00:00", "ended": "2026-11-10T03:10:00", "clips": 0,
             "stopped": "401: ログインが切れたか拒まれた(login をやり直す)"},
            {"started": "2026-11-10T04:00:00", "ended": "2026-11-10T04:10:00", "clips": 3,
             "stopped": "動画でない応答(text/html・10 バイト): https://example.invalid/secret?token=abc"},
            {"started": "2026-11-10T05:00:00", "ended": "2026-11-10T05:10:00", "stopped": "何か C:\\x\\y"},
            {"started": "2026-11-07T01:00:00", "ended": "2026-11-07T02:00:00", "stopped": "data/paddock/STOP がある"},
            {"started": "2026-11-10T06:00:00", "ended": "2026-11-10T07:00:00", "clips": 5, "stopped": None}]
    mk(root, "data/paddock/runs.jsonl", "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    got = {k: e for k, e in run(root, now, {}).items() if k[0] == "N10" and k[1].startswith("run:")}
    texts_ = sorted(e.text for e in got.values())
    assert len(got) == 4 and all(e.bad is None and e.level == "info" for e in got.values())
    joined = "\n".join(texts_)
    assert "止めの印" in joined and "ログイン" in joined and "動画でない応答" in joined and "そのほかの理由" in joined
    assert "example" not in joined and "token" not in joined and "paddock" not in joined and "C:" not in joined


def test_n10_autologin_mark_waits_while_trying(root):
    p = "data/paddock/autologin_failed.json"
    mkjson(root, p, {"at": "2026-11-10T21:50:00", "reason": "試行の途中で終わった(成功を確かめる前)"})
    assert ("N10", "autologin") not in run(root, datetime(2026, 11, 10, 21, 55), {})
    e = run(root, datetime(2026, 11, 10, 22, 10), {})[("N10", "autologin")]
    assert e.bad is True and e.level == "warning"  # 21:30〜23:30 は warning
    mkjson(root, p, {"at": "2026-11-10T01:00:00", "reason": "ID かパスワードが違う"})
    assert run(root, datetime(2026, 11, 10, 9, 0), {})[("N10", "autologin")].level == "info"
    mk(root, "data/paddock/STOP")
    assert run(root, TUE, {})[("N10", "stop")].bad is True


def test_paddock_secrets_are_never_opened(root, monkeypatch):
    mk(root, "data/paddock/cred.bin", "SECRET-CRED")
    mk(root, "data/paddock/session.bin", "SECRET-SESSION")
    mk(root, "logs/notify/cred.bin", "x")
    mk(root, "data/notify/cred.bin", "x")
    mkjson(root, "data/paddock/autologin_failed.json", {"at": "2026-11-10T01:00:00", "reason": "x"})
    opened = []
    real_shared, real_open, real_io = ops.open_shared, builtins.open, io.open

    def shared(p):
        opened.append(("shared", str(p)))
        return real_shared(p)

    def bopen(file, mode="r", *a, **k):
        opened.append((mode, str(file)))
        return real_open(file, mode, *a, **k)

    def iopen(file, mode="r", *a, **k):
        opened.append((mode, str(file)))
        return real_io(file, mode, *a, **k)

    monkeypatch.setattr(ops, "open_shared", shared)
    monkeypatch.setattr(builtins, "open", bopen)
    monkeypatch.setattr(io, "open", iopen)
    for i in range(3):
        ops.check(root, TUE + timedelta(minutes=5 * i), CFG, {})
    names = [Path(p).name for _, p in opened]
    assert "cred.bin" not in names and "session.bin" not in names
    assert all(m in ("shared", "r", "rb") for m, _ in opened)  # 書く形で開かない


# ---- N11 通知そのもの ------------------------------------------------------------------------------
def test_n11_broken_outbox_and_streak(root):
    mkjson(root, "logs/notify/broken.json", {"discord_urgent": {"at": "x", "status": 404}})
    old = (TUE - timedelta(hours=2)).isoformat(timespec="seconds")
    mk(root, "logs/notify/outbox.jsonl", json.dumps({"id": "a", "created": old, "sender": "line", "text": "t"}) + "\n")
    sent = mk(root, "logs/notify/sent_20261110.jsonl",
              "".join(json.dumps({"at": "x", "key": "k", "sender": "discord_digest", "result": r}) + "\n"
                      for r in ("ok", "fail", "outbox", "fail")))
    mem = {}
    got = run(root, TUE, mem)
    assert got[("N11", "broken:discord_urgent")].bad is True and got[("N11", "broken:line")].bad is False
    assert got[("N11", "outbox")].bad is True and "1 件" in got[("N11", "outbox")].text
    assert got[("N11", "fail:discord_digest")].bad is True and got[("N11", "fail:line")].bad is False
    with open(sent, "a", encoding="utf-8") as f:
        f.write(json.dumps({"sender": "discord_digest", "result": "ok"}) + "\n")
    assert run(root, TUE, mem)[("N11", "fail:discord_digest")].bad is False
    for e in got.values():
        assert "http" not in e.text and "webhook" not in e.text


def test_n11_rows_skipped_for_a_broken_sender_are_not_failures(root):
    """壊れた印のある送り先へ送らなかった回(broken)は broken:<送り先> が知らせる。fail:<送り先> で 2 通目にしない。"""
    mkjson(root, "logs/notify/broken.json", {"line": {"at": "x", "status": 401}})
    mk(root, "logs/notify/sent_20261110.jsonl",
       "".join(json.dumps({"at": "x", "key": "k", "sender": "line", "result": "broken"}) + "\n" for _ in range(5)))
    got = run(root, TUE, {})
    assert got[("N11", "broken:line")].bad is True and got[("N11", "fail:line")].bad is False


# ---- N12 夜の点検 ------------------------------------------------------------------------------------
def night(root, at, ok, tests=None, pin_rc=0):
    t = {"rc": 0, "failed": 0, "errors": 0} if tests is None else tests
    mkjson(root, "logs/night_check/latest.json", {"at": at, "ok": ok, "tests": t, "pin": {"rc": pin_rc}})


def test_n12_night_check(root):
    assert not [k for k in run(root, TUE, {}) if k[0] == "N12"]  # まだ 1 回も動いていない
    night(root, "2026-11-09T21:02:00+09:00", True)
    got = run(root, TUE, {})
    assert got[("N12", "result")].bad is False and got[("N12", "stale")].bad is False
    night(root, "2026-11-09T21:02:00+09:00", False, {"rc": 1, "failed": 2, "errors": 1})
    e = run(root, TUE, {})[("N12", "result")]
    assert e.bad is True and e.level == "warning" and "3 件" in e.text and "開催日" not in e.text
    night(root, "2026-11-13T21:02:00+09:00", False, pin_rc=1)  # 金曜の夜 → 明日は土曜
    e = run(root, datetime(2026, 11, 13, 21, 5), {})[("N12", "result")]
    assert e.level == "critical" and "固定のハッシュ" in e.text and "開催日" in e.text and "件" not in e.text
    night(root, "2026-11-09T21:02:00+09:00", False, {"rc": None, "timeout": True})
    assert "30 分" in run(root, TUE, {})[("N12", "result")].text
    night(root, "2026-11-07T21:02:00+09:00", True)
    assert run(root, datetime(2026, 11, 10, 0, 0), {})[("N12", "stale")].bad is True  # 51 時間前
    mk(root, "logs/night_check/latest.json", "{broken")
    assert not [k for k in run(root, TUE, {}) if k[0] == "N12"]


def test_n12_first_line_names_failed_tests(root):
    """落ちたテストの名前を 1 行目から外したら落ちる(朝のまとめは 1 行目しか載らない。11/23 は名前が無く何が落ちたか分からなかった)。"""
    names = [f"tests/test_a.py::test_{i}" for i in range(4)]
    night(root, "2026-11-09T21:02:00+09:00", False, {"rc": 1, "failed": 4, "errors": 0, "names": names})
    first = run(root, TUE, {})[("N12", "result")].text.split("\n")[0]
    assert first == "全体のテストが 4 件落ちました: test_a の test_0・test_a の test_1・test_a の test_2 ほか 1 件"


# ---- 読み手 ----------------------------------------------------------------------------------------
def test_read_new_partial_line_and_reset(tmp_path):
    p = tmp_path / "a.jsonl"
    p.write_bytes(b'{"n": 1}\n{"n": 2}\n{"n": 3')
    pos = {}
    rows, reset = ops.read_new(p, pos, "k")
    assert [r["n"] for r in rows] == [1, 2] and reset is False
    with open(p, "ab") as f:
        f.write(b'}\nnot json\n{"n": 4}\n')
    rows, _ = ops.read_new(p, pos, "k")
    assert [r["n"] for r in rows] == [3, 4]
    assert ops.read_new(p, pos, "k") == ([], False)
    p.write_bytes(b'{"n": 9}\n')  # 縮んだ(置き換え)→ 頭から
    rows, reset = ops.read_new(p, pos, "k")
    assert [r["n"] for r in rows] == [9] and reset is True


@pytest.mark.skipif(os.name != "nt", reason="Windows の共有の形")
def test_open_shared_does_not_block_writers(tmp_path):
    p = tmp_path / "x.json"
    p.write_text("{}", encoding="utf-8")
    with ops.open_shared(p) as f:
        f.read(1)
        with open(p, "ab") as w:  # 書き手の追記
            w.write(b"\n")
        p.unlink()  # 書き手の削除(lock・印の片づけ)。置き換えは短い読みの間だけ妨げうる(書き手は数回試す)
        assert not p.exists()
    p.write_text("{}", encoding="utf-8")
    with open(p, "rb"):  # 普通の open は削除を妨げる(この形を見張りで使わない理由)
        with pytest.raises(PermissionError):
            p.unlink()
    with pytest.raises(FileNotFoundError):
        ops.open_shared(tmp_path / "none.json")


# ---- 全体 ------------------------------------------------------------------------------------------
def rich_root(root):
    mk(root, "logs/live_launcher.blocked", "x")
    mk(root, "logs/live_launcher.nar_net", "x")
    warn(root, *WARNS, "次の T3 の朝の予想が止まる未コミットの変更: scripts/a.py(コミットか片づけを)")
    mkjson(root, "logs/live_launcher/state_2026-11-07.json",
           {"jra_races": 3, "day_stopped": ["jra_morning"], "warnings": ["10:00 T3(odds_capture)が終了コード 1 で終わった(ログ logs/x)"]})
    mkjson(root, "logs/record_errors_2026-11-07.json", {"平場の影": {"n": 1, "last": "C:\\x"}})
    mk(root, "logs/odds_capture_stop_20261107.json", "{}")
    mkjson(root, "data/raw/jravan/daily/status.json", {"state": "stopped"})
    mk(root, "data/raw/jravan/daily/fetch_log.jsonl", end_row(stuck=True))
    mk(root, "data/paddock/runs.jsonl", json.dumps({"started": "2026-11-07T19:00:00", "ended": "2026-11-07T19:30:00",
                                                  "stopped": "C の空きが 30GB 未満"}, ensure_ascii=False) + "\n")
    mk(root, "data/paddock/STOP")
    mkjson(root, "data/paddock/autologin_failed.json", {"at": "2026-11-07T01:00:00", "reason": "x"})
    mkjson(root, "logs/notify/broken.json", {"line": {"status": 401}})
    mkjson(root, "logs/night_check/latest.json", {"at": "2026-11-05T21:00:00+09:00", "ok": False,
                                                  "tests": {"rc": 1, "failed": 1, "errors": 0}, "pin": {"rc": 1}})
    mkjson(root, "logs/odds_capture.lock", {"pid": 60748, "started": "2026-11-07T07:00:02+09:00"})


def test_texts_plain_short_and_no_paths(root, fakes):
    rich_root(root)
    fakes["proc"] = {}
    fakes["disk"] = {"C": 10.0, "D": None}
    mem = {}
    ops.check(root, datetime(2026, 11, 7, 21, 0), CFG, mem)
    evs = ops.check(root, datetime(2026, 11, 7, 22, 0), CFG, mem)
    bad = [e for e in evs if e.bad is not False]
    assert {e.cond for e in bad} >= {"N1", "N2", "N3", "N4", "N5", "N6", "N7", "N8", "N9", "N10", "N11", "N12", "N13", "W"}
    for e in evs:
        assert e.level in ("critical", "warning", "info", "debug") and isinstance(e, state.Event)
        for t in (e.text, e.recover_text or ""):
            assert t.count("\n") <= 3
            for bad_word in ("/", "\\", "http", ".json", ".py", "logs", "jra_", "nar_", "T3", "phase", "lock の中身"):
                assert bad_word not in t, (e.cond, e.target, t)
    json.dumps(mem)  # state に保存できる形
    assert "errors" not in mem


def test_check_never_writes(root, fakes):
    rich_root(root)
    before = snapshot(root)
    mem = {}
    for i in range(4):
        fakes["proc"] = {} if i % 2 else fakes["proc"]
        ops.check(root, SAT + timedelta(minutes=5 * i), CFG, mem)
    assert snapshot(root) == before


def test_one_failing_condition_does_not_stop_others(root, monkeypatch):
    def boom(*a):
        raise RuntimeError("C:\\secret https://x")

    monkeypatch.setattr(ops, "CHECKS", (boom,) + ops.CHECKS[1:])
    mem = {}
    got = run(root, TUE, mem)
    assert ("N2", "blocked") in got and mem["errors"] == {"boom": "RuntimeError"}


def test_events_work_with_state_apply(root):
    mk(root, "logs/live_launcher.blocked", "x")
    st, mem, cfg = state.fresh(), {}, {"quiet": ["23:30", "06:30"]}
    out, st = state.apply(ops.check(root, TUE, CFG, mem), st, TUE, cfg)
    assert [m.text for m in out if "全体" in m.text]
    out, st = state.apply(ops.check(root, TUE + timedelta(minutes=5), CFG, mem), st, TUE + timedelta(minutes=5), cfg)
    assert not [m for m in out if "全体" in m.text]  # 続く間は送らない
    (root / "logs" / "live_launcher.blocked").unlink()
    out, st = state.apply(ops.check(root, TUE + timedelta(minutes=10), CFG, mem), st, TUE + timedelta(minutes=10), cfg)
    assert [m for m in out if "停止の印が消えました" in m.text]


# ---- N13 中央のオッズの記録が途中で止まった(phase280)---------------------------------------------------
SAT14 = datetime(2026, 11, 14, 9, 20)  # 土曜(11/14 に T3 が 09:14 ごろ止まった日)
T3_LOCK = {"pid": 60748, "host": "PC1", "started": "2026-11-14T07:00:02+09:00"}


def test_n13_dead_t3_lock_on_race_day_is_critical_and_repeats(root, monkeypatch):
    """odds_lock_dead・_n13 の判定か重さを変えて、開催日に止まった記録が急ぎで(毎時)届かなくなったら落ちる。"""
    monkeypatch.setenv("COMPUTERNAME", "PC1")
    mkjson(root, "logs/odds_capture.lock", T3_LOCK)
    warn(root, "残っている lock: odds_capture.lock(PID 60748 は終わっている)(自動では消さない。確かめてから消す)")
    mem = {}
    assert run(root, SAT14, mem)[("N13", "odds_lock")].bad is False  # 1 回目は数えるだけ
    got = run(root, SAT14 + timedelta(minutes=5), mem)
    e = got[("N13", "odds_lock")]
    assert e.bad is True and e.level == "critical" and e.every == 3600 and "11月15日" in e.text
    assert not [k for k in got if k[0] == "W"]  # launcher の同じ警告は N13 が見るので、まとめに重ねない


def test_n13_not_critical_when_no_race_today_or_tomorrow(root, monkeypatch):
    """_n13 の重さの決め方を変えて、開催の無い週の中ごろに急ぎで鳴るようになったら落ちる。"""
    monkeypatch.setenv("COMPUTERNAME", "PC1")
    mkjson(root, "logs/odds_capture.lock", {**T3_LOCK, "started": "2026-11-08T07:00:02+09:00"})
    mem = {}
    run(root, TUE, mem)
    e = run(root, TUE + timedelta(minutes=5), mem)[("N13", "odds_lock")]
    assert e.bad is True and e.level == "warning" and "11月14日" in e.text  # 火曜: 次の開催日は土曜


def test_n13_recovers_once_when_lock_is_removed(root, monkeypatch):
    """lock が消えた回の扱いを変えて、片づけた後も「まだ続いています」が鳴り続ける・直った知らせが出ないなら落ちる。"""
    monkeypatch.setenv("COMPUTERNAME", "PC1")
    lock = mkjson(root, "logs/odds_capture.lock", T3_LOCK)
    st, mem = state.fresh(), {}
    t = SAT14
    for i in range(2):
        _, st = state.apply(ops.check(root, t + timedelta(minutes=5 * i), CFG, mem), st, t + timedelta(minutes=5 * i), {})
    lock.unlink()
    out, st = state.apply(ops.check(root, t + timedelta(hours=6), CFG, mem), st, t + timedelta(hours=6), {})
    assert [m.text for m in out if m.key.startswith("N13")] == ["直りました: 中央のオッズの記録の起動の印が片づきました。"]
    out, st = state.apply(ops.check(root, t + timedelta(hours=7), CFG, mem), st, t + timedelta(hours=7), {})
    assert not [m for m in out if m.key.startswith("N13")]