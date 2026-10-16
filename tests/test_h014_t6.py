"""phase76 B・C・B0 のテスト(手で作ったデータだけ。実データ・成績は読まない)。"""
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import h011_class_change as h11  # noqa: E402
import h014_t6_b0_compare as b0  # noqa: E402
import h014_t6_fit_ref as fr  # noqa: E402
import h014_t6_forward as fw  # noqa: E402
import h014_training_explore as hx  # noqa: E402
from training import trial_report as tr  # noqa: E402

JST = timezone(timedelta(hours=9))
W = "D-14..D-1"


def V(kind, center, tdate, horse, f4=True, fetched="2026-11-01T10:00:00+09:00", made=None, div="1", time="0600", jv_file="X20261101100000.jvd"):
    made = made or tdate.replace("-", "")
    v = tr.Version((kind, center, tdate, time, horse, div, made, "", jv_file, fetched))
    v.f4 = 52.3 if f4 else None
    return v


def vday_of(vs):
    keys = {}
    for v in vs:
        keys.setdefault(v.key, []).append(v)
    for k in keys:
        keys[k].sort(key=tr.Version.order)
    return fw.by_day(keys)


def full_days(d_from, d_to, extra=()):
    """4 種類すべてに毎日 1 本(馬 Z、穴を作らない)の記録 + extra。"""
    out = list(extra)
    d = d_from
    while d <= d_to:
        for k, c in fw.KINDS:
            out.append(V(k, c, d.isoformat(), "Z", fetched=d.isoformat() + "T23:00:00+09:00"))
        d += timedelta(days=1)
    return out


# ---- テスト 1: 全部の版が見えるとき、T6 が phase49 の features の T6 と同じ ----
def test_t6_matches_dev_definition():
    D = date(2025, 6, 15)
    recs = [("2025-06-01", "0600", "S", 0, 0.1, 0.1, True), ("2025-06-05", "0601", "W", 0, 0.2, 0.2, True),
            ("2025-06-10", "0602", "S", 0, None, None, False), ("2025-06-14", "0603", "W", 1, 0.3, 0.3, True),
            ("2025-05-31", "0604", "S", 0, 0.1, 0.1, True), ("2025-06-15", "0605", "S", 0, 0.1, 0.1, True)]
    recs.sort()
    dev = hx.features(recs, D)["T6"]
    vs = [V("HC" if k == "S" else "WC", ce, d, "H", f4=has) for d, t, k, ce, _a, _b, has in recs]
    for v in vs:
        v.fetched = datetime(2025, 5, 1, tzinfo=JST)
    tab = fw.table_at(vday_of(vs), "i", D, 44)
    assert fw.t6_of(tab, D, W).get("H", 0) == dev == 3


# ---- テスト 2: 締めの後の版・D の朝・区分 0 は数えない ----
def test_cutoff_versions_and_deleted():
    D = date(2026, 12, 6)
    late = V("HC", 0, "2026-12-05", "H", fetched="2026-12-06T00:30:00+09:00")       # 締めの後に届いた
    ok = V("HC", 0, "2026-12-04", "H", fetched="2026-12-05T01:00:00+09:00")
    same_day = V("HC", 0, "2026-12-06", "H", fetched="2026-12-06T00:10:00+09:00")   # D の朝(窓の外)
    dele = V("WC", 1, "2026-12-03", "H", fetched="2026-12-04T01:00:00+09:00")
    dele0 = V("WC", 1, "2026-12-03", "H", fetched="2026-12-04T02:00:00+09:00", div="0")
    tab = fw.table_at(vday_of([late, ok, same_day, dele, dele0]), "i", D, 44)
    assert fw.t6_of(tab, D, W) == {"H": 1}
    tab_ii = fw.table_at(vday_of([V("HC", 0, "2026-12-05", "H", made="20261206")]), "ii", D, 44)
    assert tab_ii == []                                                             # データ作成年月日 > D−1


