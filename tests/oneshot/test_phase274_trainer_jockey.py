"""phase274 調教師 × 騎手の組(scripts/phase274_trainer_jockey.py)。1 回だけの調べなので全体テストの外(tests/oneshot)。

走らせ方: uv run pytest tests/oneshot/test_phase274_trainer_jockey.py -p no:cacheprovider
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np

import phase274_trainer_jockey as p


def test_lift_leaves_the_pair_out():
    """騎手の分・調教師の分を「その組を除かずに」求める形に変えたら、よく使う組に仕込んだ上乗せが縮んで落ちる。"""
    a = np.array([0.04, -0.04, 0.02, -0.02, 0.0, 0.0])
    b = np.array([0.03, -0.03, 0.05, -0.05, 0.0, 0.0])
    jc, tc, r = [], [], []
    for t in range(6):
        for j in range(6):
            n = 400 if (t, j) == (0, 0) else 20 if t == 0 else 40  # 調教師 0 は騎手 0 が主戦(500 走のうち 400)
            jc += [j] * n
            tc += [t] * n
            r += [a[j] + b[t] + (0.15 if (t, j) == (0, 0) else 0.0)] * n
    jc, tc, r = np.array(jc), np.array(tc), np.array(r)
    pu, pid = np.unique(tc * 6 + jc, return_inverse=True)
    pt, pj, mask = pu // 6, pu % 6, np.ones(len(r), bool)
    lift, _, _, _ = p.leave_out_lift(r, jc, tc, pid, pj, pt, 6, 6, mask, 0.16)
    planted = int(np.flatnonzero((pt == 0) & (pj == 0))[0])
    unrelated = lift[(pt != 0) & (pj != 0)]  # 仕込んだ組と調教師も騎手も違う組(同じ調教師・同じ騎手の組は「ふだん」が上がる分だけ負になる)
    ga, gb, *_ = p.main_effects(r, jc, tc, 6, 6, mask, 0.16)
    naive = (a[0] + b[0] + 0.15) - ga[0] - gb[0]  # 組を除かない引き算
    assert lift[planted] > 0.12
    assert np.abs(unrelated).max() < 0.03
    assert naive < lift[planted] - 0.05


def _synthetic(market: str, seed_second: int) -> p.Rides:
    """調教師 40・騎手 30、各調教師に主な騎手 3 人。前半 80 日・後半 80 日。後半の着順だけ seed_second で変わる。"""
    rng, out_rng = np.random.default_rng(1), {0: np.random.default_rng(2), 1: np.random.default_rng(seed_second)}
    regular = {t: rng.choice(30, size=3, replace=False) for t in range(40)}
    regular[0][0] = 0
    cols: dict[str, list] = {k: [] for k in ("date", "half", "race", "horse", "trainer", "jockey", "band", "klass", "q", "h3", "hcb",
                                             "top3", "win", "wret", "pret")}
    horse_no = 0
    for d in range(160):
        half, day = int(d >= 80), (date(2024, 1, 1) + timedelta(days=d)).isoformat()
        for k in range(12):
            n = int(rng.choice([7, 10, 12]))
            s = rng.gamma(2.0, size=n)
            q = s / s.sum()
            rank = np.argsort(np.argsort(-q)) + 1
            order = out_rng[half].choice(n, size=3, replace=False, p=q)
            klass = ("flat" if k < 9 else "special") if market == "jra" else ("44" if k < 6 else "45")
            for i in range(n):
                t = int(rng.integers(40))
                j = int(rng.choice(regular[t])) if rng.random() < 0.9 else int(rng.integers(30))
                horse_no += 1
                for key, v in (("date", day), ("half", half), ("race", f"{day}-{k:02d}"), ("horse", f"h{horse_no % 900}"),
                               ("trainer", "01160" if t == 0 else f"t{t:02d}"), ("jockey", "00666" if j == 0 else f"j{j:02d}"),
                               ("band", p.band_of(int(rank[i]))), ("klass", klass), ("q", q[i]), ("h3", min(3 * q[i], 0.95)),
                               ("hcb", 0 if n <= 7 else 1 if n <= 11 else 2), ("top3", float(i in order)), ("win", float(i == order[0])),
                               ("wret", 0.8 / q[i] if i == order[0] else 0.0), ("pret", max(0.27 / q[i], 1.0) if i in order else 0.0)):
                    cols[key].append(v)
    arr = lambda k, t: np.array(cols[k], dtype=t)  # noqa: E731
    if market == "nar":
        e3, ew = p.nar_market(arr("klass", object), arr("hcb", int), arr("q", float), arr("h3", float), arr("top3", float),
                              arr("win", float), arr("half", int))
    else:
        e3, ew = arr("h3", float), arr("q", float)
    return p.Rides(arr("date", object), arr("half", np.int64), arr("race", object), arr("horse", object), arr("trainer", object),
                   arr("jockey", object), arr("band", np.int64), arr("klass", object), e3, ew, arr("top3", float), arr("win", float),
                   arr("wret", float), arr("pret", float), {})


def _selection_side(res: dict) -> list:
    """選びの段で決まる数(候補・選んだ組・前半の値)。後半の着順に左右されてはいけない。"""
    groups = [res["look1"], res["look2"], res["look6"]] + ([res["look4"]["flat"]] if "look4" in res else [])
    out = [(g["candidates"], g["selected"], g.get("true_sd_pt"),
            *[(g[s]["first_rides"], g[s]["first_raw"], g[s]["first_score"]) for s in ("plus", "minus")]) for g in groups]
    return out + [(res["look5"]["plus"]["low"]["selected"], res["look5"]["plus"]["high"]["selected"])]


def test_selection_ignores_second_half_outcomes():
    """選びの段(マスの平均・地方の見込みの当てはめ・縮め・並べ)のどこかに後半の着順が混ざったら落ちる。集計と表を端から端まで通す。"""
    res = {}
    for market in ("jra", "nar"):
        a, _ = p.analyze(_synthetic(market, 3), market)
        b, rows = p.analyze(_synthetic(market, 4), market)
        assert a["look1"]["measurable"] and a["look1"]["selected"] >= 10
        assert _selection_side(a) == _selection_side(b)
        assert a["look1"]["plus"]["ex3"] != b["look1"]["plus"]["ex3"]  # 後半の着順は確かに変わっている
        assert rows and all(r["n"] >= p.MIN_RIDES for r in rows)
        res[market] = a
    assert res["jra"]["look4"]["special"]["measurable"] is False  # 候補が 100 組に届かない区分は値を出さない
    text = p.tables(res)
    assert "特別以上: 候補" in text and "測れない" in text
    assert res["jra"]["examples"][0]["cuts"]["all"]["n"] > 0 and "武豊 × 武幸四郎" in text


def test_prev_status_uses_only_earlier_runs():
    """前走の騎手の判定に今回より後の走りが混ざったら落ちる(行の並びが違っても同じ)。"""
    horse = np.array(["h1", "h1", "h1", "h2", ""], dtype=object)
    jockey = np.array(["a", "b", "b", "a", "a"], dtype=object)
    day = np.array(["2024-01-01", "2024-02-01", "2024-03-01", "2024-02-01", "2024-02-01"], dtype=object)
    race = np.array(["r1", "r2", "r3", "r2", "r2"], dtype=object)
    base = p.prev_status(horse, jockey, day, race)
    assert base.tolist() == ["none", "switch", "same", "none", "none"]
    more = [np.append(x, v) for x, v in ((horse, "h1"), (jockey, "c"), (day, "2024-04-01"), (race, "r4"))]
    assert p.prev_status(*more)[:5].tolist() == base.tolist()  # 後の走りを足しても前の判定は変わらない
    rev = slice(None, None, -1)
    assert p.prev_status(horse[rev], jockey[rev], day[rev], race[rev])[rev].tolist() == base.tolist()


def test_nar_trainer_key_merges_only_unambiguous_blank():
    """所属なしの行の寄せ方を変えて、同名の別人(金沢と美浦)が 1 人に数えられたら落ちる。"""
    names = ["佐々木国", "佐々木国", "加藤和宏", "加藤和宏", "加藤和宏"]
    affs = [None, "北海道", "金沢", "美浦", None]
    assert p.nar_trainer_keys(names, affs) == ["佐々木国|北海道", "佐々木国|北海道", "加藤和宏|金沢", "加藤和宏|美浦", "加藤和宏|"]
