"""phase50 毎日の取得のテスト(手で作ったレコード・偽の起動・手で作ったログだけ。JV-Link・外部は使わない)。"""
import json
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from training import daily, trial_launcher as tl  # noqa: E402

HC_BODY = "0" + "20991005" + "0600" + "2097100001" + "0600150045015003001501" + "50"
assert len(HC_BODY) == 47


def rec(body=HC_BODY, div="1", made="20991005"):
    return "HC" + div + made + body


def summ(**kw):
    s = {"init_rc": 0, "open_rc": 0, "readcount": 1, "downloadcount": 0, "lastfiletimestamp": "20991005103000", "status_rc": None,
         "status_timeout": False, "read_rc": 0, "read_retry_exceeded": False, "records": 1, "files": 1, "max_file_ts": None,
         "exception": None, "started": "2099-10-05T11:00:00.000+09:00", "ended": "2099-10-05T11:01:00.000+09:00"}
    s.update(kw)
    return s


# ---- 分類 ----
@pytest.mark.parametrize("kw,cls", [
    ({}, "ok"),
    ({"open_rc": -1}, "no_data"),
    ({"open_rc": -504}, "temp"), ({"open_rc": -411}, "temp"),
    ({"open_rc": -412}, "perm"), ({"open_rc": -305}, "perm"), ({"open_rc": -301}, "perm"), ({"open_rc": -999}, "perm"),
    ({"status_rc": -502}, "temp"), ({"status_rc": -203}, "perm"), ({"status_timeout": True}, "temp"),
    ({"read_rc": -402}, "temp"), ({"read_rc": -3, "read_retry_exceeded": True}, "temp"), ({"read_rc": -201}, "perm"),
    ({"read_rc": -777}, "perm"), ({"exception": "x"}, "perm"), ({"init_rc": -101}, "perm"),
])
def test_classify(kw, cls):
    assert daily.classify(summ(**kw)) == cls


def test_launch_without_window(monkeypatch):
    if not hasattr(daily.subprocess, "CREATE_NO_WINDOW"):
        pytest.skip("Windows だけ")
    seen = {}
    monkeypatch.setattr(daily.subprocess, "Popen", lambda cmd, **kw: seen.update(cmd=cmd, **kw))
    daily._launch_hidden(["x"])
    assert seen["creationflags"] == daily.subprocess.CREATE_NO_WINDOW  # 画面なし(11/08。前の最小化の窓はフォーカスを奪った)
    assert "startupinfo" not in seen


def test_next_fromtime_only_forward():
    assert daily.next_fromtime("20991005000000", "ok", "20991005103000") == "20991005103000"
    assert daily.next_fromtime("20991005000000", "no_data", "20991005103000") == "20991005000000"   # −1 は進めない
    assert daily.next_fromtime("20991005000000", "temp", "20991005103000") == "20991005000000"
    assert daily.next_fromtime("20991005103000", "ok", "20991005000000") == "20991005103000"       # 戻る向きには進めない
    assert daily.next_fromtime("20991005103000", "ok", "") == "20991005103000"


def test_state_atomic_and_initial(tmp_path):
    st = daily.load_state(tmp_path)
    assert st["SLOP"] == daily.INITIAL_FROM
    st["SLOP"] = "20991005103000"
    daily.save_state(st, tmp_path)
    assert daily.load_state(tmp_path)["SLOP"] == "20991005103000" and not (tmp_path / "state.json.tmp").exists()


# ---- ログ ----
def test_log_chain_and_tamper(tmp_path):
    daily.append_log({"type": "start", "x": "あ"}, tmp_path)
    daily.append_log({"type": "end", "x": 1}, tmp_path)
    recs = daily.read_log(tmp_path / "fetch_log.jsonl")
    assert recs[0]["prev"] == daily.ZERO and len(recs) == 2
    p = tmp_path / "fetch_log.jsonl"
    p.write_bytes(p.read_bytes().replace(b'"x": 1', b'"x": 2'))
    daily.append_log({"type": "end", "x": 3}, tmp_path)
    p.write_bytes(p.read_bytes().replace("あ".encode(), "い".encode()))
    with pytest.raises(ValueError):
        daily.read_log(p)


