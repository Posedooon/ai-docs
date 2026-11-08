"""phase59(予想サイトの常時の自動作成・更新)のテスト。ネットワークにはアクセスしない。合成のデータはテスト専用。"""

import json
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]

import build_site as bs  # noqa: E402
import jra_live as jl  # noqa: E402
import live_launcher as ll  # noqa: E402
import nar_pre as npre  # noqa: E402
import nar_predict as npd  # noqa: E402
import site_nar  # noqa: E402
import track_bias_fetch as tbf  # noqa: E402
from keiba_ai import nar, storage, tracking  # noqa: E402
from keiba_ai.odds import JST, OddsStatus  # noqa: E402

FIX = ROOT / "tests" / "fixtures"


# ---- tracking: 印 auto -------------------------------------------------------------------------
def _pred_db():
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    return conn


def _insert(conn, rid, flag, at, status="interim"):
    conn.execute("INSERT INTO predictions (race_id, race_date, predicted_at, model_kind, is_primary, probs_json, pre_race_flag, odds_status) "
                 "VALUES (?,?,?,?,?,?,?,?)", (rid, "2026-10-17", at, "a1:general", 1, "{}", flag, status))


def test_select_predictions_auto_does_not_change_defaults():
    conn = _pred_db()
    _insert(conn, "r1", "batch", "2026-10-17T20:00:00+09:00")
    _insert(conn, "r1", "same_day", "2026-10-17T09:00:00+09:00")
    _insert(conn, "r1", "auto", "2026-10-17T10:00:00+09:00")
    _insert(conn, "r2", "auto", "2026-10-17T10:00:00+09:00")
    _insert(conn, "r2", "auto", "2026-10-17T11:00:00+09:00", status="final")  # 確定オッズの auto は選ばない
    assert {r["race_id"] for r in tracking.select_predictions(conn, "a1:general", None, "batch")} == {"r1"}
    pre = tracking.select_predictions(conn, "a1:general", None, "pre_race")
    assert [(r["race_id"], r["pre_race_flag"]) for r in pre] == [("r1", "same_day")]  # 副指標に auto は入らない
    auto = {r["race_id"]: r for r in tracking.select_predictions(conn, "a1:general", None, "auto")}
    assert set(auto) == {"r1", "r2"} and auto["r2"]["predicted_at"].startswith("2026-10-17T10")


def test_pick_shown_latest_pre_or_auto_else_batch():
    pre = {"predicted_at": "2026-10-17T09:00:00+09:00"}
    auto = {"predicted_at": "2026-10-17T10:00:00+09:00"}
    bat = {"predicted_at": "2026-10-17T20:00:00+09:00"}
    assert bs.pick_shown(pre, auto, bat) == (auto, "auto")
    assert bs.pick_shown(dict(pre, predicted_at="2026-10-17T11:00:00+09:00"), auto, bat)[1] == "pre"
    assert bs.pick_shown(None, None, bat) == (bat, "batch")
    assert "自動" in bs.src_mark((auto, "auto")) and "最終確定版ではない" in bs.src_note((dict(auto, pre_race_flag="auto"), "auto"))


def test_swap_in_keeps_previous_on_failure(tmp_path, monkeypatch):
    out, new = tmp_path / "site", tmp_path / "site_new"
    out.mkdir()
    (out / "index.html").write_text("old", encoding="utf-8")
    new.mkdir()
    (new / "index.html").write_text("new", encoding="utf-8")
    assert bs.swap_in(new, out, sleep=lambda s: None)
    assert (out / "index.html").read_text(encoding="utf-8") == "new" and not new.exists()
    new.mkdir()
    real = Path.rename

    def fail_new(self, target):
        if self.name == "site_new":
            raise OSError("使用中")
        return real(self, target)
    monkeypatch.setattr(Path, "rename", fail_new)
    assert not bs.swap_in(new, out, tries=2, sleep=lambda s: None)
    assert (out / "index.html").read_text(encoding="utf-8") == "new"  # 前の版が残る


# ---- 中央の偏りの取り込み ------------------------------------------------------------------------
def test_confirm_reason_real_full_page():
    html = (FIX / "jra_result_full_202605040401.html").read_text(encoding="utf-8")
    assert tbf.confirm_reason(html, "202605040401") is None


def _fake_result(monkeypatch, n_rows, conditions, odds=True, kinds=("単勝", "複勝")):
    """テスト専用の合成: 行数・条件文・オッズ・払戻だけを変えた結果のページ。"""
    from keiba_ai import parser
    ents = [{"finish_position": i, "win_odds": 3.0 if odds else None, "popularity": i if odds else None} for i in range(1, n_rows + 1)]
    monkeypatch.setattr(parser, "parse_race_result", lambda html, race_id=None: {"race": {"conditions": conditions}, "entries": ents})
    import keiba_ai.payouts as pay
    monkeypatch.setattr(pay, "parse_payouts", lambda html, rid: [{"bet_type": k} for k in kinds])


@pytest.mark.parametrize("n, cond, odds, kinds, ok", [
    (3, "3歳未勝利 16頭", True, ("単勝", "複勝"), False),   # 速報(上位3頭の行だけ)
    (4, "3歳未勝利 16頭", True, ("単勝", "複勝"), False),   # 同着の速報
    (16, "3歳未勝利 16頭", True, ("単勝", "複勝"), True),
    (16, "3歳未勝利", True, ("単勝", "複勝"), False),       # 頭数が読めない
    (16, "3歳未勝利 16頭", False, ("単勝", "複勝"), False),  # オッズ・人気が空
    (16, "3歳未勝利 16頭", True, ("単勝",), False),          # 複勝の払戻が無い
])
def test_confirm_reason_rules(monkeypatch, n, cond, odds, kinds, ok):
    _fake_result(monkeypatch, n, cond, odds, kinds)
    assert (tbf.confirm_reason("x", "202605040401") is None) == ok


