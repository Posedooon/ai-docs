"""phase94 お試しの見直しの材料(scripts/phase94_trial_review.py)のテスト。"""

import importlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
tr = importlib.import_module("phase94_trial_review")


def test_period_of():
    assert tr.period_of("2026-10-23") == "before"
    assert tr.period_of("2026-10-24") == "trial" and tr.period_of("2026-10-28") == "trial"
    assert tr.period_of("2026-10-29") == "after"


def test_table_counts_only_hit_miss():
    recs = [{"with_exacta": {"rule": "exacta", "hit_p": 0.2, "status": "hit", "points": 2, "yen": 1500, "verdict": "買い"}},
            {"with_exacta": {"rule": "exacta", "hit_p": 0.1, "status": "miss", "points": 2, "yen": 0, "verdict": "買い"}},
            {"with_exacta": {"rule": "exacta", "hit_p": 0.3, "status": "refund", "points": 2, "yen": 0, "verdict": "買い"}},
            {"with_exacta": None}]
    t = tr.table(recs, "with_exacta", lambda p: p["rule"])
    assert t["exacta"]["n"] == 2 and t["exacta"]["hit"] == 1
    assert abs(t["exacta"]["expected"] - 0.15) < 1e-9 and abs(t["exacta"]["roi"] - 1500 / 400) < 1e-9
    assert tr.band_of({"rule": "exacta", "hit_p": 0.17}) == "15-20%" and tr.band_of({"rule": "quinella", "hit_p": 0.17}) is None


def test_evaluate_with_overrides_trial(monkeypatch):
    seen = []
    monkeypatch.setattr(tr.nd, "evaluate", lambda row: seen.append(tr.nd.load_plan_trial(row["race_date"])) or {"ok": 1})
    assert tr.evaluate_with({"race_date": "2026-10-25"}, ("exacta",)) == {"ok": 1}
    assert tr.evaluate_with({"race_date": "2026-10-25"}, ()) == {"ok": 1}
    assert seen == [("exacta",), ()]
    assert tr.nd.load_plan_trial("2026-10-25") == ("exacta",)  # 元に戻っている
