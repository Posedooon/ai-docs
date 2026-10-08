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
    cols = [r for r in conn.execute("PRAGMA table_info(predictions)") if r[3] and r[4] is None and not r[5]]  # NOT NULL で既定値なし
    vals = {"race_id": "r1", "race_date": "2026-10-04", "predicted_at": "2026-10-04T20:00", "model_kind": "a1:general",
            "is_primary": 1, "pre_race_flag": "batch", "jockey_adj_json": json.dumps(adj)}
    for c in cols:
        vals.setdefault(c[1], "{}" if c[1].endswith("_json") else "x")
    conn.execute(f"insert into predictions ({','.join(vals)}) values ({','.join('?' * len(vals))})", list(vals.values()))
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
