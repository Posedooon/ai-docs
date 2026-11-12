"""phase274 v1.1 中央を 2012〜2019 年まで広げる(scripts/phase274_wide.py)。1 回だけの調べなので全体テストの外(tests/oneshot)。

走らせ方: uv run pytest tests/oneshot/test_phase274_wide.py -p no:cacheprovider
"""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta

import numpy as np
import pytest

import phase274_trainer_jockey as p
import phase274_wide as w

WINDOW = ("2012-01-01", "2015-01-01", "2016-12-31")


def _make_db(path) -> int:
    """jv_hist の形の小さな DB。戻りは「数えられるべき騎乗」の数。混ぜ物: 地方(A)・障害・4 頭立て・窓の外・取消・オッズなし。"""
    rng = np.random.default_rng(1)
    regular = {t: rng.choice(30, size=3, replace=False) for t in range(40)}
    races, runs, pays, valid = [], [], [], 0

    def add_race(rid, day, n, kind="7", jump=0, grade="", count=True):
        nonlocal valid
        s = rng.gamma(2.0, size=n)
        q = s / s.sum()
        order = rng.choice(n, size=min(3, n), replace=False, p=q).tolist()
        rest = [i for i in rng.permutation(n).tolist() if i not in order]
        finish = {i: k + 1 for k, i in enumerate(order + rest)}
        races.append((rid, day, kind, grade, "芝" if n % 2 else "ダート", jump))
        for i in range(n):
            t = int(rng.integers(40))
            j = int(rng.choice(regular[t])) if rng.random() < 0.9 else int(rng.integers(30))
            runs.append((rid, i + 1, f"h{len(runs) % 900}", f"{j:05d}", f"騎手{j}", f"調教師{t}", f"{t:05d}", None, finish[i], round(0.8 / q[i], 1)))
        pays.append((rid, "単勝", str(order[0] + 1), int(80 / q[order[0]])))
        pays.extend((rid, "複勝", str(i + 1), 150) for i in order[:2 if n <= 7 else 3])
        if count:
            valid += n

    for d in range(160):
        day = (date(2012, 1, 1) + timedelta(days=d * 10) if d < 80 else date(2015, 1, 1) + timedelta(days=(d - 80) * 8)).isoformat()
        for k in range(12):
            add_race(f"{day}-{k:02d}", day, int(rng.choice([7, 10, 12])), grade="" if k < 9 else "E")
    add_race("X_NAR", "2013-05-05", 10, kind="A", count=False)
    add_race("X_JUMP", "2013-05-05", 10, jump=1, count=False)
    add_race("X_SMALL", "2013-05-05", 4, count=False)
    add_race("X_OUT", "2011-12-31", 10, count=False)
    first = races[0][0]
    runs.append((first, 17, "SCRATCHED", "00001", "騎手1", "調教師1", "00001", "取消", None, None))
    runs.append((first, 18, "NOODDS", "00001", "騎手1", "調教師1", "00001", None, 9, None))
    conn = sqlite3.connect(path)
    conn.executescript(
        "CREATE TABLE races (race_id TEXT PRIMARY KEY, date TEXT, kind TEXT, grade TEXT, surface TEXT, is_jump INTEGER);"
        "CREATE TABLE runs (race_id TEXT, horse_number INTEGER, horse_id TEXT, jockey_code TEXT, jockey_name TEXT, trainer_name TEXT,"
        " trainer_code TEXT, abnormal TEXT, finish INTEGER, win_odds REAL);"
        "CREATE TABLE payouts (race_id TEXT, bet_type TEXT, combination TEXT, payout_yen INTEGER);")
    conn.executemany("INSERT INTO races VALUES (?,?,?,?,?,?)", races)
    conn.executemany("INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?)", runs)
    conn.executemany("INSERT INTO payouts VALUES (?,?,?,?)", pays)
    conn.commit()
    conn.close()
    return valid


def test_hist_loader_keeps_only_central_flat_starters_and_pools(tmp_path):
    """読み込みの絞り(地方 A・B、障害、取消、オッズなし、5 頭未満、窓の外)のどれかを外して騎乗に混ざったら落ちる。読み込み → 集計 → まとめ → 表を通す。"""
    db = tmp_path / "hist.db"
    valid = _make_db(db)
    rides, src = w.load_block(db, *WINDOW, results=True)
    assert len(rides.date) == valid
    assert not {"X_NAR", "X_JUMP", "X_SMALL", "X_OUT"} & set(rides.race.tolist())
    assert not {"SCRATCHED", "NOODDS"} & set(rides.horse.tolist())
    assert (src["starters_without_odds"], src["payout_duplicates"]) == (1, 0)
    assert len(w.load_block(db, *WINDOW, results=False)[0]) == valid  # counts は run と同じ数
    body, _ = p.analyze(rides, "jra")
    assert body["look1"]["measurable"]
    block = {"source": src, **body}
    summ = w.summarize({"b1": block, "b2": block, "b3": block})
    one, two = summ["rows"][0]["b1"], summ["rows"][0]["new"]
    assert two["v"] == pytest.approx(one["v"], abs=1e-3) and two["n"] == 2 * one["n"]  # 同じブロック 2 つなら値は同じ
    assert two["se"] == pytest.approx(w.se_of(one) / np.sqrt(2), rel=0.02)            # 幅は 1/√2
    text = w.tables({"blocks": {"b1": block, "b2": block}, "summary": summ})
    assert "見出しの数" in text and w.NAMES["new"] in text
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO payouts SELECT race_id, bet_type, combination, payout_yen FROM payouts WHERE bet_type = '単勝' LIMIT 1")
    conn.commit()
    conn.close()
    with pytest.raises(SystemExit):  # 払戻の同じ行が 2 つあれば、数える前に止まる(回収率を 2 倍に数えない)
        w.load_block(db, *WINDOW, results=True)


def test_pooling_weights_and_widths():
    """群のまとめの重みを騎乗数から単純平均に変える・差のまとめを騎乗数の重みに変える・幅の合成を足し算に変えると落ちる。"""
    a = {"v": 1.0, "ci95": [1.0 - 0.98, 1.0 + 0.98], "n": 1000}    # SE 0.5
    b = {"v": -1.0, "ci95": [-1.0 - 0.588, -1.0 + 0.588], "n": 3000}  # SE 0.3
    g = w.pool_by_rides([a, b, None])
    assert (g["v"], g["n"], g["blocks"]) == (pytest.approx(-0.5), 4000, 2)
    assert g["se"] == pytest.approx(np.sqrt(1000 ** 2 * 0.25 + 3000 ** 2 * 0.09) / 4000, abs=1e-3)
    d = w.pool_by_precision([a, b])
    assert d["v"] == pytest.approx((4 - 1 / 0.09) / (4 + 1 / 0.09), abs=1e-3)
    assert d["se"] == pytest.approx(1 / np.sqrt(4 + 1 / 0.09), abs=1e-3)
    diff = w.difference(a, b)
    assert diff["v"] == pytest.approx(2.0) and diff["se"] == pytest.approx(np.hypot(0.5, 0.3), abs=1e-3)
