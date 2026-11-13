"""phase277 「3 つの見方がそろう」札の本番の部品(設計 reports/phase277_three_views_tag_design.md v1.3 5 章のテスト 5 本)。"""
from __future__ import annotations

import json
import math
import sqlite3

import numpy as np
import pytest

import phase275_three_views as p
import site_three_views as stv

D = "2026-11-14"
RID = "202605050611"
POST = "2026-11-14T15:00:00+09:00"
NOW = "2026-11-14T14:40:00+09:00"


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    for k in ("_FEAT", "_LAST", "_PED", "_MODEL"):
        monkeypatch.setattr(stv, k, {})
    monkeypatch.setattr(stv, "LOG_DIR", tmp_path / "tv")
    monkeypatch.setattr(stv, "NK_DB", tmp_path / "none.db")   # 馬場状態の 1 つ目の出どころは無い形が既定
    monkeypatch.setattr(stv, "JV_LOCK", tmp_path / "no.lock")


def _now(s=NOW):
    from datetime import datetime
    return datetime.fromisoformat(s)


def _cfg(start="2026-11-01", model_sha="m1"):
    c = dict(stv.load_config())
    c.update({"start": start, "model_sha256": model_sha, "_sha256": "cfg"})
    return c


def _art(col=1):
    """列 col だけ係数 1(平均 0・標準偏差 1)= C はその列の値そのもの。"""
    k = len(p.C0_COLS)
    return {"cols": list(p.C0_COLS), "mu": [0.0] * k, "sd": [1.0] * k, "coef": [1.0 if i == col else 0.0 for i in range(k)],
            "intercept": 0.0, "fn_sha256": stv.fn_sha(), "_sha256": "m1"}


def _race(a, b, c, going=None):
    """馬番 1..n の A(予想2 の top3)・B(人気との差)・C(適性の列 1 の値)を持つ行と材料。"""
    n = len(a)
    hid = {i: f"H{i}" for i in range(1, n + 1)}
    lq = math.log(0.3 / 0.7)
    y3 = {"ok": True, "why": None, "model_sha": "y3m", "feat_sha": "y3f", "odds_at": "2026-11-14T14:10",
          "horses": {i: {"hid": hid[i], "p": 1 / (1 + math.exp(-(lq + b[i - 1]))), "p_mkt": 0.3} for i in hid}}
    probs = {hid[i]: {"name": f"馬{i}", "top3": a[i - 1]} for i in hid}
    pred = {"probs_json": json.dumps(probs, ensure_ascii=False), "predicted_at": "2026-11-14T14:30:00+09:00"}
    row = {"rid": RID, "date": D, "post_time": POST, "yosou3": y3, "v2": (pred, "pre"), "meta": {}}
    g = going or {"良": 0.0, "稍重": 0.0, "重不良": 0.0}
    feat = {"date": D, "guard": None, "_sha256": "feat",
            "races": {RID: {"horses": {str(i): {"hid": hid[i], "going": dict(g), "cols": [c[i - 1]] + [0.0] * 7} for i in hid}}}}
    return row, feat


# ---- 1. 適性の 9 列 --------------------------------------------------------------------------------
def _run(rid, date, hid, s, going="良", surface="芝", band=1, track="05", num=1):
    return p.CRun(rid, date, num, hid, surface, going, band, track, "左", "中", p.season_of(int(date[5:7])), True, s)


def _days_db(path, rows):
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE IF NOT EXISTS races (race_id, date, surface)")
    c.executemany("INSERT INTO races VALUES (?, ?, ?)", rows)
    c.commit()
    c.close()


