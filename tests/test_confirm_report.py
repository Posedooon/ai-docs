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


def _no_amend(tmp_path):
    """本物の early_stop_a1.md・preregistration.md を見ないための差し替え(修正 3 が無い状態)。"""
    return {"early_path": tmp_path / "no_early.md", "prereg_path": tmp_path / "no_prereg.md"}


def test_judgement_once_and_only_on_or_after_judge_day(tmp_path):
    out = tmp_path / "j.md"
    kw = _no_amend(tmp_path)
    with pytest.raises(SystemExit, match="途中で見ない"):
        cr.judgement(None, datetime(2026, 11, 27, tzinfo=JST), evaluate=_fake_eval(0.01, -0.02, 0.04, 500), out_path=out, **kw)
    lines = cr.judgement(None, datetime(2026, 11, 28, 9, 0, tzinfo=JST), evaluate=_fake_eval(0.01, -0.02, 0.04, 500), out_path=out, **kw)
    text = "\n".join(lines)
    assert "A1 の判定: 判定できない" in text and "採用条件⑤(本判定)" in text and out.exists()
    with pytest.raises(SystemExit, match="1 回"):
        cr.judgement(None, datetime(2026, 11, 28, 9, 0, tzinfo=JST), evaluate=_fake_eval(0.01, -0.02, 0.04, 500), out_path=out, **kw)


def _counts(last="2026-11-08", pending=0):
    return lambda conn: {k: {"races": 384, "days": 13, "first": "2026-10-03", "last": last, "pending": pending,
                             "multi": 0, "rows_sha": "ab" * 32} for k, _ in cr.KINDS}


def _early_kw(tmp_path, amend=True, **over):
    prereg = tmp_path / "prereg.md"
    prereg.write_text("# 確認期間\n\n## 修正 1\n" + ("\n## 修正 3(打ち切り)\n" if amend else ""), encoding="utf-8")
    kw = {"evaluate": _fake_eval(-0.15, -0.2, -0.1, 384), "out_path": tmp_path / "e.md", "judged_path": tmp_path / "j.md",
          "count": _counts(), "cap": lambda conn, until: None, "prereg_path": prereg}
    kw.update(over)
    return kw


def test_early_stop_writes_description_without_verdict_words(tmp_path):
    """phase259: 打ち切りの時点の記述。判定の言葉(合格・逆向き)を出さず、1 回だけ書く。"""
    capped = []
    kw = _early_kw(tmp_path, cap=lambda conn, until: capped.append(until))
    lines = cr.early_stop(None, datetime(2026, 11, 10, 20, 0, tzinfo=JST), **kw)
    text = "\n".join(lines)
    assert capped == ["2026-11-08"] and kw["out_path"].exists()
    assert "登録どおりの判定ではありません" in text and "A1 の打ち切りの時点の記述: 区間は 0 より下" in text
    assert "384R・13 開催日(2026-10-03〜2026-11-08)・未確定 0" in text and "abababababababab" in text
    assert "採用条件⑤(打ち切りの値。本判定ではない)" in text and "買い目 A の払戻 ÷ 買った点数" in text
    for word in ("逆向き", "合格", "A1 の判定:", "採用条件⑤(本判定)"):
        assert word not in text
    with pytest.raises(SystemExit, match="1 回"):
        cr.early_stop(None, datetime(2026, 11, 10, 20, 5, tzinfo=JST), **kw)


def test_early_stop_guards(tmp_path):
    now = datetime(2026, 11, 10, 20, 0, tzinfo=JST)
    with pytest.raises(SystemExit, match="登録が先"):
        cr.early_stop(None, now, **_early_kw(tmp_path, amend=False))
    with pytest.raises(SystemExit, match="2026-11-08 ではない"):
        cr.early_stop(None, now, **_early_kw(tmp_path, count=_counts(last="2026-11-01")))
    with pytest.raises(SystemExit, match="未確定"):
        cr.early_stop(None, now, **_early_kw(tmp_path, count=_counts(pending=2)))
    kw = _early_kw(tmp_path)
    kw["judged_path"].write_text("x", encoding="utf-8")
    with pytest.raises(SystemExit, match="登録の判定が済んでいる"):
        cr.early_stop(None, now, **kw)
    assert not kw["out_path"].exists()


