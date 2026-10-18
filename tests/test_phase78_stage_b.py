"""phase78 段 B: 固定・期間・評価の組み立てのテスト(合成データだけ。実データは読まない。計画書 8.5.4)。"""
import dataclasses
import json
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import jockey_lore as jl  # noqa: E402
import m003_group_compare as mg  # noqa: E402
import phase78_stage_b as sb  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402

NF = len(mg.FEATS)


def _race(i, year, rng, n=8):
    keys = [f"h{i}_{j}" for j in range(n)]
    X = rng.normal(size=(n, NF))
    strength = X[:, 0] + rng.normal(scale=1.0, size=n)
    order = np.argsort(-strength)
    finish = {keys[j]: int(np.where(order == j)[0][0]) + 1 for j in range(n)}
    odds = np.exp(-strength * 0.8) * 8 + 1.2
    inv = 1 / odds
    row = m2.RaceRow(race_id=f"r{year}{i:04d}", date=f"{year}-0{1 + i % 9}-{1 + i % 27:02d}", keys=keys, X=X, finish=finish,
                     horse_numbers={k: j + 1 for j, k in enumerate(keys)}, win_odds=dict(zip(keys, odds.tolist())),
                     conditions="", race_name="", no_history_share=0.0, a1_scores=[0.0] * n)
    return {"row": row, "year": str(year), "date": row.date, "odds": odds, "logq": np.log(inv / inv.sum()), "n": n,
            "dirt": i % 2, "y": np.array([1.0 if finish[k] <= 3 else 0.0 for k in keys]),
            "y_win": np.array([1.0 if finish[k] == 1 else 0.0 for k in keys]),
            "jcA": {"main": rng.normal(scale=0.05, size=n)}}


@pytest.fixture(scope="module")
def dev():
    rng = np.random.default_rng(0)
    return [_race(i, y, rng) for y in sb.FIT_YEARS for i in range(40)]


@pytest.fixture(scope="module")
def fixed(dev):
    fx = {"M0": sb.fit_fixed(dev), "MA": sb.fit_fixed(dev, sb.design_A)}
    snap = sb.snapshot()
    return {"at": "2026-10-18T12:00:00+09:00", "fixed": fx, "params_sha256": {k: sb.params_hash(v) for k, v in fx.items()},
            "snapshot": snap, "snapshot_sha256": sb.params_hash(snap)}


def test_fixed_matches_fit_version(dev, fixed):
    ev = [r for r in dev if r["year"] == "2024"][:10]
    spec = mg.versions()["mkt_full"]
    for name, dfn in (("M0", None), ("MA", sb.design_A)):
        ref = mg.fit_version(dev, ev, spec, dfn)
        for i, r in enumerate(ev):
            w, t = sb.predict_fixed(fixed["fixed"][name], r, r["jcA"]["main"] if dfn else None)
            assert np.max(np.abs(w - ref["pw"][i])) < 1e-12 and np.max(np.abs(t - ref["p3"][i])) < 1e-12


def test_hash_and_snapshot_guards(tmp_path, fixed):
    p = tmp_path / "fixed.json"
    p.write_text(json.dumps(fixed, default=float), encoding="utf-8")
    sb.load_fixed(p)  # 通る
    bad = json.loads(p.read_text(encoding="utf-8"))
    bad["fixed"]["M0"]["tau"] += 1e-6
    p.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(sb.StopError):
        sb.load_fixed(p)
    bad = json.loads(json.dumps(fixed, default=float))
    bad["snapshot_sha256"] = "x"
    p.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(sb.StopError):
        sb.load_fixed(p)  # 候補・腕の一覧が固定の時点と違う


def test_period_once_and_settle(tmp_path):
    pp = tmp_path / "period.json"
    with pytest.raises(sb.StopError):
        sb.set_period("2026-10-18", "2027-03-28", "2026-10-18T12:00:00", pp)  # 開始日は固定の日より後
    with pytest.raises(sb.StopError):
        sb.set_period("2026-10-24", "2027-04-04", "2026-10-18T12:00:00", pp)  # 終了日は 2027-03-31 まで
    r = sb.set_period("2026-10-24", "2027-03-28", "2026-10-18T12:00:00", pp)
    assert r["settle"] == "2027-04-18" and len(r["sha256"]) == 64
    with pytest.raises(sb.StopError):
        sb.set_period("2026-10-24", "2027-03-28", "2026-10-18T12:00:00", pp)  # 1 回だけ
    with pytest.raises(sb.StopError):
        sb.check_ready(date(2027, 4, 1), pp, tmp_path)  # 確定の待ちの前
    assert sb.check_ready(date(2027, 4, 18), pp, tmp_path)["start"] == "2026-10-24"
    (tmp_path / "stage_b.json").write_text("{}", encoding="utf-8")
    with pytest.raises(sb.StopError):
        sb.check_ready(date(2027, 4, 18), pp, tmp_path)  # 評価は 1 回だけ
    with pytest.raises(sb.StopError):
        sb.check_ready(date(2027, 4, 18), tmp_path / "none.json", tmp_path)  # 期間のファイルが無い


def _lore(rid, d, k, jockey, surface="ダート", dist=1400, pop=5):
    return jl.Row(rid, d, jockey, pop, 10.0, 1, surface, "06", dist, False, None, None, None, False, True, 0, 0, 0.0, 0.1, 0.2,
                  horse_id=k)


