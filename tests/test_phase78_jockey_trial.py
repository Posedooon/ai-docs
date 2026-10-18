import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import phase78_jockey_trial as tr  # noqa: E402


@dataclass
class FakeRow:
    jockey: str
    surface: str | None
    distance: int | None
    debut: bool = False
    pop: int = 5
    odds: float = 10.0
    track: str = "06"
    style: str | None = None
    light: bool = False
    hiraba: bool = False
    date: str = "2022-01-01"

    @property
    def ninki(self):
        return self.pop <= 3

    @property
    def nukete(self):
        return self.pop == 1 and self.odds <= 2.0

    @property
    def strong(self):
        return self.pop <= 2

    @property
    def senko(self):
        return self.style in ("nige", "senko")

    @property
    def ana(self):
        return self.pop >= 6


def test_candidate_counts_and_arms():
    core = tr.CORE_PLUS + tr.CORE_MINUS
    assert len(tr.CORE_PLUS) == 5 and len(tr.CORE_MINUS) == 3 and len(tr.EXT) == 8 and len(tr.V1) == 3
    a = tr.arms_stage_a()
    # 個別: 中心 8 セル + 拡張 7(C20 を除く)= 15 本 + 騎手全体 A は MA の腕(計画書の 16 本 = 15 + MA)
    assert sum(1 for k in a if k.startswith("only_")) == 15 and "MA" in a
    assert sum(1 for k in a if k.startswith("drop_")) == 8
    assert "C20" not in a["M±ext"]["cands"] and set(core) <= set(a["M±ext"]["cands"])
    assert a["M±A"]["use_A"] and a["M±_x0.5"]["scale"] == 0.5 and a["M±ext_x2.0"]["scale"] == 2.0


def test_conditions_r3_without_date_and_v1():
    conds = tr.conditions()
    j_r3, f_r3 = conds["R3"]
    assert f_r3(FakeRow("01174", "芝", 1600, pop=2, track="09", date="2021-05-01"))  # 日付の条件なし
    assert not f_r3(FakeRow("01174", "芝", 1600, pop=5, track="09"))
    _, fa = conds["H-a"]
    assert fa(FakeRow("05339", "芝", 2000)) and not fa(FakeRow("05339", "芝", 1800)) and not fa(FakeRow("05339", "芝", 2400, debut=True))
    _, fc = conds["H-c"]
    assert fc(FakeRow("01088", "ダート", 1600)) and not fc(FakeRow("01088", "障", 3000))
    h = tr.hits_for(FakeRow("01122", "ダート", 1400, pop=2), conds, ["R1", "C17", "H-b"])
    assert h == {"R1": True, "C17": False, "H-b": True}
    assert tr.hits_for(None, conds, ["R1"]) == {"R1": False}


def test_compose_order_and_bounds():
    t = np.array([0.30, 0.30, 0.002, 0.995, 0.30])
    w = np.array([0.10, 0.10, 0.001, 0.50, 0.25])
    d3 = np.array([0.03, 0.0, -0.01, 0.03, -0.10])
    ds = np.array([0.0, -0.029, 0.0, 0.0, 0.0])
    dw = np.zeros(5)
    r = tr.compose(t, w, d3, ds, dw)
    assert np.isclose(r["t"][0], 0.33) and np.isclose(r["w"][0], 0.10)          # 3着内だけ: 勝率は変えない
    assert np.isclose(r["w"][1], 0.30 * (0.10 / 0.30 - 0.029))                  # 勝ちの割合: t' × (s + d)
    assert r["t"][2] == 0.001 and r["t"][3] == 0.999                            # 3着内率の範囲
    assert r["w"][4] <= r["t"][4] and np.isclose(r["w"][4], 0.20)               # 勝率 ≤ 3着内率
    assert np.all(r["w"] <= r["t"] + 1e-15) and r["clip_t"] == 2 and r["clip_w"] >= 1


def test_compose_leaves_unadjusted_horses_as_base():
    # 修正版: 補正の無い馬は土台のまま(勝率 0.0005 でも 0.001 に切らない)
    t, w = np.array([0.05, 0.30]), np.array([0.0005, 0.10])
    r = tr.compose(t, w, np.array([0.0, 0.03]), np.zeros(2), np.zeros(2))
    assert r["w"][0] == 0.0005 and r["t"][0] == 0.05 and r["clip_w"] == 0 and r["clip_t"] == 0
    ev = _synthetic()
    ev["w0"][0] = 0.0005
    res = tr.evaluate(ev, {"M0": {"cands": [], "scale": 1.0, "use_A": False}}, n_boot=0)
    assert res["M0"]["win"]["all"]["est"] == 0.0 and res["M0"]["clip_w"] == 0


def test_compose_share_bounds_and_win_add():
    t, w = np.array([0.4, 0.4]), np.array([0.3, 0.1])
    r = tr.compose(t, w, np.zeros(2), np.array([0.9, 0.0]), np.array([0.0, 0.041]))
    assert np.isclose(r["w"][0], 0.99 * 0.4)  # 勝ちの割合の上限 0.99
    assert np.isclose(r["w"][1], 0.141)       # 勝率の加算


def _synthetic(n_races=60, size=8, seed=0):
    rng = np.random.default_rng(seed)
    n = n_races * size
    t0 = rng.uniform(0.1, 0.5, n)
    w0 = t0 * rng.uniform(0.2, 0.5, n)
    y3 = (rng.uniform(size=n) < t0).astype(float)
    yw = y3 * (rng.uniform(size=n) < 0.3)
    year = np.repeat(np.array(["2021", "2022", "2023", "2024"] * (n_races // 4)), size)
    date = np.repeat(np.array([f"2021-01-{1 + i % 20:02d}" for i in range(n_races)]), size)
    race = np.repeat(np.array([f"r{i}" for i in range(n_races)]), size)
    hits = {c: np.zeros(n, dtype=bool) for c in tr.CANDIDATES}
    hits["R1"][::7] = True
    hits["C17"][::11] = True
    hits["R2"][::13] = True
    debut = np.zeros(n, dtype=bool)
    debut[: size * 5] = True
    return {"t0": t0, "w0": w0, "tA": t0, "wA": w0, "y3": y3, "yw": yw, "year": year, "date": date, "race": race,
            "debut": debut, "hits": hits}


def test_evaluate_end_to_end_synthetic():
    ev = _synthetic()
    res = tr.evaluate(ev, tr.arms_stage_a(), n_boot=50)
    assert res["M0"]["top3"]["all"]["est"] == 0.0 and res["M0"]["n_affected"] == 0
    assert res["M+"]["n_affected"] > 0 and "ci95" in res["M+"]["top3"]["all"]
    assert set(res["M±"]["top3"]["by_year"]) == {"2021", "2022", "2023", "2024"}
    # MA は土台が同じ(tA = t0)なので差は 0
    assert abs(res["MA"]["top3"]["all"]["est"]) < 1e-12
    d = tr.describe_candidates(ev)
    assert d["candidates"]["R1"]["n"] == int(ev["hits"]["R1"].sum()) and "R1&C17" in d["overlaps"]
    t = tr.r2_debut_table(ev, n_boot=0)
    assert t["n_horses"] == int(ev["debut"].sum()) and t["n_races"] == 5


def test_honmei_changed_contiguous():
    race = np.array(["a", "a", "b", "b"])
    assert tr._honmei_changed(race, np.array([0.5, 0.4, 0.3, 0.6]), np.array([0.4, 0.5, 0.3, 0.6])) == 1
