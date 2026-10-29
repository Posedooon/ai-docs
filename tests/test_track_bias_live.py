"""phase39 当日の内外の偏りの表示の部品のテスト(合成データ、ネットワークなし)。"""
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import track_bias_live as tl  # noqa: E402


def _runner(num, fin, exp3=0.3):
    return SimpleNamespace(number=num, finish=fin, top3=(fin is not None and fin <= 3), exp3=exp3)


def _race(rid, date, fins, track="05", surface="ダート", dist=1400):
    return SimpleNamespace(race_id=rid, date=date, track=track, surface=surface, distance=dist,
                           runners=[_runner(i + 1, f) for i, f in enumerate(fins)])


INNER = [1, 2, 3, 9, 9, 9, 9, 9, 9, 9]
OUTER = [9, 9, 9, 9, 9, 9, 9, 1, 2, 3]


def test_race_r_and_exclusions():
    assert tl.race_r(_race("r", "d", INNER), False) < 0 < tl.race_r(_race("r", "d", OUTER), False)
    assert tl.race_r(_race("r", "d", INNER), True) is None  # 直線
    assert tl.race_r(_race("r", "d", [1, 2, 3, 3, 9, 9]), False) is None  # 3着内が4頭(同着)
    assert tl.is_straight(None, "04", "芝", 1000) and not tl.is_straight(None, "04", "芝", 1200)


def test_past_baseline_min_n_and_past_only():
    pb = tl.PastBaseline()
    for _ in range(29):
        pb.add(("05", "ダート", 1400), -0.2)
    assert pb.base(("05", "ダート", 1400)) == 0.0  # 30 件未満は 0
    pb.add(("05", "ダート", 1400), -0.2)
    assert pb.base(("05", "ダート", 1400)) == pytest.approx(-0.2)
    races = [_race(f"2024050201{i:02d}", "2024-05-01", INNER) for i in range(1, 13)] + \
            [_race(f"2024050202{i:02d}", "2024-05-02", OUTER) for i in range(1, 13)]
    meta = {}
    pb2, rows = tl.baseline_until(races, meta, "2024-05-02")
    assert all(x["race"].date == "2024-05-01" for x in rows)  # 当日と後のレースは入らない
    assert pb2.n[("05", "ダート", 1400)] == 12


def test_b_day_and_sides():
    assert tl.b_day([]) is None
    b = tl.b_day([(-0.4, 0.0), (-0.4, 0.0)])
    assert b == pytest.approx(-0.2)  # (−0.8)/(2+2)
    s = tl.sides([1, 2, 3, 4, 5, 6, 7, 8, 9], b, 0.1)
    assert s[0]["side"] == "有利" and s[-1]["side"] == "不利" and s[4]["side"] == "中"
    assert s[0]["delta_pt"] > 0 > s[-1]["delta_pt"]  # 内が来ている日は内の馬がプラス


def test_forward_refuses_during_period(tmp_path, monkeypatch):
    import track_bias_check as tb

    monkeypatch.setattr(tb, "OUT_DIR", tmp_path)
    with pytest.raises(RuntimeError, match="途中では計算しない"):
        tb.run_forward(today="2026-12-28")


def test_forward_rows_use_only_earlier_races_and_past_baseline():
    import track_bias_check as tb

    races = [_race(f"2026101005{i:02d}", "2026-10-10", INNER if i < 3 else OUTER) for i in range(1, 6)]
    races = [SimpleNamespace(**{**vars(r), "race_id": f"20260510{r.race_id[8:]}"}) for r in races]
    rows = tb.forward_rows(races, {}, ("2026-10-10", "2026-12-28"))
    by = {x["R"]: x for x in rows}
    assert 1 not in by and by[3]["b_day"] < 0  # 1R は前のレースなし、3R は内が来た 1・2R から
    races2 = list(races)
    races2[2] = SimpleNamespace(**{**vars(races[2]), "runners": _race("x", "2026-10-10", INNER).runners})
    by2 = {x["R"]: x for x in tb.forward_rows(races2, {}, ("2026-10-10", "2026-12-28"))}
    assert by2[3]["b_day"] == pytest.approx(by[3]["b_day"])  # 3R 自身の結果は 3R の b に入らない