# ---- テスト 3: データの無い期間・未着で NULL。最終の版ではあるが締めの版には無い日は未着 ----
def test_null_rules():
    D = date(2026, 12, 6)
    base = full_days(date(2026, 11, 1), date(2026, 12, 5))
    assert fw.null_reason(fw.table_at(vday_of(base), "i", D, 44), D, W) is None
    # 栗東のウッドに 6 日の穴 → gap
    holes = [v for v in base if not (v.kind == "WC" and v.center == 1 and "2026-11-25" <= v.tdate <= "2026-11-30")]
    assert fw.null_reason(fw.table_at(vday_of(holes), "i", D, 44), D, W).startswith("gap")
    # 調教の無い日(月曜など、後の日は届いている)は良い
    monday = [v for v in base if v.tdate != "2026-11-30"]
    assert fw.null_reason(fw.table_at(vday_of(monday), "i", D, 44), D, W) is None
    # D−1 の美浦の坂路が締めの後に届いた(最終の版では調教あり)→ 未着
    late = [V(v.kind, v.center, v.tdate, v.horse, fetched="2026-12-06T03:00:00+09:00") if (v.tdate == "2026-12-05" and v.kind == "HC"
            and v.center == 0) else v for v in base]
    assert fw.null_reason(fw.table_at(vday_of(late), "i", D, 44), D, W).startswith("not_covered")
    t6, why = fw.race_t6(vday_of(late), "i", D, W, ["Z", "Q"], "later_day_arrived")
    assert t6 == [None, None] and why
    t6, why = fw.race_t6(vday_of(base), "i", D, W, ["Z", "Q"], "later_day_arrived")
    assert t6 == [56, 0] and why is None                                         # 4 種類 × 14 日。未出現の馬は 0 本


# ---- テスト 4・5: 群・θ(成績は群に使わない。h011 と同じ値、片方の群が 0 人の区分は除く)----
def test_groups_and_theta():
    assert fw.group_flags([None, 0, 3, 7, 9], a=7, b=2) == [None, False, None, True, True]
    rng = np.random.default_rng(1)
    n = 400
    dates = [f"2027-01-{1 + i % 20:02d}" for i in range(n)]
    flags = [bool(x) for x in rng.integers(0, 2, n)]
    exp3 = rng.uniform(0.01, 0.6, n)
    e = rng.normal(0, 0.3, n)
    t = fw.theta(dates, flags, e, exp3, h11.DEC_EDGES, n_boot=200)
    st = np.searchsorted(h11.DEC_EDGES, exp3)
    bk, nb = fw.hp.day_blocks(dates)
    ref = h11.strat_diff(h11.strat_sums(np.array(flags), e, st, bk, nb, 10).sum(0), 10)[0]
    assert t["theta_pt"] == pytest.approx(ref * 100)
    one_side = [True if s == 0 else f for s, f in zip(st, flags)]   # 区分 0 は上の群だけ → 除かれる
    t2 = fw.theta(dates, one_side, e, exp3, h11.DEC_EDGES, n_boot=0)
    keep = st != 0
    bk2, nb2 = fw.hp.day_blocks(list(np.array(dates)[keep]))
    ref2 = h11.strat_diff(h11.strat_sums(np.array(one_side)[keep], e[keep], st[keep], bk2, nb2, 10).sum(0), 10)[0]
    assert t2["theta_pt"] == pytest.approx(ref2 * 100)
    # 成績(e)を変えても群は変わらない(群は T6 だけから)
    assert fw.group_flags([5, 1, 8], 7, 2) == fw.group_flags([5, 1, 8], 7, 2)


def test_verdict_boundaries():
    v = fw.verdict({"theta_pt": 1.0, "ci95_pt": [0.1, 2.0], "p_one_sided": 0.01}, 1.0, 0.025)
    assert v["adopt"] and v["axis2"] == "M と区別できない"
    v = fw.verdict({"theta_pt": 0.9, "ci95_pt": [0.1, 2.0], "p_one_sided": 0.01}, 1.0, 0.025)
    assert not v["adopt"]
    v = fw.verdict({"theta_pt": 0.5, "ci95_pt": [0.0, 1.0], "p_one_sided": 0.03}, 1.0, 0.025)
    assert v["axis1"] == "0 と区別できない" and v["axis2"] == "M と区別できない"   # 境界は区別できない


