"""phase205: 勘①(K1)の look の副の比べ。合成のレースだけ(本物の DB・K1 の記録は開かない)。"""
import hashlib
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import k1_forward as k1  # noqa: E402
import phase205_k1_look_side as ps  # noqa: E402
from keiba_ai import nar_model as nm  # noqa: E402

JST = k1.JST
LAM = {"method": "harville_lambda", "lam2": 0.8, "lam3": 0.6}
CAL = {"calib": {"m0star": LAM, "raw_q": {"method": "harville_lambda", "lam2": 0.9, "lam3": 0.7}},
       "band_ratio": {"m0star": {b: {"ratio": 1.0 + 0.05 * i} for i, (b, _lo, _hi) in enumerate(ps.BANDS)}}}
CFG = json.loads(ps.M0STAR.read_text(encoding="utf-8"))


def _world(n_races=16, seed=3):
    """合成のレース: 写し・前走・着順・確定オッズ。(db, snaps, posts, hana)"""
    rng = np.random.default_rng(seed)
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE races (race_id TEXT PRIMARY KEY, date TEXT)")
    db.execute("CREATE TABLE entries (race_id TEXT, horse_id TEXT, horse_number INTEGER, finish_position INTEGER, margin TEXT, win_odds REAL)")
    db.execute("CREATE TABLE payouts (race_id TEXT, bet_type TEXT, combination TEXT, payout_yen INTEGER)")
    snaps, posts, hana = {}, {}, {}
    for i in range(n_races):
        rid, d = f"2026441{i:03d}01", f"2026-11-{1 + i % 5:02d}"
        n = int(rng.integers(4, 11)) if i else 3  # 3 頭(全馬 e = 1)も 1 つ
        odds = [1.3] + sorted(np.round(rng.uniform(2.0, 60.0, n - 1), 1).tolist())
        hids = [f"h{i}_{j}" for j in range(n)]
        db.execute("INSERT INTO races VALUES (?, ?)", (f"P{i}", "2026-10-01"))
        db.executemany("INSERT INTO entries VALUES (?, ?, ?, ?, ?, ?)", [(f"P{i}", hids[0], 1, 1, None, 1.5), (f"P{i}", f"x{i}", 2, 2, "4", 5.0)])
        fin = rng.permutation(n) + 1
        db.execute("INSERT INTO races VALUES (?, ?)", (rid, d))
        db.executemany("INSERT INTO entries VALUES (?, ?, ?, ?, ?, ?)",
                       [(rid, h, j + 1, int(fin[j]), "1", float(o) * (1.0 + 0.1 * rng.standard_normal() if j else 1.0)) for j, (h, o) in enumerate(zip(hids, odds))])
        runners = [{"horse_id": h, "horse_number": j + 1, "odds": float(o)} for j, (h, o) in enumerate(zip(hids, odds))]
        snaps[rid] = {"fetched_at": f"{d}T14:40:00+09:00", "sha": hashlib.sha256(rid.encode()).hexdigest(),
                      "race": {"surface": "ダート", "track_condition": "重" if i % 2 == 0 else "良", "distance_m": 1200}, "runners": runners,
                      "horses": [{"horse_number": r["horse_number"], "horse_id": r["horse_id"], "jockey_id": "j"} for r in runners]}
        posts[rid] = (d, f"{d}T15:00:00+09:00")
        hana[rid] = {j + 1: float(p) for j, p in enumerate(rng.dirichlet(np.ones(n)))}
    return db, snaps, posts, hana


class _Conn:  # close() で閉じないように包む
    def __init__(self, db):
        self.db = db

    def execute(self, *a):
        return self.db.execute(*a)

    def close(self):
        pass


