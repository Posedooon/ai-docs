"""phase239 計画を書く係(scripts/plan_up_wide.py)。偽の置き場・偽の予想・meta・DB だけ。IPATGO・DPAPI・本物の data/ipat は触らない。"""

import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import ipat_auto as a  # noqa: E402
import ipat_buy as m  # noqa: E402
import plan_up_wide as w  # noqa: E402
import site_fade  # noqa: E402

DAY = "2026-11-08"
PREV = "2026-10-18"
R1, R2, R3, R4 = "202605050201", "202605050202", "202605050203", "202605050204"
NOW = datetime(2026, 11, 8, 8, 15, tzinfo=m.JST)


def _mk_db(path: Path):
    c = sqlite3.connect(path)
    c.executescript("""
    create table races (race_id text primary key, date text);
    create table entries (race_id text, horse_id text, horse_number int, finish_position int, final_3f real, primary key (race_id, horse_number));
    create table payouts (race_id text, bet_type text, combination text, payout_yen int, popularity_rank int, primary key (race_id, bet_type, combination));
    create table predictions (prediction_id integer primary key autoincrement, race_id text, race_date text, is_primary int, probs_json text, scratched_json text,
                              model_kind text default 'a1:general');
    """)
    return c


def _prev_race(c, rid, rows):
    """rows = [(horse_id, 着順, 上がり)]。前走の 1 レース。"""
    c.execute("insert into races values (?, ?)", (rid, PREV))
    for i, (h, fin, f3) in enumerate(rows, 1):
        c.execute("insert into entries values (?, ?, ?, ?, ?)", (rid, h, i, fin, f3))


@pytest.fixture
def env(tmp_path, monkeypatch):
    d = tmp_path / "ipat"
    monkeypatch.setattr(m, "DIR", d)
    monkeypatch.setattr(m, "STOP", d / "STOP")
    monkeypatch.setattr(m, "LOCK", d / "ipat.lock")
    cfg = tmp_path / "ipat.json"
    cfg.write_text(json.dumps({"bet_max": 1000, "race_max": 3000, "day_max": 30000, "auto": {"bet_max": 100}}), encoding="utf-8")
    monkeypatch.setattr(m, "CONFIG", cfg)
    db = tmp_path / "k.db"
    c = _mk_db(db)
    # 前走: 馬 h1〜h3 は 3着内で上がり 3 位以内(札)、h4 は 3着内だが上がり 4 位、h5 は 5 着、h6 は前走なし
    _prev_race(c, "P1", [("h1", 1, 34.0), ("h2", 2, 34.1), ("h3", 3, 34.2), ("h4", 4, 35.5), ("x1", 5, 35.0)])
    # h4 は別の前走で 3 着・上がり 4 位
    _prev_race(c, "P2", [("h4", 3, 35.0), ("y1", 1, 34.0), ("y2", 2, 34.1), ("y3", 4, 34.2), ("h7", 2, 34.3)])
    # h8・h9: 札(P3)
    _prev_race(c, "P3", [("h8", 1, 34.0), ("h9", 3, 34.1), ("z1", 2, 35.5), ("h5", 5, 33.0)])
    c.commit()
    log = tmp_path / "log"
    meta = log / "meta"
    meta.mkdir(parents=True)
    monkeypatch.setattr(w, "DBS", [db])
    monkeypatch.setattr(w, "PRED_DB", db)

    def pred(rid, horses, scratched=(), top=None, kind="a1:general", primary=None):
        """◎(win が最大)は top、無ければ並びの最後の馬。kind は予想の種類(phase267)、primary は既定で予想1 だけ 1。"""
        top = top or horses[-1]
        primary = (1 if kind == "a1:general" else 0) if primary is None else primary
        probs = {h: {"name": f"n{h}", "win": 0.5 if h == top else 0.1} for h in horses}
        c.execute("insert into predictions (race_id, race_date, is_primary, probs_json, scratched_json, model_kind) values (?, ?, ?, ?, ?, ?)",
                  (rid, DAY, primary, json.dumps(probs), json.dumps([f"n{h}(結果)" for h in scratched]), kind))
        c.commit()

    def write_meta(rid, horses, head=None, drop=()):
        hs = [{"name": f"n{h}", "num": i} for i, h in enumerate(horses, 1) if h not in drop]
        (meta / f"{rid}.json").write_text(json.dumps({"race_id": rid, "race": {"head_count": head or len(horses)}, "horses": hs}),
                                          encoding="utf-8")

    return {"d": d, "c": c, "db": db, "log": log, "meta": meta, "pred": pred, "write_meta": write_meta}