def test_read_summary_with_bom_crlf(tmp_path):
    p = tmp_path / "s.json"
    p.write_bytes(b"\xef\xbb\xbf" + json.dumps(summ()).encode() + b"\r\n")
    assert daily.read_summary(p)["open_rc"] == 0


# ---- 1 回の取得(偽の起動)----
class FakeProc:
    def __init__(self, cmd, s, lines):
        args = dict(zip(cmd[1::1], cmd[2::1]))
        raw, sm = Path(args["-RawPath"]), Path(args["-SummaryPath"])
        if lines is not None:
            raw.write_bytes(("\r\n".join(lines) + "\r\n").encode("cp932"))
        sm.write_text(json.dumps(s), encoding="utf-8")

    def poll(self):
        return 0


def test_run_once_ok_and_no_data(tmp_path):
    lines = ["HCEW2099100520991005103000.jvd\t" + rec()]
    r = daily.run_once("SLOP", tmp_path, launch=lambda cmd: FakeProc(cmd, summ(max_file_ts="20991005103000"), lines))
    assert r["class"] == "ok" and r["next_fromtime"] == "20991005103000" and r["raw_lines"] == 1
    assert daily.load_state(tmp_path)["SLOP"] == "20991005103000"
    r2 = daily.run_once("SLOP", tmp_path, launch=lambda cmd: FakeProc(cmd, summ(open_rc=-1, lastfiletimestamp=""), None))
    assert r2["class"] == "no_data" and daily.load_state(tmp_path)["SLOP"] == "20991005103000"
    kinds = [x["type"] for x in daily.read_log(tmp_path / "fetch_log.jsonl")]
    assert kinds == ["start", "end", "start", "end"]


# ---- 取り込み ----
def write_raw(path: Path, lines):
    path.write_bytes(("\r\n".join(lines) + "\r\n").encode("cp932"))


def test_ingest_min_fetched_conflict_and_versions(tmp_path):
    c = daily.connect(tmp_path / "t.db")
    a = tmp_path / "a.txt"
    b = tmp_path / "b.txt"
    write_raw(a, ["F1.jvd\t" + rec(), "F1.jvd\t" + rec(div="0")])
    write_raw(b, ["F1.jvd\t" + rec()])
    daily.ingest_raw(c, a, "2099-10-05T12:00:00")
    daily.ingest_raw(c, b, "2099-10-05T11:00:00")                       # 同じ版が早い時刻で来た → 小さい方に
    rows = c.execute("SELECT div, first_fetched_at FROM training_versions ORDER BY div").fetchall()
    assert rows == [("0", "2099-10-05T12:00:00"), ("1", "2099-10-05T11:00:00")]   # 区分 0 の行も残る
    bad = tmp_path / "c.txt"
    write_raw(bad, ["F1.jvd\t" + rec(body=HC_BODY[:23] + "0610" + HC_BODY[27:])])
    with pytest.raises(daily.IngestConflict):
        daily.ingest_raw(c, bad, "2099-10-05T13:00:00")


def test_ingest_order_independent(tmp_path):
    a, b = tmp_path / "a.txt", tmp_path / "b.txt"
    write_raw(a, ["F1.jvd\t" + rec()])
    write_raw(b, ["F1.jvd\t" + rec()])
    out = []
    for order in ((a, "T2", b, "T1"), (b, "T1", a, "T2")):
        c = daily.connect(tmp_path / f"{order[1]}.db")
        daily.ingest_raw(c, order[0], order[1], label=order[0].name)
        daily.ingest_raw(c, order[2], order[3], label=order[2].name)
        out.append(c.execute("SELECT first_fetched_at FROM training_versions").fetchall())
    assert out[0] == out[1] == [("T1",)]