def test_c_columns_match_phase275_within_windows(tmp_path, monkeypatch):
    """過去走の切り方(5 年前の同じ日から当日より前)・本人を除く血統の集計・血統の年の固定(前の年の末までの 4 年)を変えると、
    窓に収まる作り物の成績で phase275 の build_c と一致しなくなるか、窓の外の走が混ざって落ちる。
    血統の集計を作ってよい印(keiba_jv.db の窓の終わりまでの最後の開催日 ≥ keiba.db の同じ物。中央の芝・ダート)を変えても落ちる。"""
    parents = {"T": ("S", "DS"), "A": ("S", "X"), "B": ("Y", "DS"), "C": ("S", "DS")}
    inside = [_run("t1", "2021-11-14", "T", 0.8),                                   # 馬自身の窓の始め(含む)
              _run("t2", "2023-05-01", "T", 0.3, going="重不良", track="06"),        # 血統の窓の中の本人の走(除く)
              _run("t3", "2024-08-01", "T", 0.9, going="稍重", surface="ダート", band=2),
              _run("t4", "2026-06-01", "T", 0.6),
              _run("t5", D, "T", 1.0),                                              # 当日の走は使わない
              _run("a1", "2022-01-01", "A", 1.0), _run("a2", "2025-12-31", "A", 0.0, band=2),   # 血統の窓の両端
              _run("a3", "2026-03-01", "A", 0.5),                                   # 今年の産駒の走は血統に入らない
              _run("b1", "2024-07-01", "B", 0.7, surface="ダート", band=0),
              _run("c1", "2023-02-01", "C", 0.2), _run("c2", "2025-06-01", "C", 0.9)]
    outside = [_run("t0", "2021-11-13", "T", 0.0), _run("a0", "2021-12-31", "A", 0.0)]
    card = {RID: {"surface": "芝", "dist": 1600, "track": "05", "dir": "左", "heads": 12, "horses": {3: "T"}}}

    def live(runs):
        ped = stv.ped_build(runs, parents, *stv.ped_window(2026))
        return stv.build_day(D, card, runs, parents, ped)["races"][RID]["horses"]["3"]

    def target(g):
        return p.CRun(RID, D, 3, "T", "芝", g, p.dist_band(1600), "05", "左", p.gate_of(3, 12), p.season_of(11), True, None)

    got = live(inside)
    for g in stv.GOINGS:
        want = p.build_c(inside + [target(g)], parents)[(RID, 3)]
        assert np.allclose([got["going"][g]] + got["cols"], want, atol=1e-12, rtol=0)
    assert any(abs(v) > 1e-9 for v in got["cols"][:5]) and any(abs(v) > 1e-9 for v in got["cols"][6:])   # 比べる値が 0 だけでない
    assert live(inside + outside) == got   # 窓の外の走は使わない
    assert not np.allclose(p.build_c(inside + outside + [target("良")], parents)[(RID, 3)],
                           p.build_c(inside + [target("良")], parents)[(RID, 3)])   # 窓の外の走は、切らなければ値を変える

    jv, nk = tmp_path / "jv.db", tmp_path / "nk.db"
    _days_db(jv, [("202506050811", "2025-12-21", "芝"), ("202606010101", "2026-01-05", "芝")])   # 次の年の行はあるが、窓の中は 12/21 まで
    _days_db(nk, [("202506050911", "2025-12-28", "ダート"), ("202530123101", "2025-12-31", "ダート"),   # 地方(場 30)は比べない
                  ("202506051001", "2025-12-30", "障害")])                                          # 障害も比べない
    monkeypatch.setattr(stv, "history_rows", lambda *a, **k: [])
    ped, why = stv.ped_for(2026, _cfg(), tmp_path / "tv", save=False, parents={}, jv=jv, nk=nk)
    assert ped is None and "2025-12-21" in why and "2025-12-28" in why
    _days_db(jv, [("202506050911", "2025-12-28", "芝")])                                            # 同じ日まで入れば作る
    ped, why = stv.ped_for(2026, _cfg(), tmp_path / "tv", save=False, parents={}, jv=jv, nk=nk)
    assert why is None and ped["jv_last"] == ped["nk_last"] == "2025-12-28"