def _races(env, rids, posts=None):
    (env["log"] / f"races_{DAY}.json").write_text(json.dumps(rids), encoding="utf-8")
    if posts:
        (env["log"] / f"posts_{DAY}.json").write_text(json.dumps(posts), encoding="utf-8")


def _kw(env):
    return {"log_dir": env["log"], "meta_dir": env["meta"]}


def _plan_rows():
    live, _ = a.read_plan(DAY)
    return live


def test_up_good_same_as_site():
    # 判定は site_fade.up_good をそのまま使う(前走 3着内かつ上がり 3 位以内)
    assert w.site_fade.up_good is site_fade.up_good
    assert site_fade.up_good(3, 3) is True and site_fade.up_good(3, 4) is False and site_fade.up_good(4, 1) is None


def test_three_tagged_writes_three_wide_lines(env):
    env["pred"](R1, ["h1", "h2", "h3", "h5", "h6"])
    env["write_meta"](R1, ["h1", "h2", "h3", "h5", "h6"])
    _races(env, [R1], {R1: f"{DAY}T10:05:00+09:00"})
    out = w.plan(DAY, now=lambda: NOW, **_kw(env))
    rows = _plan_rows()
    assert out["written"] == 3 and out["eligible"] == 1 and out["chosen"] == 1
    assert sorted(tuple(r["numbers"]) for r in rows) == [(1, 2), (1, 3), (2, 3)]
    assert all(r["bet_type"] == "WIDE" and r["amount"] == 100 and r["strategy"] == "up_wide3" for r in rows)
    assert all(r["post"] == f"{DAY}T10:05:00+09:00" for r in rows)
    # 件数のファイルに組番・額が無い
    txt = w.counts_path(DAY).read_text(encoding="utf-8")
    assert '"numbers"' not in txt and "amount" not in txt and "[1, 2]" not in txt and json.loads(txt)["written"] == 3


def test_two_or_four_tagged_not_written(env):
    env["pred"](R1, ["h1", "h2", "h5"])  # 札 2 頭
    env["write_meta"](R1, ["h1", "h2", "h5"])
    env["pred"](R2, ["h1", "h2", "h3", "h8", "h5"])  # 札 4 頭(◎ h5 は札でない)
    env["write_meta"](R2, ["h1", "h2", "h3", "h8", "h5"])
    _races(env, [R1, R2])
    out = w.plan(DAY, now=lambda: NOW, **_kw(env))
    assert out["written"] == 0 and out["eligible"] == 0 and _plan_rows() == []


def test_axis_flow_when_top_is_tagged(env):
    # ◎ h1 が札 → 札の頭数を問わず ◎ → 他の札へ流し(up_axis)。4 頭なら 3 点、2 頭なら 1 点、3 頭でも BOX でなく流し 2 点
    env["pred"](R1, ["h1", "h2", "h3", "h8", "h5"], top="h1")
    env["write_meta"](R1, ["h1", "h2", "h3", "h8", "h5"])
    env["pred"](R2, ["h5", "h1", "h2"], top="h1")
    env["write_meta"](R2, ["h5", "h1", "h2"])
    env["pred"](R3, ["h1", "h2", "h3", "h5"], top="h1")
    env["write_meta"](R3, ["h1", "h2", "h3", "h5"])
    _races(env, [R1, R2, R3])
    out = w.plan(DAY, now=lambda: NOW, **_kw(env))
    rows = _plan_rows()
    assert out["eligible"] == 3 and out["axis_races"] == 3 and out["written"] == 6
    assert w.plan(DAY, now=lambda: NOW, **_kw(env))["other_rows"] == 0  # 自分の 2 つの戦略の行は「他の戦略」に数えない
    assert sorted((r["race_id"], tuple(r["numbers"])) for r in rows) == [(R1, (1, 2)), (R1, (1, 3)), (R1, (1, 4)), (R2, (2, 3)),
                                                                          (R3, (1, 2)), (R3, (1, 3))]
    assert all(r["strategy"] == "up_axis" for r in rows)


