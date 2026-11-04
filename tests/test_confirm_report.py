"""phase115 A: A1 の確認期間の判定(scripts/confirm_report.py)。"""
from datetime import datetime, timedelta, timezone

import pytest

import confirm_report as cr

JST = timezone(timedelta(hours=9))


def test_classify_three_way_and_floor():
    assert cr.classify(0.03, (0.01, 0.05), 400) == "合格"
    assert cr.classify(-0.03, (-0.05, -0.01), 400) == "逆向き"
    assert cr.classify(0.0, (-0.02, 0.02), 400) == "判定できない"
    assert cr.classify(0.03, (0.0, 0.06), 400) == "判定できない"  # 端が 0 ちょうどは区別できない側
    assert cr.classify(0.03, (0.01, 0.05), 299) == "判定不能(件数不足)"
    assert cr.classify(None, None, 400) == "判定不能(件数不足)"
    assert cr.MIN_RACES == 300 and cr.JUDGE_ON == "2026-11-28"


def test_ratio5_uses_train_v2_range():
    r = cr.ratio5({"plan_races_with_hit_probability": 400, "plan_mean_hit_probability": 0.30, "plan_hit_rate": 0.33})
    assert r["n"] == 400 and abs(r["ratio"] - 1.1) < 1e-9 and r["in_range"]
    r = cr.ratio5({"plan_races_with_hit_probability": 400, "plan_mean_hit_probability": 0.30, "plan_hit_rate": 0.20})
    assert not r["in_range"]
    assert cr.ratio5({"plan_races_with_hit_probability": 0})["ratio"] is None


def _fake_eval(diff, lo, hi, n):
    def f(conn, kind, since, source="batch"):
        return {"races_evaluated": n, "race_days": 10, "honmei_place_rate": 0.6, "favorite_place_rate": 0.62,
                "paired_diff_honmei_minus_favorite": diff, "paired_diff_ci95": (lo, hi), "paired_diff_ci95_day_block(参考)": (lo, hi),
                "plan_hit_rate": 0.3, "plan_mean_hit_probability": 0.28, "plan_races_with_hit_probability": n, "pending": 0,
                "honmei_scratched_excluded": 0, "by_verdict": {}}
    return f


def test_judgement_once_and_only_on_or_after_judge_day(tmp_path):
    out = tmp_path / "j.md"
    with pytest.raises(SystemExit, match="途中で見ない"):
        cr.judgement(None, datetime(2026, 11, 27, tzinfo=JST), evaluate=_fake_eval(0.01, -0.02, 0.04, 500), out_path=out)
    lines = cr.judgement(None, datetime(2026, 11, 28, 9, 0, tzinfo=JST), evaluate=_fake_eval(0.01, -0.02, 0.04, 500), out_path=out)
    text = "\n".join(lines)
    assert "A1 の判定: 判定できない" in text and "採用条件⑤(本判定)" in text and out.exists()
    with pytest.raises(SystemExit, match="1 回"):
        cr.judgement(None, datetime(2026, 11, 28, 9, 0, tzinfo=JST), evaluate=_fake_eval(0.01, -0.02, 0.04, 500), out_path=out)


def test_weekly_jockey_section_counts_only_during_stage_b(monkeypatch):
    """phase133 P-6: 段 B の期間中は騎手補正の節が件数だけ。期間の後は従来の節。"""
    import forward_jockey as fj

    monkeypatch.setattr(cr, "evaluate_predictions", _fake_eval(0.05, 0.02, 0.08, 500))
    monkeypatch.setattr(cr, "honmei_agreement", lambda conn, kind, since: {"races_with_both": 0, "share": None, "differ": []})
    prog = [{"rule_label": "R1 x", "n": 10, "actual_rate": 0.4, "expected_rate": 0.5, "diff": -0.18, "diff_ci95": (-0.3, 0.1)}]
    monkeypatch.setattr(fj, "rows_with_expectation", lambda conn, end: [])
    monkeypatch.setattr(fj, "rule_progress", lambda rows: prog)
    monkeypatch.setattr(fj, "adj_logloss", lambda conn: {"horses": 3, "logloss_before": 0.547, "logloss_after": 0.528})
    text = "\n".join(cr.weekly(None, datetime(2026, 11, 2, 12, 0, tzinfo=JST)))
    assert "件数だけ" in text and "| R1 x | 10 |" in text and "3 頭" in text
    assert "-18.0%" not in text and "0.547" not in text and "0.528" not in text and "40.0%" not in text
    text = "\n".join(cr.weekly(None, datetime(2027, 3, 11, 12, 0, tzinfo=JST)))
    assert "-18.0%" in text and "0.547" in text


def test_judgement_does_not_call_jockey_section(monkeypatch, tmp_path):
    """--judge の経路は騎手補正の節を呼ばない(phase133 P-6 の変更が判定に入らない回帰)。"""
    import forward_jockey as fj

    def boom(*a, **k):
        raise AssertionError("judgement が騎手補正の節を呼んだ")

    monkeypatch.setattr(fj, "section", boom)
    monkeypatch.setattr(fj, "section_counts", boom)
    lines = cr.judgement(None, datetime(2026, 11, 28, 9, 0, tzinfo=JST), evaluate=_fake_eval(0.01, -0.02, 0.04, 500), out_path=tmp_path / "j.md")
    assert any("A1 の判定: 判定できない" in s for s in lines) and not any("騎手補正" in s for s in lines)


def test_weekly_mentions_rule_but_not_verdict(monkeypatch):
    import forward_jockey as fj

    # 騎手補正の節は差し替える(本物の keiba.db を開かない・jl.END を書き換えない。このテストは主の報告の文言だけを見る)
    stub = lambda today: ["## 騎手補正の前向きの確認", "- (テストの差し替え)", ""]  # noqa: E731
    monkeypatch.setattr(fj, "section", stub)
    monkeypatch.setattr(fj, "section_counts", stub)
    monkeypatch.setattr(cr, "evaluate_predictions", _fake_eval(0.05, 0.02, 0.08, 500))
    monkeypatch.setattr(cr, "honmei_agreement", lambda conn, kind, since: {"races_with_both": 0, "share": None, "differ": []})
    lines = cr.weekly(None, datetime(2026, 10, 26, 12, 0, tzinfo=JST))
    text = "\n".join(lines)
    assert "判定ではありません" in text and "判定の形(修正 2)" in text
    assert "A1 の判定:" not in text and "| 合格" not in text