def test_fetch_day_post_time_gate_and_partial(monkeypatch, tmp_path):
    from keiba_ai import cli, parser
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    rids = ["202605040101", "202605040102"]
    monkeypatch.setattr(cli, "discover_race_ids_for_date", lambda d, f, track_codes=None: rids)
    monkeypatch.setattr(tbf, "confirm_reason", lambda html, rid: "行数が足りない(3/16)")
    monkeypatch.setattr(parser, "parse_shutuba", lambda html, rid: {"race": {"surface": "芝"}, "entries": [{"horse_number": 1}]})
    calls = []

    class F:
        def get(self, url):
            calls.append(url)
            return SimpleNamespace(text="<div>10:30発走</div>")
    monkeypatch.setattr(tbf.tbl, "DAILY_PAGES", 100)
    memo = {"race_ids": rids, "shutuba": {"202605040101": {"post_time": "2026-10-17T10:00:00+09:00"}}}
    b = tbf.Budget(tmp_path / "b.json")
    tbf.fetch_day(conn, "2026-10-17", memo, b, datetime(2026, 10, 17, 9, 50, tzinfo=JST), F(), log=lambda m: None)
    assert calls == [] and memo["next"]["05"] == "202605040101"  # 発走前は結果のページを取らない
    tbf.fetch_day(conn, "2026-10-17", memo, b, datetime(2026, 10, 17, 10, 20, tzinfo=JST), F(), log=lambda m: None)
    assert len(calls) == 1 and memo["next"]["05"] == "202605040101" and not memo.get("partial")  # 未確定は待つ
    tbf.fetch_day(conn, "2026-10-17", memo, b, datetime(2026, 10, 17, 11, 5, tzinfo=JST), F(), log=lambda m: None)
    assert "202605040101" in memo["partial"]  # 60 分を過ぎたら partial で先へ
    assert conn.execute("select count(*) from races").fetchone()[0] == 0  # 本番 DB には書かない


def test_fetch_day_empty_list_not_saved(monkeypatch, tmp_path):
    from keiba_ai import cli
    monkeypatch.setattr(cli, "discover_race_ids_for_date", lambda d, f, track_codes=None: [])
    memo = {}
    out = tbf.fetch_day(sqlite3.connect(":memory:"), "2026-10-13", memo, tbf.Budget(tmp_path / "b.json"),
                        datetime(2026, 10, 13, 10, tzinfo=JST), SimpleNamespace(get=lambda u: None))
    assert out == {"note": "開催なし"} and "race_ids" not in memo


# ---- 中央の発走前の予想 ------------------------------------------------------------------------
def test_due_for_pre_window():
    posts = {"a": "2026-10-17T10:00:00+09:00", "b": "2026-10-17T10:30:00+09:00", "c": "2026-10-17T09:48:00+09:00"}
    now = datetime(2026, 10, 17, 9, 40, tzinfo=JST)
    assert jl.due_for_pre(list(posts), posts, set(), now) == ["a"]  # c は 10 分前を過ぎた、b はまだ
    assert jl.due_for_pre(list(posts), posts, {"a"}, now) == []


def _fake_prediction(post="10:00", status=OddsStatus.INTERIM, finish=True, reason=None):
    snap = SimpleNamespace(status=status, source="netkeiba", reason=reason, odds_as_of="2026-10-17T09:30:00+09:00")
    return SimpleNamespace(shutuba_html=f"<div>{post}発走</div>", odds_snapshots=[snap], finish=object() if finish else None,
                           notices=["確率モデル: A1(重み general)"])


def _run_one(tmp_path, monkeypatch, now, **kw):
    monkeypatch.setattr(jl, "record_shadow", lambda *a, **k: None)
    monkeypatch.setattr(jl, "META_DIR", tmp_path / "meta")  # 出馬表の事実は一時フォルダに(phase74)
    recorded, seen = [], {}

    def predict(rid, fetcher, cache, conn, **kwargs):
        seen.update(kwargs)
        return {"race": {"date": "2026-10-17"}}, _fake_prediction(**kw)

    def record(conn, race, pred, kind, primary, flag=None):
        recorded.append(flag)
        return 1
    rec = jl.predict_and_record("202605040101", "2026-10-17", "pre30", None, None, None, None, jl.Budget("2026-10-17", log_dir=tmp_path),
                                now_fn=lambda: now, predict=predict, record=record)
    return rec, recorded, seen


def test_predict_and_record_rules(tmp_path, monkeypatch):
    rec, recorded, seen = _run_one(tmp_path, monkeypatch, datetime(2026, 10, 17, 9, 40, tzinfo=JST))
    assert rec["result"] == "recorded" and recorded == ["auto"]  # 印 auto
    assert seen["odds_fetcher"].__name__ == "netkeiba_only"  # JRA 公式には触らない
    rec, recorded, _ = _run_one(tmp_path, monkeypatch, datetime(2026, 10, 17, 9, 56, tzinfo=JST))
    assert rec["result"] == "too_late" and recorded == []  # 発走の5分前を過ぎた
    rec, recorded, _ = _run_one(tmp_path, monkeypatch, datetime(2026, 10, 17, 9, 40, tzinfo=JST), status=OddsStatus.FINAL)
    assert rec["result"] == "final_odds" and recorded == []
    with pytest.raises(jl.Blocked):
        _run_one(tmp_path, monkeypatch, datetime(2026, 10, 17, 9, 40, tzinfo=JST), status=OddsStatus.UNAVAILABLE, reason="bot_block_suspected")


def test_jra_budget_counts_across_runs(tmp_path):
    b = jl.Budget("2026-10-17", limit=4, log_dir=tmp_path)
    b.take(2)
    b.take(2)
    with pytest.raises(jl.BudgetExceeded):
        jl.Budget("2026-10-17", limit=4, log_dir=tmp_path).take(2)


# ---- 地方の30分前 -----------------------------------------------------------------------------
from test_nar_predict import _FakeRunner, _days, _four, _make_db, _minfo  # noqa: E402


def _nar_setup(tmp_path, monkeypatch):
    mi = _minfo(tmp_path)
    monkeypatch.setattr(npd, "model_info", lambda: mi)
    monkeypatch.setattr(npd, "history_gaps", lambda runner, conn, day, now=None: [])
    db = tmp_path / "n.db"
    _make_db(db, _days())
    rid = "202644101101"
    pages = {nar.NAR_RACE_LIST_URL.format(date="20261011"): f"<a href='?race_id={rid}'></a>",
             nar.NAR_SHUTUBA_URL.format(race_id=rid): _four()}
    npd.run("2026-10-11", None, True, False, db_path=db, runner_factory=lambda c: _FakeRunner(c, pages), today="2026-10-11",
            jra_dbs=(), now=datetime(2026, 10, 11, 8, 30, tzinfo=JST))
    return db, rid, pages