# ---- 2. 札の条件 ------------------------------------------------------------------------------------
def test_tag_only_when_all_three_in_top3():
    """「3 つとも上位 3 頭」の判定・同点は馬番の小さい順・点の欠けた馬がいるレースは札なし、のどれかを変えると落ちる。"""
    a = [0.9, 0.85, 0.2, 0.7, 0.1, 0.1, 0.1, 0.1]   # A の上位 3 = 1, 2, 4
    b = [1.0, 0.9, 0.0, 0.8, 0.0, 0.0, 0.0, 0.0]    # B の上位 3 = 1, 2, 4
    c = [0.9, 0.0, 0.8, 0.5, 0.5, 0.0, 0.0, 0.0]    # C の上位 3 = 1, 3, 4(4 と 5 は同点 → 馬番の小さい 4)
    row, feat = _race(a, b, c)
    res = stv.compute(row, cfg=_cfg(), art=_art(), feat=feat)
    assert res["ok"] and res["tagged"] == [1, 4] and stv.tagged(res) == {1, 4}
    assert [res["horses"][n]["up"] for n in range(1, 9)] == [3, 2, 1, 3, 0, 0, 0, 0]   # 2 は C だけ欠ける
    probs = json.loads(row["v2"][0]["probs_json"])
    del probs["H6"]
    row["v2"] = ({**row["v2"][0], "probs_json": json.dumps(probs)}, "pre")
    bad = stv.compute(row, cfg=_cfg(), art=_art(), feat=feat)
    assert not bad["ok"] and "点の欠けた馬" in bad["why"] and stv.tagged(bad) == set()


