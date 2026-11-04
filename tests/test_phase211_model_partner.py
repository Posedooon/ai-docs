"""phase211 v1.1 案 c とモデルで選ぶ相手(scripts/phase211_model_partner.py)。合成のデータと合成の DB だけ。"""
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import phase211_model_partner as pm  # noqa: E402


def _runners(probs: dict[int, float | None], R: dict[int, dict] | None = None) -> list[dict]:
    R = R or {}
    return [{"num": n, "hid": f"h{n}", "odds": 2.0 + n, "fin": n, "p_top3": p, "R": R.get(n, {}),
             "R_sum": sum(1 for v in R.get(n, {}).values() if v)} for n, p in probs.items()]


def test_model_window_is_model_valid_period():
    assert pm.NAR_MODEL_WIN == ("2026-01-01", "2026-06-30")


def test_model_order_excludes_fav_and_breaks_ties_by_number():
    rs = _runners({1: 0.9, 2: 0.3, 3: 0.5, 4: 0.5, 5: 0.1})
    assert pm.model_order(rs, 1) == [3, 4, 2, 5]
    assert pm.model_order(rs, 1, {2, 5}) == [2, 5]
    assert pm.model_order(_runners({1: 0.9, 2: None, 3: 0.4}), 1) is None


def test_forms_for_with_and_without_model():
    order = [1, 2, 3, 4, 5]
    pts = pm.forms_for(order, [4, 3, 2, 5], [3, 2])
    assert pts["W23"] == [("ワイド", (2, 3))]
    assert pts["M23"] == [("ワイド", (4, 3))]
    assert len(pts["M234"]) == 3 and pts["M23T5"] == [("ワイド", (3, 2))]
    assert pts["P1"] == [("複勝", (1,))] and pts["Q23"] == [("馬連", (2, 3))]
    assert "M23" not in pm.forms_for(order, None, None)


def test_harville_top3():
    assert pm.harville_top3({1: 1.0, 2: 1.0, 3: 1.0}, 1) == pytest.approx(1.0)
    assert pm.harville_top3({1: 1.0, 2: 1.0, 3: 1.0, 4: 1.0}, 2) == pytest.approx(0.75)
    assert pm.harville_top3({1: 1 / 1.2, 2: 1 / 5, 3: 1 / 8, 4: 1 / 20, 5: 1 / 30}, 1) > 0.9


def test_danger_groups():
    fx = {"R_sum": 2, "R": {"R2": True, "R4": True}}
    assert pm.danger_groups(fx, "jra") == ["R>=1 yes", "R>=2 yes", "R>=3 no", "H116 yes"]
    assert pm.danger_groups({"R_sum": 0, "R": {}}, "nar") == ["R>=1 no", "R>=2 no", "R>=3 no"]
    assert pm.danger_groups(None, "jra") == []


def test_pay_dict_keeps_types_with_rows():
    assert pm.pay_dict({("ワイド", "2-3"): 500, ("複勝", "1"): 110}, {"ワイド", "複勝", "馬連"}) == \
        {"ワイド": {"2-3": 500}, "複勝": {"1": 110}, "馬連": {}}


def test_tally_groups_and_flag_diff():
    s = {"rid": "r1", "date": "2026-02-01", "runners": _runners({1: 0.9, 2: 0.5, 3: 0.4, 4: 0.6, 5: 0.1}, {1: {"R2": True, "R4": True}})}
    pay = {"ワイド": {"2-3": 400, "1-2": 150, "1-3": 160}, "馬連": {"1-2": 300}, "複勝": {"1": 110, "2": 150, "3": 170}}
    t = pm.Tally("jra")
    t.add(s, [1, 2, 3, 4, 5], {1: 1.3, 2: 5.0, 3: 7.0, 4: 9.0, 5: 30.0}, pay, {1, 2, 3, 4, 5}, {1: 1, 2: 2, 3: 3, 4: 4, 5: 5})
    out = t.out()
    assert {"standout", "standout_model", "R>=2 yes", "H116 yes", "R>=3 no"} <= set(out["groups"])
    assert out["groups"]["standout_model"]["forms"]["W23"]["roi"] == pytest.approx(4.0)
    assert out["groups"]["standout_model"]["forms"]["M23"]["roi"] == 0.0  # モデルは 4-2(当たらない)
    assert out["model_same_pair_as_w23"] == {"races": 1, "share": 0.0}
    t.add(s, [1, 2, 3, 4, 5], {1: 2.5, 2: 5.0, 3: 7.0, 4: 9.0, 5: 30.0}, pay, {1, 2, 3, 4, 5}, {})  # 抜けていない → 数えない
    assert t.out()["counts"]["standout"] == 1


def _src_db(path: Path) -> None:
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE races (race_id TEXT PRIMARY KEY, date TEXT, track_code TEXT)")
    c.execute("CREATE TABLE entries (race_id TEXT NOT NULL, horse_number INTEGER, PRIMARY KEY (race_id, horse_number))")
    c.execute("CREATE TABLE payouts (race_id TEXT NOT NULL, bet_type TEXT NOT NULL, combination TEXT NOT NULL, payout_yen INTEGER,"
              " PRIMARY KEY (race_id, bet_type, combination))")
    for rid, d in (("a", "2026-05-30"), ("b", "2026-06-15"), ("c", "2026-07-02")):
        c.execute("INSERT INTO races VALUES (?, ?, '30')", (rid, d))
        c.executemany("INSERT INTO entries VALUES (?, ?)", [(rid, 1), (rid, 2)])
        c.execute("INSERT INTO payouts VALUES (?, 'ワイド', '1-2', 300)", (rid,))
    c.commit()
    c.close()


def test_build_snapshot_cuts_at_until(tmp_path):
    src, dst = tmp_path / "src.db", tmp_path / "snap.db"
    _src_db(src)
    meta = pm.build_snapshot(dst, src=src, until="2026-06-30", pause=0)
    assert (meta["races"], meta["entries"], meta["payouts"]) == (2, 4, 2)
    assert meta["max_date"] == "2026-06-15"
    c = sqlite3.connect(dst)
    assert c.execute("SELECT COUNT(*) FROM entries WHERE race_id = 'c'").fetchone()[0] == 0
    c.close()
    with pytest.raises(SystemExit):
        pm.build_snapshot(dst, src=src, until="2026-06-30", pause=0)