def test_judgement_stops_after_amend3_or_early_stop(tmp_path):
    """修正 3 が事前登録にあるか、打ち切りの評価が済んでいれば、11/28 以降でも --judge は止まる。"""
    now = datetime(2026, 11, 28, 9, 0, tzinfo=JST)
    ev = _fake_eval(0.01, -0.02, 0.04, 500)
    kw = _early_kw(tmp_path)
    with pytest.raises(SystemExit, match="登録の判定は行わない"):
        cr.judgement(None, now, evaluate=ev, out_path=tmp_path / "j.md", early_path=tmp_path / "none.md", prereg_path=kw["prereg_path"])
    early = tmp_path / "early.md"
    early.write_text("x", encoding="utf-8")
    with pytest.raises(SystemExit, match="登録の判定は行わない"):
        cr.judgement(None, now, evaluate=ev, out_path=tmp_path / "j.md", early_path=early, prereg_path=tmp_path / "none2.md")
    assert not (tmp_path / "j.md").exists()


def test_cap_and_counts_on_real_tables():
    """一時の view で期間の終わりを区切ると、件数も tracking.select_predictions も上限より後を見ない。DB の表は変わらない。"""
    import sqlite3

    from keiba_ai.tracking import select_predictions

    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE predictions (prediction_id INTEGER PRIMARY KEY, race_id TEXT, race_date TEXT, predicted_at TEXT, "
                 "model_kind TEXT, pre_race_flag TEXT, odds_status TEXT)")
    conn.execute("CREATE TABLE payouts (race_id TEXT, bet_type TEXT, combination TEXT, payout_yen INTEGER)")
    rows = [("r1", "2026-10-03", "2026-10-05T10:00", "batch"), ("r1", "2026-10-03", "2026-10-06T10:00", "batch"),
            ("r2", "2026-11-08", "2026-11-09T10:00", "batch"), ("r3", "2026-11-14", "2026-11-16T10:00", "batch"),
            ("r4", "2026-11-08", "2026-11-08T09:00", "before"), ("r0", "2026-09-27", "2026-09-28T10:00", "batch")]
    for kind in ("a1:general", "v2"):
        conn.executemany("INSERT INTO predictions (race_id, race_date, predicted_at, model_kind, pre_race_flag) VALUES (?,?,?,?,?)",
                         [(r, d, at, kind, flag) for r, d, at, flag in rows])
    conn.executemany("INSERT INTO payouts VALUES (?,?,?,?)", [("r1", "複勝", "1", 110), ("r3", "複勝", "1", 110)])
    before = cr.batch_counts(conn)["a1:general"]
    assert (before["races"], before["last"], before["pending"], before["multi"]) == (3, "2026-11-14", 1, 1)
    cr.cap_predictions(conn, "2026-11-08")
    c = cr.batch_counts(conn)["a1:general"]
    assert (c["races"], c["days"], c["first"], c["last"], c["pending"], c["multi"]) == (2, 2, "2026-10-03", "2026-11-08", 1, 1)
    assert len(c["rows_sha"]) == 64 and c["rows_sha"] != before["rows_sha"]
    picked = select_predictions(conn, "a1:general", cr.CONFIRM_FROM, "batch")
    assert sorted(r["race_id"] for r in picked) == ["r1", "r2"]
    assert next(r for r in picked if r["race_id"] == "r1")["predicted_at"] == "2026-10-06T10:00"  # 最後の予想
    assert conn.execute("SELECT COUNT(*) FROM main.predictions").fetchone()[0] == 12  # 表そのものは変わらない
    with pytest.raises(ValueError):
        cr.cap_predictions(conn, "2026-11-08' OR 1=1 --")
    assert "複数あるレース 1" in "\n".join(cr.counts_lines(cr.batch_counts(conn)))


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
    lines = cr.judgement(None, datetime(2026, 11, 28, 9, 0, tzinfo=JST), evaluate=_fake_eval(0.01, -0.02, 0.04, 500),
                         out_path=tmp_path / "j.md", **_no_amend(tmp_path))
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
