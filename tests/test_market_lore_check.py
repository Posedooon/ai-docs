"""phase37 経験則4つの検証の部品のテスト(合成データ、DB・ネットワークなし)。"""
import sys
from itertools import permutations
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import market_lore_check as ml  # noqa: E402


def test_mark_and_first_pos():
    assert ml.mark_of("▲佐藤") == "▲" and ml.mark_of("◇小林美") == "◇" and ml.mark_of("内田博") == "" and ml.mark_of(None) == ""
    assert ml.first_pos("1-1-1-1") == (1, 4) and ml.first_pos("5-5") == (5, 2)
    assert ml.first_pos("2") is None and ml.first_pos(None) is None  # 直線のコース(値が1つ)・欠けは判定しない


def _race(dist, marks):
    return SimpleNamespace(distance=dist), {f"h{i}": m for i, m in enumerate(marks)}


def test_judge_h1():
    r, marks = _race(1200, ["▲", "", "◇", "☆"])
    assert ml.judge_h1(r, marks, "h0") is True and ml.judge_h1(r, marks, "h1") is False
    assert ml.judge_h1(r, marks, "h2") is None  # ◇ は見習いではない(主から外す)
    r2, marks2 = _race(1200, ["", "◇"])
    assert ml.judge_h1(r2, marks2, "h0") is None  # 見習いが1人もいないレースは対象外
    r3, marks3 = _race(1400, ["▲", ""])
    assert ml.judge_h1(r3, marks3, "h0") is None


def test_prev_run_includes_any_race_and_only_before():
    runs = [("2024-01-05", "新馬", 1, "1-1", 450, 1600, "芝"), ("2024-03-01", "r2", 3, "2-2", 452, 1600, "芝"),
            ("2024-05-01", "today", 1, "1-1", 455, 1600, "芝")]
    assert ml.prev_run(runs, "2024-03-01")[1] == "新馬"  # 同じ日は使わない、新馬戦も前走として拾う
    assert ml.prev_run(runs, "2024-01-05") is None


def test_judge_h8():
    esc_win = ("2024-01-01", "r", 1, "1-1-1-1", 450, 1600, "芝")
    assert ml.judge_h8("2024-03-01", esc_win)["H8"] is True
    assert ml.judge_h8("2024-03-01", ("2024-01-01", "r", 1, "3-2", 450, 1600, "芝"))["H8"] is False  # 前走 逃げずに1着(主の対照)
    second = ml.judge_h8("2024-03-01", ("2024-01-01", "r", 2, "1-1", 450, 1600, "芝"))
    assert second["H8"] is None and second["H8_all"] is False
    assert ml.judge_h8("2024-03-01", ("2024-01-01", "r", 1, "1", 450, 1000, "芝"))["H8"] is None  # 直線のコース
    assert ml.judge_h8("2025-03-01", esc_win)["H8"] is None  # 365 日を超える


def test_judge_h9():
    prev = ("2024-01-01", "r", 3, "2-2", 480, 1600, "芝")
    f = ml.judge_h9("2024-03-15", prev, {"bw": 458, "bd": -22})  # 74 日
    assert f["H9a"] is True and f["H9b"] is None
    assert ml.judge_h9("2024-03-15", prev, {"bw": 470, "bd": -10})["H9a"] is False  # ±19 以内の休み明け = 対照
    assert ml.judge_h9("2024-03-09", prev, {"bw": 458, "bd": -22})["H9a"] is None  # 68 日は休み明けでない
    mis = ml.judge_h9("2024-03-15", prev, {"bw": 458, "bd": -30})  # 照合が合わない(地方・海外の走と比べている)
    assert mis["H9a"] is None and mis["H9_mismatch"] is True
    assert ml.judge_h9("2024-03-15", prev, {"bw": 500, "bd": 20})["H9b"] is True


def test_h6_expect_matches_brute_force_and_is_unbiased():
    q = np.array([0.35, 0.25, 0.2, 0.12, 0.08])
    nums = np.array([1, 2, 3, 4, 5])
    e, ec, eadj = ml.h6_expect(q, nums, 0.8, 0.7, 2)
    tot = es = 0.0
    p2, p3 = q ** 0.8, q ** 0.7
    for i, j, k in permutations(range(5), 3):
        p = q[i] * p2[j] / (p2.sum() - p2[i]) * p3[k] / (p3.sum() - p3[i] - p3[j])
        tot += p
        es += p * ml.s_of((nums[i], nums[j], nums[k]))
    assert tot == pytest.approx(1.0) and e == pytest.approx(es / tot)
    assert ec == pytest.approx(3.0)  # 広がり 2 の組は3頭とも差2以内
    # 市場の確率どおりに着順が出るなら、S の実際の平均は期待と一致する
    rng = np.random.default_rng(0)
    q8 = rng.dirichlet(np.ones(8))
    n8 = np.arange(1, 9)
    e8 = ml.h6_expect(q8, n8, 0.8, 0.7, 3)[0]
    ss = []
    for _ in range(20000):
        rest = list(range(8))
        a = rng.choice(rest, p=q8)
        rest.remove(a)
        w = q8[rest] ** 0.8
        b = rest[rng.choice(len(rest), p=w / w.sum())]
        rest.remove(b)
        w = q8[rest] ** 0.7
        c = rest[rng.choice(len(rest), p=w / w.sum())]
        ss.append(ml.s_of((n8[a], n8[b], n8[c])))
    assert np.mean(ss) == pytest.approx(e8, abs=0.03)


