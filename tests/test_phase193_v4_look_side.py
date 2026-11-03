"""phase193: 地方 v4 の look の副の比べ。合成のレースだけ(本物の DB・Forward の記録は開かない)。"""
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import nar_v4_forward as fw  # noqa: E402
import phase193_v4_look_side as ps  # noqa: E402

ART = json.loads(fw.MODEL_PATH.read_text(encoding="utf-8"))
CFG = json.loads(ps.M0STAR.read_text(encoding="utf-8"))


def _recs(n_races=12, seed=1):
    rng = np.random.default_rng(seed)
    out = []
    for i in range(n_races):
        n = int(rng.integers(3, 13))
        odds = np.round(np.sort(rng.uniform(1.5, 80, n)), 1)
        win = int(rng.integers(0, n))
        runners = [{"horse_id": f"h{i}_{j}", "horse_number": j + 1, "odds": float(odds[j])} for j in range(n)]
        out.append({"rid": f"2026{44 + i % 3:02d}1103{i:02d}", "date": f"2026-11-{1 + i % 4:02d}", "post_time": "", "fetched_at": "",
                    "sha": hashlib.sha256(str(i).encode()).hexdigest(), "runners": runners,
                    "finish": {r["horse_id"]: (1 if j == win else j + 2) for j, r in enumerate(runners)}})
    return out


def test_decomposition_and_tau_one():
    rows = [fw.to_row(r) for r in _recs()]
    ll = ps.winner_losses(rows, ART, CFG)
    S = ps.diffs(ll)
    assert np.allclose(S["S0"] + S["S1"], ll["m0"] - ll["v4"])  # D = S0 + S1
    ll1 = ps.winner_losses(rows, {**ART, "tau": 1.0}, CFG)
    assert np.allclose(ps.diffs(ll1)["S3"], ps.diffs(ll1)["S1"])  # τ = 1 なら S3 = S1
    assert ART["tau"] != 1.0 and not np.allclose(S["S3"], S["S1"])  # 固定の τ(10/26)は 1 でない


def test_apply_tau_matches_nar_model():
    p = np.array([0.5, 0.3, 0.15, 0.05])
    assert np.allclose(ps.apply_tau(p, 1.3), fw.nm.apply_tau(p, 1.3))


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(ps, "LOG", tmp_path / "p193")
    monkeypatch.setattr(ps, "verify", lambda path=None: [])
    monkeypatch.setattr(fw, "LOG", tmp_path / "p122")
    monkeypatch.setattr(fw, "verify", lambda path=None: [])
    monkeypatch.setattr(fw, "_conn", lambda: type("C", (), {"close": lambda self: None})())
    recs = _recs()
    monkeypatch.setattr(fw, "collect", lambda conn, period, with_results=True: (recs, {}))
    rows = [fw.to_row(r) for r in recs]
    ll = ps.winner_losses(rows, ART, CFG)
    look = {"period": ["2026-10-28", "2026-12-27"], "races": len(recs), "decision": "続ける",
            "D": {"point": float((ll["m0"] - ll["v4"]).mean())},
            "hash": {"snapshots": hashlib.sha256("".join(sorted(r["sha"] for r in recs)).encode()).hexdigest()}}
    (tmp_path / "p122").mkdir()
    return {"look": look, "path": tmp_path / "p122" / "look_1.json", "out": tmp_path / "p193" / "side_look_1.json",
            "started": tmp_path / "p193" / "side_look_1_started.json"}


def _write(env, **over):
    env["path"].write_text(json.dumps({**env["look"], **over}), encoding="utf-8")


def test_stops_before_look(env):
    with pytest.raises(SystemExit, match="look 1 がまだ"):
        ps.run_side(1)
    assert not env["started"].exists()


def test_runs_once_and_writes(env):
    _write(env)
    out = ps.run_side(1)
    assert env["out"].exists() and env["started"].exists()
    assert abs(out["D_recomputed"] - env["look"]["D"]["point"]) < 1e-12
    assert abs(out["S"]["S0"]["point"] + out["S"]["S1"]["point"] - out["D_recomputed"]) < 1e-12
    assert out["under5_races"] == sum(1 for r in _recs() if len(r["runners"]) < 5)
    assert (out["first_line"] is not None) == (out["flags"]["S1_le_0"] or out["flags"]["S2_le_0"])
    with pytest.raises(SystemExit, match="すでに始めている"):
        ps.run_side(1)


@pytest.mark.parametrize("over", [{"races": 999}, {"D": {"point": 0.123}}, {"hash": {"snapshots": "0" * 64}}])
def test_mismatch_stops_without_writing(env, over):
    _write(env, **over)
    with pytest.raises(SystemExit, match="食い違う"):
        ps.run_side(1)
    assert not env["started"].exists() and not env["out"].exists()  # 1 回を使わない


def test_register_and_verify(tmp_path, monkeypatch):
    reg = tmp_path / "registration.json"
    out = ps.register(reg, now=lambda tz: datetime(2026, 11, 3, 12, 0, tzinfo=tz))
    assert set(out["modules"]) == set(ps.MODULES) and out["modules"]["config/nar_market_base.json"] == ps.M0STAR_SHA
    assert ps.verify(reg) == []
    with pytest.raises(SystemExit, match="1 回"):
        ps.register(reg)
    d = json.loads(reg.read_text(encoding="utf-8"))
    d["modules"]["scripts/nar_market_base.py"] = "0" * 64
    reg.write_text(json.dumps(d), encoding="utf-8")
    assert ps.verify(reg) == ["scripts/nar_market_base.py"]
