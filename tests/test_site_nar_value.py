"""phase206 地方の札「人気のわりに来そう」(scripts/site_nar_value.py と site_nar・site_glance の表示)。合成のデータと書き出しの JSON だけ。"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import build_site  # noqa: E402
import phase206_nar_tree_display as p206  # noqa: E402
import site_glance  # noqa: E402
import site_nar  # noqa: E402
import site_nar_value as snv  # noqa: E402
from keiba_ai import nar_model as nm  # noqa: E402

JST = timezone(timedelta(hours=9))
NV1 = len(nm.FEATURES)
NCOL = len(p206.COLS)
M0 = json.loads(snv.M0_PATH.read_text(encoding="utf-8"))


def _fake_art(tag_v=1.25, pop_max=8):
    """列 0(近 5 走の着順の平均)≤ 0.5 の馬に +1.0 を足すだけの木 1 本。"""
    tree = {"baseline": 0.0, "nodes": {"value": [0.0, 1.0, 0.0], "feature_idx": [0, 0, 0], "num_threshold": [0.5, 0.0, 0.0],
                                       "missing_go_to_left": [0, 0, 0], "left": [1, 0, 0], "right": [2, 0, 0], "is_leaf": [0, 1, 1],
                                       "is_categorical": [0, 0, 0], "bitset_idx": [0, 0, 0]},
            "raw_left_cat_bitsets": [], "known_cat_bitsets": [], "f_idx_map": [0] * NCOL, "cat_cols": [], "num_cols": list(range(NCOL)),
            "categories": []}
    return {"v1_features": list(nm.FEATURES), "_m0": M0, "track_codes": ["44"], "surface_major": {"44|1400": 0.0}, "nu": 1.0, "T": 1.0,
            "tag_v": tag_v, "tag_pop_max": pop_max, "_trees": [snv._np_tree(tree)], "_sha256": "x"}


def _race(nums, good, odds, **kw):
    X = np.ones((len(nums), NV1))
    for n in good:
        X[nums.index(n), 0] = 0.0
    fj = {"names": list(nm.FEATURES), "horse_numbers": nums, "X": X.tolist()}
    post = (datetime.now(JST) + timedelta(hours=1)).isoformat(timespec="seconds")
    r = {"race_id": "202644110101", "race_date": "2026-11-04", "status": "ok", "post_hoc": 0, "post_time": post,
         "predicted_at": "2026-11-04T09:00:00+09:00", "features_json": json.dumps(fj),
         "race": {"track_code": "44", "distance_m": 1400, "track_condition": None},
         "signals": {"odds": odds, "pop_at": "2026-11-04T14:30:00+09:00"},
         "horses": [{"horse_number": n, "post_position": (n + 1) // 2, "horse_name": f"馬{n}"} for n in nums]}
    r.update(kw)
    return r


NUMS = list(range(1, 11))
ODDS = {n: float(1.5 * n + 0.5) for n in NUMS}  # 馬番の順に人気 1〜10


def test_tree_predict_matches_sklearn_with_categorical_first():
    rng = np.random.default_rng(0)
    n = 20000
    X = np.column_stack([rng.normal(size=n), rng.integers(0, 6, n).astype(float) * 2, rng.normal(size=n)])
    y = np.isin(X[:, 1], [2, 8]) * 1.5 + X[:, 0] - 0.5 * X[:, 2] + rng.normal(scale=0.3, size=n)
    X[::40, 0] = np.nan
    X[::55, 1] = np.nan
    reg = HistGradientBoostingRegressor(max_iter=1, learning_rate=1.0, categorical_features=np.array([False, True, False]),
                                        max_leaf_nodes=31, min_samples_leaf=50, l2_regularization=1.0, random_state=0)
    reg.fit(X, y, sample_weight=rng.uniform(0.5, 2, n))
    t = snv._np_tree(json.loads(json.dumps(p206.export_tree(reg))))
    assert sum(p206.export_tree(reg)["nodes"]["is_categorical"]) >= 1
    Xt = np.column_stack([rng.normal(size=3000), rng.choice([-1.0, 0, 1, 2, 4, 6, 8, 10, 11, 99, np.nan], 3000), rng.normal(size=3000)])
    Xt[::7, 0] = np.nan
    assert np.abs(snv.tree_predict(t, Xt) - reg.predict(Xt)).max() == 0.0  # 知らない値・負・欠けも同じ
    assert np.abs(snv.tree_predict(t, X) - reg.predict(X)).max() == 0.0


def test_real_artifact_loads_and_guards_market_config(tmp_path):
    art = snv.load()
    assert art is not None and len(art["cols"]) == NCOL and art["tag_v"] == 1.25 and art["tag_pop_max"] == 8
    assert len(art["_trees"]) == art["best_rounds"] == 20 and art["v1_features"] == list(nm.FEATURES)
    other = tmp_path / "m0.json"
    other.write_text(snv.M0_PATH.read_text(encoding="utf-8") + " ", encoding="utf-8")
    assert snv.load(snv.MODEL_PATH, other) is None  # 市場の config が書き出したときと違えば出さない
    assert snv.load(tmp_path / "missing.json") is None


def test_compute_tags_only_popular_enough_and_sorted():
    art = _fake_art()
    info = snv.compute(_race(NUMS, good=[2, 5, 10], odds=ODDS), art)
    assert info["show"] == [5, 2] or info["show"] == [2, 5]
    assert 10 not in info["show"] and info["v"][10] >= 1.25  # 9 番人気以下は出さない
    assert all(info["v"][a] >= info["v"][b] for a, b in zip(info["show"], info["show"][1:]))
    assert abs(sum(info["p_tree"].values()) - 1) < 1e-12 and abs(sum(info["p_market"].values()) - 1) < 1e-12
    assert snv.compute(_race(NUMS, good=[], odds=ODDS), art)["show"] == []
    s_keys = snv.compute(_race(NUMS, good=[2], odds={str(k): v for k, v in ODDS.items()}), art)
    assert s_keys["show"] == [2]  # 単勝の馬番が文字でも同じ


def test_compute_out_of_scope_and_unknown():
    art = _fake_art()
    assert snv.compute(_race(NUMS, [2], ODDS, post_hoc=1), art) is None
    assert snv.compute(_race(NUMS, [2], ODDS, status="failed"), art) is None
    assert snv.compute(_race(NUMS, [2], ODDS, race_id="202665110101"), art) is None  # 帯広
    assert snv.compute(_race([1, 2, 3, 4], [2], {n: 3.0 for n in range(1, 5)}), art) is None  # 5 頭未満
    assert snv.compute(_race(NUMS, [2], ODDS, signals={"odds": {}}), art) == {"unknown": "no_odds"}
    assert snv.compute(_race(NUMS, [2], {1: 2.0, 2: 3.0, 3: 4.0}), art) == {"unknown": "lt5_with_odds"}
    one_scratched = {n: o for n, o in ODDS.items() if n != 7}
    assert 7 not in snv.compute(_race(NUMS, [2], one_scratched), art)["v"]  # 単勝の無い馬(取消)は外して計算


def test_tag_and_glance_rendering():
    info = snv.compute(_race(NUMS, [2], ODDS), _fake_art())
    tag = snv.tag_html(info, 2, site_nar._bs().e)
    assert "class='tag blue'" in tag and snv.LABEL in tag and "回収率は87%・78%" in tag
    assert snv.tag_html(info, 3, site_nar._bs().e) == "" and snv.tag_html({"unknown": "no_odds"}, 2, str) == ""
    assert site_glance.VALUE_LABEL == snv.LABEL
    r = {**_race(NUMS, [2], ODDS), "value": info}
    h = build_site.soon_helpers()
    it = {"kind": "nar", "top": {"pop": 3}, "dangers": [], "front_n": 1, "bias": "記録なし", "pop_at": None, "value": site_nar.value_item(r)}
    html = site_glance.glance_card(it, h)
    assert html.count("glance-row") == 3 and "馬2<small>2番人気</small>" in html and "人気のわりに来そう" in html
    assert "なし" in site_glance.glance_card({**it, "value": site_nar.value_item({**r, "value": {**info, "show": []}})}, h)
    assert "確認できない" in site_glance.glance_card({**it, "value": site_nar.value_item({**r, "value": {"unknown": "no_odds"}})}, h)
    assert site_glance.glance_card({**it, "value": None}, h).count("glance-row") == 2
    assert site_nar.value_tag(r, 2) and not site_nar.value_tag(r, 3)


def test_synthetic_s_tag_is_gone_from_nar_rows():
    r = {"signals": {"by_num": {1: []}, "s": {1: 2.0}}}
    assert site_nar.signal_tags(r, 1) == ""  # 合成 S は出さない(phase206 で替えた)


def test_record_pre_race_only_and_dedup(tmp_path):
    art = _fake_art()
    r = _race(NUMS, [2], ODDS)
    info = snv.compute(r, art)
    snv._LAST.clear()
    assert snv.record(r, info, art, log_dir=tmp_path) is True
    assert snv.record(r, info, art, log_dir=tmp_path) is False  # 同じ内容は書かない
    rows = [json.loads(x) for x in (tmp_path / "2026-11.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1 and rows[0]["horses"]["2"]["show"] is True and rows[0]["horses"]["3"]["show"] is False
    assert not any(k in rows[0]["horses"]["2"] for k in ("finish", "finish_position", "payout"))  # 結果は書かない
    late = {**r, "post_time": (datetime.now(JST) - timedelta(minutes=1)).isoformat(timespec="seconds")}
    assert snv.record(late, snv.compute(late, art), art, log_dir=tmp_path / "b") is False  # 発走後は書かない
    assert snv.record(r, {"unknown": "no_odds"}, art, log_dir=tmp_path / "c") is False
