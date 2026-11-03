"""phase206 地方の木を表示の目安に使う前の調べ(scripts/phase206_nar_tree_display.py)。合成の DB と合成のデータだけ。"""
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import nar_market_base as nmb  # noqa: E402
import nar_predict  # noqa: E402
import phase191_nar_tree_residual as p191  # noqa: E402
import phase206_nar_tree_display as p206  # noqa: E402
from db_window import WindowError  # noqa: E402
from keiba_ai import nar_model as nm  # noqa: E402

CFG = json.loads(p191.CFG_PATH.read_text(encoding="utf-8"))  # M0*(読むだけ)
NV1 = len(nm.FEATURES)


class _Tree:
    """predict が列 0 の 0.1 倍を返す木の代わり。"""

    def predict(self, X):
        return 0.1 * np.nan_to_num(X[:, 0])


def _features(nums, seed=0):
    rng = np.random.default_rng(seed)
    return {"names": list(nm.FEATURES), "horse_numbers": list(nums), "X": rng.normal(size=(len(nums), NV1)).round(6).tolist()}


def _pred_db(path: Path, rows: list[dict]) -> Path:
    """nar_predictions だけの DB(races・entries・payouts は無い。読めば落ちる)。"""
    c = sqlite3.connect(path)
    c.executescript(nar_predict.SCHEMA)
    for i, r in enumerate(rows):
        base = {"race_id": r["race_id"], "race_date": r["race_date"], "track_code": r["race_id"][4:6], "race_number": 1,
                "post_time": f"{r['race_date']}T15:00:00+09:00", "predicted_at": f"{r['race_date']}T09:00:00+09:00",
                "status": r.get("status", "ok"), "post_hoc": r.get("post_hoc", 0), "model_sha256": "m", "model_status": "s",
                "code_sha256": f"c{i}", "features_json": json.dumps(r["features"]), "features_sha256": f"f{i}",
                "race_json": json.dumps({"track_code": r["race_id"][4:6], "distance_m": 1400, "track_condition": r.get("cond")})}
        c.execute(f"INSERT INTO nar_predictions ({','.join(base)}) VALUES ({','.join('?' * len(base))})", tuple(base.values()))
    c.commit()
    c.close()
    return path


def test_band_index_edges():
    v = np.array([0.5, 0.8, 0.99, 1.0, 1.249, 1.25, 1.5, 9.0])
    assert p206.band_index(v).tolist() == [0, 1, 2, 3, 4, 5, 6, 6]
    assert len(p206.band_names()) == len(p206.EDGES) - 1


def test_live_race_columns_and_centering():
    nums = [1, 2, 3, 4, 5, 6]
    row = {"race_id": "202644110101", "race_date": "2026-10-11", "features_json": json.dumps(_features(nums)),
           "race_json": json.dumps({"track_code": "44", "distance_m": 1400, "track_condition": "重"})}
    odds = {1: 2.0, 2: 3.5, 3: 6.0, 4: 10.0, 5: 25.0, 6: 50.0}
    lr, why = p206.live_race(row, odds, CFG, ["44"], {("44", 1400): 0.0})
    assert why is None and lr["X"].shape == (6, len(p206.COLS))
    X = lr["X"]
    mk = X[:, NV1:NV1 + len(p191.MKT)]
    assert np.allclose(mk[:, p191.MKT.index("log_q")], np.log(lr["q"]))
    assert mk[:, p191.MKT.index("pop")].tolist() == [1, 2, 3, 4, 5, 6]
    assert (mk[:, p191.MKT.index("field_n")] == 6).all() and (mk[:, p191.MKT.index("cond_ord")] == 2.0).all()
    assert (mk[:, p191.MKT.index("track")] == 0.0).all() and (mk[:, p191.MKT.index("is_turf")] == 0.0).all()
    assert np.allclose(lr["p0"], nmb.race_win_probs(CFG, lr["q"]))
    assert np.allclose(X[:, NV1 + len(p191.MKT):].mean(axis=0), 0.0)  # 差の列はレース内の平均との差


def test_live_race_drops_horses_without_odds_and_needs_five():
    nums = [1, 2, 3, 4, 5, 6]
    row = {"race_id": "202644110101", "race_date": "2026-10-11", "features_json": json.dumps(_features(nums)),
           "race_json": json.dumps({"track_code": "99", "distance_m": 1400})}
    lr, why = p206.live_race(row, {1: 2.0, 2: 3.0, 3: 5.0, 4: 9.0, 5: 20.0}, CFG, ["44"], {})
    assert why is None and lr["dropped_no_odds"] == 1 and lr["hn"].tolist() == [1, 2, 3, 4, 5]
    assert np.isnan(lr["X"][:, NV1 + p191.MKT.index("track")]).all() and not lr["track_known"]
    assert np.isnan(lr["X"][:, NV1 + p191.MKT.index("cond_ord")]).all()  # 馬場が無ければ欠け
    _lr, why = p206.live_race(row, {1: 2.0, 2: 3.0, 3: 5.0, 4: 9.0}, CFG, ["44"], {})
    assert why == "lt5_with_odds"
    bad = {**row, "features_json": json.dumps({**_features(nums), "names": ["x"] * NV1})}
    assert p206.live_race(bad, {n: 3.0 for n in nums}, CFG, ["44"], {})[1] == "feature_names_mismatch"


