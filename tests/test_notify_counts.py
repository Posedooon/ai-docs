"""phase307 数えている記録の数え(scripts/notify_counts.py)。本物の記録と DB は読まない(tmp と作り物の数えだけ)。"""

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import notify_counts as nc  # noqa: E402


def test_manifest_total_sums_the_registered_field(tmp_path):
    """勘①(重・不良の候補 heavy_cands)と初出走が多い未勝利戦(high の印 high_marks)の足す欄を取り違えるか、
    固めた最後の月を取り違えたら落ちる(目安と比べる数は道具の counts と同じ欄の合計)。"""
    p = tmp_path / "records_manifest.json"
    p.write_text(json.dumps({"months": {"2026-10": {"heavy_cands": 3, "light_cands": 6, "high_marks": 0},
                                        "2026-11": {"heavy_cands": 4, "light_cands": 9, "high_marks": 5}}, "end": None}), encoding="utf-8")
    assert nc.manifest_total(p, "heavy_cands") == (7, "2026-11")
    assert nc.manifest_total(p, "high_marks") == (5, "2026-11")


def test_one_counter_failing_does_not_stop_others_and_banei_waits(tmp_path):
    """1 つの道具の SystemExit(manifest の sha 違いなど)で数え全体が止まるか、ばんえいの発売中(14〜21 時)に
    売れた馬の記録の DB を開くように変えたら落ちる。書くのは出力の 1 ファイルだけ。"""
    seen = []

    def ok(today):
        seen.append(today.isoformat())
        return {"parts": {"n": 1}, "targets": [10]}

    def stops(today):
        raise SystemExit("終わった月の記録の sha が manifest と違う")

    counters = {"a": ok, "b": stops, "banei_sold": ok, "c": ok}
    out = tmp_path / "data" / "notify" / "counts_latest.json"
    res = nc.run(datetime(2026, 11, 17, 15, 0, tzinfo=nc.JST), out=out, counters=counters)
    assert res["items"]["a"]["parts"] == {"n": 1} and res["items"]["c"]["parts"] == {"n": 1}
    assert "SystemExit" in res["items"]["b"]["error"]
    assert "parts" not in res["items"]["banei_sold"] and seen == ["2026-11-17", "2026-11-17"]
    assert json.loads(out.read_text(encoding="utf-8")) == res
    assert [x.relative_to(tmp_path).as_posix() for x in tmp_path.rglob("*") if x.is_file()] == ["data/notify/counts_latest.json"]
    res = nc.run(datetime(2026, 11, 18, 6, 0, tzinfo=nc.JST), out=out, counters=counters)
    assert res["items"]["banei_sold"]["parts"] == {"n": 1}  # 朝の 6 時は数える
