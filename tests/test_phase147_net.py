"""phase147: 地方の常駐の子の通信の不調の種類(dns / conn / timeout)と、nar_pre の刻みの飛ばし。ネットワークなし。"""
import json
from datetime import datetime, timedelta

import pytest
import requests
from urllib3.exceptions import ConnectTimeoutError, MaxRetryError, NewConnectionError

import backfill_nar as bf
import live_launcher as ll
from keiba_ai.odds import JST

URL = "/race/shutuba.html?race_id=202611001101"  # 番号に 11001 を含んでも dns にしない


def _wrap(reason):
    """requests が返す実際の入れ子: ConnectionError ← MaxRetryError ← reason。"""
    return requests.ConnectionError(MaxRetryError(None, URL, reason=reason))


def _dns_2x():
    from urllib3.exceptions import NameResolutionError
    return _wrap(NameResolutionError("nar.netkeiba.com", None, OSError(11001, "getaddrinfo failed")))


def _dns_1x():
    return _wrap(NewConnectionError(None, "Failed to establish a new connection: [Errno 11001] getaddrinfo failed"))


def _conn():
    return _wrap(NewConnectionError(None, "Failed to establish a new connection: [WinError 10061] 接続できませんでした"))


def test_kind_real_nesting_and_order():
    assert bf.net_fail_kind(_dns_2x()) == "dns"  # urllib3 2.x(NameResolutionError は ConnectTimeoutError の子)
    assert bf.net_fail_kind(_dns_1x()) == "dns"  # 1.x の Windows の形
    assert bf.net_fail_kind(_conn()) == "conn"
    assert bf.net_fail_kind(requests.ConnectionError("dns")) == "conn"  # 文字の「dns」だけでは dns にしない
    assert bf.net_fail_kind(requests.ReadTimeout("read timed out")) == "timeout"
    assert bf.net_fail_kind(requests.ConnectTimeout(MaxRetryError(None, URL, reason=ConnectTimeoutError(None, "timed out")))) == "timeout"


class _R(bf.Runner):
    def __init__(self):
        self.net_retries = bf.LIVE_NET_RETRIES
        self.dns_wait = bf.LIVE_DNS_WAIT
        self.dns_max_wait = bf.LIVE_DNS_MAX_WAIT  # fetcher は持たない(dns は fetcher が上限まで待った後に届く想定、phase225)


def _run(excs, monkeypatch, env_path=None):
    sleeps = []
    monkeypatch.setattr(bf.time, "sleep", lambda s: sleeps.append(s))
    if env_path is None:
        monkeypatch.delenv(bf.NET_FAIL_ENV, raising=False)
    else:
        monkeypatch.setenv(bf.NET_FAIL_ENV, str(env_path))
    it = iter(excs)

    def call():
        raise next(it)
    with pytest.raises(bf.Stop) as ei:
        _R()._with_network_retry(call)
    return ei.value, sum(sleeps)


@pytest.mark.parametrize("excs, kind, waited", [
    ((_dns_2x(), _dns_2x(), _dns_2x()), "dns", 0),         # dns は fetcher が上限まで待った後に届くので、ここでは待たず即 8(dns)(phase225)
    ((_conn(), _conn(), _dns_2x()), "dns", 600),           # conn の後の dns も dns(回数に数えない)
    ((_dns_1x(), _conn(), _dns_2x()), "dns", 0),
    ((_conn(),) * 3, "conn", 600),
    ((requests.ReadTimeout("t"),) * 3, "timeout", 600),
])
def test_retry_kind_wait_and_file(tmp_path, monkeypatch, excs, kind, waited):
    f = tmp_path / "nf" / "nar_pre.json"
    stop, slept = _run(excs, monkeypatch, f)
    assert stop.code == 8 and stop.kind == kind and slept == waited
    d = json.loads(f.read_text(encoding="utf-8"))
    n = next((i + 1 for i, e in enumerate(excs) if bf.net_fail_kind(e) == "dns"), len(excs))
    assert d["kind"] == kind and len(d["kinds"]) == n and datetime.fromisoformat(d["at"]).tzinfo is not None


def test_no_file_without_env(tmp_path, monkeypatch):
    stop, _ = _run((_dns_2x(),) * 3, monkeypatch)
    assert stop.kind == "dns" and not list(tmp_path.iterdir())


def test_bulk_runner_dns_unlimited(monkeypatch):
    # 一括の取得: 名前解決の失敗は上限なし(停止ファイルで止まる)、接続断・タイムアウトは今までどおり 12 回(phase225)
    assert bf.Runner.dns_wait == bf.DNS_WAIT == bf.LIVE_DNS_WAIT == 60 and bf.Runner.dns_max_wait is None
    assert bf.Runner.net_retries == bf.NET_RETRIES and bf.LIVE_DNS_MAX_WAIT == 300 and bf.Runner.stop_file == bf.STOP_FILE


# ---- launcher -------------------------------------------------------------------------------------
class _P:
    def __init__(self, name, args, logfile, rc=28):
        self.name, self.rc, self.pid = name, rc, 99999

    def poll(self):
        return self.rc


