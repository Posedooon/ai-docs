"""phase172 展開のシミュレーション: 周辺が ρ に依らないこと、ρ で順位相関が上がること、同着の順位、起伏の帯の対応表。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai import course_elevation as ce  # noqa: E402
from keiba_ai import formation_prob as fp  # noqa: E402
from keiba_ai import race_sim  # noqa: E402


def _race(h=10, seed=1):
    rng = np.random.default_rng(seed)
    exp3, expl, nh = rng.uniform(0, 1, h), rng.uniform(0, 1, h), np.zeros(h)
    part = {"p3": {"show": True, "tau": 0.36, "b": -1.0, "delta": 1.0}, "p4": {"show": True, "tau": 0.36, "b": -1.0, "delta": 1.0}}
    s3, k3 = fp.point_params(exp3, nh, part, "p3")
    s4, k4 = fp.point_params(expl, nh, part, "p4")
    hp = rng.dirichlet(np.ones(h))
    win = rng.dirichlet(np.ones(h) * 0.7)
    return hp, s3, k3, s4, k4, np.log(win), win


def test_marginals_do_not_depend_on_rho():
    hp, s3, k3, s4, k4, sf, win = _race()
    n = 40000
    a = race_sim.sample(hp, s3, k3, s4, k4, sf, 0.0, 0.0, n, np.random.default_rng(2))
    b = race_sim.sample(hp, s3, k3, s4, k4, sf, 0.9, 0.9, n, np.random.default_rng(3))
    for ra, rb in zip(a, b):
        assert np.abs(fp.group_probs(ra) - fp.group_probs(rb)).max() < 0.02
    assert np.abs((b[2] == 1).mean(axis=0) - win).max() < 0.015       # 勝つ割合 = 勝率
    assert np.abs((b[0] == 1).mean(axis=0) - hp).max() < 0.015        # 3 角の先頭 = ハナの確率


def test_marginal_matches_formation_sampler():
    hp, s3, k3, s4, k4, sf, _w = _race(seed=5)
    n = 40000
    ours = race_sim.sample(hp, s3, k3, s4, k4, sf, 0.6, 0.4, n, np.random.default_rng(7))
    ref3 = fp.sample_ranks(s3, n, np.random.default_rng(8), hp, k3)
    ref4 = fp.sample_ranks(s4, n, np.random.default_rng(9), None, k4)
    assert np.abs(fp.group_probs(ours[0]) - fp.group_probs(ref3)).max() < 0.02
    assert np.abs(fp.group_probs(ours[1]) - fp.group_probs(ref4)).max() < 0.02


def test_rho_raises_rank_correlation():
    hp, s3, k3, s4, k4, sf, _w = _race(seed=11)
    lo = race_sim.sample(hp, s3, k3, s4, k4, sf, 0.0, 0.0, 3000, np.random.default_rng(1))
    hi = race_sim.sample(hp, s3, k3, s4, k4, sf, 0.9, 0.9, 3000, np.random.default_rng(1))
    f = lambda r, i, j: race_sim.spearman_rows(r[i].astype(float), r[j].astype(float)).mean()  # noqa: E731
    assert f(hi, 0, 1) > f(lo, 0, 1) + 0.05
    assert f(hi, 1, 2) > f(lo, 1, 2) + 0.05


def test_keep_lead_only_changes_4c():
    """phase175: keep_lead は 4 角の順位だけを変える(3 角・ゴールは同じ乱数で完全に一致、0 なら 4 角も一致)。"""
    hp, s3, k3, s4, k4, sf, _w = _race(seed=13)
    base = race_sim.sample(hp, s3, k3, s4, k4, sf, 0.9, 0.5, 2000, np.random.default_rng(4))
    zero = race_sim.sample(hp, s3, k3, s4, k4, sf, 0.9, 0.5, 2000, np.random.default_rng(4), keep_lead=0.0)
    kept = race_sim.sample(hp, s3, k3, s4, k4, sf, 0.9, 0.5, 2000, np.random.default_rng(4), keep_lead=0.7)
    for x, y in zip(base, zero):
        assert (x == y).all()
    assert (kept[0] == base[0]).all() and (kept[2] == base[2]).all()
    assert not (kept[1] == base[1]).all()


def test_keep_lead_rate():
    """3 角の先頭が 4 角でも先頭の割合 = π + (1 − π)·(つながないときの割合)。π = 1 なら必ず保つ。"""
    hp, s3, k3, s4, k4, sf, _w = _race(seed=17)
    n = 20000
    keep = lambda r: (r[1][np.arange(n), np.argmin(r[0], axis=1)] == 1).mean()  # noqa: E731
    p0 = keep(race_sim.sample(hp, s3, k3, s4, k4, sf, 0.9, 0.5, n, np.random.default_rng(5)))
    p6 = keep(race_sim.sample(hp, s3, k3, s4, k4, sf, 0.9, 0.5, n, np.random.default_rng(5), keep_lead=0.6))
    assert keep(race_sim.sample(hp, s3, k3, s4, k4, sf, 0.9, 0.5, n, np.random.default_rng(5), keep_lead=1.0)) == 1.0
    assert abs(p6 - (0.6 + 0.4 * p0)) < 0.015


def test_avg_ranks_and_spearman_with_ties():
    assert list(race_sim.avg_ranks(np.array([1, 1, 3, 4]))) == [1.5, 1.5, 3.0, 4.0]
    assert abs(race_sim.spearman([1, 2, 3, 4], [1, 2, 3, 4]) - 1.0) < 1e-12
    assert race_sim.spearman([1, 1, 1], [1, 2, 3]) is None


def test_bands_words():
    lap, s = 2000.0, 500.0
    t = (lap - 2 * s) / 2
    ent = {"profile": [
        {"where": "3〜4角", "slope": "ゆるい下り", "m": 1.6, "approx": True},
        {"where": "4角〜直線", "slope": "ゆるい下り"},
        {"where": "ゴール前", "slope": "急な上り(勾配1.5%)", "m": 2.2, "from_goal": [180, 70]},
        {"where": "全体", "slope": "ほぼ平坦"},
        {"where": "2角", "slope": "丘"},
    ]}
    b = ce.bands(ent, lap, s)
    assert [x["kind"] for x in b] == ["down", "down", "up", "other"]
    assert (b[0]["hi"], b[0]["lo"]) == (s + 0.75 * t, s + 0.25 * t) and b[0]["label"] == "ゆるい下り 約1.6m" and b[0]["approx"]
    assert (b[1]["hi"], b[1]["lo"]) == (s + 0.25 * t, s / 2)
    assert (b[2]["hi"], b[2]["lo"]) == (180.0, 70.0) and not b[2]["approx"] and b[2]["label"] == "急な上り 2.2m"
    assert b[3]["label"] == "起伏"


def test_bands_cover_all_jra_profiles():
    """公式の言葉は全部、近似図の位置に置ける(平坦は出さない)。"""
    import json
    master = json.loads((ROOT / "config" / "course_master.json").read_text(encoding="utf-8"))
    data = ce.load()
    missed = []
    for code, tr in data["jra"].items():
        mt = master["tracks"].get(code)
        if not mt:
            continue
        for key, ent in tr.items():
            if key == "name":
                continue
            variants = [("dirt", ent)] if key == "dirt" else list(ent.items())
            for v, e in variants:
                spec = mt["dirt"] if key == "dirt" else mt["turf"].get(v)
                if not spec or "lap" not in spec:
                    continue
                lap = spec["lap"] if isinstance(spec["lap"], (int, float)) else spec["lap"].get("A")
                st = spec["straight"] if isinstance(spec["straight"], (int, float)) else spec["straight"].get("A", spec["straight"].get("*"))
                want = sum(1 for p in e.get("profile") or [] if ce.slope_kind(p.get("slope")) != "flat")
                got = len(ce.bands(e, lap, st))
                if got != want:
                    missed.append((code, key, v, got, want))
    assert not missed, missed


def test_bands_chain_without_overlap():
    """「向正面の半ば〜3角 上り」→「3角〜4角 下り」(京都)のように続く区間は重ならない。"""
    ent = {"profile": [{"where": "向正面の半ば〜3角", "slope": "上り"}, {"where": "3角〜4角", "slope": "一気の下り"}]}
    a, b = ce.bands(ent, 1894.3, 403.7)
    assert a["lo"] == b["hi"]


def test_anim_html_adds_sim_and_falls_back():
    """build_site.anim_html: 全頭の材料と勝率がそろえば sim_link つきで描き直す。1 頭でも欠ければ None(今までのページ)。"""
    import json
    sys.path.insert(0, str(ROOT / "scripts"))
    import build_site
    from keiba_ai import replay
    data = {"mode": "prediction", "race": {"name": "テスト", "head_count": 2}, "corner_labels": ["3コーナー(予想)", "4コーナー(予想)"],
            "corner_spacing": 1.2, "horses": [{"num": 1, "name": "A", "win": 0.6, "corners": [1, 1], "finish": 1},
                                               {"num": 2, "name": "B", "win": 0.4, "corners": [2, 2], "finish": 2}], "course": None}
    page = replay.render_html(data)
    p = {"hana": 0.5, "s3": 0.0, "k3": 1.0, "s4": 0.0, "k4": 1.0}
    row = {"meta": {"replay_html": page}, "simp": {1: p, 2: p}, "tcode": "05", "surface": "芝"}
    out = build_site.anim_html(row)
    assert out is not None
    d = json.loads(build_site._DATA.search(out).group(1))
    cfg = race_sim.load_config()["jra"]
    assert set(d["sim_link"]["horses"]) == {"1", "2"} and d["sim_link"]["rho_c"] == cfg["rho_c"]
    assert d["sim_link"]["keep_lead"] == cfg.get("keep_lead", 0.0)
    assert build_site.anim_html({**row, "simp": {1: p}}) is None


def test_pre_race_horses(tmp_path):
    """phase180: 結果の取り込みの前(entries が空)は、予想の probs(キー = horse_id)と出馬表の事実(meta)の馬番・騎手を名前で合わせる。"""
    import json
    sys.path.insert(0, str(ROOT / "scripts"))
    import build_site
    from keiba_ai import replay
    probs = {"h1": {"name": "A"}, "h2": {"name": "B"}, "h9": {"name": "Z"}}
    (tmp_path / "R1.json").write_text(json.dumps({"horses": [{"name": "A", "num": 3, "jockey_id": "j1"},
                                                             {"name": "B", "num": 5, "jockey_id": None}]}), encoding="utf-8")
    page = replay.render_html({"mode": "prediction", "race": {"name": "テスト", "going": "稍重"}, "horses": [], "course": None})
    row = {"rid": "R1", "a1": ({"probs_json": json.dumps(probs)}, "auto"), "v2": None,
           "meta": {"horses": {"A": {}, "B": {}}, "replay_html": page}}  # Z は展開予想にいない(取消)
    assert build_site.pre_race_horses(row, tmp_path) == [{"horse_number": 3, "horse_id": "h1", "jockey_id": "j1"},
                                                         {"horse_number": 5, "horse_id": "h2", "jockey_id": None}]
    assert build_site.replay_race(row["meta"])["going"] == "稍重"
    assert build_site.pre_race_horses({**row, "meta": {"horses": {"A": {}, "B": {}, "Z": {}}}}, tmp_path) == []  # 馬番の分からない馬がいれば出さない
    assert build_site.pre_race_horses({**row, "rid": "R2"}, tmp_path) == []  # meta が無い
    assert build_site.pre_race_horses({**row, "a1": None}, tmp_path) == []