def test_eligible_target():
    assert tl.eligible_target("2歳新馬", None, 12, False, "芝").startswith("新馬")
    assert tl.eligible_target("3歳未勝利", None, 4, False, "ダート").startswith("5頭未満")
    assert tl.eligible_target("x", None, 12, True, "芝").startswith("直線")
    assert tl.eligible_target("x", None, 12, False, "障害").startswith("障害")
    assert tl.eligible_target("3歳未勝利", None, 12, False, "ダート") is None


def test_budget_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(tl, "DAILY_PAGES", 2)
    b = tl.Budget(tmp_path / "b.json")
    b.take()
    b.take()
    with pytest.raises(RuntimeError):
        b.take()
    assert tl.Budget(tmp_path / "b.json").used == 2  # 実行をまたいで数える


def test_fetch_day_stops_at_unconfirmed_and_writes_nothing(monkeypatch, tmp_path):
    """未確定の結果のページでは DB に何も書かず、そのレースを次のレースにする。出馬表は1ページだけ。"""
    from keiba_ai import cli, storage

    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    rids = ["202605040101", "202605040102", "202605040103"]
    monkeypatch.setattr(cli, "discover_race_ids_for_date", lambda d, f, track_codes=None: rids)
    confirmed = {"202605040101"}
    monkeypatch.setattr(tl, "page_is_confirmed", lambda html, rid: rid in confirmed)
    stored = []
    monkeypatch.setattr(cli, "fetch_and_store_race_result", lambda rid, f, c, cn, known_date=None: stored.append(rid))
    calls = []

    class F:
        def get(self, url):
            calls.append(url)
            return SimpleNamespace(text="<div class='RaceData01'>15:40発走 / ダ1200m (右)</div>")

    from keiba_ai import parser
    monkeypatch.setattr(parser, "parse_shutuba", lambda html, rid: {"race": {"race_name": "未勝利", "surface": "ダート",
                                                                             "distance_m": 1200}, "entries": [{"horse_number": i} for i in range(1, 9)]})
    memo = {}
    tl.fetch_day(conn, "2026-10-10", memo, tl.Budget(tmp_path / "b.json"), fetcher=F())
    assert stored == ["202605040101"] and memo["next"]["05"] == "202605040102"
    assert memo["shutuba"]["202605040102"]["post_time"] == "2026-10-10T15:40:00+09:00"
    assert sum("shutuba" in u for u in calls) == 1 and not any("202605040103" in u for u in calls)


def test_site_section_only_pre_post_and_period(tmp_path):
    import build_site as bs

    db = tmp_path / "x.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE track_bias_live (race_id TEXT, computed_at TEXT, date TEXT, track TEXT, surface TEXT, post_time TEXT, "
              "b_day REAL, n_prior INTEGER, prior_race_ids TEXT, strong INTEGER, favored TEXT, excluded TEXT, horses_json TEXT, "
              "gamma REAL, def_version TEXT, code_commit TEXT)")
    h = '[{"number": 1, "side": "有利", "delta_pt": 1.2}]'
    c.execute("INSERT INTO track_bias_live VALUES ('r1','2026-10-10T15:00:00+09:00','2026-10-10','05','芝','2026-10-10T15:40:00+09:00',-0.2,3,'[]',1,'内',NULL,?,0.1,'v','c')", (h,))
    c.execute("INSERT INTO track_bias_live VALUES ('r1','2026-10-10T16:00:00+09:00','2026-10-10','05','芝','2026-10-10T15:40:00+09:00',0.3,4,'[]',1,'外',NULL,?,0.1,'v','c')", (h,))
    c.commit()
    rec = bs.load_bias_live("r1", db)
    assert rec["favored"] == "内"  # 発走後(16:00)の記録は使わない
    assert "内有利" in bs.bias_live_section(rec, "2026-10-10")  # phase161 の札
    assert bs.bias_live_section(rec, "2026-10-04") == ""  # 期間より前は出さない
    assert "発走前の記録なし" in bs.bias_live_section(bs.load_bias_live("r2", db), "2026-10-11")
    assert bs.load_bias_live("r1", tmp_path / "none.db") is None