def _fwd(rng, fx_dev):
    """段 B の合成のレース 3 つ(1 つは馬名が欠ける、1 つは発走前のオッズが欠ける)。"""
    races, preds, meta = [], {}, {}
    for i in range(3):
        r = _race(i, 2026, rng)
        row = dataclasses.replace(r["row"], race_id=f"f{i}", date=f"2026-11-0{i + 1}")
        keys = row.keys
        names = {k: f"馬{i}_{j}" for j, k in enumerate(keys)}
        lore = {k: _lore(row.race_id, row.date, k, "99999") for k in keys}
        lore[keys[0]] = _lore(row.race_id, row.date, keys[0], "01122")  # 三浦・ダート
        races.append({"race_id": row.race_id, "date": row.date, "row": row, "dirt": 1, "names": names,
                      "numbers": {k: j + 1 for j, k in enumerate(keys)}, "final_odds": dict(row.win_odds), "lore": lore,
                      "jcA": r["jcA"]["main"]})
        pre = {names[k]: o for k, o in row.win_odds.items()}
        probs = {k: {"win": 0.1, "top3": 0.3} for k in keys}
        preds[row.race_id] = {"odds": pre, "probs": probs, "after": {keys[0]: {"win": 0.12, "top3": 0.333}}}
        meta[row.race_id] = {j + 1: ("01122" if j == 0 else "99999") for j in range(len(keys))}
    races[1]["names"][races[1]["row"].keys[2]] = None          # 馬名で結べない
    first = races[2]["row"].keys[0]
    del preds["f2"]["odds"][races[2]["names"][first]]           # 発走前のオッズが欠ける
    return races, preds, meta


def test_assemble_rules(fixed):
    rng = np.random.default_rng(1)
    races, preds, meta = _fwd(rng, fixed)
    ev, ev1, cnt = sb.assemble(races, preds, meta, fixed, "pre")
    assert cnt["races"] == 1 and cnt["excluded_name_unmatched"] == 1 and cnt["excluded_pre_odds_missing"] == 1
    k0 = races[0]["row"].keys[0]
    # 三浦 × ダート(H-b)は meta の騎手で当たる
    assert ev["hits"]["H-b"][0] and ev["hits"]["H-b"].sum() == 1
    # A1-cur は after、A1-0 は probs_json
    assert ev1["tA"][0] == 0.333 and ev1["t0"][0] == 0.3 and ev1["tA"][1] == 0.3
    # 期間の外のレースは入らない(load_forward の絞り込みの前提: assemble は渡されたレースだけ)
    assert set(ev["race"]) == {"f0"}
    assert k0  # noqa


def test_pre_vs_final_popularity_and_jockey_change(fixed):
    rng = np.random.default_rng(2)
    races, preds, meta = _fwd(rng, fixed)
    r0 = races[0]
    keys = r0["row"].keys
    # 発走前は 4 番人気、確定は 2 番人気になる馬を作る(R1 = 三浦 × ダート × 1〜3番人気)
    fin = sorted(keys, key=lambda k: r0["final_odds"][k])
    target = fin[1]
    pre = {r0["names"][k]: v for k, v in r0["final_odds"].items()}
    lowest = sorted(pre.values())
    pre[r0["names"][target]] = (lowest[3] + lowest[4]) / 2  # 発走前は 4 番人気
    preds["f0"]["odds"] = pre
    j = keys.index(target)
    meta["f0"] = {n: ("01122" if n == j + 1 else "99999") for n in range(1, len(keys) + 1)}  # 予測の時点の騎手は三浦
    ev_pre, _, cnt = sb.assemble(races[:1], preds, meta, fixed, "pre")
    ev_fin, _, _ = sb.assemble(races[:1], preds, meta, fixed, "final")
    assert not ev_pre["hits"]["R1"][j] and ev_fin["hits"]["R1"][j]
    assert cnt["horses_jockey_changed_after_prediction"] == 2  # DB の騎手(h0 = 三浦)と meta の騎手が違う馬が 2 頭


def test_outcomes_do_not_change_conditions_or_market(fixed):
    rng = np.random.default_rng(3)
    races, preds, meta = _fwd(rng, fixed)
    ev1, _, _ = sb.assemble(races[:1], preds, meta, fixed, "pre")
    r = races[0]
    fin = list(r["row"].finish.values())[::-1]
    r2 = dict(r, row=dataclasses.replace(r["row"], finish=dict(zip(r["row"].keys, fin))))
    ev2, _, _ = sb.assemble([r2], preds, meta, fixed, "pre")
    assert all((ev1["hits"][c] == ev2["hits"][c]).all() for c in ev1["hits"])
    assert np.allclose(ev1["t0"], ev2["t0"]) and np.allclose(ev1["tA"], ev2["tA"]) and not np.array_equal(ev1["y3"], ev2["y3"])


def test_evaluate_all_runs_and_restores_years(fixed):
    rng = np.random.default_rng(4)
    races, preds, meta = _fwd(rng, fixed)
    ev, ev1, _ = sb.assemble(races, preds, meta, fixed, "pre")
    saved = sb.tr.EVAL_YEARS
    out = sb.evaluate_all(ev, ev1, n_boot=20)
    assert sb.tr.EVAL_YEARS == saved
    assert "M±ext" in out["arms"] and "only_C20" in out["arms"] and set(out["a1"]) == {"A1-0", "A1-cur", "A1-±"}
    assert "C20" in sb.arms_stage_b()["M±ext"]["cands"]