# ---- テスト 6: 固定の値・台帳の印・1 回だけ・打ち切り ----
def _fixed(tmp_path, status="fixed", **over):
    fx = {"cand": "i", "window": W, "a": 7, "b": 2, "dec_edges": list(h11.DEC_EDGES), "M_pt": 1.0, "alpha": 0.025, "min_frac": 0.5,
          "expected_pairs": 20000, "no_training_rule": {"name": "later_day_arrived", "status": status}, "ref_model_sha256": "x",
          "ref_a1_model_sha256": "x", "sub_model_sha256": "x", "p37_sha256": "x", **over}
    p = tmp_path / "fixed.json"
    p.write_text(json.dumps(fx), encoding="utf-8")
    code = tmp_path / "code.py"
    code.write_text("print(1)\n", encoding="utf-8")
    led = tmp_path / "ledger.md"
    led.write_text(f"| ... | h014_t6_fixed_sha256={fw.sha256_file(p)} h014_t6_code_sha256={fw.code_sha([code])} |\n", encoding="utf-8")
    return p, led, [code]


def test_load_fixed_guards(tmp_path):
    p, led, files = _fixed(tmp_path)
    assert fw.load_fixed(p, led, files)["a"] == 7
    with pytest.raises(fw.StopError):
        fw.load_fixed(tmp_path / "none.json", led, files)
    files[0].write_text("print(2)\n", encoding="utf-8")                       # コードを直した
    with pytest.raises(fw.StopError, match="スクリプト一式"):
        fw.load_fixed(p, led, files)
    p2, led2, files2 = _fixed(tmp_path, status="provisional")
    with pytest.raises(fw.StopError, match="暫定"):
        fw.load_fixed(p2, led2, files2)
    assert fw.load_fixed(p2, led2, files2, require_final=False)["no_training_rule"]["status"] == "provisional"
    p.write_text(p.read_text(encoding="utf-8").replace('"a": 7', '"a": 8'), encoding="utf-8")   # 値だけ書き換え
    with pytest.raises(fw.StopError, match="固定の値"):
        fw.load_fixed(p, led2, files2)


def test_period_truncation_and_forward_guard(tmp_path):
    per = tmp_path / "period.json"
    with pytest.raises(fw.StopError):
        fw.set_period("2026-12-05", False, per)
    rec = fw.set_period("2026-12-05", True, per)
    assert rec["end"] == "2027-12-04" and fw.read_period(per) == ("2026-12-05", "2027-12-04")
    with pytest.raises(fw.StopError):
        fw.set_period("2026-12-06", True, per)
    period = fw.read_period(per)
    led = tmp_path / "ledger.md"
    led.write_text("", encoding="utf-8")
    kw = dict(ledger=led, started=tmp_path / "s.json", result=tmp_path / "r.json", trunc=tmp_path / "t.json")
    with pytest.raises(fw.StopError, match="確定の前"):
        fw.guard_forward(period, date(2027, 12, 20), **kw)
    with pytest.raises(fw.StopError, match="開始の印"):
        fw.guard_forward(period, date(2027, 12, 26), **kw)
    led.write_text("h014_t6_forward_started=2027-12-04\n", encoding="utf-8")
    assert fw.guard_forward(period, date(2027, 12, 26), **kw) == "2027-12-04"
    (tmp_path / "s.json").write_text("{}", encoding="utf-8")
    with pytest.raises(fw.StopError, match="1 回だけ"):
        fw.guard_forward(period, date(2027, 12, 26), **kw)
    # 打ち切り: 成績の前に 1 回だけ、期間の中、理由あり。判定は打ち切りの日 + 21 日から
    tk = dict(path=tmp_path / "t2.json", started=tmp_path / "none.json")
    with pytest.raises(fw.StopError):
        fw.record_truncation("2028-01-01", "契約の終了", period, **tk)
    fw.record_truncation("2027-06-30", "契約の終了", period, **tk)
    with pytest.raises(fw.StopError):
        fw.record_truncation("2027-07-01", "契約の終了", period, **tk)
    assert fw.effective_end(period, tmp_path / "t2.json") == ("2027-06-30", True)
    assert fw.truncation_ok(10000, 20000, 0.5) and not fw.truncation_ok(9999, 20000, 0.5)


