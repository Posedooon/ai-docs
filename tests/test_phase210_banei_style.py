"""phase210 探索の特徴(scripts/phase210_banei_style.py)。合成のデータと合成の DB だけ。"""
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import phase209_banei_model as p209  # noqa: E402
import phase210_banei_style as p210  # noqa: E402

HORSES = ["A", "B", "C", "D", "E"]


def _race(rid, d, order=HORSES):
    rows = []
    for i, h in enumerate(order):
        rows.append({"horse_id": h, "horse_number": HORSES.index(h) + 1, "post_position": 1, "sex_age": "牡4", "weight_carried": 600.0,
                     "jockey_id": "J", "body_weight": 1000, "body_weight_diff": 0, "time": 120.0 + i, "finish_position": i + 1,
                     "win_odds": 2.0 + 2 * HORSES.index(h), "popularity": HORSES.index(h) + 1})
    return {"race_id": rid, "date": d, "conditions": "", "rows": rows, "pay": {"単勝": {}, "複勝": {}}}


def _passes(races):
    """A が先頭で逃げて第2障害で 3 つ下げる、など決まった通過。上りは着順と同じ順。"""
    out = {}
    for race in races:
        for r in race["rows"]:
            k = HORSES.index(r["horse_id"])
            out[(race["race_id"], r["horse_number"])] = {"pass1": k + 1, "pass2": k + 1, "pass3": min(5, k + 1 + (3 if k == 0 else 0)),
                                                        "agari": 40.0 + r["finish_position"]}
    return out


def _build(races, moist):
    moisture = {r["race_id"]: moist[i] for i, r in enumerate(races)}
    rs = p209.build(races, moisture)
    return rs, p210.extra_features(races, moisture, _passes(races), rs)


def test_extra_uses_only_previous_days_and_aligns():
    races = [_race("202465010101", "2024-01-01"), _race("202465010201", "2024-01-02"), _race("202465010202", "2024-01-02"),
             _race("202465010301", "2024-01-03")]
    rs, ext = _build(races, [1.0, 2.0, 2.0, 2.0])
    col = {c: i for i, c in enumerate(p210.EXTRA)}
    assert all(ext[r["race_id"]].shape == (r["n"], len(p210.EXTRA)) for r in rs)
    assert np.isnan(ext["202465010101"][:, col["nige"]]).all()  # 初日は履歴なし
    # 1/2 の 2R は同じ日の 1R を使わない(前日までの 1 走だけ)
    assert ext["202465010202"][0, col["n_pass"]] == 1.0 and ext["202465010301"][0, col["n_pass"]] == 3.0
    a = ext["202465010201"][0]  # 馬番 1 = A
    assert a[col["nige"]] == pytest.approx(0.2) and a[col["climb"]] == pytest.approx(-0.6)  # 1/5、(1 − 4)/5
    assert a[col["nige_x_moist"]] == pytest.approx(0.2 * 2.0)  # その日の最初のレースの水分 2.0
    others = np.nanmean(ext["202465010201"][1:, col["nige"]])
    assert a[col["field_nige"]] == pytest.approx(others)  # 自分を除いたほかの馬の平均


def test_aptitude_is_market_relative_and_by_going():
    # E(5 番人気)は軽い馬場(水分 > 1.7)で 1 着、重い馬場で 5 着(人気どおり)
    r1 = _race("202465010101", "2024-01-01", ["E", "A", "B", "C", "D"])
    r2 = _race("202465010201", "2024-01-02")
    races = [r1, r2, _race("202465010301", "2024-01-03"), _race("202465010401", "2024-01-04")]
    rs, ext = _build(races, [2.5, 1.0, 2.5, 1.0])
    col = {c: i for i, c in enumerate(p210.EXTRA)}
    e_light = ext["202465010301"][4, col["apt_today"]]  # 1/3 は軽い: 軽い 1 走(+0.8) − 重い 1 走(0)
    assert e_light == pytest.approx(0.8 / (1 + p210.APT_M) - 0.0)
    e_heavy = ext["202465010401"][4, col["apt_today"]]  # 1/4 は重い: 重い 1 走(0) − 軽い 2 走(+0.8, 0)
    assert e_heavy == pytest.approx(0.0 - 0.8 / (2 + p210.APT_M))


def test_load_passes_only_window_and_coverage(tmp_path):
    db = tmp_path / "b.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE pass (race_id TEXT, horse_number INTEGER, finish TEXT, pass1 INTEGER, pass2 INTEGER, pass3 INTEGER, agari REAL, time_s REAL)")
    c.executemany("INSERT INTO pass VALUES (?,?,?,?,?,?,?,?)", [("202465010101", 1, "1", 1, 1, 1, 40.0, 100.0),
                                                                ("202665100101", 1, "1", 2, 2, 2, 41.0, 101.0)])
    c.commit()
    c.close()
    got = p210.load_passes({"202465010101"}, db)
    assert list(got) == [("202465010101", 1)]  # 窓の外(2026 年)は読まない
    assert p210.coverage([{"race_id": "202465010101"}, {"race_id": "202465010102"}], got) == {"races": 2, "with_pass": 1}


def test_explore_refuses_existing_output(tmp_path, monkeypatch):
    out = tmp_path / "explore.json"
    out.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(p210, "OUT", out)
    with pytest.raises(p210.WindowError):
        p210.explore()
    assert p210.END == "2025-12-31"