def test_more_than_five_tagged_not_bought():
    assert w.bets_for([1, 2, 3, 4, 5], 1) == ("up_axis", [(1, 2), (1, 3), (1, 4), (1, 5)])
    assert w.bets_for([1, 2, 3, 4, 5, 6], 1) is None
    assert w.bets_for([1, 2, 3, 4, 5, 6], None) is None and w.bets_for([1, 2, 3], None) == ("up_wide3", [(1, 2), (1, 3), (2, 3)])


def test_axis_fixed_to_morning_prediction_and_scratched_axis(env):
    # 朝の予想の ◎ h5(札でない)→ 3 頭 BOX。後の予想で ◎ が h1 に変わっても買い目は動かさない
    env["pred"](R1, ["h1", "h2", "h3", "h5"], top="h5")
    env["write_meta"](R1, ["h1", "h2", "h3", "h5"])
    _races(env, [R1])
    w.plan(DAY, now=lambda: NOW, **_kw(env))
    env["pred"](R1, ["h1", "h2", "h3", "h5"], top="h1")
    out = w.plan(DAY, now=lambda: NOW, **_kw(env))
    assert out["dropped"] == 0 and out["skipped"] == 3 and all(r["strategy"] == "up_wide3" for r in _plan_rows())
    # ◎ が取消 → ◎ なし。残り 3 頭なら BOX
    env["pred"](R2, ["h1", "h2", "h3", "h8"], top="h8", scratched=["h8"])
    env["write_meta"](R2, ["h1", "h2", "h3", "h8"])
    _races(env, [R1, R2])
    out = w.plan(DAY, now=lambda: NOW, **_kw(env))
    assert out["axis_races"] == 0 and len([r for r in _plan_rows() if r["race_id"] == R2]) == 3


def test_axis_reads_v2_from_switch_day(env, monkeypatch):
    # phase267: AXIS_V2_FROM からは ◎ = 予想2 の朝の版。前の日は予想1。馬の一覧と取消は予想1 のまま
    env["pred"](R1, ["h1", "h2", "h3", "h5"], top="h1")  # 予想1 の ◎ h1(札)
    env["pred"](R1, ["h1", "h2", "h3", "h5"], top="h2", kind="v2")  # 予想2 の ◎ h2(札)
    env["write_meta"](R1, ["h1", "h2", "h3", "h5"])
    _races(env, [R1])
    assert w.axis_model(DAY) == "a1:general"  # 本番の定数(11/14)より前の日
    out = w.plan(DAY, dry=True, now=lambda: NOW, **_kw(env))
    assert out["axis_model"] == "a1:general" and out["no_axis"] == 0 and out["axis_races"] == 1
    assert w.select_races(DAY, now=NOW, **_kw(env))["eligible"][R1] == ("up_axis", [(1, 2), (1, 3)])
    monkeypatch.setattr(w, "AXIS_V2_FROM", DAY)
    out = w.plan(DAY, now=lambda: NOW, **_kw(env))
    assert out["axis_model"] == "v2" and out["no_axis"] == 0
    assert sorted(tuple(r["numbers"]) for r in _plan_rows()) == [(1, 2), (2, 3)] and all(r["strategy"] == "up_axis" for r in _plan_rows())
    assert json.loads(w.counts_path(DAY).read_text(encoding="utf-8"))["axis_model"] == "v2"