@pytest.fixture
def env(tmp_path, monkeypatch):
    db, snaps, posts, hana = _world()
    monkeypatch.setattr(k1, "snapshot_race", lambda conn, rid, pt: (snaps[rid], None))
    monkeypatch.setattr(k1.fw, "post_times", lambda conn, period: posts)
    monkeypatch.setattr(k1.hana, "day_probs", lambda conn, races, d, nar, cfg: {rid: hana[rid] for rid in races})
    monkeypatch.setattr(k1.fw, "_conn", lambda: _Conn(db))
    monkeypatch.setattr(k1.fw, "head", lambda: "abc")
    recs, _reasons = k1.collect(db, ("2026-11-01", "2026-11-05"), {}, k1._models())
    assert len(recs) == 16 and {r["group"] for r in recs} == {"heavy", "light"}
    # K1 の記録と look(本物の手順を一時のフォルダで)
    monkeypatch.setattr(k1, "LOG", tmp_path / "p150")
    monkeypatch.setattr(k1, "REG_PATH", tmp_path / "h106_registration.json")
    (tmp_path / "h106_registration.json").write_text("{}", encoding="utf-8")
    ledger = tmp_path / "ledger.md"
    ledger.write_text(k1.LEDGER_MARK, encoding="utf-8")
    monkeypatch.setattr(k1, "LEDGER", ledger)
    monkeypatch.setattr(k1, "_load", lambda: {})
    monkeypatch.setattr(k1, "verify", lambda: ([], []))
    b = k1.dumps_records(recs)
    (tmp_path / "p150").mkdir()
    (tmp_path / "p150" / "records_2026-11.jsonl").write_bytes(b)
    k1._save_manifest({"months": {"2026-11": {"period": ["2026-11-01", "2026-11-30"], "sha": k1.sha_bytes(b)}}, "end": "2026-11-30"})
    k1.run_look(now=lambda: datetime(2026, 12, 5, tzinfo=JST))
    # phase205
    cal = tmp_path / "calib.json"
    cal.write_text(json.dumps(CAL), encoding="utf-8")
    monkeypatch.setattr(ps, "CALIB_OUT", cal)
    monkeypatch.setattr(ps, "LOG", tmp_path / "p205")
    monkeypatch.setattr(ps, "verify", lambda path=None: [])
    return {"look": k1.LOG / "look.json", "out": tmp_path / "p205" / "side_look.json", "started": tmp_path / "p205" / "side_look_started.json",
            "snaps": snaps, "recs": recs}


NOW = lambda: datetime(2026, 12, 5, 9, 0, tzinfo=JST)  # noqa: E731


def test_band_of():
    assert [ps.band_of(p) for p in (1, 2, 3, 4, 5, 6, 8, 9, 16)] == ["1", "2", "3", "4-5", "4-5", "6-8", "6-8", "9-", "9-"]


def test_side_reproduces_main_and_writes_once(env):
    look = json.loads(env["look"].read_text(encoding="utf-8"))
    out = ps.run_side(None, now=NOW)
    assert env["out"].exists() and env["started"].exists()
    assert out["main"]["heavy"]["mean_pt"] == look["main"]["heavy"]["mean_pt"]
    assert set(out["B"]) == {"B1", "B2", "B3", "B4"} and out["B"]["B4"]["heavy"]["n"] == look["final_odds"]["heavy"]["n"]
    assert out["B"]["B1"]["heavy"]["n"] == look["main"]["heavy"]["n"] and "heavy_minus_light" in out["B"]["B1"]
    assert out["B"]["B1"]["heavy"]["mean_pt"] != out["main"]["heavy"]["mean_pt"]  # 土台が違えば値も違う
    assert out["s3_win"]["heavy"]["W0_pt"] == pytest.approx(look["secondary"]["heavy"]["s3_win_excess_pt"])
    assert sum(v["n"] for b in out["by_band"].values() for v in b.values()) == look["main"]["heavy"]["n"] + look["main"]["light"]["n"]
    assert (out["note_after_main"] is not None) == out["trigger"]["note"]
    with pytest.raises(SystemExit, match="すでに始めている"):
        ps.run_side(None, now=NOW)


