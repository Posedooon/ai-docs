import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import phase78_k5_supplement as sup  # noqa: E402


def test_rows_monotonic_in_alpha_and_scenario():
    k1 = {"counts": {"H-a": {"rides_per_year_mean": 125.25}, "H-c": {"rides_per_year_mean": 321.5},
                     "H-b": {"rides_per_year_mean": 295.75, "r1_overlap_reference": {"2021": {"R1 の対象外(4番人気以下)": 190}}}}}
    rows = sup.run(k1)
    pick = {(r["hyp"], r["scenario"], r["years"], round(r["alpha"], 4)): r["mde50_worst"] for r in rows}
    opt, con = list(sup.SCEN)
    # α を小さくすると MDE は大きくなる
    assert pick[("H-c", opt, 2.0, 0.0083)] > pick[("H-c", opt, 2.0, 0.0125)] > pick[("H-c", opt, 2.0, 0.025)]
    # 保守の件数(n × 0.8 / 1.2)は楽観の 2/3 年分と同じ
    assert abs(pick[("H-c", con, 3.0, 0.025)] - pick[("H-c", opt, 2.0, 0.025)]) < 1e-9