@pytest.fixture
def la(tmp_path, monkeypatch):
    for k, v in {"DIR": tmp_path / "ll", "STATUS": tmp_path / "status.json", "BLOCKED": tmp_path / "blocked",
                 "STOP": tmp_path / "stop", "LOGS": tmp_path, "BATCH_LOCK": tmp_path / "wb.lock",
                 "CHILD_LOCKS": [], "TRAINING_DIR": tmp_path / "training",
                 "NET_STOP_DAYS": tmp_path / "ll" / "net_stop_days.json", "NAR_NET_MARK": tmp_path / "nar_net"}.items():  # 本物の logs に書かない
        monkeypatch.setattr(ll, k, v)
    clock = {"t": datetime(2026, 10, 25, 13, 20, tzinfo=JST)}
    la = ll.Launcher(clock=lambda: clock["t"], spawn=_P, cmdlines=lambda: [], build_site=False,
                     port_check=lambda: False, worktree_check=lambda: [], pin_check=lambda: [])
    la.clock_box = clock
    return la


def _finish(la, st, name, rc, kind=None, key="13:20", at_offset=timedelta(minutes=2)):
    started = la.clock_box["t"]
    p = ll.net_fail_path(name)
    p.unlink(missing_ok=True)
    if kind:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"at": (started + at_offset).isoformat(timespec="seconds"), "kind": kind}), encoding="utf-8")
    la.seq = (name, key, _P(name, [], None, rc), started, st)
    la.finish_seq(rc)


def _st(tmp_path, day="2026-10-25"):
    return ll.DayState(day, tmp_path / "ll" / f"s_{day}.json", {"nar_predict_ok": True})


def test_nar_pre_dns_skips_tick_without_escalation(la, tmp_path):
    st = _st(tmp_path)
    for i in range(6):  # 名前解決の失敗は回数の上限なし
        _finish(la, st, "nar_pre", 28, "dns", key=f"13:{20 + i}")
        assert st.get(f"done:nar_pre:13:{20 + i}") and "nar_pre" not in st.get("day_stopped", [])
    assert st.get("net28_skips:nar_pre") == 6 and not st.get("net28_other:nar")
    assert not ll.NET_STOP_DAYS.exists() and not (tmp_path / "blocked").exists()  # 格上げの数に入れない
    assert any("刻みを飛ばした" in w and "state" not in w for w in st.get("warnings"))
    st2 = _st(tmp_path, "2026-10-26")
    _finish(la, st2, "nar_pre", 28, "dns")
    assert not (tmp_path / "blocked").exists()  # 2 日続いても dns なら全体を止めない


def test_nar_pre_conn_day_total_stops(la, tmp_path):
    st = _st(tmp_path)
    for i, (rc, kind) in enumerate([(28, "conn"), (0, None), (28, "conn"), (0, None)]):
        _finish(la, st, "nar_pre", rc, kind, key=f"14:{i}0")
        assert "nar_pre" not in st.get("day_stopped", [])
    _finish(la, st, "nar_pre", 28, "conn", key="14:40")  # 成功を挟んでも累計 3 回で止める
    assert "nar_pre" in st.get("day_stopped", []) and not (tmp_path / "blocked").exists()
    assert json.loads(ll.NET_STOP_DAYS.read_text(encoding="utf-8")) == ["2026-10-25"]


def test_conn_on_two_days_marks_without_stop(la, tmp_path):
    _finish(la, _st(tmp_path), "nar_pre", 28, "conn")
    assert not ll.NAR_NET_MARK.exists()
    st2 = _st(tmp_path, "2026-10-26")
    _finish(la, st2, "nar_pre", 28, "timeout")
    # 名前解決以外が 2 開催日 → 印と警告だけ。全体も地方も止めない(phase192、ユーザー 11/03「止めないで」)
    assert not (tmp_path / "blocked").exists() and "nar_pre" not in st2.get("day_stopped", [])
    assert ll.NAR_NET_MARK.read_text(encoding="utf-8").split() == ["2026-10-26"]
    _finish(la, _st(tmp_path, "2026-10-27"), "nar_bias", 28, "conn")
    assert ll.NAR_NET_MARK.read_text(encoding="utf-8").split() == ["2026-10-26", "2026-10-27"]
    la.st = st2
    la.write_status()
    warns = json.loads(ll.STATUS.read_text(encoding="utf-8"))["warnings"]
    assert warns[0].startswith(ll.NAR_NET_WARN) and "2026-10-27" in warns[0]  # 日が変わっても人が消すまで先頭に出る


def test_nar_children_share_day_limit(la, tmp_path):
    st = _st(tmp_path)
    _finish(la, st, "nar_bias", 28, "conn")
    assert st.get("day_stopped") == ["nar_bias"]  # 表示だけの子は 1 回でその日の停止(今のまま)
    _finish(la, st, "nar_predict", 28, "timeout", key="once")
    assert "nar_predict" not in st.get("day_stopped", []) and st.get("retry_at:nar_predict")  # 取り直す
    _finish(la, st, "nar_pre", 28, "conn", key="13:30")
    # 3 つの子の合計が 3 回 → その日の地方を全部止める。中央と全体は止めない
    assert set(st.get("day_stopped")) == set(ll.NAR_JOBS) and not (tmp_path / "blocked").exists()