def test_nar_pre_duplicate_then_scratch(tmp_path, monkeypatch):
    db, rid, pages = _nar_setup(tmp_path, monkeypatch)
    logd = tmp_path / "pre"
    at = lambda h, m: (lambda: datetime(2026, 10, 11, h, m, tzinfo=JST))  # noqa: E731
    code, s = npre.run("2026-10-11", db, lambda c: _FakeRunner(c, pages), clock=at(19, 30), log_dir=logd, jra_dbs=())
    assert s["targets"] == 0  # 窓(発走 20:10 の 35〜15 分前)の前
    code, s = npre.run("2026-10-11", db, lambda c: _FakeRunner(c, pages), clock=at(19, 45), log_dir=logd, jra_dbs=())
    assert code == 0 and s["duplicate"] == 1 and s["inserted"] == 0  # 同じ入力は行を増やさない(決定性)
    assert "変化なし" in site_nar.pre_check(rid, "2026-10-11", logd)
    code, s = npre.run("2026-10-11", db, lambda c: _FakeRunner(c, pages), clock=at(19, 50), log_dir=logd, jra_dbs=())
    assert s["targets"] == 0  # 確かめ済み
    # 別の日の想定: 記録を消して、取消の出馬表で確かめる → 新しい行(notes に nar_pre)
    (logd / "2026-10-11.jsonl").unlink()
    pages2 = dict(pages, **{nar.NAR_SHUTUBA_URL.format(race_id=rid): _four(scratch_last=True)})
    code, s = npre.run("2026-10-11", db, lambda c: _FakeRunner(c, pages2), clock=at(19, 45), log_dir=logd, jra_dbs=())
    assert s["inserted"] == 1
    conn = sqlite3.connect(db)
    best = npd.latest_rows(conn, "2026-10-11")[0]
    assert "nar_pre" in best["notes_json"]  # 表示は30分前の版
    assert npre.morning_rows(conn, "2026-10-11")[rid]["notes_json"] is None or "nar_pre" not in npre.morning_rows(conn, "2026-10-11")[rid]["notes_json"]


def test_nar_pre_skips_when_history_differs(tmp_path, monkeypatch):
    db, rid, pages = _nar_setup(tmp_path, monkeypatch)
    from keiba_ai import nar_model as nm

    def other_history(*a, **k):
        hist, hinfo = nm.build_history(*a, **k)
        return hist, dict(hinfo, history_races=(hinfo.get("history_races") or 0) + 1)
    logd = tmp_path / "pre"
    code, s = npre.run("2026-10-11", db, lambda c: _FakeRunner(c, pages), clock=lambda: datetime(2026, 10, 11, 19, 45, tzinfo=JST),
                       log_dir=logd, build_history=other_history, jra_dbs=())
    assert s["skipped"] == 1 and s["inserted"] == 0 and s["duplicate"] == 0
    assert "確認できない" in site_nar.pre_check(rid, "2026-10-11", logd)


# ---- 起動スクリプト ----------------------------------------------------------------------------
@pytest.mark.parametrize("job, rc, act", [
    ("nar_predict", 0, ll.OK), ("nar_predict", 12, ll.RETRY), ("nar_predict", 22, ll.ALL_STOP),
    ("jra_pre", 2, ll.ALL_STOP), ("jra_pre", 13, ll.SKIP), ("jra_pre", 14, ll.DAY_STOP), ("jra_bias", 1, ll.RETRY),
    ("jra_bias", 16, ll.DAY_STOP), ("weekend_batch", 1, ll.DAY_STOP), ("weekend_batch", 2, ll.DAY_STOP),
    ("nar_bias", 13, ll.SKIP), ("nar_pre", 20, ll.ALL_STOP),
])
def test_action_table(job, rc, act):
    assert ll.action(job, rc) == act


def _st(tmp_path, **data):
    return ll.DayState("2026-10-17", tmp_path / "state.json", dict(data))


def test_due_jobs_order_and_once(tmp_path, monkeypatch):
    monkeypatch.setattr(ll, "odds_capture_morning_done", lambda day, now, st: True)
    st = _st(tmp_path, jra_races=24, nar_predict_ok=True)
    now = datetime(2026, 10, 17, 10, 7, tzinfo=JST)
    names = [j[0] for j in ll.due_jobs(now, st) if j[0] not in ll.BANEI_JOBS]  # ばんえいの記録(phase208)は最後で、別のテスト
    assert names == ["jra_pre", "nar_pre", "jra_morning", "nar_bias", "jra_bias"]  # 優先の順(10:00 の刻みは 10:07 でも有効)
    st.set("done:jra_pre:10:05", True)
    st.set("done:nar_bias:10:00", True)
    st.set("jra_morning_ok", True)
    assert [j[0] for j in ll.due_jobs(now, st) if j[0] not in ll.BANEI_JOBS] == ["nar_pre", "jra_bias"]
    off = _st(tmp_path, jra_races=0)
    assert [j[0] for j in ll.due_jobs(datetime(2026, 10, 13, 8, 31, tzinfo=JST), off)] == ["nar_predict"]  # 中央の開催なし


def test_odds_digest_job(tmp_path):
    st = _st(tmp_path, jra_races=36, weekend_batch_done=True)
    assert "odds_digest" not in [j[0] for j in ll.due_jobs(datetime(2026, 10, 17, 20, 59, tzinfo=JST), st)]
    assert [j[0] for j in ll.due_jobs(datetime(2026, 10, 17, 21, 5, tzinfo=JST), st)] == ["odds_digest", "odds_eval"]  # odds_eval は phase132 O-5
    assert "odds_digest" not in [j[0] for j in ll.due_jobs(datetime(2026, 10, 17, 21, 5, tzinfo=JST), _st(tmp_path, jra_races=0))]
    st.set("done:odds_digest:once", True)
    st.set("done:odds_eval:once", True)
    assert ll.due_jobs(datetime(2026, 10, 17, 22, 0, tzinfo=JST), st) == []
    assert (ll.action("odds_digest", 0), ll.action("odds_digest", 1), ll.action("odds_digest", 3)) == (ll.OK, ll.RETRY, ll.DAY_STOP)