def test_b1_equals_main_when_base_is_registered_m0(env, monkeypatch):
    m0, knots, calib = k1._models()
    monkeypatch.setattr(ps.nmb, "race_win_probs", lambda cfg, q: m0.win_probabilities(ps.tm.market_cols(np.log(q), knots)))
    cal = json.loads(ps.CALIB_OUT.read_text(encoding="utf-8"))
    cal["calib"]["m0star"] = calib
    cal["band_ratio"]["m0star"] = {b: {"ratio": 1.0} for b, _lo, _hi in ps.BANDS}
    ps.CALIB_OUT.write_text(json.dumps(cal), encoding="utf-8")
    look = json.loads(env["look"].read_text(encoding="utf-8"))
    out = ps.run_side(None, now=NOW)
    assert ps.same(out["B"]["B1"], look["main"], 1e-12) and ps.same(out["B"]["B4"], look["final_odds"], 1e-12)
    assert ps.same(out["B"]["B3"], out["B"]["B1"], 1e-12)  # r = 1 なら B3 = B1
    assert out["s3_win"]["heavy"]["W1_pt"] == pytest.approx(out["s3_win"]["heavy"]["W0_pt"])


@pytest.mark.parametrize("edit", [lambda lk: lk["main"]["heavy"].update(mean_pt=lk["main"]["heavy"]["mean_pt"] + 1e-6),
                                  lambda lk: lk["final_odds"]["light"].update(n=lk["final_odds"]["light"]["n"] + 1),
                                  lambda lk: lk.update(status={"pending": 1}),
                                  lambda lk: lk.update(target_races=99)])
def test_mismatch_with_look_stops_without_writing(env, edit):
    lk = json.loads(env["look"].read_text(encoding="utf-8"))
    edit(lk)
    env["look"].write_text(json.dumps(lk), encoding="utf-8")
    with pytest.raises(SystemExit, match="食い違う"):
        ps.run_side(None, now=NOW)
    assert not env["started"].exists() and not env["out"].exists()  # 1 回を使わない


def test_snapshot_mismatch_stops_without_writing(env, monkeypatch):
    bad = {rid: {**s, "sha": "0" * 64} for rid, s in env["snaps"].items()}
    monkeypatch.setattr(k1, "snapshot_race", lambda conn, rid, pt: (bad[rid], None))
    with pytest.raises(SystemExit, match="食い違う"):
        ps.run_side(None, now=NOW)
    assert not env["started"].exists() and not env["out"].exists()


def test_stops_before_look_and_on_changed_pins(env, monkeypatch):
    env["look"].unlink()
    with pytest.raises(SystemExit, match="look がまだ"):
        ps.run_side(None, now=NOW)
    monkeypatch.setattr(ps, "verify", lambda path=None: ["config/nar_market_base.json"])
    with pytest.raises(SystemExit, match="変わっている"):
        ps.run_side(None, now=NOW)
    assert not env["started"].exists()


def test_check_counts_only(env, monkeypatch):
    monkeypatch.setattr(ps, "M0STAR_SHA", ps.sha(ps.M0STAR))
    out = ps.run_check(now=NOW)
    assert out["ok"] and out["rechecked"] == out["races"] == 16 and out["mismatch"] == {}
    rid = env["recs"][1]["rid"]
    env["recs"][1]["cands"][0]["p_top3"] += 1e-6  # 記録の見込みとずれる
    _models = k1._models()
    B, bad = ps.reread(env["recs"], None, _models, CFG, CAL)
    assert bad == {rid: "registered_expectation"} and len(B) == 15


def test_trigger_rule():
    st = {"n": 10, "mean_pt": 2.0, "p_le0": 0.04}
    assert ps.passes(st, None) is True and ps.passes(st, 0.025) is False and ps.passes(st, 0.05) is True
    assert ps.passes({"n": 10, "mean_pt": -0.1, "p_le0": 0.6}, None) is False and ps.passes({"n": 0}, None) is None


