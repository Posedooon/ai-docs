"""phase195 確定票数の券種の間の探索(scripts/phase195_votes_explore.py)のテスト。合成データだけ(C:\\TFJV・実 DB は読まない)。"""
import copy
import itertools
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import market_d_explore as mde  # noqa: E402
import phase195_votes_explore as p195  # noqa: E402
from keiba_ai import market_d as md  # noqa: E402
from test_jvhist import hr  # noqa: E402


def block(k, n=4, w=None, rid="202406010101", date="20240106", kubun="5", flags="7777777", flag6="7", refund="0" * 28, bad_total=False):
    """TARGET の HY{k} の 1 区画。票は組の馬の重み w の積(馬単・3連単は先頭の馬を 10 倍)。馬番 > n の組は −1(馬単は 0)。"""
    w = w or {i: i for i in range(1, n + 1)}
    hl, cnt = p195.LAYOUT[k]
    key = f"{kubun}20240108{date}{rid[4:]}{n:02d}{n:02d}"
    if k == 1:
        tan = [w[i] * 10 if i <= n else -1 for i in range(1, 29)]
        fuku = [w[i] * 3 if i <= n else -1 for i in range(1, 29)]
        ints = tan + fuku + [-1] * 36
    else:
        table = {2: p195.PAIRS, 3: p195.PAIRS, 4: p195.PERM2, 5: p195.TRIOS, 6: p195.PERM3}[k]
        first = k in (4, 6)
        ints = []
        for c in table:
            if max(c) > n:
                ints.append(0 if k == 4 else -1)
            else:
                ints.append(int(np.prod([w[i] for i in c])) * (10 if first and c[0] == c.min() else 1) + (c[0] if first else 0))
    ints = np.array(ints)
    assert len(ints) == cnt
    if k == 6:
        head = f"H6{key}{flag6}{refund[:18]}"
    else:
        head = f"H1{key}{flags}{'2' if n <= 7 else '3'}{refund}{'0' * 16}"
    tots = [int(ints[a:b][ints[a:b] > 0].sum()) for _, _, a, b in p195.TOTALS[k]]
    if bad_total:
        tots[0] += 1
    head += "".join(f"{t:011d}" if t else " " * 11 for t in tots)  # 票の無い券種(枠連)は空白
    head = head.ljust(hl)
    assert len(head) == hl
    return head.encode("ascii") + ints.astype("<i4").tobytes()


def blocks_of(**kw):
    out = {}
    for k in range(1, 7):
        rid, date, kubun, head, ints = p195.parse_block(k, block(k, **kw))
        out[k] = (kubun, head, ints)
    return rid, date, out


def test_parse_block_and_sum_checks():
    rid, date, kubun, head, ints = p195.parse_block(6, block(6, n=5))
    assert rid == "202406010101" and date == "2024-01-06" and kubun == "5" and len(ints) == 4896
    assert p195.sum_checks(6, head, ints) == [("trifecta", "ok")]
    _, _, _, h1, i1 = p195.parse_block(1, block(1, n=5, bad_total=True))
    assert dict(p195.sum_checks(1, h1, i1)) == {"tan": "ng", "fuku": "ok", "waku": "blank"}
    with pytest.raises(ValueError):
        p195.parse_block(2, block(2)[:-1])
    with pytest.raises(ValueError):
        p195.parse_block(2, block(6)[:717])  # 種別が H6


def test_build_race_shares_by_hand():
    w = {1: 1, 2: 2, 3: 3, 4: 4}
    rid, date, bl = blocks_of(n=4, w=w)
    vr = p195.build_race(rid, date, bl)
    assert vr.status == "ok" and vr.nums == [1, 2, 3, 4] and list(vr.tan) == [10, 20, 30, 40]
    assert np.allclose(vr.shares["fuku"], np.array([3, 6, 9, 12]) / 30)
    pairs = list(itertools.combinations(range(1, 5), 2))
    tot = sum(w[i] * w[j] for i, j in pairs)
    assert np.allclose(vr.shares["umaren"], [sum(w[i] * w[j] for i, j in pairs if h in (i, j)) / tot for h in range(1, 5)])
    assert vr.shares["umaren"].sum() == pytest.approx(2.0) and vr.shares["trio"].sum() == pytest.approx(3.0)
    perm = list(itertools.permutations(range(1, 5), 2))
    v = {p: w[p[0]] * w[p[1]] * (10 if p[0] < p[1] else 1) + p[0] for p in perm}
    assert np.allclose(vr.shares["umatan1"], [sum(x for p, x in v.items() if p[0] == h) / sum(v.values()) for h in range(1, 5)])
    assert vr.shares["trifecta1"].sum() == pytest.approx(1.0)