def test_axis_v2_missing_or_not_in_list_is_no_axis(env, monkeypatch):
    monkeypatch.setattr(w, "AXIS_V2_FROM", DAY)
    # 予想2 が無いレース → ◎ なし(予想1 に戻さない)→ 札 3 頭の BOX
    env["pred"](R1, ["h1", "h2", "h3", "h5"], top="h1")
    env["write_meta"](R1, ["h1", "h2", "h3", "h5"])
    # 予想2 の ◎ が予想1 の一覧で取消 → ◎ なし
    env["pred"](R2, ["h1", "h2", "h3", "h8"], top="h1", scratched=["h8"])
    env["pred"](R2, ["h1", "h2", "h3", "h8"], top="h8", kind="v2")
    env["write_meta"](R2, ["h1", "h2", "h3", "h8"])
    _races(env, [R1, R2])
    sel = w.select_races(DAY, now=NOW, **_kw(env))
    assert sel["no_axis"] == 2 and sel["axis_model"] == "v2"
    assert sel["eligible"][R1][0] == "up_wide3" and sel["eligible"][R2][0] == "up_wide3"


def test_axis_v2_by_model_kind_even_if_primary_flag_moves(env, monkeypatch):
    # レビュー 1: 予想2 は model_kind だけで引く。予想2 の行の is_primary が 1 でも、予想1 の行があっても予想2 の ◎
    monkeypatch.setattr(w, "AXIS_V2_FROM", DAY)
    env["pred"](R1, ["h1", "h2", "h3", "h5"], top="h1")
    env["pred"](R1, ["h1", "h2", "h3", "h5"], top="h3", kind="v2", primary=1)
    assert w.morning_top(env["c"], DAY) == {R1: "h3"}
    monkeypatch.setattr(w, "AXIS_V2_FROM", "2099-01-01")
    assert w.morning_top(env["c"], DAY) == {R1: "h1"}  # 前の日の規則は予想1(primary の最初の行)


def test_scratched_excluded_from_count(env):
    # 札 4 頭のうち 1 頭が取消 → 3 頭で条件に入る。取消の馬は買い目に入らない
    env["pred"](R1, ["h1", "h2", "h3", "h8"], scratched=["h8"])
    env["write_meta"](R1, ["h1", "h2", "h3", "h8"])
    _races(env, [R1])
    out = w.plan(DAY, now=lambda: NOW, **_kw(env))
    assert out["written"] == 3 and all(4 not in r["numbers"] for r in _plan_rows())


def test_max_races_in_post_order_and_unknown_post_last(env):
    rids = [f"2026050502{i:02d}" for i in range(1, 5)]
    posts = {rids[0]: f"{DAY}T12:00:00+09:00", rids[1]: f"{DAY}T09:50:00+09:00", rids[3]: f"{DAY}T10:30:00+09:00"}  # rids[2] は発走不明
    for rid in rids:
        env["pred"](rid, ["h1", "h2", "h3", "h5"])
        env["write_meta"](rid, ["h1", "h2", "h3", "h5"])
    _races(env, rids, posts)
    out = w.plan(DAY, max_races=2, now=lambda: NOW, **_kw(env))
    assert out["eligible"] == 4 and out["chosen"] == 2 and out["written"] == 6
    assert {r["race_id"] for r in _plan_rows()} == {rids[1], rids[3]}  # 発走の早い 2 つ。不明は後ろ


def test_rerun_no_duplicates_and_keeps_existing_first(env):
    env["pred"](R1, ["h1", "h2", "h3", "h5"])
    env["write_meta"](R1, ["h1", "h2", "h3", "h5"])
    _races(env, [R1], {R1: f"{DAY}T12:00:00+09:00"})
    w.plan(DAY, max_races=1, now=lambda: NOW, **_kw(env))
    # 後から発走の早いレースが条件に入っても、既に計画にあるレースを先に残す
    env["pred"](R2, ["h8", "h9", "h1", "h5"])
    env["write_meta"](R2, ["h8", "h9", "h1", "h5"])
    _races(env, [R1, R2], {R1: f"{DAY}T12:00:00+09:00", R2: f"{DAY}T09:50:00+09:00"})
    out = w.plan(DAY, max_races=1, now=lambda: NOW, **_kw(env))
    assert out["written"] == 0 and out["skipped"] == 3 and out["dropped"] == 0
    assert {r["race_id"] for r in _plan_rows()} == {R1} and len(_plan_rows()) == 3


