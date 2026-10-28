"""phase150 H106(勘 K1)の前向きの記録の部品のテスト。合成の入力だけ、本物の DB は読まない。"""

import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import k1_forward as k1  # noqa: E402

T = "202644111001"  # 対象のレース(大井)
NOW = lambda: datetime(2026, 10, 29, 9, 0, tzinfo=k1.JST)  # noqa: E731


def _db():
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE races (race_id TEXT PRIMARY KEY, date TEXT)")
    c.execute("CREATE TABLE entries (race_id TEXT, horse_id TEXT, horse_number INTEGER, finish_position INTEGER, margin TEXT, win_odds REAL)")
    c.execute("CREATE TABLE payouts (race_id TEXT, bet_type TEXT, combination TEXT, payout_yen INTEGER)")
    return c


def _race(c, rid, d, rows):
    """rows = [(horse_id, 馬番, 着順, 着差, 単勝)]"""
    c.execute("INSERT INTO races VALUES (?, ?)", (rid, d))
    c.executemany("INSERT INTO entries VALUES (?, ?, ?, ?, ?, ?)", [(rid, *r) for r in rows])


def test_lengths():
    assert k1.lengths("3") == 3.0 and k1.lengths("2.1/2") == 2.5 and k1.lengths("クビ") == 0.3
    assert k1.lengths("大差") == 10.0 and k1.lengths("大") == 10.0 and k1.lengths(None) is None


def test_prev_big_win():
    c = _db()
    _race(c, "202644110101", "2026-11-01", [("a", 1, 1, None, 1.8), ("b", 2, 2, "3", 5.0), ("z", 3, 3, "1", 9.0)])
    assert k1.prev_big_win(c, "a", "2026-11-10")
    assert not k1.prev_big_win(c, "a", "2026-11-01")  # 同じ日は前走に数えない
    assert not k1.prev_big_win(c, "b", "2026-11-10")  # 2 着
    assert not k1.prev_big_win(c, None, "2026-11-10")
    c.execute("UPDATE entries SET margin = '2.1/2' WHERE horse_id = 'b'")
    assert not k1.prev_big_win(c, "a", "2026-11-10")  # 3 馬身に届かない
    c.execute("UPDATE entries SET margin = '大差' WHERE horse_id = 'b'")
    assert k1.prev_big_win(c, "a", "2026-11-10")
    _race(c, "202644110501", "2026-11-05", [("a", 1, None, None, None), ("y", 2, 1, None, 3.0)])  # 取消は前走にしない
    assert k1.prev_big_win(c, "a", "2026-11-10")
    _race(c, "202644110701", "2026-11-07", [("a", 4, 4, "1", 2.0), ("y", 1, 1, None, 3.0), ("w", 2, 2, "5", 4.0)])  # 直前が 4 着
    assert not k1.prev_big_win(c, "a", "2026-11-10")
    assert k1.prev_big_win(c, "y", "2026-11-10")  # y の直前は 11-07 の 5 馬身差の勝ち
    _race(c, "202644110801", "2026-11-08", [("p", 1, 1, None, 2.0), ("q", 2, 1, None, 2.0), ("s", 3, 3, "4", 9.0)])  # 同着
    assert not k1.prev_big_win(c, "p", "2026-11-10")


def test_s3_of_strict_odds():
    c = _db()
    _race(c, "202644110101", "2026-11-01", [("a", 1, 1, None, 1.8), ("b", 2, 2, "4", 5.0)])
    _race(c, "202644110201", "2026-11-02", [("x", 1, 1, None, 1.8), ("y", 2, 2, "4", 5.0)])
    runners = [{"horse_id": "a", "horse_number": 3, "odds": 1.4}, {"horse_id": "x", "horse_number": 5, "odds": 1.5},
               {"horse_id": "b", "horse_number": 6, "odds": None}]
    assert [r["horse_id"] for r in k1.s3_of(c, runners, "2026-11-10")] == ["a"]  # 1.5 は含めない(< 1.5)


