"""中央→地方の取得の連携(phase27)の判定のテスト。ネットワーク・プロセスは使わない。"""

import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import chain_nar_after_hist as ch  # noqa: E402
from keiba_ai import storage  # noqa: E402


def test_hist_completed(monkeypatch, tmp_path):
    p = tmp_path / "h.log"
    p.write_text("x INFO backfill_hist 進捗 1/2日\n", encoding="utf-8")
    monkeypatch.setattr(ch, "HIST_LOG", p)
    assert not ch.hist_completed()
    p.write_text("x INFO backfill_hist 完了: 追加1 既存0 失敗0 / races総数=1\nx INFO backfill_hist 終了コード 0\n", encoding="utf-8")
    assert ch.hist_completed()


def test_sample_quality(monkeypatch, tmp_path):
    db = tmp_path / "n.db"
    conn = sqlite3.connect(db)
    storage.init_db(conn)
    storage.insert_race(conn, {"race_id": "202344100101", "date": "2023-10-01"})
    storage.insert_entry(conn, {"race_id": "202344100101", "horse_id": "h", "horse_number": 1, "jockey_id": "a01",
                                "passing_order": "1-1", "win_odds": 2.0})
    conn.commit()
    monkeypatch.setattr(ch, "NAR_DB", db)
    assert not ch.sample_quality("2023-10-01", "2023-10-03")["ok"]  # 払戻が無い
    conn.execute("insert into payouts (race_id, bet_type, combination, payout_yen) values ('202344100101','単勝','1',200)")
    conn.commit()
    assert ch.sample_quality("2023-10-01", "2023-10-03")["ok"]
    assert ch.FROM == "2023-10-01" and ch.TO == "2025-09-30" and "--jra-pause=00:00-00:00" in ch.ARGS