def test_drop_own_rows_when_race_no_longer_qualifies_and_keep_others(env):
    env["pred"](R1, ["h1", "h2", "h3", "h5"])
    env["write_meta"](R1, ["h1", "h2", "h3", "h5"])
    _races(env, [R1])
    w.plan(DAY, now=lambda: NOW, **_kw(env))
    a.add_plan(DAY, R1, "TANSYO", [5], 100, strategy="manual", now=lambda: NOW)  # 他の戦略の行
    # h3 が取消 → 札 2 頭 → 自分の 3 行だけ drop
    env["pred"](R1, ["h1", "h2", "h3", "h5"], scratched=["h3"])
    out = w.plan(DAY, now=lambda: NOW, **_kw(env))
    assert out["dropped"] == 3 and out["written"] == 0 and out["other_rows"] == 1
    rows = _plan_rows()
    assert len(rows) == 1 and rows[0]["strategy"] == "manual"


def test_missing_or_mismatched_numbers_not_written(env):
    env["pred"](R1, ["h1", "h2", "h3", "h5"])
    env["write_meta"](R1, ["h1", "h2", "h3", "h5"], drop=["h5"])  # 1 頭 meta に無い(頭数も合わない)
    env["pred"](R2, ["h1", "h2", "h3", "h5"])
    env["write_meta"](R2, ["h1", "h2", "h3", "h5"], head=5)  # 頭数が合わない
    env["pred"](R3, ["h1", "h2", "h3", "h5"])  # meta 自体が無い
    _races(env, [R1, R2, R3])
    out = w.plan(DAY, now=lambda: NOW, **_kw(env))
    assert out["written"] == 0 and out["no_numbers"] == 3 and _plan_rows() == []


def test_dry_writes_nothing(env):
    env["pred"](R1, ["h1", "h2", "h3", "h5"])
    env["write_meta"](R1, ["h1", "h2", "h3", "h5"])
    _races(env, [R1])
    out = w.plan(DAY, dry=True, now=lambda: NOW, **_kw(env))
    assert out["written"] == 3 and out["dry"] is True
    assert _plan_rows() == [] and not w.counts_path(DAY).exists() and not a.plan_path(DAY).exists()


def test_past_or_imminent_race_not_written_and_own_rows_dropped(env):
    # 送る時刻(発走 − 300 秒)を過ぎたレースは条件から外す。先に書いてあった自分の行は drop
    env["pred"](R1, ["h1", "h2", "h3", "h5"])
    env["write_meta"](R1, ["h1", "h2", "h3", "h5"])
    env["pred"](R2, ["h8", "h9", "h1", "h5"])
    env["write_meta"](R2, ["h8", "h9", "h1", "h5"])
    _races(env, [R1, R2], {R1: f"{DAY}T11:05:00+09:00", R2: f"{DAY}T15:05:00+09:00"})
    w.plan(DAY, now=lambda: NOW, **_kw(env))  # 08:15: 両方書く
    assert len(_plan_rows()) == 6
    later = datetime(2026, 11, 8, 13, 26, tzinfo=m.JST)
    out = w.plan(DAY, now=lambda: later, **_kw(env))
    assert out["eligible"] == 1 and out["dropped"] == 3 and out["written"] == 0 and out["skipped"] == 3
    assert {r["race_id"] for r in _plan_rows()} == {R2}
    # 発走 4 分前(窓の中)も書かない
    at_1101 = datetime(2026, 11, 8, 11, 1, tzinfo=m.JST)
    assert w._past(f"{DAY}T11:05:00+09:00", at_1101) is True and w._past(f"{DAY}T11:05:00+09:00", datetime(2026, 11, 8, 10, 59, tzinfo=m.JST)) is False


