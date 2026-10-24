"""phase107 平場の影の記録(scripts/shadow_special.py・phase107_evaluate.py)。作った例だけ。"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import graded_special as gs  # noqa: E402
import phase107_evaluate as ev  # noqa: E402
import shadow_special as sh  # noqa: E402

JST = timezone(timedelta(hours=9))


class _Gidx:
    def prev_of(self, hid, date):
        return ("2026-10-01", "R0", 1) if hid == "h1" else None

    prun = {("h1", "R0"): (None, "1-1-1")}


def _row(**kw):
    r = {"rid": "202605050101", "date": "2026-11-01", "surface": "芝", "graded": None, "graded_known": True,
         "post_time": "2026-11-01T10:05:00+09:00", "post_hoc": False,
         "a1": ({"predicted_at": "2026-11-01T09:00:00+09:00"}, "auto")}
    r.update(kw)
    return r


SIG = {"info": {"h1": {"num": 1, "pop": 1, "grp": "前", "top3": 0.5},
                "h2": {"num": 2, "pop": 2, "grp": "後", "top3": 0.3},
                "h3": {"num": 3, "pop": 3, "grp": None, "top3": None}}}
BIAS = {"b_day": 0.4, "excluded": None, "computed_at": "2026-11-01T09:50:00+09:00", "n_prior": 2,
        "prior_race_ids": "a,b", "horses_json": json.dumps([{"number": 1, "side": "有利", "delta_pt": 1.0},
                                                            {"number": 2, "side": "不利", "delta_pt": -1.0}])}


def _setup(monkeypatch, tmp_path, start="2026-10-31", end="2027-03-31"):
    fx = tmp_path / "fixed.json"
    fx.write_text(json.dumps({"start": start, "end": end, "hashes": {}}), encoding="utf-8")
    monkeypatch.setattr(sh, "FIXED", fx)
    monkeypatch.setattr(sh, "_ok", None)
    import site_signals
    monkeypatch.setattr(site_signals, "_LAST", {})


def _read(d):
    return [json.loads(x) for p in sorted(d.glob("*.jsonl")) for x in p.read_text(encoding="utf-8").splitlines()]


def test_amounts_same_as_phase96():
    fixed96 = json.loads((ROOT / "reports" / "phase96_logs" / "fixed.json").read_text(encoding="utf-8"))
    assert gs.AMOUNTS == fixed96["amounts"]


def test_no_m1_and_values(monkeypatch, tmp_path):
    hs = sh.horses(SIG["info"], {"h1": True}, gs.bias_deltas(BIAS))
    assert set(hs) == {"h1", "h2"}  # top3 の無い馬は入れない
    # h1: 前走逃げ勝ち −3 + 偏り +1 ×1.5(前)+ 前 −0.7 = −2.2pt
    assert abs(hs["h1"]["adj"] - (-0.03 + 0.015 - 0.007)) < 1e-9
    assert abs(hs["h2"]["adj"] - (-0.01)) < 1e-9
    assert not any("候補" in w for h in hs.values() for w in h["why"])


def test_target_excludes(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    assert sh.target(_row())
    assert not sh.target(_row(graded=object()))  # 重賞は H068
    assert not sh.target(_row(graded_known=False))  # 重賞か分からない
    assert not sh.target(_row(surface="障害"))
    assert not sh.target(_row(date="2026-10-25"))  # 期間の前
    assert not sh.target(_row(post_hoc=True))
    assert not sh.target(_row(a1=({"predicted_at": "x"}, "bulk")))


def test_record_once_and_not_after_post(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    before = datetime(2026, 11, 1, 9, 55, tzinfo=JST)
    assert sh.record_row(_row(), SIG, _Gidx(), BIAS, now=before, log_dir=tmp_path)
    assert not sh.record_row(_row(), SIG, _Gidx(), BIAS, now=before, log_dir=tmp_path)  # 同じ中身は 2 回書かない
    after = datetime(2026, 11, 1, 10, 6, tzinfo=JST)
    assert not sh.record_row(_row(rid="X"), SIG, _Gidx(), BIAS, now=after, log_dir=tmp_path)
    lines = _read(tmp_path)
    assert len(lines) == 1
    r = lines[0]
    assert r["kind"] == sh.KIND and r["has_bias"] and r["bias_rec"]["prior_race_ids"] == "a,b"
    assert r["horses"]["h1"]["front_win"] and "finish" not in json.dumps(r)


def test_bias_computed_after_record_time_not_used(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    now = datetime(2026, 11, 1, 9, 40, tzinfo=JST)  # BIAS は 9:50 に計算した記録
    assert sh.record_row(_row(), SIG, _Gidx(), BIAS, now=now, log_dir=tmp_path)
    r = _read(tmp_path)[0]
    assert not r["has_bias"] and r["bias_rec"] is None and r["horses"]["h2"]["bias_delta"] is None


def test_fixed_mismatch_stops(monkeypatch, tmp_path):
    fx = tmp_path / "fixed.json"
    fx.write_text(json.dumps({"start": "2026-10-31", "end": "2027-03-31",
                              "hashes": {"scripts/graded_special.py": "0" * 64}}), encoding="utf-8")
    monkeypatch.setattr(sh, "FIXED", fx)
    monkeypatch.setattr(sh, "_ok", None)
    assert not sh.record_row(_row(), SIG, _Gidx(), BIAS, now=datetime(2026, 11, 1, 9, 0, tzinfo=JST), log_dir=tmp_path)


def test_eval_uses_last_prerace_line(tmp_path):
    base = {"kind": sh.KIND, "race_id": "R1", "date": "2026-11-01", "post_time": "2026-11-01T10:05:00+09:00",
            "horses": {"h1": {"num": 1, "top3": 0.5, "sp": 0.6, "front_win": False, "pos": None,
                              "bias_side": None, "bias_delta": None}}}
    rows = [{**base, "built_at": "2026-11-01T09:00:00+09:00"},
            {**base, "built_at": "2026-11-01T09:50:00+09:00", "horses": {"h1": {**base["horses"]["h1"], "sp": 0.7}}},
            {**base, "built_at": "2026-11-01T10:10:00+09:00", "horses": {"h1": {**base["horses"]["h1"], "sp": 0.9}}}]
    (tmp_path / "2026-11.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    got = ev.last_lines({"start": "2026-10-31", "end": "2027-03-31"}, tmp_path)
    assert len(got) == 1 and got[0]["horses"]["h1"]["sp"] == 0.7
    res = ev.evaluate(got, {"R1": {"h1": 1}}, {"seed": 0, "bootstrap": 10})
    # 3着内に入った馬で sp 0.7 > top3 0.5 なので特化が良い(+)
    assert res["full"]["logloss_gain_x1000"] > 0 and res["full"]["races"] == 1