def test_build_race_refund_and_reasons():
    ref = "0100" + "0" * 24  # 2 番が発売後取消
    rid, date, bl = blocks_of(n=5, refund=ref)
    vr = p195.build_race(rid, date, bl)
    assert vr.status == "ok" and vr.nums == [1, 3, 4, 5]
    w = {1: 1, 3: 3, 4: 4, 5: 5}
    pairs = list(itertools.combinations([1, 3, 4, 5], 2))
    tot = sum(w[i] * w[j] for i, j in pairs)
    assert vr.shares["wide"][0] == pytest.approx(sum(w[i] * w[j] for i, j in pairs if 1 in (i, j)) / tot)
    assert p195.build_race(rid, date, {k: bl[k] for k in range(1, 6)}).status == "missing_hy6"
    _, _, b2 = blocks_of(n=5, flags="7707707")  # 馬単なし(6 文字目)
    assert p195.build_race(rid, date, b2).status == "not_sold"
    _, _, b3 = blocks_of(n=5, kubun="9")
    assert p195.build_race(rid, date, b3).status == "cancelled_or_deleted"


def test_load_votes_years_cap_and_order_check(tmp_path):
    for y, date in (("2024", "20241228"), ("2025", "20250105")):
        (tmp_path / y).mkdir()
        for k in range(1, 7):
            (tmp_path / y / f"HY{k}{y}11.DAT").write_bytes(block(k, n=6, date=date) * 2)  # 同じレースが 2 区画(重複を数える)
    (tmp_path / "2024" / "HY22024ZZ.DAT").write_bytes(b"x" * 10)
    votes, info = p195.load_votes(tmp_path, years=[2024], check_every=1)
    assert list(votes) == ["202406010101"] and info["status"] == {"ok": 1} and info["duplicates"] == 6
    assert info["len_mismatch_files"] == ["HY22024ZZ.DAT"] and info["sum_check"]["tan_ok"] == 2
    oc = info["order_check"][0]
    assert oc["pattern_ok"] and oc["corr_umaren_umatan"] > 0.9 and oc["corr_trio_trifecta"] > 0.9
    _, info2 = p195.load_votes(tmp_path, years=[2024, 2025])
    assert info2["over_cap"] == 12 and info2["races"] == 1


def test_set_masks_rules():
    nums = list(range(1, 9))
    tan = np.array([80, 70, 60, 50, 40, 30, 20, 10], float)  # 人気 = 馬番
    base = tan / tan.sum()
    shares = {p: base.copy() for p in p195.POOLS}
    shares["umaren"] = np.array([80, 70, 10, 50, 40, 30, 60, 20], float)  # 7 番(7 番人気)が 3 位、3 番(3 番人気)が 8 位
    vr = p195.VoteRace("r", "2024-01-06", "ok", nums, tan, shares)
    m = p195.set_masks(vr)
    assert list(np.flatnonzero(m["under_umaren"]) + 1) == [7] and list(np.flatnonzero(m["fade_umaren"]) + 1) == [3]
    assert not m["under_fuku"].any() and not m["fade_fuku"].any()
    assert m["pop6plus_all"].sum() == 3 and m["pop1to3_all"].sum() == 3
    f = p195.features(vr, ("fuku", "umaren"))
    assert f.shape == (8, 2) and np.allclose(f.mean(axis=0), 0)


