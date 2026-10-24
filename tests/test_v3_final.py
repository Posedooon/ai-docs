"""v3 の最終の参考の評価(phase103 9章)の計算と守りのテスト。合成のデータを使う。"""

import json
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import jockey_lore as jl  # noqa: E402
import train_v3 as t3  # noqa: E402
import v3_final as vf  # noqa: E402
from keiba_ai import storage  # noqa: E402


def test_boot_ratio_point_and_interval():
    num = [1.0, 2.0, 3.0, 4.0]
    r = vf.boot_ratio(num, [1, 1, 1, 1], ["d1", "d1", "d2", "d2"], n_boot=2000)
    assert r["point"] == pytest.approx(2.5)
    assert r["lo"] <= r["point"] <= r["hi"]
    assert r["days"] == 2 and r["races"] == 4
    assert vf.boot_ratio(num, [1, 1, 1, 1], ["d1", "d1", "d2", "d2"], n_boot=2000) == r  # seed 固定


def test_axis1_boundaries():
    assert vf.axis1({"lo": 0.1, "hi": 0.3}) == "0 より良いと区別できる"
    assert vf.axis1({"lo": -0.3, "hi": -0.1}) == "0 より悪いと区別できる"
    assert vf.axis1({"lo": 0.0, "hi": 0.3}) == "0 と区別できない"  # 境界ちょうどは区別できない側
    assert vf.negate({"point": 1.0, "lo": 0.5, "hi": 2.0}) == {"point": -1.0, "lo": -2.0, "hi": -0.5}


def test_date_folds_contiguous():
    dates = [f"2026-01-{i:02d}" for i in range(1, 11)]
    f = vf.date_folds(dates, 5)
    assert [f[d] for d in sorted(dates)] == sorted(f.values())  # 日付の順に連続
    assert set(f.values()) == set(range(5))


def test_crossfit_uses_other_folds():
    rng = np.random.default_rng(1)
    cases, dates = [], []
    for i in range(60):
        lq = np.log(rng.dirichlet(np.ones(5)))
        lp = np.log(rng.dirichlet(np.ones(5)))
        cases.append((lq, lp, int(np.argmax(lq))))
        dates.append(f"2026-{1 + i // 20:02d}-{1 + i % 20:02d}")
    probs, params = vf.crossfit_mix(cases, dates, 3)
    assert len(params) == 3 and all(abs(p.sum() - 1) < 1e-9 for p in probs)
    assert params[0][0] > 0  # 市場の向き


def test_place_ll_finite():
    s, n = vf.place_ll(np.array([0.5, 0.3, 0.15, 0.05]), np.array([1.0, 1.0, 1.0, 0.0]), 0.86, 0.72)
    assert n == 4 and 0 < s < 10


def test_bands_ratio():
    b = vf.bands([np.array([0.6, 0.3, 0.1])], [0])
    assert b["20%以上"]["wins"] == 1 and b["20%以上"]["predicted"] == pytest.approx(0.9)


def _lore_db(path, later_finish):
    conn = sqlite3.connect(path)
    storage.init_db(conn)
    for rid, d in (("r1", "2025-10-04"), ("r2", "2025-10-05")):
        storage.insert_race(conn, {"race_id": rid, "date": d, "surface": "ダート", "distance_m": 1600, "track_code": "07",
                                   "track_condition": "良"})
    for rid in ("r1", "r2"):
        for n, (hid, jid) in enumerate((("h1", jl.J["吉村"]), ("h2", "09999"), ("h3", "09998")), start=1):
            fin = later_finish[n - 1] if rid == "r2" else n
            storage.insert_entry(conn, {"race_id": rid, "horse_id": hid + rid, "horse_number": n, "jockey_id": jid,
                                        "finish_position": fin, "win_odds": 2.0 * n * n, "popularity": n,
                                        "weight_carried": 55.0, "passing_order": f"{n}-{n}"})
    conn.commit()
    return conn


def test_lore_flags_do_not_depend_on_later_results(tmp_path):
    """後の日の着順を変えても前の日の当てはまりは変わらない(R3)。"""
    import v3_features as v3f

    a = v3f.lore_flags(_lore_db(tmp_path / "a.db", (1, 2, 3)), "2026-09-27")
    b = v3f.lore_flags(_lore_db(tmp_path / "b.db", (3, 1, 2)), "2026-09-27")
    keys = [k for k in a if k[0] == "r1"]
    assert keys and all(np.array_equal(a[k], b[k]) for k in keys)


def test_final_guards(tmp_path, monkeypatch):
    monkeypatch.setattr(t3, "FINAL_PATH", tmp_path / "final.json")
    monkeypatch.setattr(t3, "STARTED_PATH", tmp_path / "final_started.json")
    monkeypatch.setattr(t3, "COUNTS_PATH", tmp_path / "final_counts.json")
    monkeypatch.setattr(t3, "LEDGER", tmp_path / "ledger.md")
    (tmp_path / "final.json").write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit, match="1 回だけ"):
        t3.final()
    (tmp_path / "final.json").unlink()
    (tmp_path / "final_started.json").write_text(json.dumps({"retries": 0}), encoding="utf-8")
    with pytest.raises(SystemExit, match="--retry"):
        t3.final()
    (tmp_path / "final_started.json").write_text(json.dumps({"retries": 1}), encoding="utf-8")
    with pytest.raises(SystemExit, match="1 回だけ"):
        t3.final(retry=True)
    (tmp_path / "final_started.json").unlink()
    with pytest.raises(SystemExit, match="落ちたときだけ"):
        t3.final(retry=True)
    with pytest.raises(SystemExit, match="段1"):
        t3.final()
    (tmp_path / "final_counts.json").write_text("{}", encoding="utf-8")
    (tmp_path / "ledger.md").write_text("なし", encoding="utf-8")
    with pytest.raises(SystemExit, match="台帳"):
        t3.final()


def test_final_counts_stops_if_exists(tmp_path, monkeypatch):
    monkeypatch.setattr(t3, "COUNTS_PATH", tmp_path / "final_counts.json")
    (tmp_path / "final_counts.json").write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit, match="1 回"):
        t3.final_counts()