def test_pick_candidates():
    runners = [{"horse_number": n} for n in (1, 2, 3, 4)]
    assert k1.pick_candidates({1: 0.5, 2: 0.2, 3: 0.2, 4: 0.1}, runners, 1) == [2, 3]  # S3 を除き、同じ確率は馬番の小さい方
    assert k1.pick_candidates({1: 0.1, 2: 0.1, 3: 0.5, 4: 0.3}, runners, 3) == [4, 1]
    assert k1.pick_candidates({1: 0.5, 2: 0.2, 3: 0.2}, runners, 1) is None  # 確率の欠け
    assert k1.pick_candidates({1: 0.5, 2: 0.5}, runners[:2], 1) is None  # 候補が 2 頭に足りない


def test_group_of_and_months():
    assert k1.group_of("重") == k1.group_of("不良") == "heavy"
    assert k1.group_of("良") == k1.group_of("稍重") == "light"
    assert k1.group_of(None) is None and k1.group_of("稍") is None
    assert k1.month_periods("2026-10-30", "2027-01-15") == [("2026-10", ("2026-10-30", "2026-10-31")), ("2026-11", ("2026-11-01", "2026-11-30")),
                                                            ("2026-12", ("2026-12-01", "2026-12-31")), ("2027-01", ("2027-01-01", "2027-01-15"))]


def test_paper_bets_settle():
    from keiba_ai import user_bets as ub

    bets = k1.paper_bets(5, [2, 7])
    pays = [("ワイド", "2-5", 350), ("ワイド", "5-9", 200), ("ワイド", "2-9", 900), ("馬連", "2-5", 800), ("複勝", "2", 190), ("複勝", "5", 110)]
    w = ub.settle(bets["ワイド"][0], pays)
    assert w["settled"] and w["hit"] == 1 and w["payout_yen"] == 350 and w["cost"] == 200
    assert ub.settle(bets["馬連"][0], pays)["payout_yen"] == 800
    assert [ub.settle(b, pays)["payout_yen"] for b in bets["複勝"]] == [190, 0]  # 複勝は候補ごと
    assert ub.settle(bets["ワイド"][0], pays, {7})["refund_yen"] == 100  # 取消の相手は返還


def _target(c, finished: bool):
    _race(c, "202644110101", "2026-11-01", [("a", 1, 1, None, 1.8), ("b", 2, 2, "3", 5.0)])
    rows = [("a", 1, 1 if finished else None, None, 1.3 if finished else None), ("b", 2, 2 if finished else None, "1", 5.0 if finished else None),
            ("c", 3, 3 if finished else None, "1", 8.0 if finished else None), ("d", 4, 4 if finished else None, "2", 12.0 if finished else None)]
    _race(c, T, "2026-11-10", rows)


def _patch_snapshot(monkeypatch, cond="重"):
    runners = [{"horse_id": h, "horse_number": n, "odds": o} for h, n, o in (("a", 1, 1.3), ("b", 2, 5.0), ("c", 3, 8.0), ("d", 4, 12.0))]
    snap = {"fetched_at": "2026-11-10T14:40:00+09:00", "sha": "s", "race": {"surface": "ダート", "track_condition": cond, "distance_m": 1200},
            "runners": runners, "horses": [{"horse_number": r["horse_number"], "horse_id": r["horse_id"], "jockey_id": "j"} for r in runners]}
    monkeypatch.setattr(k1.fw, "post_times", lambda conn, period: {T: ("2026-11-10", "2026-11-10T15:00:00+09:00")})
    monkeypatch.setattr(k1, "snapshot_race", lambda conn, rid, pt: (snap, None))
    monkeypatch.setattr(k1.hana, "day_probs", lambda conn, races, d, nar, cfg: {T: {1: 0.4, 2: 0.1, 3: 0.3, 4: 0.2}})
    monkeypatch.setattr(k1, "market_probs", lambda runners, rid, d, m0, knots, calib: (
        {"a": 0.6, "b": 0.2, "c": 0.12, "d": 0.08}, {"a": 0.9, "b": 0.5, "c": 0.35, "d": 0.25}))


def _collect(c):
    return k1.collect(c, ("2026-11-10", "2026-11-10"), {}, (None, None, None))