def test_nar_predict_net_retries_then_day_stop(la, tmp_path):
    st = _st(tmp_path)
    assert ll.action("nar_predict", 28) == ll.RETRY
    for i in range(6):  # dns は回数に数えず 20 分後に取り直す(上限なし、phase225)
        _finish(la, st, "nar_predict", 28, "dns", key="once")
        at = datetime.fromisoformat(st.get("retry_at:nar_predict"))
        assert at - la.clock_box["t"] == timedelta(minutes=20) and not ll.NET_STOP_DAYS.exists()
        assert "nar_predict" not in st.get("day_stopped", []) and not st.get("tries:nar_predict")
    assert st.get("dns_retries:nar_predict") == 6
    for _ in range(4):
        _finish(la, st, "nar_predict", 28, "timeout", key="once")
    assert "nar_predict" in st.get("day_stopped", []) and not (tmp_path / "blocked").exists()  # 名前解決以外は 4 回でその日の停止


@pytest.mark.parametrize("job", ll.NAR_JOBS)
@pytest.mark.parametrize("rc", [20, 22, 25])
def test_stop_file_bot_http_still_all_stop(job, rc):
    assert ll.action(job, rc) == ll.ALL_STOP  # 停止ファイル・Bot 対策・HTTP エラーの連続は今までどおり全体の停止


@pytest.mark.parametrize("kind, at_offset", [(None, None), ("dns", timedelta(minutes=-5))])
def test_missing_or_stale_file_is_conn(la, tmp_path, kind, at_offset):
    st = _st(tmp_path)
    _finish(la, st, "nar_pre", 28, kind, at_offset=at_offset or timedelta(0))
    assert st.get("net28_other:nar") == 1 and ll.NET_STOP_DAYS.exists()


def test_nar_pre_broken_file_is_conn(la, tmp_path):
    st = _st(tmp_path)
    p = ll.net_fail_path("nar_pre")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{壊れた", encoding="utf-8")
    la.seq = ("nar_pre", "13:20", _P("nar_pre", [], None), la.clock_box["t"], st)
    la.finish_seq(28)
    assert st.get("net28_other:nar") == 1


def test_nar_bias_dns_skips_tick_without_day_stop(la, tmp_path):
    st = _st(tmp_path)
    for i in range(3):  # dns は nar_bias も刻みを飛ばすだけ(前はその日の停止。phase225)
        _finish(la, st, "nar_bias", 28, "dns", key=f"13:{20 + i}")
        assert st.get(f"done:nar_bias:13:{20 + i}") and "nar_bias" not in st.get("day_stopped", [])
    assert st.get("net28_skips:nar_bias") == 3 and not ll.NET_STOP_DAYS.exists() and not st.get("net28_other:nar")
    assert any("nar_bias は通信の不調で刻みを飛ばした" in w for w in st.get("warnings"))
    _finish(la, _st(tmp_path, "2026-10-26"), "nar_bias", 28, "dns")
    assert not (tmp_path / "blocked").exists()


@pytest.mark.parametrize("job, key, wait", [("jra_morning", "once", 10), ("jra_races", "once", 10), ("jra_bias", "13:22", 10)])
def test_jra_children_dns_retry_uncounted(la, tmp_path, job, key, wait):
    # 中央の子の名前解決の失敗(28、kind=dns)は tries に数えず、10 分後に取り直す。その日の停止にならない(phase225)
    st = _st(tmp_path)
    assert ll.action(job, 28) == ll.RETRY
    for _ in range(15):
        _finish(la, st, job, 28, "dns", key=key)
        assert job not in st.get("day_stopped", []) and not st.get(f"tries:{job}") and not st.get(f"done:{job}:{key}")
        assert datetime.fromisoformat(st.get(f"retry_at:{job}")) - la.clock_box["t"] == timedelta(minutes=wait)
    assert st.get(f"dns_retries:{job}") == 15 and not (tmp_path / "blocked").exists()
    _finish(la, st, job, 1, None, key=key)  # dns でない失敗は今までどおり tries に数える
    assert st.get(f"tries:{job}") == 1


def test_proc_passes_env_and_clears_old_file(tmp_path, monkeypatch):
    monkeypatch.setattr(ll, "DIR", tmp_path / "ll")
    seen = {}

    class FakePopen:
        def __init__(self, cmd, **kw):
            seen["env"] = kw["env"]
            self.pid = 1

    monkeypatch.setattr(ll.subprocess, "Popen", FakePopen)
    old = ll.net_fail_path("nar_pre")
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_text("{}", encoding="utf-8")
    ll.Proc("nar_pre", ["scripts/nar_pre.py"], tmp_path / "nar_pre.log")
    assert seen["env"][ll.NET_FAIL_ENV] == str(old) and not old.exists()
    assert ll.NET_FAIL_ENV == bf.NET_FAIL_ENV