def test_morning_done_with_unparseable_or_absent_start(tmp_path, monkeypatch):
    monkeypatch.setattr(ll, "BATCH_LOCK", tmp_path / "weekend_batch.lock")
    now = datetime(2026, 10, 17, 7, 40, tzinfo=JST)
    assert ll.odds_capture_morning_done("2026-10-17", now, _st(tmp_path), db=tmp_path / "none.db")  # 起動していない日は待たない
    assert ll.odds_capture_morning_done("2026-10-17", now, _st(tmp_path, odds_capture_started_at="already"), db=tmp_path / "none.db")
    st = _st(tmp_path, odds_capture_started_at="2026-10-17T07:20:00+09:00")
    assert not ll.odds_capture_morning_done("2026-10-17", now, st, db=tmp_path / "none.db")  # 30 分までは待つ
    assert ll.odds_capture_morning_done("2026-10-17", now + timedelta(minutes=15), st, db=tmp_path / "none.db") and st.get("warnings")


def test_morning_done_when_t3_refused_with_reason(tmp_path, monkeypatch):
    """2026-10-18・24: T3 が作業ツリーを理由に朝の予想を出さなかった日は、30 分待たずに本当の理由で警告して進む(phase102)。"""
    monkeypatch.setattr(ll, "BATCH_LOCK", tmp_path / "weekend_batch.lock")
    monkeypatch.setattr(ll, "LOGS", tmp_path)
    (tmp_path / "odds_capture.log").write_text(
        '2026-10-17 07:05:00,000 INFO odds_capture 朝の予想: {"day": "2026-10-16", "races": 0, "reason": "old"}\n'
        '2026-10-17 07:00:24,646 INFO odds_capture 朝の予想: {"day": "2026-10-17", "races": 0, "ok": 0, "failed": 0, '
        '"reason": "worktree:{\\"unknown\\": [\\"data/graded_races.json\\"]}"}\n', encoding="utf-8")
    st = _st(tmp_path, odds_capture_started_at="2026-10-17T07:00:00+09:00")
    assert ll.odds_capture_morning_done("2026-10-17", datetime(2026, 10, 17, 7, 30, tzinfo=JST), st, db=tmp_path / "none.db")
    assert "data/graded_races.json" in st.get("warnings")[0] and "30分" not in st.get("warnings")[0]
    st2 = _st(tmp_path, odds_capture_started_at="2026-10-18T07:00:00+09:00")  # その日の要約がまだ無い → 30 分までは待つ
    assert not ll.odds_capture_morning_done("2026-10-18", datetime(2026, 10, 18, 7, 10, tzinfo=JST), st2, db=tmp_path / "none.db")


def test_check_worktree_warns_at_night_only(tmp_path, monkeypatch):
    la, _, clock = _launcher(tmp_path, monkeypatch, datetime(2026, 10, 24, 12, 0, tzinfo=JST))
    calls = []
    la.worktree_check = lambda: calls.append(1) or ["scripts/json.py"]
    la.st = _st(tmp_path)
    la.check_worktree(clock["t"])
    assert not calls  # 昼は見ない
    la.check_worktree(datetime(2026, 10, 24, 18, 5, tzinfo=JST))
    la.check_worktree(datetime(2026, 10, 24, 18, 40, tzinfo=JST))
    assert len(calls) == 1 and any("scripts/json.py" in w for w in la.warnings)  # 1 時間に 1 回
    la.worktree_check = lambda: []
    la.check_worktree(datetime(2026, 10, 24, 19, 0, tzinfo=JST))
    assert not any("T3" in w for w in la.warnings)  # 片づけたら警告を消す


def _records(tmp_path, day="2026-10-24", jra=1, nar=1, shadow=0):
    sig, sh = tmp_path / "signals", tmp_path / "shadow"
    sig.mkdir(exist_ok=True)
    sh.mkdir(exist_ok=True)
    lines = [{"kind": "jra", "date": day}] * jra + [{"kind": "nar", "date": day}] * nar + [{"kind": "jra", "date": "2026-10-23"}]
    (sig / f"{day[:7]}.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\nbroken\n", encoding="utf-8")
    (sh / f"{day[:7]}.jsonl").write_text("".join(json.dumps({"kind": "jra_shadow", "date": day}) + "\n" for _ in range(shadow)), encoding="utf-8")
    fixed = tmp_path / "fixed.json"
    fixed.write_text(json.dumps({"start": "2026-10-31", "end": "2027-03-31"}), encoding="utf-8")
    return sig, sh, fixed


def test_record_counts_and_missing(tmp_path):
    sig, sh, fixed = _records(tmp_path, jra=2, nar=0, shadow=0)
    assert ll.record_counts("2026-10-24", sig, sh) == {"jra": 2, "nar": 0, "jra_shadow": 0}  # 前日の行と壊れた行は数えない
    assert ll.record_counts("2026-10-24", tmp_path / "none", tmp_path / "none2") == {"jra": 0, "nar": 0, "jra_shadow": 0}
    per = ll.shadow_period(fixed)
    assert per == ("2026-10-31", "2027-03-31") and ll.shadow_period(tmp_path / "no.json") is None
    st = ll.DayState("2026-10-24", tmp_path / "s.json", {"jra_races": 24, "nar_predict_ok": True})
    assert ll.missing_records(st, {"jra": 0, "nar": 0, "jra_shadow": 0}, per) == []  # 発走前の予想がまだ 1 回も終わっていない
    st.set("done:jra_pre:10:05", True)
    st.set("done:nar_pre:10:00", True)
    assert ll.missing_records(st, {"jra": 0, "nar": 0, "jra_shadow": 0}, per) == ["中央の印(data/signals)", "地方の印(data/signals)"]
    st2 = ll.DayState("2026-11-01", tmp_path / "s2.json", {"jra_races": 24, "done:jra_pre:10:05": True})
    assert ll.missing_records(st2, {"jra": 3, "nar": 0, "jra_shadow": 0}, per) == ["平場の影(data/shadow_special)"]  # 期間の中だけ見る
    assert ll.missing_records(st2, {"jra": 3, "nar": 0, "jra_shadow": 1}, per) == []


