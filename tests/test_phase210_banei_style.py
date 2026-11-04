"""phase210 探索の特徴(scripts/phase210_banei_style.py)。合成のデータと合成の DB だけ。"""
import json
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


def test_fwd_count_reads_only_ids_and_dates(tmp_path):
    db = tmp_path / "nar.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE races (race_id TEXT, date TEXT)")
    rows = [("202665093001", "2026-09-30")] + [(f"2026651001{i:02d}", "2026-10-01") for i in range(1, 13)] + \
           [(f"2026651002{i:02d}", "2026-10-02") for i in range(1, 13)] + [("202644100301", "2026-10-03")]
    c.executemany("INSERT INTO races VALUES (?,?)", rows)
    c.commit()
    c.close()
    monkeypatch_target = 20
    out = p210.fwd_count(db, today="2026-10-05")
    assert out["races"] == 24 and out["days"] == 2 and out["end_date"] is None  # 9/30 と平地は数えない
    old = p210.FWD_RACES
    try:
        p210.FWD_RACES = monkeypatch_target
        assert p210.fwd_count(db, today="2026-10-05")["end_date"] == "2026-10-02"  # 20 番目のレースの開催日(その日は全部)
        assert p210.fwd_count(db, today="2026-10-02")["races"] == 12  # 今日は数えない
    finally:
        p210.FWD_RACES = old


def test_confirm_ledger_guard():
    sha = "abcdef1234567890" * 4
    with pytest.raises(p210.WindowError):
        p210.check_confirm_ledger("| 何か |", sha, 1)
    with pytest.raises(p210.WindowError):
        p210.check_confirm_ledger(f"| {p210.ledger_key(1)} | 0000aaaa1111 |", sha, 1)  # ハッシュが違う
    with pytest.raises(p210.WindowError):
        p210.check_confirm_ledger(f"| {p210.ledger_key(1)} | モデル abcdef123456… |", sha, 2)  # 回が違う
    p210.check_confirm_ledger(f"| {p210.ledger_key(1)} | モデル abcdef123456… |", sha, 1)
    assert p210.LOOKS == {1: (930, 2.797), 2: (1800, 1.977)}


def test_verdict_two_looks():
    strong = {"mean": 0.006, "lo": 0.0018, "hi": 0.0102}  # SE 約 0.00214、z 約 2.80
    assert p210.verdict(strong, 1).startswith("上積みを確認")
    mid = {"mean": 0.004, "lo": 0.0, "hi": 0.008}  # z 約 1.96
    assert p210.verdict(mid, 1).startswith("1 回目の境に届かない") and "相談" not in p210.verdict(mid, 1)
    assert p210.verdict({"mean": -0.001, "lo": -0.005, "hi": 0.003}, 1).endswith("閉じるかを相談(拘束しない)")
    assert p210.verdict({"mean": 0.004, "lo": 0.0001, "hi": 0.0079}, 2).startswith("上積みを確認")  # z 約 2.01
    assert p210.verdict({"mean": 0.002, "lo": -0.002, "hi": 0.006}, 2).startswith("弱い手がかり")
    assert p210.verdict({"mean": -0.001, "lo": -0.005, "hi": 0.003}, 2).startswith("今回のデータからは")
    assert "202665110201" in p210.FWD_EXCLUDE and p210.FWD_START == "2026-10-01" and p210.FINAL_TRAIN[1] == "2026-06-30"


def test_pre_race_q(tmp_path):
    import banei_odds as bo
    db = tmp_path / "o.db"
    conn = bo.connect(db)
    for label, odds in (("m10", (2.0, 4.0)), ("m30", (3.0, 3.0))):
        sid = conn.execute("INSERT INTO snap (race_id, label, target_at, fetched_at, page_post_time, sale_state, sha256, body) "
                           "VALUES ('r1', ?, '', '', '14:30', '不明', '', x'00')", (label,)).lastrowid
        conn.executemany("INSERT INTO snap_win VALUES (?,?,?,?,?,?,?)", [(sid, i + 1, o, None, None, None, 0) for i, o in enumerate(odds)])
    conn.commit()
    conn.close()
    assert p210.pre_race_q({"r1", "r2"}, db) == {"r1": {1: 2.0, 2: 4.0}}  # 10 分前だけ
    assert p210.pre_race_q({"r1"}, tmp_path / "none.db") == {}


def test_fit_fixed_finds_signal():
    rng = np.random.default_rng(0)
    rs = []
    for k in range(400):
        q = rng.dirichlet(np.ones(6) * 2)
        X = rng.normal(size=(6, 3))
        logit = np.log(q) + 0.5 * X[:, 1]
        p = np.exp(logit) / np.exp(logit).sum()
        rs.append({"race_id": f"r{k}", "date": "2024-05-01", "moist": 1.5, "n": 6, "w": int(rng.choice(6, p=p)), "q": q, "X": X,
                   "win_pay": np.zeros(6), "place_pay": np.zeros(6)})
    d = p209.stack(rs)
    m = p210.fit_fixed(d, d["s0"], 1e-4)
    assert m["converged"] and m["w"][1] > 0.2 and abs(m["w"][0]) < m["w"][1]


def test_final_steps_refuse_existing_output(tmp_path, monkeypatch):
    out = tmp_path / "m.json"
    out.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(p210, "MODEL_PATH", out)
    with pytest.raises(p210.WindowError):
        p210.fit_final()
    monkeypatch.setattr(p210, "LOG_DIR", tmp_path)
    (tmp_path / "confirm_look1.json").write_text("{}", encoding="utf-8")
    with pytest.raises(p210.WindowError, match="各回 1 回だけ"):
        p210.confirm(1)
    (tmp_path / "confirm_look1.json").write_text(json.dumps({"verdict": "上積みを確認(z 3.10 ≥ 2.797)"}), encoding="utf-8")
    with pytest.raises(p210.WindowError, match="1 回目で確認して終わっている"):
        p210.confirm(2)


def test_scores_of_uses_leading_columns_for_base():
    d = {"s0": np.log(np.array([0.5, 0.5])), "X": np.array([[1.0, 2.0, 9.0], [0.0, 0.0, -9.0]])}
    base = {"T": 1.0, "mean": [0.0, 0.0], "std": [1.0, 1.0], "w": [1.0, 0.0]}
    s = p210.scores_of(base, d)  # 3 列目(EXTRA)は使わない
    assert s == pytest.approx(np.log(0.5) + np.array([1.0, 0.0]))


def test_explore_refuses_existing_output(tmp_path, monkeypatch):
    out = tmp_path / "explore.json"
    out.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(p210, "OUT", out)
    with pytest.raises(p210.WindowError):
        p210.explore()
    assert p210.END == "2025-12-31"
