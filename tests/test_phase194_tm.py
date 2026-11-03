"""phase194 TM の点数の探索(scripts/phase194_tm_explore.py)のテスト。合成データだけ(C:\\TFJV・実 DB は読まない)。"""
import copy
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import market_d_explore as mde  # noqa: E402
import phase194_tm_explore as p194  # noqa: E402
from keiba_ai import market_d as md  # noqa: E402


def tm_line(date="20240106", place="06", kai="01", day="01", r="01", hm="0905", scores=None, kubun="7"):
    """JV-Data 29 番の形(改行を除く 139 文字)。scores = {馬番: 点数}。"""
    body = ""
    for n, sc in sorted((scores or {}).items()):
        body += f"{n:02d}{round(sc * 10):04d}"
    body = body.ljust(108)
    return f"TM{kubun}20240108{date}{place}{kai}{day}{r}{hm}{body}"


def test_parse_line_key_time_scores():
    s = tm_line(scores={1: 80.1, 2: 59.8, 12: 100.0})
    assert len(s) == p194.TM_LEN
    r = p194.parse_tm_line(s + "\r\n")
    assert r.race_id == "202406010101" and r.date == "2024-01-06" and r.made_at == "2024-01-06T09:05:00+09:00"
    assert r.scores == {1: 80.1, 2: 59.8, 12: 100.0} and r.kubun == "7"
    assert p194.parse_tm_line(tm_line(kubun="0", scores={1: 50})) is None  # 削除
    assert p194.parse_tm_line("DM7" + "0" * 200) is None and p194.parse_tm_line("TM7short") is None


def test_load_tm_opens_only_given_years_and_cap(tmp_path):
    for y, d in (("2024", "20241228"), ("2025", "20250105")):
        (tmp_path / y).mkdir()
        (tmp_path / y / "TM0001.DAT").write_bytes((tm_line(date=d, scores={1: 50, 2: 40}) + "\r\n\r\n").encode("cp932"))
    tm, info = p194.load_tm(tmp_path, years=[2024])
    assert list(tm) == ["202406010101"] and info["files"] == 1
    tm2, info2 = p194.load_tm(tmp_path, years=[2024, 2025])  # 上限を越える行は読まずに数える
    assert info2["over_cap"] == 1 and len(tm2) == 1


def test_z_ranks_and_guard():
    r = p194.parse_tm_line(tm_line(scores={1: 70, 2: 50, 3: 50, 4: 30}))
    z = p194.tm_z(r, [1, 2, 3, 4])
    assert z.shape == (4, 1) and abs(z.mean()) < 1e-12 and abs(z.std() - 1) < 1e-12
    assert p194.tm_z(r, [1, 5]) is None
    assert list(p194.tm_ranks(r, [3, 2, 1, 4])) == [3, 2, 1, 4]  # 同点は馬番の小さい方が上
    at_ok, at_early = "2024-01-06T09:40:00+09:00", "2024-01-06T09:00:00+09:00"
    assert p194.tm_usable(r, [1, 2], at_ok) == "ok"
    assert p194.tm_usable(r, [1, 2], at_early) == "made_after_t10"  # 作成 09:05 > T−10 の行 09:00
    assert p194.tm_usable(r, [1, 9], at_ok) == "missing_horse" and p194.tm_usable(None, [1], at_ok) == "no_tm"


def _synthetic(n_races, beta, seed):
    """q はランダム、TM の点数は隠れた強さ s。本物の着順は log q + beta × s から引く(beta=0 なら TM は無情報)。"""
    rng = np.random.default_rng(seed)
    drs, ys, tm = [], [], {}
    for i in range(n_races):
        n = 10
        s = rng.normal(size=n)
        q = rng.dirichlet(np.ones(n))
        y = 2021 + (i * 4) // n_races
        rid = f"{y}0601{i % 100:02d}{i // 100 % 100:02d}"
        nums = list(range(1, n + 1))
        d = md.DRace(rid, f"{y}-06-01", nums, [f"h{rid}{k}" for k in nums], q, i % 2, np.zeros((n, 4)), np.zeros((n, 5)),
                     None, None, [None] * n, f"{y}-06-01T12:00:00+09:00")
        pos = md.simulate_order(np.log(q) + beta * s, rng)
        drs.append(d)
        ys.append({k: int(p) for k, p in zip(d.keys, pos)})
        tm[rid] = p194.TMRec(rid, d.date, f"{y}-06-01T11:00:00+09:00", "7", {k: 50 + 10 * float(v) for k, v in zip(nums, s)})
    return drs, ys, tm


def _cfg():
    cfg, _ = mde.load_config()
    return copy.deepcopy(cfg)


def test_compare_positive_control_and_null():
    cfg = _cfg()
    for beta, expect_pos in ((0.8, True), (0.0, False)):
        drs, ys, tm = _synthetic(1200, beta, seed=3)
        keep, yy, z, why = p194.filter_tm(drs, ys, tm, {d.race_id: d.at for d in drs})
        assert why == {"ok": len(drs)}
        res = p194.compare(mde.split(keep, yy, cfg), z, (), cfg)
        e = res["effect_b"]
        if expect_pos:
            assert e["ci95"][0] > 0 and res["new"]["coef_last"] > 0.4
        else:
            assert e["ci95"][0] < 0.01 and abs(e["mean"]) < 0.01


def test_describe_sets_refund_and_roi():
    drs, ys, tm = _synthetic(80, 0.5, seed=5)
    bases = {d.race_id: SimpleNamespace(horses={n: SimpleNamespace(final_odds=(None if n == 10 else 1.0 / float(qq)))
                                                for n, qq in zip(d.nums, d.q)}) for d in drs}
    exp3 = {(d.race_id, k): 0.3 for d in drs for k in d.keys}
    out = p194.describe_sets(drs, ys, tm, exp3, bases)
    a = out["all"]["pop6plus_all"]
    assert a["n"] > 0 and a["refunded"] > 0 and a["win_roi_final_pct"] is not None
    assert out["all"]["pop1to3_all"]["n"] == 3 * len(drs)