def test_check_records_hourly_and_clears(tmp_path, monkeypatch):
    sig, sh, fixed = _records(tmp_path, jra=0, nar=1)
    monkeypatch.setattr(ll, "SIGNALS_DIR", sig)
    monkeypatch.setattr(ll, "SHADOW_DIR", sh)
    monkeypatch.setattr(ll, "SHADOW_FIXED", fixed)
    monkeypatch.setattr(ll, "NAR_DB", tmp_path / "no_nar.db")  # 地方 DB の欠けた日の警告はこのテストでは見ない
    la, _, clock = _launcher(tmp_path, monkeypatch, datetime(2026, 10, 24, 10, 0, tzinfo=JST))
    la.st = ll.DayState("2026-10-24", tmp_path / "s.json", {"jra_races": 24, "done:jra_pre:09:30": True})
    la.check_records(clock["t"])
    assert not la.warnings  # 12 時より前は見ない
    la.check_records(datetime(2026, 10, 24, 12, 3, tzinfo=JST))
    assert len(la.warnings) == 1 and "中央の印" in la.warnings[0] and "地方" not in la.warnings[0]
    _records(tmp_path, jra=5, nar=1)  # 記録が入った
    la.check_records(datetime(2026, 10, 24, 12, 40, tzinfo=JST))
    assert len(la.warnings) == 1  # 1 時間に 1 回
    la.check_records(datetime(2026, 10, 24, 13, 0, tzinfo=JST))
    assert la.warnings == []  # 消える


def _nar_db(path, days):
    import sqlite3
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE races (race_id TEXT, date TEXT)")
    c.executemany("INSERT INTO races VALUES (?, ?)", [(f"r{d}", d) for d in days])
    c.commit()
    c.close()


def test_nar_gap_days_and_warning(tmp_path, monkeypatch):
    db = tmp_path / "nar.db"
    _nar_db(db, ["2026-10-17", "2026-10-18", "2026-10-19", "2026-10-21", "2026-10-22", "2026-10-23"])  # 10-20 が無い
    assert ll.nar_gap_days(db, "2026-10-24") == ["2026-10-20"]
    assert ll.nar_gap_days(db, "2026-10-24", back=3) == []
    assert ll.nar_gap_days(tmp_path / "none.db", "2026-10-24") == []  # DB が無ければ警告しない
    sig, sh, fixed = _records(tmp_path, jra=1, nar=1)
    monkeypatch.setattr(ll, "SIGNALS_DIR", sig)
    monkeypatch.setattr(ll, "SHADOW_DIR", sh)
    monkeypatch.setattr(ll, "SHADOW_FIXED", fixed)
    monkeypatch.setattr(ll, "NAR_DB", db)
    la, _, _clock = _launcher(tmp_path, monkeypatch, datetime(2026, 10, 24, 12, 0, tzinfo=JST))
    la.st = ll.DayState("2026-10-24", tmp_path / "s.json", {"jra_races": 24, "done:jra_pre:09:30": True})
    la.check_records(datetime(2026, 10, 24, 12, 1, tzinfo=JST))
    assert len(la.warnings) == 1 and la.warnings[0].startswith(ll.NAR_GAP_WARN) and "2026-10-20" in la.warnings[0]
    _nar_db(tmp_path / "nar2.db", [f"2026-10-{d}" for d in range(17, 24)])  # 7 日とも揃った DB
    monkeypatch.setattr(ll, "NAR_DB", tmp_path / "nar2.db")
    la.check_records(datetime(2026, 10, 24, 13, 0, tzinfo=JST))
    assert all(not w.startswith(ll.NAR_GAP_WARN) for w in la.warnings)  # 次の時間に消える


class FakeProc:
    def __init__(self, name, args, logfile, rc=0):
        self.name, self.args, self.rc, self.pid = name, args, rc, 99999

    def poll(self):
        return self.rc


def _launcher(tmp_path, monkeypatch, now, cmdlines=(), rcs=None):
    monkeypatch.setattr(ll, "DIR", tmp_path / "ll")
    monkeypatch.setattr(ll, "STATUS", tmp_path / "status.json")
    monkeypatch.setattr(ll, "BLOCKED", tmp_path / "blocked")
    monkeypatch.setattr(ll, "STOP", tmp_path / "stop")
    monkeypatch.setattr(ll, "LOGS", tmp_path)
    monkeypatch.setattr(ll, "BATCH_LOCK", tmp_path / "weekend_batch.lock")
    monkeypatch.setattr(ll, "CHILD_LOCKS", [tmp_path / "odds_capture.lock"])
    monkeypatch.setattr(ll, "TRAINING_DIR", tmp_path / "training")
    monkeypatch.setattr(ll, "KEIBA_DB", tmp_path / "keiba.db")  # 逃した一括処理の確認(無ければ探さない)
    monkeypatch.setattr(ll, "nar_ok_rows", lambda day, db=None: 10)
    spawned = []
    rcs = rcs or {}

    def spawn(name, args, logfile):
        spawned.append(name)
        return FakeProc(name, args, logfile, rcs.get(name, 0))
    clock = {"t": now}
    la = ll.Launcher(clock=lambda: clock["t"], spawn=spawn, cmdlines=lambda: None if cmdlines is None else list(cmdlines),
                     build_site=False, port_check=lambda: False, worktree_check=lambda: [], pin_check=lambda: [])
    return la, spawned, clock


def _training(tmp_path, state, start="2026-10-10"):
    d = tmp_path / "training"
    d.mkdir(exist_ok=True)
    (d / "status.json").write_text(json.dumps({"state": state, "reason": "x"}), encoding="utf-8")  # 実物と同じ形(キーは state)
    if start:
        (d / "fetch_log.jsonl").write_text(json.dumps({"type": "launcher_start", "trial_start": start}) + "\n", encoding="utf-8")