# ---- 3. 何も書かない・理由だけの行 -------------------------------------------------------------------------
def test_nothing_before_start_and_reason_rows_without_values(tmp_path, monkeypatch):
    """始める日より前・予想3 の対象外で何かを書く、または予想2 なし・予想3 が ok でない・係数や列の関数の sha 違いで札や値を作ると落ちる。
    予想3 の表示の前の裏の計算が、start だけ替えた写し・data/three_views/y3/ の材料を使わない(data/yosou3/ を使う)、
    または予想3 の表示の日からも裏で計算すると落ちる。"""
    import site_yosou3 as sy

    real = dict(sy.load_config())
    monkeypatch.setattr(sy, "load_config", lambda *a, **k: {**real, "start": "2026-11-21"})
    calls = {}

    def fake_feat(D_, cfg=None, now=None, log_dir=sy.LOG_DIR, **kw):
        calls["feat"] = (D_, cfg["start"], log_dir)
        return {"f": 1}

    def fake_compute(row_, cfg=None, art=None, feat=None, now=None):
        calls["compute"] = (cfg["start"], feat)
        return {"ok": True, "via": "shadow"}
    monkeypatch.setattr(sy, "features_for", fake_feat)
    monkeypatch.setattr(sy, "compute", fake_compute)
    r0, _f0 = _race([0.9] * 6, [0.1] * 6, [0.1] * 6)
    assert stv.yosou3_for({**r0, "yosou3": None}, _cfg(start=D))["via"] == "shadow"
    assert calls["feat"] == (D, D, stv.LOG_DIR / "y3") and calls["compute"] == (D, {"f": 1})
    assert stv.yosou3_for(r0, _cfg(start=D)) is r0["yosou3"]                                       # 画面の予想3 があればそのまま
    assert stv.yosou3_for({**r0, "yosou3": None, "date": "2026-11-21"}, _cfg(start=D)) is None     # 予想3 の表示の日からは裏で計算しない
    assert stv.yosou3_for({**r0, "yosou3": None}, _cfg(start="2026-11-28")) is None                # 札の start より前
    row, feat = _race([0.9] * 6, [0.1] * 6, [0.1] * 6)
    assert stv.compute(row, cfg=_cfg(start="2026-11-28"), art=_art(), feat=feat) is None
    assert stv.compute({**row, "yosou3": None}, cfg=_cfg(), art=_art(), feat=feat) is None
    assert not stv.record(row, None, now=_now(), log_dir=tmp_path) and not list(tmp_path.glob("*.jsonl"))
    cases = [({**row, "v2": None}, _cfg(), _art(), "予想2"),
             ({**row, "yosou3": {**row["yosou3"], "ok": False, "why": "オッズ待ち"}}, _cfg(), _art(), "予想3"),
             (row, _cfg(model_sha=None), _art(), "係数の sha"),
             (row, _cfg(), {**_art(), "fn_sha256": "other"}, "列の関数")]
    for r, cfg, art, word in cases:
        res = stv.compute(r, cfg=cfg, art=art, feat=feat)
        assert not res["ok"] and word in res["why"] and stv.tagged(res) == set()
        assert stv.record(r, res, now=_now(), log_dir=tmp_path)
    lines = [json.loads(x) for x in (tmp_path / "2026-11.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 4 and all(x["why"] and not x["ok"] and "horses" not in x and "tagged" not in x for x in lines)


# ---- 4. 記録 ---------------------------------------------------------------------------------------
def test_record_only_before_post_and_once(tmp_path):
    """発走後・post_hoc に書く、同じ中身を 2 度書く、結果を書く、「最後の行」で理由の行が値の行に勝つ、
    または発走の後に見せる札を計算の結果から取る(発走前の最後の記録でない・理由だけの行や記録なしで札を出す)と落ちる。"""
    import three_views_records as tr

    row, feat = _race([0.9, 0.8, 0.7, 0.1, 0.1], [0.3, 0.2, 0.1, 0.0, 0.0], [0.3, 0.2, 0.1, 0.0, 0.0])
    wait = stv.compute({**row, "yosou3": {**row["yosou3"], "ok": False, "why": "オッズ待ち"}}, cfg=_cfg(), art=_art(), feat=feat)
    assert stv.record(row, wait, now=_now("2026-11-14T13:00:00+09:00"), log_dir=tmp_path)
    res = stv.compute(row, cfg=_cfg(), art=_art(), feat=feat)
    assert stv.record(row, res, now=_now(), log_dir=tmp_path)
    assert not stv.record(row, res, now=_now("2026-11-14T14:41:00+09:00"), log_dir=tmp_path)   # 同じ中身
    assert not stv.record(row, {**res, "tagged": []}, now=_now(POST), log_dir=tmp_path)        # 発走の時刻
    assert not stv.record({**row, "post_hoc": True}, {**res, "tagged": []}, now=_now(), log_dir=tmp_path)
    lines = [json.loads(x) for x in (tmp_path / "2026-11.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 2 and set(lines[1]["horses"]["1"]) == {"hid", "A", "B", "C", "up", "tag"}
    assert not any(k in json.dumps(lines, ensure_ascii=False) for k in ("finish", "着順", "payout"))
    c = tr.counts(tmp_path)
    assert c["races"] == 1 and c["races_ok"] == 1 and c["why"] == {} and c["tagged"] == 3

    after, other = _now("2026-11-14T15:30:00+09:00"), {**res, "tagged": [5]}
    assert stv.shown_tags(row, other, cfg=_cfg(), now=_now(), log_dir=tmp_path) == [5]              # 発走前は今の計算
    assert stv.shown_tags(row, other, cfg=_cfg(), now=after, log_dir=tmp_path) == [1, 2, 3]          # 発走の後は最後の記録
    stv._LAST.clear()                                                                                # 読み直しても同じ
    assert stv.shown_tags({**row, "post_hoc": True}, other, cfg=_cfg(), now=_now(), log_dir=tmp_path) == [1, 2, 3]
    row2 = {**row, "rid": "202605050612"}
    stv.record(row2, wait, now=_now(), log_dir=tmp_path)
    assert stv.shown_tags(row2, other, cfg=_cfg(), now=after, log_dir=tmp_path) == []               # 最後が理由だけの行
    assert stv.shown_tags({**row, "rid": "202605050613"}, other, cfg=_cfg(), now=after, log_dir=tmp_path) == []   # 記録が無い


# ---- 5. 馬場状態が読めないとき ---------------------------------------------------------------------------
def test_unknown_going_zero_column_and_null_in_record(tmp_path):
    """馬場状態が読めないときに馬場の列を 0 以外(良と見なす等)にする、または記録の going を null 以外にすると落ちる。"""
    g = {"良": 0.4, "稍重": -0.2, "重不良": 0.7}
    row, feat = _race([0.9, 0.8, 0.7, 0.1, 0.1], [0.3, 0.2, 0.1, 0.0, 0.0], [0.0] * 5, going=g)
    res = stv.compute(row, cfg=_cfg(), art=_art(col=0), feat=feat)
    assert res["ok"] and res["going"] is None and all(v["C"] == 0.0 for v in res["horses"].values())
    stv.record(row, res, now=_now(), log_dir=tmp_path)
    x = json.loads((tmp_path / "2026-11.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert "going" in x and x["going"] is None and x["going_src"] is None
    page = {"replay_html": 'const DATA = {"race": {"going": "重"}};\n'}
    res2 = stv.compute({**row, "meta": page}, cfg=_cfg(), art=_art(col=0), feat=feat)
    assert res2["going"] == "重不良" and res2["going_src"] == "page" and all(v["C"] == 0.7 for v in res2["horses"].values())