def test_nar_before_only_past():
    nar = {"h1": "2024-05-01"}
    assert ml.nar_before(nar, "h1", "2024-06-01") is True
    assert ml.nar_before(nar, "h1", "2024-05-01") is False and ml.nar_before(nar, "h1", "2024-01-01") is False  # 後で地方へ移った馬は外さない
    assert ml.nar_before(nar, "h2", "2024-06-01") is False


def test_prepare_refuses_2026():
    with pytest.raises(RuntimeError):
        ml.prepare("2026-01-31")


def _stub_h004(monkeypatch, tmp_path, n=320):
    calls = {"prepare": [], "rows": []}
    monkeypatch.setattr(ml, "H004_DIR", tmp_path)
    monkeypatch.setattr(ml, "prepare", lambda end, fixed_market=None: calls["prepare"].append(end) or (None, [], {"lam2": 1}))
    for f in ("load_entries", "all_runs"):
        monkeypatch.setattr(ml, f, lambda conn: None)
    monkeypatch.setattr(ml, "nar_horses", lambda: None)
    rows = [SimpleNamespace(flags={"H9a": i < n, "year": "2020" if i < 30 else "2022"}, exp3=0.2 + i / 10000) for i in range(1000)]
    monkeypatch.setattr(ml, "build_rows", lambda races, per, *a: calls["rows"].append(per) or rows)
    r = {"diff": -0.05, "p_two_sided": 0.004, "ci90": [-0.08, -0.02], "ci95": [-0.09, -0.01]}
    monkeypatch.setattr(ml.ha, "matched_diff", lambda *a, **k: {"n": n, "excess_top3": r})
    return calls


def test_h004_dev_periods_and_once(monkeypatch, tmp_path):
    calls = _stub_h004(monkeypatch, tmp_path)
    out = ml.run_h004()
    assert out["verdict"].startswith("開発期間で通過") and out["n"] == 320
    assert set(calls["prepare"]) == {"2024-12-31"} and set(calls["rows"]) == {("2020-01-01", "2024-12-31")}
    with pytest.raises(RuntimeError):
        ml.run_h004()


def test_h004_confirm_skips_db_when_dev_failed(monkeypatch, tmp_path):
    calls = _stub_h004(monkeypatch, tmp_path, n=299)
    assert ml.run_h004()["verdict"] == "C 件数不足"
    calls["prepare"].clear()
    assert ml.run_h004_confirm()["verdict"].startswith("確認しない") and calls["prepare"] == []
    with pytest.raises(RuntimeError):
        ml.run_h004_confirm()


def test_h004_confirm_reads_only_2025(monkeypatch, tmp_path):
    calls = _stub_h004(monkeypatch, tmp_path)
    ml.run_h004()
    calls["prepare"].clear()
    calls["rows"].clear()
    assert ml.run_h004_confirm()["verdict"].startswith("A")
    assert calls["prepare"] == ["2025-12-31"] and calls["rows"] == [("2025-01-01", "2025-12-31")]


def test_h004_verdicts():
    assert ml.h004_dev_verdict(320, 0.02, True).startswith("B 超過なし")  # 0.05 は通るが 0.01 は通らない
    assert ml.h004_dev_verdict(320, 0.005, False).startswith("B(")
    # 向きは開発期間の符号に固定: 負の効果で上側の境界が 0 未満なら確認
    assert ml.h004_confirm_verdict(-0.04, [-0.07, -0.01], [-0.08, 0.0]).startswith("A")
    assert ml.h004_confirm_verdict(-0.04, [0.01, 0.07], [0.0, 0.08]).startswith("D")
    assert ml.h004_confirm_verdict(-0.04, [-0.09, 0.02], [-0.1, 0.03]).startswith("保留")


def test_bh_monotone():
    adj = ml.bh({"a": 0.01, "b": 0.04, "c": 0.03})
    assert adj["a"] <= adj["c"] <= adj["b"] and adj["a"] == pytest.approx(0.03)