def test_main_stops_without_fixed(tmp_path, monkeypatch):
    monkeypatch.setattr(fw, "FIXED", tmp_path / "none.json")
    with pytest.raises(fw.StopError):
        fw.main(["--forward"])


# ---- C: 比べる相手のモデルの学習の手順 ----
class _R:
    def __init__(self, rid, d, n=6, seed=0):
        rng = np.random.default_rng(seed)
        self.race_id, self.date = rid, d
        self.keys = [f"h{i}" for i in range(n)]
        self.exp3 = rng.uniform(0.1, 0.6, n)
        self.qwin = rng.uniform(0.05, 0.3, n)
        self.X = rng.normal(size=(n, len(fr.hp.V2N)))
        self.a1 = rng.normal(size=n)
        self.top3 = np.array([1.0, 1.0, 1.0] + [0.0] * (n - 3))
        self.finish = {k: i + 1 for i, k in enumerate(self.keys)}
        self.horse_numbers = {k: i + 1 for i, k in enumerate(self.keys)}


def test_fit_ref_spec_and_once(tmp_path):
    with pytest.raises(fr.StopError):
        fr.check_spec(stage=(1.0, 0.0, 0.0), l2=0.001)
    with pytest.raises(fr.StopError):
        fr.check_spec(stage=(1.0, 0.5, 0.25), l2=0.01)
    fr.check_spec()                                                     # 今の h009 の値は登録案 3.3 と同じ
    called = {}

    def build(end):
        called["end"] = end
        return [_R(f"2024{i:08d}", "2024-05-01", seed=i) for i in range(30)] + [_R("2020x", "2020-12-31")], {}, []

    def fake_fit(st):
        return {"coef": np.zeros(st.X.shape[1]), "mean": st.X.mean(0), "std": st.X.std(0)}
    out = tmp_path / "ref.json"
    rec = fr.run(build=build, out=out, fit_cl=fake_fit, freeze=lambda: [])
    assert called["end"] == "2024-12-31" and rec["max_race_date"] <= "2024-12-31" and rec["main_v2"]["races"] == 30
    assert rec["main_v2"]["data_sha256"] == fr.data_hash([_R(f"2024{i:08d}", "2024-05-01", seed=i) for i in range(30)], "v2")
    with pytest.raises(fr.StopError, match="1 回だけ"):
        fr.run(build=build, out=out, fit_cl=fake_fit, freeze=lambda: [])
    with pytest.raises(fr.StopError, match="model_freeze"):
        fr.run(build=build, out=tmp_path / "ref2.json", fit_cl=fake_fit, freeze=lambda: ["src/keiba_ai/model_v2.py"])


# ---- B0: 馬 × 日の突き合わせ ----
def test_b0_window_sum_and_compare():
    m = np.arange(30).reshape(2, 15)
    ws = b0.window_sum(m, 14, 1)
    assert ws.shape == (2, 2) and ws[0, 0] == m[0, 0:14].sum() and ws[1, 1] == m[1, 1:15].sum()
    jv = {("HC", 0, "2026-01-01", "0600", "A"): True, ("HC", 0, "2026-01-05", "0600", "A"): True,
          ("WC", 1, "2026-01-07", "0700", "B"): False, ("HC", 1, "2026-01-08", "0800", "C"): True}
    tg = {("HC", 0, "2026-01-01", "0600", "A"): True, ("WC", 1, "2026-01-07", "0700", "B"): True, ("HC", 1, "2026-01-08", "0800", "C"): True}
    res = b0.compare(jv, tg, "2026-01-01", "2026-01-20")
    assert res["records"] == {"both": 3, "only_jv": 1, "only_target": 0, "f4_null_mismatch": 1}
    assert res["horse_days"] > 0 and 0 < res["t6_equal_rate"] < 1