def test_launcher_does_not_restart_odds_capture(tmp_path, monkeypatch):
    la, spawned, _ = _launcher(tmp_path, monkeypatch, datetime(2026, 10, 17, 7, 1, tzinfo=JST))
    (tmp_path / "odds_capture.log").write_text("2026-10-17 07:00 開始 run 2026-10-17\n", encoding="utf-8")
    la.st = ll.DayState("2026-10-17", tmp_path / "ll" / "state.json", {"jra_races": 24})
    la.ensure_odds_capture()
    assert "odds_capture" not in spawned and la.st.get("odds_capture_checked")  # 自動では起動し直さない
    assert not la.st.get("odds_capture_started_at")


def test_launcher_training_rules(tmp_path, monkeypatch):
    _training(tmp_path, "stopped")
    la, spawned, _ = _launcher(tmp_path, monkeypatch, datetime(2026, 10, 17, 7, 1, tzinfo=JST))
    la.st = ll.DayState("2026-10-17", tmp_path / "ll" / "s1.json", {})
    la.ensure_training()
    assert "training" not in spawned and any("stopped" in w for w in la.warnings)  # stopped は起動しない
    _training(tmp_path, "running")
    la2, spawned2, _ = _launcher(tmp_path, monkeypatch, datetime(2026, 10, 17, 7, 1, tzinfo=JST),
                                 cmdlines=["pythonw.exe C:\\x\\scripts\\training\\trial_launcher.py --start 2026-10-10"])
    la2.st = ll.DayState("2026-10-17", tmp_path / "ll" / "s2.json", {})
    la2.ensure_training()
    assert "training" not in spawned2  # 既に動いている(部分一致)
    assert not la2.st.get("training_checked")  # 動いていた確認は回数に数えない(後で落ちたら同じ日に起動し直す)
    la2._cmd_cache = (la2.mono(), ["pythonw.exe C:\\x\\scripts\\live_launcher.py"])  # その後に落ちた
    la2.ensure_training()
    la2.training = None
    la2.ensure_training()
    assert spawned2.count("training") == 1  # 落ちた後に 1 回だけ起動し直す(1 日 1 回まで)
    la3, spawned3, _ = _launcher(tmp_path, monkeypatch, datetime(2026, 10, 17, 7, 1, tzinfo=JST), cmdlines=None)
    la3.st = ll.DayState("2026-10-17", tmp_path / "ll" / "s3.json", {})
    la3.ensure_training()
    assert "training" not in spawned3 and not la3.st.get("training_checked")  # 確かめられなければ起動しない(次の回に)
    la4, spawned4, _ = _launcher(tmp_path, monkeypatch, datetime(2026, 10, 17, 7, 1, tzinfo=JST))
    la4.st = ll.DayState("2026-10-17", tmp_path / "ll" / "s4.json", {})
    la4.ensure_training()
    la4.training = None
    la4.ensure_training()
    assert spawned4.count("training") == 1  # 1 日 1 回まで


def test_launcher_blocked_on_bot(tmp_path, monkeypatch):
    _training(tmp_path, "running")
    la, spawned, clock = _launcher(tmp_path, monkeypatch, datetime(2026, 10, 17, 10, 6, tzinfo=JST), rcs={"jra_pre": 2},
                                   cmdlines=["trial_launcher.py", "odds_capture.py"])
    monkeypatch.setattr(ll, "odds_capture_morning_done", lambda day, now, st: True)
    monkeypatch.setattr(ll.DayState, "load", classmethod(lambda cls, day, d=None: cls(day, tmp_path / "ll" / f"state_{day}.json",
                                                                                     {"jra_races": 24, "jra_morning_ok": True})))
    la.tick()  # jra_pre を開始
    la.tick()  # 終了コード 2 → 全体を止める
    assert (tmp_path / "blocked").exists()
    n = len(spawned)
    la.tick()
    assert len(spawned) == n  # 止めた後は何も起動しない
    assert "全体を止めている" in (tmp_path / "status.json").read_text(encoding="utf-8")


def test_weekend_batch_after_restart_when_t3_finished(tmp_path, monkeypatch):
    """起動し直した後(self.odds は無い)でも、T3 が動いていなければ 17:30 以降に夜の一括処理を動かす。"""
    _training(tmp_path, "running")
    la, spawned, clock = _launcher(tmp_path, monkeypatch, datetime(2026, 10, 17, 17, 40, tzinfo=JST), cmdlines=["trial_launcher.py"])
    monkeypatch.setattr(ll.DayState, "load", classmethod(lambda cls, day, d=None: cls(
        day, tmp_path / "ll" / f"state_{day}.json", {"jra_races": 24, "jra_morning_ok": True, "nar_predict_ok": True,
                                                     "odds_capture_checked": True, "odds_capture_started_at": "2026-10-17T07:00:00+09:00",
                                                     **{f"done:{n}:{k}": True for n, k in (("nar_pre", "17:40"), ("nar_bias", "17:30"),
                                                                                              ("jra_bias", "17:37"))}})))
    la.tick()
    assert "weekend_batch" in spawned
    la2, spawned2, _ = _launcher(tmp_path, monkeypatch, datetime(2026, 10, 17, 17, 40, tzinfo=JST),
                                 cmdlines=["trial_launcher.py", "odds_capture.py run"])
    la2.tick()
    assert "weekend_batch" not in spawned2  # T3 がまだ動いている


def test_finish_seq_writes_to_start_day(tmp_path, monkeypatch):
    la, spawned, clock = _launcher(tmp_path, monkeypatch, datetime(2026, 10, 17, 22, 50, tzinfo=JST))
    d1 = ll.DayState("2026-10-17", tmp_path / "ll" / "s17.json", {})
    la.st = ll.DayState("2026-10-18", tmp_path / "ll" / "s18.json", {})  # 日付が変わった後に終わった
    la.seq = ("weekend_batch", "once", FakeProc("weekend_batch", [], None), datetime(2026, 10, 17, 22, 50, tzinfo=JST), d1)
    la.finish_seq(0)
    assert d1.get("weekend_batch_done") and not la.st.get("weekend_batch_done")