def test_rows_kept_during_send_window(env):
    """係が送る窓(送る時刻から 2 分)の中のレースの行を消すように戻ったら落ちる(11/21 京都 2R、係が送る 1 秒前に消した)。"""
    env["pred"](R1, ["h1", "h2", "h3", "h5"])
    env["write_meta"](R1, ["h1", "h2", "h3", "h5"])
    _races(env, [R1], {R1: f"{DAY}T11:05:00+09:00"})
    w.plan(DAY, now=lambda: NOW, **_kw(env))
    assert len(_plan_rows()) == 3
    out = w.plan(DAY, now=lambda: datetime(2026, 11, 8, 11, 0, 2, tzinfo=m.JST), **_kw(env))  # 送る時刻の 2 秒後
    assert out["dropped"] == 0 and len(_plan_rows()) == 3
    out = w.plan(DAY, now=lambda: datetime(2026, 11, 8, 11, 2, 1, tzinfo=m.JST), **_kw(env))  # 窓が閉じた後は消す
    assert out["dropped"] == 3 and _plan_rows() == []


def test_no_races_file_does_nothing(env):
    out = w.plan(DAY, now=lambda: NOW, **_kw(env))
    assert out["seen"] == 0 and out["written"] == 0 and _plan_rows() == []


def test_prev_run_strictly_before_day_and_with_finish(env):
    c = env["c"]
    # 当日の走(結果が先に入った)と着順の無い走は前走にしない
    c.execute("insert into races values ('T1', ?)", (DAY,))
    c.execute("insert into entries values ('T1', 'h1', 1, 1, 33.0)")
    c.execute("insert into races values ('T0', '2026-10-25')")
    c.execute("insert into entries values ('T0', 'h1', 1, NULL, NULL)")
    c.commit()
    prev = w.prev_runs(w._conns([env["db"]]), ["h1", "h6"], DAY)
    assert prev == {"h1": ("P1", 1)}


def test_report_counts_cost_return_refund(env):
    c = env["c"]
    c.execute("insert into races values (?, ?)", (R1, DAY))
    for n, fin in ((1, 1), (2, 2), (3, None), (4, 5)):
        c.execute("insert into entries values (?, ?, ?, ?, ?)", (R1, f"h{n}", n, fin, 34.0))
    c.execute("insert into payouts values (?, 'ワイド', '1-2', 450, 1)", (R1,))
    c.commit()
    for combo in ("01-02", "01-03", "02-03"):
        key = f"{DAY}|{R1}|WIDE|{combo}|up_wide3"
        m.append(DAY, {"at": "x", "key": key, "race_id": R1, "strategy": "up_wide3", "kind": "intent", "live": True, "amount": 100, "line": "L"})
        m.append(DAY, {"at": "x", "key": key, "race_id": R1, "strategy": "up_wide3", "kind": "result", "live": True, "status": "ok"})
    m.append(DAY, {"at": "x", "key": f"{DAY}|{R2}|WIDE|01-02|up_wide3", "race_id": R2, "strategy": "up_wide3", "kind": "refused",
                   "reason": "after_arm", "live": True})
    m.append(DAY, {"at": "x", "key": f"{DAY}|{R1}|TANSYO|05|manual", "race_id": R1, "strategy": "manual", "kind": "intent", "live": True,
                   "amount": 100, "line": "L"})
    k4 = f"{DAY}|{R2}|WIDE|01-03|up_wide3"  # 買えたか分からない点(phase243): 分母に入れず別の列
    m.append(DAY, {"at": "x", "key": k4, "race_id": R2, "strategy": "up_wide3", "kind": "intent", "live": True, "amount": 100, "line": "L"})
    m.append(DAY, {"at": "x", "key": k4, "race_id": R2, "strategy": "up_wide3", "kind": "result", "live": True, "status": "unknown", "rc": 1})
    out = w.report(DAY, DAY, conns=w._conns([env["db"]]))
    # 1-2 的中 450 円、1-3・2-3 は 3 番が取消(着順なし)→ 返還 100 円ずつ。manual の行は数えない
    assert out["points"] == 3 and out["cost"] == 300 and out["return"] == 650 and out["hits"] == 1 and out["refunds"] == 2
    assert out["refused"] == 1 and out["races"] == 1 and out["roi_pct"] == 216.7
    assert out["unknown"] == 1 and out["unknown_cost"] == 100 and out["by_strategy"]["up_wide3"]["unknown"] == 1