def test_score_races_matches_stack_path():
    rng = np.random.default_rng(3)
    races = []
    for k in range(4):
        n = 5 + k
        q = rng.dirichlet(np.ones(n))
        races.append({"q": q, "n": n, "w": 0, "p0": nmb.race_win_probs(CFG, q), "X": rng.normal(size=(n, len(p191.ALL)))})
    trees = [_Tree(), _Tree()]
    d = p191.stack(races, p206.COLS)
    a = nmb.race_split(nmb.softmax_by_race(1.02 * p191.score_b(trees, d), d), races)
    b = p206.score_races([r["X"] for r in races], [r["p0"] for r in races], trees, 1.02)
    assert max(np.abs(x - y).max() for x, y in zip(a, b)) < 1e-12
    assert all(abs(x.sum() - 1.0) < 1e-12 for x in b)


def test_live_part_reads_only_pre_race_tables(tmp_path):
    nums = list(range(1, 9))
    db = _pred_db(tmp_path / "nar.db", [
        {"race_id": "202644110101", "race_date": "2026-10-11", "features": _features(nums, 1), "cond": "良"},
        {"race_id": "202665110101", "race_date": "2026-10-11", "features": _features(nums, 2)},  # 帯広は外す
        {"race_id": "202644110102", "race_date": "2026-10-11", "features": _features(nums, 3), "post_hoc": 1},  # 発走後は外す
        {"race_id": "202644120101", "race_date": "2026-10-12", "features": _features(nums, 4)},  # 写しが無い
        {"race_id": "202644090101", "race_date": "2026-09-01", "features": _features(nums, 5)},  # 窓の外(取り置き)
    ])
    seen = []

    def odds_fn(conn, rid, post_time):
        seen.append(rid)
        if rid == "202644120101":
            return {}, None
        return {n: 1.5 + n for n in nums}, post_time.replace("15:00", "14:40")

    ev_v = np.array([0.9, 1.3, 1.0, 0.7])
    cal = {"tag": {"share": 0.25}, "tag_per_race": {"share_races": {"0": 0.5}}}
    out = p206.live_part(CFG, ["44"], {}, [_Tree()], 1.0, cal, {"v": ev_v, "pop": np.array([1, 5, 9, 2])}, nar_db=db, odds_fn=odds_fn)
    assert sorted(seen) == ["202644110101", "202644120101"]
    assert out["races"] == 1 and out["skipped"] == {"no_snapshot_in_60min": 1} and out["horses"] == 8
    assert out["snapshot_minutes_before_post"]["0.5"] == 20.0
    assert out["cond_present_share"] == 1.0 and out["features_all_finite"]


def test_counts_uses_last_pre_race_line_per_race(tmp_path):
    rows = [{"race_id": "A", "date": "2026-11-04", "built_at": "2026-11-04T10:00:00+09:00", "model_sha256": "m",
             "horses": {"1": {"show": True}, "2": {"show": True}}},
            {"race_id": "A", "date": "2026-11-04", "built_at": "2026-11-04T14:00:00+09:00", "model_sha256": "m",
             "horses": {"1": {"show": True}, "2": {"show": False}}},
            {"race_id": "B", "date": "2026-11-05", "built_at": "2026-11-05T10:00:00+09:00", "model_sha256": "m",
             "horses": {"3": {"show": False}}}]
    rows += [{"race_id": "C", "date": "2026-11-05", "built_at": "2026-11-05T10:00:00+09:00", "model_sha256": "other",
              "horses": {"4": {"show": True}}}]
    (tmp_path / "2026-11.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\nbroken\n", encoding="utf-8")
    c = p206.counts(tmp_path, count_from="2026-11-04", model_sha="m")
    assert c["races"] == 2 and c["shown_horses"] == 1 and not c["reached"] and c["first_date"] == "2026-11-04"
    assert c["races_not_counted(前の日・別の版)"] == 1  # 別の版の行は数えない
    c2 = p206.counts(tmp_path, count_from="2026-11-05", model_sha="m")
    assert c2["races"] == 1 and c2["shown_horses"] == 0  # 数え始めより前の日は数えない
    assert p206.counts(tmp_path / "none")["races"] == 0
    assert p206.COUNT_MODEL_SHA == json.loads((ROOT / "reports" / "phase206_logs" / "export.json").read_text(encoding="utf-8"))["model_sha256"]
    assert p206.COUNT_MODEL_SHA == hashlib.sha256(p206.MODEL_OUT.read_bytes()).hexdigest()  # 書き出しを替えたら数える版も決め直す


def test_research_window_stops_before_holdout():
    with pytest.raises(WindowError):
        p191.load_all(start="2026-01-01", end="2026-07-01")