def test_ingest_from_log_requires_end_and_sha(tmp_path):
    lines = ["F1.jvd\t" + rec()]
    daily.run_once("SLOP", tmp_path, launch=lambda cmd: FakeProc(cmd, summ(), lines))
    raws = sorted(tmp_path.glob("SLOP_*.txt"))
    orphan = tmp_path / "SLOP_29991231000000_0.txt"                     # ログに「終了」の行が無い
    write_raw(orphan, ["F9.jvd\t" + rec(body=HC_BODY.replace("2097100001", "2097100009"))])
    c = daily.connect(tmp_path / "t.db")
    tot = daily.ingest_from_log(c, tmp_path)
    assert tot["runs"] == 1 and c.execute("SELECT COUNT(*) FROM training_versions").fetchone()[0] == 1
    raws[0].write_bytes(raws[0].read_bytes() + b"x\r\n")                  # 生のファイルを書き換え
    c2 = daily.connect(tmp_path / "t2.db")
    assert daily.ingest_from_log(c2, tmp_path)["sha_mismatch"] == 1


def test_ingest_min_date(tmp_path):
    a = tmp_path / "a.txt"
    write_raw(a, ["F1.jvd\t" + rec()])
    c = daily.connect(tmp_path / "t.db")
    assert daily.ingest_raw(c, a, "T", min_date="2099-10-06")["skipped_old"] == 1


# ---- 起動 ----
def test_slots_between_and_day_boundary():
    d = date(2099, 10, 5)
    t = tl.slot_times(d)
    assert [x.strftime("%H:%M") for x in t] == ["08:00", "11:00", "14:00", "18:00", "23:30"]
    got = tl.slots_between(t[4] - timedelta(minutes=1), tl.slot_times(d + timedelta(days=1))[0])
    assert [x.strftime("%m-%d %H:%M") for x in got] == ["10-05 23:30", "10-06 08:00"]


def test_stop_rules():
    r = tl.StopRules()
    d = date(2099, 10, 5)
    assert r.after("SLOP", "perm", d) == "stop"
    r = tl.StopRules()
    assert [r.after("SLOP", "temp", d) for _ in range(3)] == [None, None, "skip_day"]
    assert r.skip_day == d
    assert r.after("SLOP", "temp", d + timedelta(days=1)) == "stop"         # 翌日の 1 回の再開も失敗
    r2 = tl.StopRules()
    for _ in range(3):
        r2.after("WOOD", "temp", d)
    assert r2.after("WOOD", "ok", d + timedelta(days=1)) is None and r2.retry_day is None
    assert tl.StopRules().after("SLOP", "no_data", d) is None


def test_run_slot_target_and_stop(tmp_path):
    t = tl.slot_times(date(2099, 10, 5))[0]
    called = []
    assert tl.run_slot(t, tl.StopRules(), tmp_path, run_once=lambda s, b: called.append(s), is_target=lambda: True) is None
    assert called == [] and daily.read_log(tmp_path / "fetch_log.jsonl")[-1]["result"] == "skipped_target_running"
    res = tl.run_slot(t, tl.StopRules(), tmp_path, run_once=lambda s, b: {"class": "perm", "summary": {}}, is_target=lambda: False,
                      ingest=lambda b: None, lock_wait=lambda: 0.0)
    assert res == "stop" and json.loads((tmp_path / "status.json").read_text(encoding="utf-8"))["state"] == "stopped"


def test_run_slot_jvlink_lock(tmp_path):
    """他の JV-Link の取得の lock: 45 分まで待って始める(待った秒数を記録)/ 残れば枠を飛ばす(lock は消さない)。"""
    t = tl.slot_times(date(2099, 10, 5))[0]
    lock, naps = tmp_path / "jvlink.lock", []

    def nap(s):
        naps.append(s)
        if len(naps) == 4:
            lock.unlink()
    lock.write_text("jvodds 1 x", encoding="utf-8")
    assert tl.wait_jvlink_lock(lock, sleep=nap) == 120.0 and not lock.exists()
    assert tl.wait_jvlink_lock(lock, sleep=nap) == 0.0
    lock.write_text("jvodds 1 x", encoding="utf-8")
    assert tl.wait_jvlink_lock(lock, sleep=lambda s: None, limit_min=1) is None and lock.exists()
    called = []
    tl.run_slot(t, tl.StopRules(), tmp_path, run_once=lambda s, b: called.append(s), is_target=lambda: False, lock_wait=lambda: None)
    assert called == [] and daily.read_log(tmp_path / "fetch_log.jsonl")[-1]["result"] == "skipped_jvlink_lock"
    tl.run_slot(t, tl.StopRules(), tmp_path, run_once=lambda s, b: called.append(s) or {"class": "ok", "summary": {}},
                is_target=lambda: False, ingest=lambda b: None, lock_wait=lambda: 90.0)
    rows = daily.read_log(tmp_path / "fetch_log.jsonl")
    assert called == list(daily.SPECS) and rows[-1] == {**rows[-1], "result": "waited_jvlink_lock", "wait_sec": 90}