def _batch_db(path, day, n_races, n_batch):
    conn = sqlite3.connect(path)
    storage.init_db(conn)
    for i in range(1, n_races + 1):
        rid = f"2026050{i % 2 + 4}01{i:02d}"[:12]
        storage.insert_race(conn, {"race_id": rid, "date": day, "race_name": "S", "surface": "芝", "head_count": 6})
        if i <= n_batch:
            conn.execute("INSERT INTO predictions (race_id, race_date, predicted_at, model_kind, is_primary, probs_json, pre_race_flag) "
                         "VALUES (?,?,?,?,?,?,?)", (rid, day, day + "T20:00:00+09:00", "a1:general", 1, "{}", "batch"))
    storage.insert_race(conn, {"race_id": "202644110101", "date": day, "race_name": "N", "surface": "ダ", "head_count": 6})  # 地方は数えない
    conn.commit()
    conn.close()


def test_missed_batch_day(tmp_path):
    """総点検 3 章 4: 状態に開催があって済みの印が無い日・状態の無い土日のうち、一括の予想がレースの数に足りない直近の日。"""
    d, db = tmp_path / "ll", tmp_path / "keiba.db"
    assert ll.missed_batch_day("2026-11-04", d, db) is None                      # DB が無ければ探さない
    _batch_db(db, "2026-11-01", 4, 4)
    d.mkdir()
    for day, data in (("2026-10-31", {"jra_races": 4, "weekend_batch_done": True}), ("2026-11-01", {"jra_races": 4}),
                      ("2026-11-02", {"jra_races": 0}), ("2026-11-03", {"jra_races": 0})):
        (d / f"state_{day}.json").write_text(json.dumps(data), encoding="utf-8")
    assert ll.missed_batch_day("2026-11-04", d, db) is None                      # 11/01 は印が無いが DB で揃っている
    _batch_db(db, "2026-11-01", 6, 0)                                            # 足りない
    assert ll.missed_batch_day("2026-11-04", d, db) == "2026-11-01"
    (d / "state_2026-11-01.json").write_text(json.dumps({"jra_races": 4, "weekend_batch_done": True}), encoding="utf-8")
    (d / "state_2026-10-31.json").unlink()                                       # 土曜に PC が一日止まっていた(状態なし・DB に無い)
    assert ll.missed_batch_day("2026-11-04", d, db) == "2026-10-31"
    assert ll.missed_batch_day("2026-10-05", d, db) == "2026-10-04"              # 確認期間の前(10/03 より前)は探さない
    assert ll.missed_batch_day("2026-10-03", d, db) is None


def test_batch_catchup_job_and_finish(tmp_path, monkeypatch):
    st = _st(tmp_path, jra_races=0, batch_catchup_for="2026-11-01")
    assert "batch_catchup" not in [j[0] for j in ll.due_jobs(datetime(2026, 11, 4, 21, 59, tzinfo=JST), st)]
    assert ("batch_catchup", ["scripts/weekend_batch.py", "2026-11-01"], "once") in ll.due_jobs(datetime(2026, 11, 4, 22, 5, tzinfo=JST), st)
    assert "batch_catchup" not in [j[0] for j in ll.due_jobs(datetime(2026, 11, 4, 22, 5, tzinfo=JST), _st(tmp_path, jra_races=24))]
    assert ll.action("batch_catchup", 1) == ll.DAY_STOP
    la, spawned, clock = _launcher(tmp_path, monkeypatch, datetime(2026, 11, 4, 22, 5, tzinfo=JST), cmdlines=[])
    _batch_db(tmp_path / "keiba.db", "2026-11-01", 3, 1)
    (tmp_path / "ll").mkdir(exist_ok=True)
    (tmp_path / "ll" / "state_2026-11-01.json").write_text(json.dumps({"jra_races": 3}), encoding="utf-8")
    (tmp_path / "ll" / "state_2026-10-31.json").write_text(json.dumps({"jra_races": 0}), encoding="utf-8")
    la.st =ll.DayState("2026-11-04", tmp_path / "ll" / "state_2026-11-04.json", {"jra_races": 0, "nar_predict_ok": True,
                                                                                  "training_checked": True, "odds_capture_checked": True})
    la.check_batch_catchup(datetime(2026, 11, 4, 21, 0, tzinfo=JST))
    assert "batch_catchup_for" not in la.st.data                                 # 22 時より前は探さない
    la.check_batch_catchup(datetime(2026, 11, 4, 22, 5, tzinfo=JST))
    assert la.st.get("batch_catchup_for") == "2026-11-01"
    la.seq = ("batch_catchup", "once", FakeProc("batch_catchup", [], None), datetime(2026, 11, 4, 22, 5, tzinfo=JST), la.st)
    la.finish_seq(0)
    assert ll.DayState.load("2026-11-01").get("weekend_batch_done") and la.st.get("done:batch_catchup:once")
    assert ll.missed_batch_day("2026-11-05") is None                             # 同じ日をもう探さない


def test_jra_races_empty_before_7_retries(tmp_path, monkeypatch):
    la, spawned, clock = _launcher(tmp_path, monkeypatch, datetime(2026, 10, 17, 6, 31, tzinfo=JST))
    st = ll.DayState("2026-10-17", tmp_path / "ll" / "s.json", {})
    la.st = st
    la.seq = ("jra_races", "once", FakeProc("jra_races", [], None), clock["t"], st)
    la.finish_seq(0)  # 一覧の記録が無い = 0 件
    assert st.get("jra_races") is None and st.get("retry_at:jra_races")  # 07:00 までは取り直す
    clock["t"] = datetime(2026, 10, 17, 7, 5, tzinfo=JST)
    la.seq = ("jra_races", "once", FakeProc("jra_races", [], None), clock["t"], st)
    la.finish_seq(0)
    assert st.get("jra_races") == 0


