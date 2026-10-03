"""騎手補正の前向きの確認(phase25 A4)の対数損失の集計のテスト。合成の DB を使う。"""

import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import forward_jockey as fj  # noqa: E402
from keiba_ai import storage  # noqa: E402


def test_adj_logloss(tmp_path):
    conn = sqlite3.connect(tmp_path / "k.db")
    storage.init_db(conn)
    adj = {"applied": [{"horse": "h1", "metric": "top3", "before": 0.4, "after": 0.5}]}
    conn.execute("insert into predictions (race_id, race_date, predicted_at, model_kind, is_primary, pre_race_flag, jockey_adj_json) "
                 "values ('r1','2026-10-04','2026-10-04T20:00','a1:general',1,'batch',?)", (json.dumps(adj),))
    storage.insert_race(conn, {"race_id": "r1", "date": "2026-10-04"})
    storage.insert_entry(conn, {"race_id": "r1", "horse_id": "h1", "horse_number": 1, "finish_position": 2})
    conn.commit()
    res = fj.adj_logloss(conn)
    assert res["horses"] == 1
    assert res["logloss_after"] == pytest.approx(-__import__("math").log(0.5))
    assert res["logloss_after"] < res["logloss_before"]  # 3着内に来たので補正後(0.5)のほうが良い


def test_adj_logloss_without_column(tmp_path):
    conn = sqlite3.connect(tmp_path / "k.db")
    conn.execute("create table predictions (race_id text)")
    assert fj.adj_logloss(conn) == {"horses": 0}