def test_run_slot_ingest_failure_writes_status(tmp_path):
    t = tl.slot_times(date(2099, 10, 5))[0]

    def boom(b):
        raise daily.IngestConflict("x")
    res = tl.run_slot(t, tl.StopRules(), tmp_path, run_once=lambda s, b: {"class": "ok", "summary": {}}, is_target=lambda: False,
                      ingest=boom, lock_wait=lambda: 0.0)
    assert res == "stop" and "取り込み" in json.loads((tmp_path / "status.json").read_text(encoding="utf-8"))["reason"]


def test_target_running_parse():
    class R:
        stdout = "TFJV.EXE                     38900 Console                    1    120,000 K\n"
    assert tl.target_running(run=lambda *a, **k: R()) is True
    R.stdout = "情報: 指定された条件に一致するタスクは実行されていません。\n"
    assert tl.target_running(run=lambda *a, **k: R()) is False


# ---- 再確認の指摘の分 ----
import re  # noqa: E402


def test_iso_of_mtime_format(tmp_path):
    p = tmp_path / "x.json"
    p.write_text("{}", encoding="utf-8")
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}[+-]\d\d:\d\d", daily.iso_of_mtime(p))
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}[+-]\d\d:\d\d", daily.now_iso())


def test_import_verify_min_date(tmp_path):
    old = HC_BODY.replace("20991005", "20990920")
    for spec in daily.SPECS:
        write_raw(tmp_path / f"{spec}_S.txt", ["F1.jvd\t" + rec(), "F0.jvd\t" + rec(body=old)])
    (tmp_path / "summary_S.json").write_text("{}", encoding="utf-8")
    c = daily.connect(tmp_path / "t.db")
    out = daily.import_verify(c, "2099-10-10", vdir=tmp_path, stamp="S")
    assert out["min_date"] == "2099-09-25" and out["SLOP"]["skipped_old"] == 1
    assert c.execute("SELECT COUNT(*) FROM training_versions").fetchone()[0] == 1   # 同じ本体は 1 行(SLOP・WOOD の別ファイルでも主キーが同じ)


def test_run_slot_target_unknown_skips(tmp_path):
    t = tl.slot_times(date(2099, 10, 5))[0]
    called = []
    tl.run_slot(t, tl.StopRules(), tmp_path, run_once=lambda s, b: called.append(s), is_target=lambda: None)
    assert called == [] and daily.read_log(tmp_path / "fetch_log.jsonl")[-1]["result"] == "skipped_target_unknown"


def test_target_running_error_is_unknown():
    def bad(*a, **k):
        raise OSError("x")
    assert tl.target_running(run=bad) is None


class SlowProc(FakeProc):
    def __init__(self, cmd, s, lines):
        super().__init__(cmd, s, lines)
        self.n = 0

    def poll(self):
        self.n += 1
        return None if self.n < 3 else 0


def test_run_once_stuck_writes_status_and_skew_flag(tmp_path, monkeypatch):
    clock = iter(range(0, 1000000, 10000))                             # 呼ぶたびに 10000 秒進む時計(60 分を超える)
    monkeypatch.setattr(daily.time, "monotonic", lambda: next(clock))
    lines = ["F1.jvd\t" + rec()]
    r = daily.run_once("SLOP", tmp_path, launch=lambda cmd: SlowProc(cmd, summ(max_file_ts="20991005120000"), lines),
                       sleep=lambda s: None)
    assert r["stuck"] is True and r["file_ts_after_end"] is True     # ファイルの時刻(12:00)が終了(11:01)より後
    st = json.loads((tmp_path / "status.json").read_text(encoding="utf-8"))
    assert st["state"] == "running"                                    # 終わった後は戻す