def test_jra_pre_failure_does_not_block_other_races(tmp_path, monkeypatch):
    la, spawned, clock = _launcher(tmp_path, monkeypatch, datetime(2026, 10, 17, 10, 5, tzinfo=JST))
    st = ll.DayState("2026-10-17", tmp_path / "ll" / "s.json", {})
    la.st = st
    la.seq = ("jra_pre", "10:05", FakeProc("jra_pre", [], None, rc=1), clock["t"], st)
    la.finish_seq(1)
    # 次の 5 分の刻みで取り直す(15 秒後にまた起きない。phase250 R3)。回数に数えず、その日も止めない
    assert st.get("retry_at:jra_pre") == "2026-10-17T10:10:00+09:00" and not st.get("tries:jra_pre") and not st.get("day_stopped")
    assert "jra_pre" in [j[0] for j in ll.due_jobs(datetime(2026, 10, 17, 10, 10, 5, tzinfo=JST), ll.DayState("2026-10-17", st.path, {**st.data, "jra_races": 24}))]


def test_stale_locks(tmp_path, monkeypatch):
    p = tmp_path / "odds_capture.lock"
    p.write_text(json.dumps({"pid": 999999}), encoding="utf-8")
    q = tmp_path / "weekend_batch.lock"
    q.write_text("", encoding="utf-8")
    import os
    os.utime(q, (0, 0))
    monkeypatch.setattr(ll, "CHILD_LOCKS", [p, q])
    monkeypatch.setattr(ll, "pid_alive", lambda pid: False)
    w = ll.stale_locks(False)
    assert len(w) == 2 and p.exists() and q.exists()  # 知らせるだけで消さない
    assert len(ll.stale_locks(True)) == 1  # 順番の子が動いている間は、PID の無い lock は言わない


@pytest.mark.skipif(sys.platform != "win32", reason="msvcrt は Windows だけ")
def test_single_instance_rejects_second(tmp_path):
    lock, pid = tmp_path / "x.lock", tmp_path / "x.pid"
    lock.write_bytes(b"x" * 33)  # 前の内容が残っていても
    h1 = ll.single_instance(lock, pid)
    assert h1 is not None
    assert ll.single_instance(lock, pid) is None
    h1.close()
    h3 = ll.single_instance(lock, pid)
    assert h3 is not None
    h3.close()


def test_jra_live_never_calls_jra_official(tmp_path, monkeypatch):
    """自動の予想のオッズの取得は netkeiba だけ(fetch_best_odds・JRA 公式を呼ぶと失敗する)。"""
    import keiba_ai.odds_fetcher as of
    from keiba_ai import jra_odds
    monkeypatch.setattr(of, "fetch_best_odds", lambda *a, **k: (_ for _ in ()).throw(AssertionError("fetch_best_odds")))
    monkeypatch.setattr(jra_odds, "fetch_jra_snapshot", lambda *a, **k: (_ for _ in ()).throw(AssertionError("JRA")))
    called = []
    monkeypatch.setattr(of, "fetch_odds_snapshot", lambda rid, **k: called.append(rid) or SimpleNamespace(
        status=OddsStatus.INTERIM, source="netkeiba", reason=None, odds_as_of=None))
    monkeypatch.setattr(jl, "record_shadow", lambda *a, **k: None)
    monkeypatch.setattr(jl, "META_DIR", tmp_path / "meta")  # 出馬表の事実は一時フォルダに(phase74)

    def predict(rid, fetcher, cache, conn, **kw):
        snap = kw["odds_fetcher"](rid)
        return {"race": {"date": "2026-10-17"}}, SimpleNamespace(shutuba_html="<div>10:00発走</div>", odds_snapshots=[snap],
                                                                  finish=object(), notices=[])
    rec = jl.predict_and_record("202605040101", "2026-10-17", "pre30", None, None, None, None, jl.Budget("2026-10-17", log_dir=tmp_path),
                                now_fn=lambda: datetime(2026, 10, 17, 9, 40, tzinfo=JST), predict=predict,
                                record=lambda *a, **k: 1)
    assert rec["result"] == "recorded" and called == ["202605040101"]


def test_jra_fail_streak(tmp_path):
    for r in ("recorded", "failed", "failed"):
        jl.write_journal("2026-10-17", {"race_id": "x", "result": r}, tmp_path)
    assert jl.fail_streak("2026-10-17", tmp_path) == 2


def test_prev_day_missing(tmp_path):
    d = tmp_path / "jl"
    d.mkdir()
    (d / "races_2026-10-12.json").write_text(json.dumps(["202605040101", "202605040102"]), encoding="utf-8")
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    storage.insert_race(conn, {"race_id": "202605040101", "date": "2026-10-12"})
    storage.insert_entry(conn, {"race_id": "202605040101", "horse_id": "h", "horse_number": 1, "finish_position": 1})
    assert "1/2" in tbf.prev_day_missing("2026-10-17", conn, d)
    storage.insert_race(conn, {"race_id": "202605040102", "date": "2026-10-12"})
    storage.insert_entry(conn, {"race_id": "202605040102", "horse_id": "h2", "horse_number": 1, "finish_position": 1})
    assert tbf.prev_day_missing("2026-10-17", conn, d) is None


def test_site_nar_pre_check_wording(tmp_path):
    for rec in ({"race_id": "r", "result": "inserted", "input_changed": False},):
        npre.write_journal("2026-10-11", rec, tmp_path)
    assert "予想の版が朝と違う" in site_nar.pre_check("r", "2026-10-11", tmp_path)

def test_long_run_warning_cleared_after_finish(tmp_path, monkeypatch):
    _training(tmp_path, "running")
    now = datetime(2026, 10, 17, 7, 45, tzinfo=JST)
    la, _spawned, clock = _launcher(tmp_path, monkeypatch, now)
    la.st = ll.DayState("2026-10-17", tmp_path / "ll" / "sw.json", {})
    proc = FakeProc("jra_morning", [], None, None)
    la.seq = ("jra_morning", "jra_morning", proc, datetime(2026, 10, 17, 7, 30, tzinfo=JST), la.st)
    la.tick()
    assert any("jra_morning が 10 分を超えて" in w for w in la.warnings)          # 動いている間は出す
    proc.rc = 0
    clock["t"] = datetime(2026, 10, 17, 7, 50, tzinfo=JST)
    la.tick()
    assert not any("jra_morning が 10 分を超えて" in w for w in la.warnings)      # 終わったら消す(2026-10-18)
