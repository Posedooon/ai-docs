"""phase307 数えている記録の数え(scripts/notify_counts.py)。本物の記録と DB は読まない(tmp と作り物の数えだけ)。"""

import json
import sys
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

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


SPEC = {"start": "2026-10-30", "max_end": "2028-04-29"}
OCT = {"2026-10": {"period": ["2026-10-30", "2026-10-31"], "heavy_cands": 2}}


def test_k1_open_period_starts_after_last_closed_month_and_ends_yesterday():
    """勘①の途中の期間が締めた月の末日と重なる(二重に数える)・1 日空く(抜ける)、今日まで数える、
    記録の最長の終わりを越えるように変えたら落ちる。"""
    assert nc.k1_open_period({"months": OCT, "end": None}, SPEC, date(2026, 11, 19)) == ("2026-11-01", "2026-11-18")
    assert nc.k1_open_period({"months": {}, "end": None}, SPEC, date(2026, 11, 1)) == ("2026-10-30", "2026-10-31")
    assert nc.k1_open_period({"months": OCT, "end": None}, SPEC, date(2026, 11, 1)) is None  # 昨日 = 締めた月の末日
    assert nc.k1_open_period({"months": OCT, "end": None}, SPEC, date(2028, 5, 10))[1] == "2028-04-29"


def test_k1_adds_closed_months_and_open_days_and_stops_after_end(monkeypatch):
    """勘①の朝の数が締めた月の分を足し忘れる、記録が終わった(manifest の end がある)後も途中を数え続けるように変えたら落ちる。"""
    calls = []

    def fake(man):
        return SimpleNamespace(
            _load=lambda: {"spec": SPEC}, _manifest=lambda: man, SPEC={"n_target": 600},
            fw=SimpleNamespace(_conn=lambda: SimpleNamespace(close=lambda: None)),
            hana=SimpleNamespace(load_config=lambda: {}), _models=lambda: (None, None, None),
            collect=lambda conn, period, cfg, models: (calls.append(period) or ([], {})),
            tally=lambda recs, reasons: {"heavy_cands": 5})

    monkeypatch.setitem(sys.modules, "k1_forward", fake({"months": OCT, "end": None}))
    assert nc.k1(date(2026, 11, 19))["parts"] == {"n": 7} and calls == [("2026-11-01", "2026-11-18")]
    monkeypatch.setitem(sys.modules, "k1_forward", fake({"months": OCT, "end": "2026-10-31"}))
    assert nc.k1(date(2026, 11, 19))["parts"] == {"n": 2} and len(calls) == 1
