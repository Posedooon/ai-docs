"""phase139(H102)のテスト。手で作ったデータだけ。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import h102_graded_fade_training as m  # noqa: E402


def rec(d, f4, l1=12.5, l21=12.8, ce=1, t="0600", p4=0.5, p1=0.5):
    return (d, t, ce, f4, l1, l21, p4, p1)


def test_rank_pct_ties_and_min_group():
    assert m.rank_pct([1.0] * 5) == [None] * 5                       # 10 頭未満
    v = [50.0, 51.0, 51.0] + [52.0 + i for i in range(9)] + [None]
    p = m.rank_pct(v)
    assert p[0] == 0.0 and p[1] == p[2] == pytest.approx(1.5 / 11) and p[-1] is None
    assert p[-2] == 1.0


def test_tertile():
    assert m.tertile(0.0) == "速い" and m.tertile(1 / 3) == "速い"
    assert m.tertile(0.5) == "中" and m.tertile(2 / 3) == "遅い"


def test_train_conds_basic():
    recs = [rec("2012-04-25", 53.0), rec("2012-05-09", 52.0, l1=12.2, l21=12.6, p4=0.1, p1=0.9),
            rec("2012-05-10", 51.0, l1=12.9, l21=12.6, p4=0.05, p1=0.95), rec("2012-05-13", 49.0)]
    c = m.train_conds(recs, "2012-05-13", set())        # 当日 5-13 は含めない。最速は 5-10 の 51.0
    assert c == ["TS:直前週の坂路あり", "TK:坂路4F速い", "TE:坂路終い遅い", "TA:坂路加速なし", "TW:1週前の坂路なし"]   # 4-25 は D−18
    c2 = m.train_conds(recs, "2012-05-09", set())       # 4-25 は D−14 → 1 週前、直前週(5-02〜5-08)は無い
    assert c2 == ["TS:直前週の坂路なし", "TW:1週前の坂路あり"]


def test_train_conds_no_slope_and_gap():
    recs = [rec("2012-04-20", 53.0)]
    assert m.train_conds(recs, "2012-05-13", set()) == ["TS:直前週の坂路なし", "TW:1週前の坂路なし"]
    assert m.train_conds(recs, "2012-05-13", {("2012-05-08", 1)}) == []   # 欠けの日が D−14〜D−1 にかかる
    assert m.train_conds([], "2012-05-13", set()) == []                   # 90 日に記録なし
    assert m.train_conds([rec("2003-01-05", 52.0)], "2003-01-10", set()) == []   # 期間の前にかかる


def test_gap_days():
    n_day = {}
    # 同じ曜日(火)の 4 日: 400・400・400・100 → 100 の日は欠け。もう一方のトレセンは 400 の日にだけ無い日がある
    for d, n in (("2012-01-03", 400), ("2012-01-10", 400), ("2012-01-17", 400), ("2012-01-24", 100)):
        n_day[(d, 0)] = n
    for d in ("2012-01-03", "2012-01-10", "2012-01-24"):
        n_day[(d, 1)] = 300
    g = m.gap_days(n_day)
    assert ("2012-01-24", 0) in g
    assert ("2012-01-17", 1) in g          # 美浦は普通の頭数なのに栗東が 0
    assert ("2012-01-03", 0) not in g


def test_judge():
    added = {"n": 250, "diff_ci": [-5.0, -0.5], "by_year": {str(y): [-1.0, 20] for y in range(2010, 2016)}}
    assert m.judge(added, {"diff_pt": -0.2})["meets"]
    assert not m.judge(added, {"diff_pt": 0.3})["meets"]
    assert not m.judge({**added, "n": 199}, {"diff_pt": -0.2})["meets"]
    assert not m.judge({**added, "diff_ci": [-5.0, 0.1]}, {"diff_pt": -0.2})["meets"]
    few = {**added, "by_year": {str(y): [-1.0, 20] for y in range(2010, 2015)}}
    assert not m.judge(few, {"diff_pt": -0.2})["meets"]


def test_paired():
    rows = [{"rid": "a", "band": "x", "rate": 0.2, "top3": False, "fp": True, "fb": True},
            {"rid": "a", "band": "x", "rate": 0.2, "top3": True, "fp": False, "fb": True},
            {"rid": "b", "band": "x", "rate": 0.3, "top3": False, "fp": True, "fb": False}]
    p = m.paired(rows)
    # plus: (−0.2 − 0.3)/2 = −0.25、base: (−0.2 + 0.8)/2 = +0.3 → −55pt
    assert p["diff_pt"] == pytest.approx(-55.0)


def test_training_keys_do_not_clash():
    import graded_elim as ge
    assert all(m.is_training_key(k) for k in ("TK:坂路4F速い", "TS:直前週の坂路なし", "TW:1週前の坂路あり"))
    assert not m.is_training_key("T:何か") and ge.factor("TK:x") != ge.factor("T:x")


def test_poisson_cdf():
    assert m.poisson_cdf(0, 2.0) == pytest.approx(0.1353, abs=1e-4)
    assert m.poisson_cdf(1, 2.0) == pytest.approx(0.4060, abs=1e-4)


def test_select_v2():
    rows = []
    # 条件 A:x(人気上位、帯の率 0.4)12 頭で 3着内 1 → E 4.8、O 1 ≤ 2.4、P(X≤1|4.8)≈0.048 → 選ぶ
    rows += [({"A:x"}, i == 0, 0.4, f"a{i}") for i in range(12)]
    # 条件 C:z(人気薄、帯の率 0.08)20 頭で 3着内 0 → E 1.6、P = 0.20 → 選ばない
    rows += [({"C:z"}, False, 0.08, f"c{i}") for i in range(20)]
    # 9 頭だけの条件は N 不足
    rows += [({"D:w"}, False, 0.5, f"d{i}") for i in range(9)]
    got = m.select_v2(rows, min_n=10, ratio=0.5, p_max=0.10)
    assert [r["key"] for r in got] == ["A:x"]
    assert got[0]["o"] == 1 and got[0]["e"] == pytest.approx(4.8) and got[0]["n"] == 12
    assert m.select_v2([({"E:v"}, False, None, f"e{i}") for i in range(30)]) == []   # 帯の率の無い馬は数えない


def test_select_v2_dedupe_and_overlap():
    # 同じ 4 頭が 3 回ずつ出走(12 行)→ 馬は 4 頭なので N 不足
    rows = [({"A:x"}, False, 0.4, f"h{i % 4}") for i in range(12)]
    assert m.select_v2(rows, min_n=10) == []
    # 最も新しい 1 走だけを数える: 古い走は 3着内、新しい走は着外 → O = 0
    rows = [({"A:x"}, True, 0.4, f"h{i}") for i in range(12)] + [({"A:x"}, False, 0.4, f"h{i}") for i in range(12)]
    assert m.select_v2(rows, min_n=10)[0]["o"] == 0
    # 単独の A:x と B:y が同じ 12 頭 → 重なり 100% なので 1 行だけ。組 A|B は単独が満たすので出ない
    rows = [({"A:x", "B:y"}, False, 0.4, f"h{i}") for i in range(12)]
    assert len(m.select_v2(rows, min_n=10)) == 1


def test_select_v2_tighter_params():
    rows = [({"A:x"}, i == 0, 0.4, f"a{i}") for i in range(12)]        # O 1・E 4.8・P ≈ 0.048
    rows += [({"B:y"}, False, 0.4, f"b{i}") for i in range(12)]        # O 0・E 4.8・P ≈ 0.008
    assert [r["key"] for r in m.select_v2(rows, ratio=0.5, p_max=0.10)] == ["B:y", "A:x"]
    assert [r["key"] for r in m.select_v2(rows, ratio=0.5, p_max=0.02)] == ["B:y"]
    assert [r["key"] for r in m.select_v2(rows, ratio=0.2, p_max=0.10)] == ["B:y"]   # 1 > 0.2 × 4.8
    assert [r["key"] for r in m.select_v2(rows, ratio=0.5, p_max=0.10, top=1)] == ["B:y"]
    assert [r["key"] for r in m.select_v2(rows)] == ["B:y"]                        # 固定の値(比 0.3・P 0.02)
    multi = m._multi(rows)
    assert [r["key"] for r in multi["r0.5_p0.02_t10"]] == ["B:y"] and len(multi["r0.5_p0.1_t10"]) == 2


def test_counts2_flags_have_no_rule_contents():
    rows = [{"year": 2012, "fp": True, "fb": False, "top3": True}, {"year": 2012, "fp": True, "fb": True, "top3": False}]
    f = m._flags(rows)
    assert set(f) == {"by_year", "added", "removed", "base", "plus"}
    assert f["added"] == 1 and f["base"] == 1


def test_run2_guard(tmp_path, monkeypatch):
    monkeypatch.setattr(m, "OUT_DIR", tmp_path)
    (tmp_path / "run2.json").write_text("{}", encoding="utf-8")
    with pytest.raises(RuntimeError, match="1 回だけ"):
        m.run2()


def test_run_guards(tmp_path, monkeypatch):
    monkeypatch.setattr(m, "OUT_DIR", tmp_path)
    (tmp_path / "run.json").write_text("{}", encoding="utf-8")
    with pytest.raises(RuntimeError, match="1 回だけ"):
        m.run()
    (tmp_path / "run.json").unlink()
    (tmp_path / "counts.json").write_text('{"boundary": {"0": {"ok": false}}}', encoding="utf-8")
    with pytest.raises(RuntimeError, match="境目"):
        m.run()
