"""phase295 地方でも見方を組み合わせる(設計 reports/phase295_nar_multi_view_design.md 5 章の 5 本だけ)。本物の DB・結果・台帳は使わない。"""
from __future__ import annotations

import datetime as dt
import json

import numpy as np
import pytest

import phase295_nar_multi_view as p
from db_window import WindowError


def test_window_guard_stops_before_opening(tmp_path):
    """読む上限の確かめ(check_hi・check_rows)を外すか緩めて、2026-06-30 より後・中央の 2025-12-31 より後・期間の外の行が通ると落ちる。"""
    missing = tmp_path / "no_such.db"   # 上限の確かめが接続より先でなければ、ここで sqlite の別の例外になる
    with pytest.raises(WindowError):
        p.copy_nar(missing, tmp_path / "a.db", p.HIST_FROM, "2026-07-01")
    with pytest.raises(WindowError):
        p.copy_jra(missing, tmp_path / "b.db", set(), end="2026-01-01")
    p.check_rows(["2024-03-31", "2024-04-01", "2026-06-30"], ["", "b1", "b5"])
    for d, b in (("2023-12-31", ""), ("2024-03-31", "b1"), ("2024-04-01", ""), ("2026-07-01", "b5")):
        with pytest.raises(WindowError):
            p.check_rows([d], [b])


def test_outer_block_never_in_its_own_fits():
    """make_plan・stage1_all を変えて、外の塊 Y(と前後 7 日)の日が Y の点を付ける当てはめ・切れ端・2 段目の行に点を付けた当てはめに入ると落ちる。"""
    D = p.synth(step=9, per_day=1, n=5)
    plan = p.make_plan(D["rdate"])
    assert plan["count"] == 25 and len(plan["fits"]) == 15
    span = {name: ((dt.date.fromisoformat(s) - dt.timedelta(days=p.GAP_DAYS)).isoformat(),
                   (dt.date.fromisoformat(e) + dt.timedelta(days=p.GAP_DAYS)).isoformat()) for name, s, e in p.BLOCKS}
    for Y in p.NAMES:
        keys = [plan["outer"][Y]] + list(plan["inner"][Y].values())
        assert all(Y in k for k in keys)
        for Z, k in plan["inner"][Y].items():
            assert Z in k
        for k in keys:
            f = plan["fits"][k]
            assert f["fit"] and f["val"] and max(f["fit"]) < min(f["val"])     # 切れ端は学びの末尾
            for name in k:
                assert not [d for d in f["fit"] + f["val"] if span[name][0] <= d <= span[name][1]]

    def spy(D_, fit_r, val_r, spec):   # 点 = その行のレースが当てはめ(切れ端を含む)に入っていたら 1
        v = (fit_r | val_r)[D_["gid"]].astype(float)
        return {"mkt": v, "A": v, "Araw": v, "B": v, "C": v, "b_rounds": 0}

    S = p.stage1_all(D, plan, None, fit_fn=spy)
    ev = D["blk"] != ""
    assert ev.sum() > 0 and (S["B"]["outer"][ev] == 0).all()
    for Y in p.NAMES:
        rows = ev & (D["blk"] != Y)
        assert (S["B"]["inner"][Y][rows] == 0).all() and np.isnan(S["B"]["inner"][Y][D["blk"] == Y]).all()


def _run(rid, date, s, going="良", track="30", num=1, hid="h1"):
    return p.p275.CRun(rid, date, num, hid, "ダート", going, 1, track, "右", "中", p.p275.season_of(int(date[5:7])), True, s)


def test_c_columns_use_only_earlier_days():
    """build_c の「その日より前の走だけ」を緩めて、当日や後の日の走が混ざると落ちる。"""
    base = [_run("r1", "2024-01-10", 1.0), _run("r2", "2024-02-10", 0.2, going="重不良", track="31"), _run("r3", "2024-03-10", 0.6)]
    target = _run("rT", "2024-05-01", 0.3, going="重不良", track="31")
    later = [_run("rS", "2024-05-01", 0.0, going="重不良", track="31", num=2), _run("r9", "2024-06-01", 0.0, going="重不良", track="31")]
    a = p.build_c(base + [target])[("rT", 1)]
    b = p.build_c(later + base + [target])[("rT", 1)]
    assert len(a) == len(p.C_NAMES) and any(abs(v) > 1e-9 for v in a[:6])
    assert np.allclose(a, b)


def test_gate_boundaries():
    """gate の以上・未満を取り違えるか、1 つだけ外れる例を素通りさせると落ちる(重なり 0.9・標準偏差の比 0.8 と 1.25・見つかる割合 20%)。"""
    ok_sd = {"b1/b2": 0.8, "b2/b1": 1.25}
    low = {"A-B": 0.5, "A-C": 0.5, "B-C": 0.5}
    g = p.gate({**low, "A-B": 0.9}, ok_sd, 0.2)
    assert g["drop"] == "A" and g["parts"] == ("B", "C") and g["run_allowed"] and g["tag_path"]
    g = p.gate({**low, "A-B": 0.8999}, ok_sd, 0.2)
    assert g["drop"] is None and g["parts"] == ("A", "B", "C") and g["run_allowed"]
    assert p.gate({**low, "B-C": 0.9}, ok_sd, 0.2)["tag_path"] is False               # C を外したら札の相談へ進まない
    assert p.gate({**low, "A-B": 0.9, "A-C": 0.9}, ok_sd, 0.2)["run_allowed"] is False  # 2 組は聞く
    assert p.gate({k: 0.9 for k in low}, ok_sd, 0.2)["stop"] is True
    for bad in (0.7999, 1.2501):
        assert p.gate(low, {**ok_sd, "b3/b1": bad}, 0.2)["run_allowed"] is False       # 1 つだけ外れても止まる
    assert p.gate(low, ok_sd, 0.1999)["run_allowed"] is False
    assert p.gate(low, ok_sd, 0.4999)["weak"] is True and p.gate(low, ok_sd, 0.5)["weak"] is False


def test_run_only_once(tmp_path):
    """guard_run を緩めて、出力がある・台帳の開始の行が 0 個や 2 個・counts の線が通っていない のどれかで run へ進めると落ちる。"""
    out, counts, ledger = tmp_path / "run.json", tmp_path / "counts.json", tmp_path / "ledger.md"
    counts.write_text(json.dumps({"run_allowed": True}), encoding="utf-8")

    def go():
        return p.guard_run(out, counts, ledger, check_git=False)

    for text in ("", f"| {p.LEDGER_MARK} |\n| {p.LEDGER_MARK} |\n"):
        ledger.write_text(text, encoding="utf-8")
        with pytest.raises(SystemExit):
            go()
    ledger.write_text(f"| {p.LEDGER_MARK} |\n", encoding="utf-8")
    assert go()["run_allowed"] is True
    counts.write_text(json.dumps({"run_allowed": False}), encoding="utf-8")
    with pytest.raises(SystemExit):
        go()
    counts.write_text(json.dumps({"run_allowed": True}), encoding="utf-8")
    out.write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit):
        go()