def test_collect_record_and_ignores_target_results(monkeypatch):
    _patch_snapshot(monkeypatch)
    c1 = _db()
    _target(c1, finished=False)
    recs, reasons = _collect(c1)
    assert reasons == {} and len(recs) == 1
    r = recs[0]
    assert r["group"] == "heavy" and r["s3"]["number"] == 1 and [x["number"] for x in r["cands"]] == [3, 4]
    assert [x["p_top3"] for x in r["cands"]] == [0.35, 0.25]
    c2 = _db()
    _target(c2, finished=True)
    c2.execute("INSERT INTO payouts VALUES (?, 'ワイド', '1-3', 300)", (T,))
    c2.set_authorizer(lambda act, a1, a2, db, trg: sqlite3.SQLITE_DENY if a1 == "payouts" else sqlite3.SQLITE_OK)
    recs2, _ = _collect(c2)
    assert recs2 == recs  # 対象のレースの着順・払戻は記録に効かない(払戻は読まない)
    assert k1.dumps_records(recs2) == k1.dumps_records(recs)
    c3 = _db()
    _target(c3, finished=False)
    c3.execute("DELETE FROM races WHERE race_id = ?", (T,))
    assert _collect(c3)[0] == recs  # 結果の取り込み(races の行)の前でも nar_predictions から記録できる


def test_collect_reasons(monkeypatch):
    _patch_snapshot(monkeypatch, cond="稍")
    c = _db()
    _target(c, finished=False)
    assert _collect(c)[1] == {T: "no_condition"}
    _patch_snapshot(monkeypatch, cond="良")
    monkeypatch.setattr(k1.hana, "day_probs", lambda conn, races, d, nar, cfg: {})
    assert _collect(c)[1] == {T: "no_hana"}
    c.execute("UPDATE entries SET margin = '2' WHERE horse_id = 'b'")
    assert _collect(c)[1] == {T: "not_target"}
    assert k1.tally([], {T: "not_target"}) == {"heavy_races": 0, "light_races": 0, "heavy_cands": 0, "light_cands": 0, "reasons": {"not_target": 1}}


def test_score_boot_and_secondary(monkeypatch):
    _patch_snapshot(monkeypatch)
    c = _db()
    _target(c, finished=True)
    c.executemany("INSERT INTO payouts VALUES (?, ?, ?, ?)", [(T, "ワイド", "1-3", 300), (T, "ワイド", "2-3", 900), (T, "馬連", "1-2", 700),
                                                              (T, "複勝", "1", 110), (T, "複勝", "2", 150), (T, "複勝", "3", 260)])
    recs, _ = _collect(c)
    rows, rows_final, status = k1.score(recs, c, (None, None, None))
    assert status == {} and [(x["y"], x["e"]) for x in rows] == [(1.0, 0.35), (0.0, 0.25)]  # 候補 3 は 3 着、4 は 4 着
    assert rows_final == rows  # 確定の見込みも同じ関数(ここでは差し替え)で作る
    out = k1.boot_stats(rows, 200, 0)
    assert out["heavy"]["mean_pt"] == pytest.approx(100 * ((1 - 0.35) + (0 - 0.25)) / 2) and out["light"] == {"n": 0}
    assert "heavy_minus_light" not in out and set(out["heavy"]["q_pt"]) == {str(q) for q in k1.SPEC["quantiles"]}
    sec = k1.secondary(recs, c)
    assert sec["heavy"]["s3_win_excess_pt"] == pytest.approx(40.0)  # 1 着 − 0.6
    assert sec["heavy"]["paper"]["ワイド"] == {"tickets_unsettled": 0, "hit_tickets": 1, "cost": 200, "payout": 300, "roi": 1.5}
    assert sec["heavy"]["paper"]["馬連"]["payout"] == 0
    assert sec["heavy"]["paper"]["複勝"] == {"tickets_unsettled": 0, "hit_tickets": 1, "cost": 200, "payout": 260, "roi": 1.3}


def test_score_scratch_and_pending(monkeypatch):
    _patch_snapshot(monkeypatch)
    c = _db()
    _target(c, finished=False)
    recs, _ = _collect(c)
    assert k1.score(recs, c) == ([], [], {"pending": 1})
    c.execute("UPDATE entries SET finish_position = 2, win_odds = 5.0 WHERE race_id = ? AND horse_id IN ('b', 'c', 'd')", (T,))
    rows, _f, status = k1.score(recs, c)
    assert rows == [] and status == {"s3_scratched": 1}  # S3 の取消はレースごと外す
    c.execute("UPDATE entries SET finish_position = 1, win_odds = 1.3 WHERE race_id = ? AND horse_id = 'a'", (T,))
    c.execute("UPDATE entries SET finish_position = NULL, win_odds = NULL WHERE race_id = ? AND horse_id = 'd'", (T,))
    rows, _f, status = k1.score(recs, c)
    assert len(rows) == 1 and status == {"cand_scratched": 1}  # 候補の取消はその馬だけ外す