def _hist_rows(n=40, seed=5):
    rng = np.random.default_rng(seed)
    rows = []
    for i in range(n):
        k = int(rng.integers(4, 12))
        odds = [1.3] + rng.uniform(2.0, 50.0, k - 1).round(1).tolist()
        fin = rng.permutation(k) + 1
        rec = {"rid": f"2025441{i:03d}01", "date": "2026-02-01" if i % 3 == 0 else "2025-05-01",
               "runners": [{"horse_id": f"g{i}_{j}", "horse_number": j + 1, "odds": o} for j, o in enumerate(odds)],
               "finish": {f"g{i}_{j}": int(fin[j]) for j in range(k)}}
        rows.append(ps.fw.to_row(rec))
    return rows


def test_fit_bases_same_as_nar_model():
    rows = _hist_rows()
    models = k1._models()
    out = ps.fit_bases(rows, models, CFG)
    m0, knots, _ = models
    p0 = [m0.win_probabilities(ps.tm.market_cols(np.log(ps.v4.market_q(r)), knots)) for r in rows]
    assert out["m0"]["calib"] == nm.fit_top3_calibration(p0, rows, nm.METHOD_LAMBDA)
    for b in ("m0", "m0star", "raw_q"):
        assert sum(v["n"] for v in out[b]["band"].values()) == sum(len(r.keys) for r in rows)
        assert sum(v["act"] for v in out[b]["band"].values()) == 3 * len(rows)
        assert out[b]["band"]["1"]["n"] == len(rows)


def test_fit_guards(tmp_path, monkeypatch):
    rows = _hist_rows()
    ids = hashlib.sha256("\n".join(r.race_id for r in rows).encode()).hexdigest()
    lam = ps.fit_bases(rows, k1._models(), CFG)["m0"]["calib"]
    h106 = tmp_path / "h106.json"
    monkeypatch.setattr(k1, "CALIB_PATH", h106)
    monkeypatch.setattr(ps.fw, "head", lambda: "abc")
    out = tmp_path / "calib.json"
    load = lambda: ({"rows": {}}, rows)  # noqa: E731
    h106.write_text(json.dumps({"calib": lam, "races": len(rows), "races_sha256": "0" * 64}), encoding="utf-8")
    with pytest.raises(SystemExit, match="同じレースでない"):
        ps.run_fit(load, out)
    h106.write_text(json.dumps({"calib": {**lam, "lam2": lam["lam2"] + 1e-3}, "races": len(rows), "races_sha256": ids}), encoding="utf-8")
    with pytest.raises(SystemExit, match="合わない"):
        ps.run_fit(load, out)
    assert not out.exists()
    h106.write_text(json.dumps({"calib": lam, "races": len(rows), "races_sha256": ids}), encoding="utf-8")
    res = ps.run_fit(load, out)
    assert out.exists() and res["oot_2026H1"]["races"] == 14 and set(res["calib"]) == {"m0star", "raw_q"}
    assert res["runners_lt5"]["races"] == sum(len(r.keys) < 5 for r in rows)
    with pytest.raises(SystemExit, match="1 回"):
        ps.run_fit(load, out)


def test_register_and_verify(tmp_path, monkeypatch):
    monkeypatch.setattr(ps.fw, "dirty", lambda paths: [])
    monkeypatch.setattr(ps.fw, "head", lambda: "abc")
    cal = tmp_path / "calib.json"
    cal.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(ps, "CALIB_OUT", cal)
    reg = tmp_path / "registration.json"
    out = ps.register(reg, now=lambda: datetime(2026, 11, 4, 12, 0, tzinfo=JST))
    assert set(out["modules"]) == set(ps.MODULES) and out["modules"]["config/nar_market_base.json"] == ps.M0STAR_SHA
    assert out["h106_registration_sha256"] == ps.sha(k1.REG_PATH) and "B1" in out["spec"]["reading"]
    assert ps.verify(reg) == []
    with pytest.raises(SystemExit, match="1 回"):
        ps.register(reg)
    d = json.loads(reg.read_text(encoding="utf-8"))
    d["modules"]["scripts/nar_market_base.py"] = "0" * 64
    reg.write_text(json.dumps(d), encoding="utf-8")
    assert ps.verify(reg) == ["scripts/nar_market_base.py"]