def _synthetic(n_races, beta, seed):
    """q はランダム。3連複の票の割合だけが隠れた強さ s を持つ。着順は log q + beta × s から引く(beta=0 なら票は無情報)。"""
    rng = np.random.default_rng(seed)
    drs, ys, votes = [], [], {}
    for i in range(n_races):
        n = 10
        s = rng.normal(size=n)
        q = rng.dirichlet(np.ones(n))
        y = 2021 + (i * 4) // n_races
        rid = f"{y}0601{i % 100:02d}{i // 100 % 100:02d}"
        nums = list(range(1, n + 1))
        d = md.DRace(rid, f"{y}-06-01", nums, [f"h{rid}{k}" for k in nums], q, i % 2, np.zeros((n, 4)), np.zeros((n, 5)),
                     None, None, [None] * n, None)
        pos = md.simulate_order(np.log(q) + beta * s, rng)
        drs.append(d)
        ys.append({k: int(p) for k, p in zip(d.keys, pos)})
        sh = {p: q.copy() for p in p195.POOLS}
        t = q * np.exp(s)
        sh["trio"] = 3 * t / t.sum()
        votes[rid] = p195.VoteRace(rid, d.date, "ok", nums, q * 1000, sh)
    return drs, ys, votes


def _cfg():
    cfg, _ = mde.load_config()
    return copy.deepcopy(cfg)


def test_compare_positive_control_and_null():
    cfg = _cfg()
    vers = {"V1": p195.POOLS, "V6_trio": ("trio",), "V2_fuku": ("fuku",)}
    for beta, expect_pos in ((0.8, True), (0.0, False)):
        drs, ys, votes = _synthetic(1200, beta, seed=3)
        keep, yy, why = p195.filter_votes(drs, ys, votes)
        assert why == {"ok": len(drs)}
        res = p195.compare_all(mde.split(keep, yy, cfg), votes, vers, cfg)["results"]
        if expect_pos:
            assert res["V6_trio"]["effect_b"]["ci95"][0] > 0 and res["V6_trio"]["coef_pools"]["trio"] > 0.4
            assert res["V1"]["effect_b"]["ci95"][0] > 0
        else:
            assert res["V6_trio"]["effect_b"]["ci95"][0] < 0.01 and abs(res["V6_trio"]["effect_b"]["mean"]) < 0.01
        assert abs(res["V2_fuku"]["effect_b"]["mean"]) < 0.01  # 単勝と同じ割合の券種は何も足さない


def test_filter_votes_mismatch():
    drs, ys, votes = _synthetic(3, 0.0, seed=1)
    votes[drs[0].race_id].nums = [1, 2]
    votes[drs[1].race_id].status = "not_sold"
    del votes[drs[2].race_id]
    keep, _, why = p195.filter_votes(drs, ys, votes)
    assert keep == [] and why == {"horse_set_mismatch": 1, "not_sold": 1, "no_votes": 1}


def test_place_pay_cols_and_describe(tmp_path):
    (tmp_path / "2021").mkdir()
    lines = [hr(rr="05", refund_num=5), hr(rr="06"), hr(rr="07", kind="0")]
    (tmp_path / "2021" / "SH2021.DAT").write_bytes(b"\r\n".join(lines) + b"\r\n")
    pay, info = p195.load_place_pay(tmp_path, years=[2021])
    assert info["records"] == 2 and info["deleted"] == 1
    assert pay["202106010205"] == {"place": {3: 110, 7: 340}, "refunded": {5}}
    drs, ys, votes = _synthetic(2, 0.0, seed=2)
    for d, rid in zip(drs, ("202106010205", "202106010206")):
        votes[rid] = votes.pop(d.race_id)
        votes[rid].race_id = rid
        d.race_id = rid
        d.date = "2021-01-10"
    keys0 = drs[0].keys
    ys[0] = {k: (1 if k == keys0[2] else (2 if k == keys0[6] else 9)) for k in keys0}  # 3 番が 1 着・7 番が 2 着
    bases = {d.race_id: SimpleNamespace(horses={n: SimpleNamespace(final_odds=2.0) for n in d.nums}) for d in drs}
    exp3 = {(d.race_id, k): 0.3 for d in drs for k in d.keys}
    cols, keys = p195.horse_cols(drs, ys, exp3, bases, pay)
    assert keys[2] == ("202106010205", 3) and cols.place_yen[2] == 110 and cols.place_yen[6] == 340 and cols.refunded[4]
    st = p195._stats(np.arange(len(keys)) < 10, cols)
    assert st["n"] == 10 and st["refunded"] == 1 and st["place_roi_final_pct"] == pytest.approx((110 + 340) / 9)
    assert st["win_roi_final_pct"] == pytest.approx(200 / 9)
    out = p195.describe_sets(drs, ys, votes, cols)
    assert out["all"]["pop1to3_all"]["n"] == 6 and set(out) == {"2021", "all"}