def test_boot_stats_diff_and_p():
    rows = [{"group": "heavy", "date": "d1", "y": 1.0, "e": 0.3}, {"group": "light", "date": "d1", "y": 0.0, "e": 0.3},
            {"group": "heavy", "date": "d2", "y": 0.0, "e": 0.3}, {"group": "light", "date": "d2", "y": 1.0, "e": 0.3}]
    out = k1.boot_stats(rows, 500, 0)
    assert out["heavy"]["n"] == 2 and out["heavy_minus_light"]["mean_pt"] == pytest.approx(0.0)
    assert out["heavy"]["q_pt"]["5"] <= out["heavy"]["mean_pt"] <= out["heavy"]["q_pt"]["95"]
    pos = [{"group": "heavy", "date": f"d{i}", "y": 1.0, "e": 0.2} for i in range(10)]
    assert k1.boot_stats(pos, 200, 0)["heavy"]["p_le0"] == 0.0  # どの日も正なら片側 p は 0


def _setup_reg(monkeypatch, tmp_path):
    monkeypatch.setattr(k1.fw, "dirty", lambda paths: [])
    monkeypatch.setattr(k1.fw, "head", lambda: "abc")
    monkeypatch.setattr(k1.fw, "_conn", lambda: sqlite3.connect(":memory:"))
    monkeypatch.setattr(k1, "REG_PATH", tmp_path / "h106_registration.json")
    monkeypatch.setattr(k1, "LOG", tmp_path / "logs")
    calib = tmp_path / "calib.json"
    calib.write_text(json.dumps({"calib": {"method": "harville_lambda", "lam2": 1.0, "lam3": 1.0}}), encoding="utf-8")
    monkeypatch.setattr(k1, "CALIB_PATH", calib)
    monkeypatch.setattr(k1, "_record", lambda conn, period: ([], {}, "anchor-sha"))
    return k1.register(now=NOW)


def test_register_verify_and_guards(monkeypatch, tmp_path):
    reg = _setup_reg(monkeypatch, tmp_path)
    assert reg["spec"]["start"] == "2026-10-30" and reg["spec"]["max_end"] == "2028-04-29" and reg["anchor"]["sha"] == "anchor-sha"
    assert "scripts/k1_forward.py" in reg["modules"] and "src/keiba_ai/user_bets.py" not in reg["modules"]
    with pytest.raises(SystemExit):
        k1.register(now=NOW)  # 登録は 1 回
    assert k1.verify() == ([], [])
    bad = json.loads(k1.REG_PATH.read_text(encoding="utf-8"))
    bad["sub_modules"]["src/keiba_ai/user_bets.py"] = "x"
    k1.REG_PATH.write_text(json.dumps(bad), encoding="utf-8")
    assert k1.verify() == ([], ["src/keiba_ai/user_bets.py"])  # 副だけの食い違い
    with pytest.raises(SystemExit, match="終わりの日の後"):
        k1.run_look(now=lambda: datetime(2028, 6, 1, tzinfo=k1.JST))  # 終わりが決まっていない
    k1._save_manifest({"months": {}, "end": "2027-06-30"})
    with pytest.raises(SystemExit, match="終わりの日の後"):
        k1.run_look(now=lambda: datetime(2027, 6, 30, 23, 0, tzinfo=k1.JST))
    ledger = tmp_path / "ledger.md"
    ledger.write_text("なし", encoding="utf-8")
    monkeypatch.setattr(k1, "LEDGER", ledger)
    with pytest.raises(SystemExit, match="台帳"):
        k1.run_look(now=lambda: datetime(2027, 7, 1, tzinfo=k1.JST))
    bad["modules"]["src/keiba_ai/hana.py"] = "x"
    k1.REG_PATH.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(SystemExit, match="止める"):
        k1.run_counts(now=NOW)  # 主の食い違いで止める


