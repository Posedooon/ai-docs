"""phase274 v1.2 条件と組み合わせて探す(scripts/phase274_cond.py)。1 回だけの調べなので全体テストの外(tests/oneshot)。

走らせ方: uv run pytest tests/oneshot/test_phase274_cond.py -p no:cacheprovider
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np

import phase274_cond as c
import phase274_trainer_jockey as p

CLS = ("新馬", "未勝利", "1勝", "2勝", "3勝以上")
DIST = ("短", "マイル", "中", "長")
TYPE = ("2歳", "3歳", "古馬")


def _block(seed_first: int, seed_second: int, planted: float = 0.0, turf_shift: float = 0.0):
    """調教師 40・騎手 30(各調教師に主な騎手 3 人)。前半 80 日・後半 80 日。作りは固定で、着順だけ半期ごとの種で変わる。

    planted: 調教師 0〜11 の 1 番目の主な騎手の組は、ローカルのレースだけ 3着内がこの分だけ多い(前半も後半も)。
    turf_shift: 芝のレースは全部の馬の 3着内がこの分だけ多い(物差しのずれ)。
    """
    rng, out = np.random.default_rng(1), {0: np.random.default_rng(seed_first), 1: np.random.default_rng(seed_second)}
    regular = {t: rng.choice(30, size=3, replace=False) for t in range(40)}
    cols: dict[str, list] = {k: [] for k in ("date", "half", "race", "horse", "trainer", "jockey", "band", "klass", "e3", "ew", "top3", "win",
                                             "wret", "pret")}
    attrs = {}
    for d in range(160):
        half = int(d >= 80)
        day = (date(2012, 1, 1) + timedelta(days=d * 10) if d < 80 else date(2015, 1, 1) + timedelta(days=(d - 80) * 8)).isoformat()
        for k in range(12):
            rid, n = f"{day}-{k:02d}", int(rng.choice([7, 10, 12]))
            attrs[rid] = {"cls": CLS[k % 5], "surf": "芝" if (d + k) % 2 else "ダート", "dist": DIST[k % 4],
                          "venue": "4場" if k < 6 else "ローカル", "type": TYPE[k % 3]}
            s = rng.gamma(2.0, size=n)
            q = s / s.sum()
            rank = np.argsort(np.argsort(-q)) + 1
            for i in range(n):
                t = int(rng.integers(40))
                j = int(regular[t][0]) if rng.random() < 0.5 else int(rng.choice(regular[t])) if rng.random() < 0.8 else int(rng.integers(30))
                e3 = min(3 * q[i], 0.9)
                bonus = (planted if (t < 12 and j == int(regular[t][0]) and attrs[rid]["venue"] == "ローカル") else 0.0) \
                    + (turf_shift if attrs[rid]["surf"] == "芝" else 0.0)
                top3 = float(out[half].random() < min(e3 + bonus, 1.0))
                win = float(out[half].random() < q[i])
                for key, v in (("date", day), ("half", half), ("race", rid), ("horse", f"h{t}_{int(rng.integers(6))}"), ("trainer", f"t{t:02d}"),
                               ("jockey", f"j{j:02d}"), ("band", p.band_of(int(rank[i]))), ("klass", "flat" if k < 9 else "special"),
                               ("e3", e3), ("ew", q[i]), ("top3", top3), ("win", win), ("wret", 0.8 / q[i] * win), ("pret", 1.5 * top3)):
                    cols[key].append(v)
    arr = lambda k, t: np.array(cols[k], dtype=t)  # noqa: E731
    rides = p.Rides(arr("date", object), arr("half", np.int64), arr("race", object), arr("horse", object), arr("trainer", object),
                    arr("jockey", object), arr("band", np.int64), arr("klass", object), arr("e3", float), arr("ew", float), arr("top3", float),
                    arr("win", float), arr("wret", float), arr("pret", float), {})
    return rides, attrs


def test_labels_use_only_selection_period_and_earlier_runs():
    """騎手の格・割合・間隔・乗り替わりの札の決め方に、見る期間(後半)の着順が混ざったら落ちる。"""
    a = c.build_sample("a", *_block(2, 3), "jra")
    b = c.build_sample("b", *_block(2, 4), "jra")
    assert not np.array_equal(a.C.R.top3, b.C.R.top3)  # 後半の着順は確かに違う
    for fam in ("jgrade", "share", "jgrade_share", "gap", "switch", "switch_share", "band", "heads", "cls"):
        assert a.lab[fam].tolist() == b.lab[fam].tolist(), fam
    assert {"上位の騎手", "その他の騎手"} == set(a.lab["jgrade"].tolist())
    assert set(a.lab["gap"].tolist()) >= {None, "28日以内"}


def test_planted_condition_is_found_checked_and_carried(monkeypatch):
    """条件の結び付け・候補と確かめの決まり・見出しの傾きのどれかを壊して、ローカルにだけ仕込んだ組の効果が拾えなくなったら落ちる。"""
    monkeypatch.setattr(p, "MIN_CAND", 30)  # 作り物はマスの中で 30 騎乗以上の組が 40 しか無い(選び直す経路を通すため)
    samples ={name: c.build_sample(name, *_block(10 + i, 20 + i, planted=0.25), "jra") for i, name in enumerate(("b1", "b2", "b3"))}
    res = c.analyze_market(samples, "jra", ("b1", "b2"), "b3")
    by = {(r["kind"], r["family"], r["cell"], r["side"]): r for r in res["rows"]}
    local, main = by[("A", "venue", "ローカル", "plus")], by[("A", "venue", "4場", "plus")]
    assert local["candidate"] and local["reading"] == "hold" and local["search_pooled"]["v"] > 10
    assert not (main["candidate"] and main["reading"] == "hold") and abs(main["search_pooled"]["v"]) < 7
    h = res["headline"]["plus"]
    assert h["slope"] > 0.5 and h["slope_ci95"][0] > 0 and h["agree"] > h["cells"] / 2
    assert by[("B", "venue", "ローカル", "plus")]["reading"] == "hold"  # マスの中の成績で選び直しても拾う
    text = c.tables({"jra": res})
    assert "★" in text and "ローカル" in text and "見出し" in text


def test_condition_level_miscalibration_is_not_a_pair_effect():
    """マスの値から「同じマス・同じ人気の帯の全騎乗の平均」を引くのをやめたら、芝だけ +20pt の物差しのずれが組の効果に見えて落ちる。"""
    S = c.build_sample("x", *_block(5, 6, turf_shift=0.20), "jra")
    cells = c.sample_cells(S, "jra")
    turf = cells[("A", "surf", "芝", "plus")]
    raw = float(S.C.r3[S.mask & S.C.in_set(S.plus) & (S.lab["surf"] == "芝")].mean()) * 100
    assert raw > 6           # 引く前は芝のずれがそのまま乗る
    assert abs(turf["v"]) < 6  # 引いた後は 0 の近く
