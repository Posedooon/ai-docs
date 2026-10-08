"""一括の予想(phase18)のテスト。データはテスト専用の合成値。ネットワークにはアクセスしない。"""

import json
import sqlite3
import sys
from pathlib import Path

import pytest

from keiba_ai import cli, storage
from keiba_ai.cache import TwoStageCache

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import weekend_batch as wb  # noqa: E402
import test_cli as tc  # noqa: E402


def _predict(**kw):
    race_id = "202605040211"
    url = cli.NETKEIBA_SHUTUBA_URL.format(race_id=race_id)
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    return cli.predict_race(race_id, tc._FakeFetcher({url: tc._shutuba_html(5)}), TwoStageCache(sqlite3.connect(":memory:")),
                            conn, auto_fetch_odds=False, rules=tc._rules(), **kw)


def test_batch_params_fix_date_ignore_market_and_drop_scratched():
    _, base = _predict()
    race, p = _predict(batch_race_date="2026-10-04")
    assert race["race"]["date"] == "2026-10-04"
    assert p.finish.win == base.finish.win  # 市場の値・馬体重を消しても確率は変わらない(もともと使っていない)
    # 馬番のある実ページ(2026 日本ダービーの出馬表)で、結果で取消と分かった馬番を除く
    rid = "202605021211"
    url = cli.NETKEIBA_SHUTUBA_URL.format(race_id=rid)
    html = (Path(__file__).parent / "fixtures" / "regression" / f"shutuba_{rid}.html").read_text(encoding="utf-8")
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    _, full = cli.predict_race(rid, tc._FakeFetcher({url: html}), TwoStageCache(sqlite3.connect(":memory:")), conn,
                               auto_fetch_odds=False, rules=tc._rules(), as_of="2026-05-31", batch_race_date="2026-05-31")
    _, q = cli.predict_race(rid, tc._FakeFetcher({url: html}), TwoStageCache(sqlite3.connect(":memory:")), conn,
                            auto_fetch_odds=False, rules=tc._rules(), as_of="2026-05-31", batch_race_date="2026-05-31",
                            exclude_horse_numbers=frozenset({1}))
    assert len(q.finish.win) == len(full.finish.win) - 1 and any("結果より" in n for n in q.notices)
    assert any(s.endswith("(結果)") for s in q.scratched_excluded)


def test_batch_date_mismatch_raises():
    with pytest.raises(ValueError):
        _predict(batch_race_date="2026-10-10")


def _db():
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    storage.insert_race(conn, {"race_id": "R1", "date": "2026-10-03", "surface": "ダート", "distance_m": 1600, "track_code": "05"})
    rows = [(1, 1, 3.0, "1-1"), (2, 2, 4.0, "2-2"), (3, 3, 5.0, "3-3"), (4, None, 9.0, "4-4"), (5, None, None, None)]
    for num, pos, odds, po in rows:  # 4番は競走中止(オッズあり)、5番は取消(オッズなし)
        storage.insert_entry(conn, {"race_id": "R1", "horse_id": f"h{num}", "horse_number": num, "finish_position": pos,
                                    "win_odds": odds, "passing_order": po})
    for bt in ("単勝", "複勝"):
        storage.insert_payout(conn, {"race_id": "R1", "bet_type": bt, "combination": "1", "payout_yen": 300, "popularity_rank": 1})
    return conn


def test_confirmation_and_scratch_rules():
    conn = _db()
    assert wb.is_confirmed(conn, "R1")
    assert wb.scratched_numbers(conn, "R1") == frozenset({5})  # 競走中止(4番)は除かない
    assert not wb.passing_missing(conn, "R1")
    conn.execute("update entries set passing_order=null where race_id='R1'")
    assert wb.is_confirmed(conn, "R1")  # 予想・答え合わせには着順と払戻で足りる
    assert wb.passing_missing(conn, "R1")  # 通過順位が空 → 後日取り直す対象


def test_has_batch_is_per_model_kind():
    from keiba_ai.tracking import record_prediction

    conn = _db()
    _, p = _predict()
    record_prediction(conn, {"race_id": p.race_id, "date": "2026-10-03"}, p, "a1:general", True, flag="batch")
    assert wb.has_batch(conn, p.race_id, "a1:general") and not wb.has_batch(conn, p.race_id, "v2")


def test_freeze_mismatch_stops(tmp_path, monkeypatch):
    rec = {"main": {"config_sha256": {"model_v2.json": "0" * 64}, "code_sha256": {}, "regression_snapshot_sha256": {}}}
    f = tmp_path / "freeze.json"
    f.write_text(json.dumps(rec), encoding="utf-8")
    monkeypatch.setattr(wb, "FREEZE", f)
    with pytest.raises(wb.Stop):
        wb.check_freeze()


def test_pause_file_and_lock_are_cleaned_up(tmp_path, monkeypatch):
    monkeypatch.setattr(wb, "LOCK", tmp_path / "lock")
    monkeypatch.setattr(wb, "NAR_PAUSE", tmp_path / "pause")
    monkeypatch.setattr(wb.time, "sleep", lambda s: None)

    def boom():
        raise wb.Stop("test")

    monkeypatch.setattr(wb, "check_freeze", lambda: None)
    monkeypatch.setattr(wb.sqlite3, "connect", lambda *a, **k: (_ for _ in ()).throw(wb.Stop("db")))
    assert wb.main(["2026-10-03"]) == 2
    assert not (tmp_path / "pause").exists() and not (tmp_path / "lock").exists()  # 自分で置いた一時停止は外す
    (tmp_path / "pause").write_text("user", encoding="utf-8")
    monkeypatch.setattr(wb, "check_freeze", boom)
    assert wb.main(["2026-10-03"]) == 2
    assert (tmp_path / "pause").exists()  # 前から置いてあった一時停止は残す


def test_lock_prevents_second_run(tmp_path, monkeypatch):
    monkeypatch.setattr(wb, "LOCK", tmp_path / "lock")
    (tmp_path / "lock").write_text("", encoding="utf-8")
    assert wb.main(["2026-10-03"]) == 1