def test_counts_freeze_months_and_end(monkeypatch, tmp_path):
    _setup_reg(monkeypatch, tmp_path)
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE races (race_id TEXT, date TEXT)")
    db.execute("INSERT INTO races VALUES ('x', '2027-01-03')")

    def fake_record(conn, period):
        n = {"2026-10": 1, "2026-11": 300}.get(period[0][:7], 5)
        recs = [{"rid": f"{period[0]}-{i}", "group": "heavy", "cands": [{"number": 1}, {"number": 2}]} for i in range(n)]
        return recs, {}, k1.sha_bytes(k1.dumps_records(recs))

    monkeypatch.setattr(k1, "_record", fake_record)

    class Conn:  # close() で閉じないように包む
        def execute(self, *a):
            return db.execute(*a)

        def close(self):
            pass

    monkeypatch.setattr(k1.fw, "_conn", lambda: Conn())
    out = k1.run_counts(now=lambda: datetime(2027, 1, 5, tzinfo=k1.JST))
    assert out["recorded_now"] == ["2026-10", "2026-11"] and out["end"] == "2026-11-30" and out["heavy_cands_total"] == 602
    man = k1._manifest()
    assert man["months"]["2026-11"]["heavy_cands"] == 600 and (k1.LOG / "records_2026-11.jsonl").exists()
    assert len(k1._read_month("2026-11", man)) == 300
    out2 = k1.run_counts(now=lambda: datetime(2027, 3, 5, tzinfo=k1.JST))
    assert out2["recorded_now"] == []  # 終わりの後は固めない
    (k1.LOG / "records_2026-10.jsonl").write_text("{}\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="sha"):
        k1.run_counts(now=lambda: datetime(2027, 3, 5, tzinfo=k1.JST))  # 固めた月の書き換えを見つける


def test_counts_waits_for_ingest(monkeypatch, tmp_path):
    _setup_reg(monkeypatch, tmp_path)

    class Conn:
        def execute(self, *a):
            return sqlite3.connect(":memory:").execute("SELECT '2026-11-29'")

        def close(self):
            pass

    monkeypatch.setattr(k1.fw, "_conn", lambda: Conn())
    monkeypatch.setattr(k1, "_record", lambda conn, period: ([], {}, k1.sha_bytes(b"")))
    out = k1.run_counts(now=lambda: datetime(2026, 11, 2, tzinfo=k1.JST))
    assert out["recorded_now"] == []  # 10-31 の 3 日後まで待つ
    out = k1.run_counts(now=lambda: datetime(2026, 12, 10, tzinfo=k1.JST))
    assert out["recorded_now"] == ["2026-10"]  # 11 月は取り込みが 11-29 までなので待つ


def test_rebase(monkeypatch, tmp_path):
    _setup_reg(monkeypatch, tmp_path)
    with pytest.raises(SystemExit, match="食い違いが無い"):
        k1.rebase(now=NOW)
    monkeypatch.setattr(k1, "verify", lambda: (["src/keiba_ai/hana.py"], []))
    monkeypatch.setattr(k1, "_record", lambda conn, period: ([], {}, "other"))
    with pytest.raises(SystemExit, match="一致しない"):
        k1.rebase(now=NOW)
    monkeypatch.setattr(k1, "_record", lambda conn, period: ([], {}, "anchor-sha"))
    out = k1.rebase(now=NOW)
    assert out["checked"] == {"anchor": "anchor-sha"} and (tmp_path / "h106_rebase_1.json").exists()
    assert k1.current_pins()["modules"] == out["modules"]


def test_dry_counts_guards(monkeypatch, tmp_path):
    monkeypatch.setattr(k1, "REG_PATH", tmp_path / "none.json")
    with pytest.raises(SystemExit, match="昨日まで"):
        k1.run_counts(dry=("2026-10-20", "2026-10-29"), now=NOW)
    (tmp_path / "none.json").write_text(json.dumps({"spec": {"start": "2026-10-25"}}), encoding="utf-8")
    with pytest.raises(SystemExit, match="重なる"):
        k1.run_counts(dry=("2026-10-20", "2026-10-26"), now=NOW)
