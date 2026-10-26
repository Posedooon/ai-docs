"""phase104 v3 の Forward(scripts/v3_forward.py)と経験則の人気の置き換え(jockey_lore.POP_OVERRIDE)。"""
import json
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import jockey_lore as jl  # noqa: E402
import v3_forward as fw  # noqa: E402

JST = fw.JST


def _pred_db(path: Path) -> sqlite3.Connection:
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE predictions (prediction_id INTEGER PRIMARY KEY, race_id TEXT, predicted_at TEXT, is_primary INTEGER, "
              "pre_race_flag TEXT, odds_source TEXT, odds_status TEXT, odds_as_of TEXT, odds_json TEXT, probs_json TEXT)")
    probs = json.dumps({"h1": {"name": "アー"}, "h2": {"name": "ベー"}, "h3": {"name": "シー"}}, ensure_ascii=False)

    def odds(a, b, cc):
        return json.dumps({"アー": a, "ベー": b, "シー": cc}, ensure_ascii=False)

    c.executemany("INSERT INTO predictions VALUES (?,?,?,?,?,?,?,?,?,?)", [
        (1, "R1", "2026-11-01T09:00+09:00", 1, "auto", "netkeiba", "interim", "2026-11-01T08:50+09:00", odds(2.0, 3.0, 9.0), probs),
        (2, "R1", "2026-11-01T09:30+09:00", 1, "auto", "netkeiba", "interim", "2026-11-01T09:25+09:00", odds(4.0, 2.5, 9.0), probs),  # 採る
        (3, "R1", "2026-11-01T09:31+09:00", 0, "auto", "netkeiba", "interim", "2026-11-01T09:29+09:00", odds(9.0, 9.0, 1.1), probs),  # 影
        (4, "R1", "2026-11-01T18:00+09:00", 1, "batch", "netkeiba", "final", "2026-11-01T17:00+09:00", odds(1.5, 1.5, 1.5), probs),  # 事後
        (5, "R2", "2026-11-01T09:00+09:00", 1, "auto", "netkeiba", "interim", "2026-11-01T08:55+09:00", json.dumps({"アー": 2.0}), probs),
        (6, "R3", "2026-11-01T09:00+09:00", 1, "auto", "none", None, None, None, probs),
        (7, "R4", "2026-11-01T09:36+09:00", 1, "auto", "netkeiba", "interim", "2026-11-01T09:35+09:00", odds(2.0, 3.0, 9.0), probs),  # 5 分前より後
        (8, "R5", "2026-11-01T09:30+09:00", 1, "auto", "netkeiba", "interim", "2026-11-01T09:25+09:00", odds(2.0, 3.0, 9.0), probs),  # 指紋に無い
        (9, "R6", "2026-11-01T09:30", 1, "auto", "netkeiba", "interim", "2026-11-01T09:25", odds(2.0, 3.0, 9.0), probs),  # TZ 無し
    ])
    c.commit()
    return c


def test_h1_rows_picks_latest_pre_race_primary(tmp_path):
    got = fw.h1_rows(_pred_db(tmp_path / "k.db"), ["R1", "R2", "R3"])
    assert got["R1"]["prediction_id"] == 2 and got["R1"]["odds"] == {"h1": 4.0, "h2": 2.5, "h3": 9.0}
    assert got["R2"]["odds"] == {"h1": 2.0} and "R3" not in got


def test_popularity_ties_by_horse_number():
    assert fw.popularity({"a": 3.0, "b": 2.0, "c": 3.0}, {"a": 5, "b": 1, "c": 2}) == {"b": (1, 2.0), "c": (2, 3.0), "a": (3, 3.0)}


def _rows(*rids):
    return [SimpleNamespace(race_id=r, date="2026-11-01", keys=["h1", "h2", "h3"], horse_numbers={"h1": 1, "h2": 2, "h3": 3}) for r in rids]


def test_h1_override_reasons(tmp_path):
    h1 = fw.h1_rows(_pred_db(tmp_path / "k.db"), ["R1", "R2", "R3"])
    over, why = fw.h1_override(_rows("R1", "R2", "R3"), h1)
    assert over[("R1", "h2")] == (1, 2.5) and over[("R1", "h1")] == (2, 4.0)
    assert why == {"R2": "h1_incomplete", "R3": "h1_no_row"}


def _journal(tmp_path: Path) -> Path:
    d = tmp_path / "jra_live"
    d.mkdir()
    lines = [{"race_id": "R1", "prediction_id": 2, "post_time": "2026-11-01T09:40:00+09:00"},
             {"race_id": "R1", "prediction_id": 2, "post_time": "2026-11-01T09:50:00+09:00"},  # 2 行目は使わない
             {"race_id": "R4", "prediction_id": 7, "post_time": "2026-11-01T09:40:00+09:00"},
             {"race_id": "R5", "prediction_id": 8, "post_time": "2026-11-01T09:40:00+09:00"},
             {"race_id": "R6", "prediction_id": 9, "post_time": "2026-11-01T09:40:00+09:00"},
             {"race_id": "R9", "result": "failed"}]
    (d / "2026-11-01.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    return d


def test_journal_post_times_and_digest_ids(tmp_path):
    posts = fw.journal_post_times(["2026-11-01", "2026-11-02"], _journal(tmp_path))
    assert posts == {2: "2026-11-01T09:40:00+09:00", 7: "2026-11-01T09:40:00+09:00", 8: "2026-11-01T09:40:00+09:00", 9: "2026-11-01T09:40:00+09:00"}
    dig = tmp_path / "digest.jsonl"
    dig.write_text(json.dumps({"date": "2026-11-01", "status": "recorded", "rows": [[1, "R1"], [2, "R1"], [7, "R4"]]}) + "\n"
                   + json.dumps({"date": "2026-11-01", "status": "changed", "rows": [[8, "R5"]]}) + "\n", encoding="utf-8")
    assert fw.digest_ids(dig) == {"2026-11-01": {1, 2, 7}}


def test_h1_override_guards(tmp_path):
    h1 = fw.h1_rows(_pred_db(tmp_path / "k.db"), ["R1", "R2", "R3", "R4", "R5", "R6"])
    posts = fw.journal_post_times(["2026-11-01"], _journal(tmp_path))
    digest = {"2026-11-01": {2, 7, 9}}
    over, why = fw.h1_override(_rows("R1", "R2", "R3", "R4", "R5"), h1, posts, digest)
    assert over[("R1", "h2")] == (1, 2.5)
    assert why == {"R2": "h1_incomplete", "R3": "h1_no_row", "R4": "h1_after_cutoff", "R5": "h1_not_in_digest"}
    _, why2 = fw.h1_override(_rows("R1"), h1, {}, digest)
    assert why2 == {"R1": "h1_no_post_time"}
    with pytest.raises(SystemExit, match="タイムゾーン"):
        fw.h1_override(_rows("R6"), h1, posts, digest)
    assert fw.h1_override(_rows("R1"), h1, posts, {})[1] == {"R1": "h1_not_in_digest"}  # 指紋の無い日は除外


def test_real_formats_have_timezone():
    """実データの書式(2026-10-25 の predictions と jra_live の記録)がタイムゾーン付きであること。"""
    p = fw.JRA_LIVE_LOG / "2026-10-25.jsonl"
    if not p.exists():
        pytest.skip("jra_live の記録が無い")
    posts = fw.journal_post_times(["2026-10-25"])
    assert posts and all(fw._ts(v, "post_time").utcoffset().total_seconds() == 9 * 3600 for v in posts.values())
    assert fw._ts("2026-10-25T16:00:24+09:00", "predicted_at").utcoffset().total_seconds() == 9 * 3600


def _lore_db(path: Path) -> sqlite3.Connection:
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE races (race_id TEXT, date TEXT, track_code TEXT, surface TEXT, distance_m INTEGER, race_name TEXT, conditions TEXT)")
    c.execute("CREATE TABLE entries (race_id TEXT, horse_id TEXT, horse_number INTEGER, post_position INTEGER, jockey_id TEXT, "
              "weight_carried REAL, finish_position INTEGER, passing_order TEXT, win_odds REAL, popularity INTEGER)")
    c.execute("CREATE TABLE payouts (race_id TEXT, bet_type TEXT, combination TEXT, payout_yen INTEGER)")
    c.execute("INSERT INTO races VALUES ('R1','2026-11-01','05','芝',1600,'','')")
    c.executemany("INSERT INTO entries VALUES (?,?,?,?,?,?,?,?,?,?)", [
        ("R1", "h1", 1, 1, "j1", 55, 1, "1-1", 2.0, 1), ("R1", "h2", 2, 2, "j2", 55, 2, "2-2", 5.0, 2),
        ("R1", "h3", 3, 3, "j3", 55, 3, "3-3", 9.0, 3)])
    c.commit()
    return c


def test_lore_pop_override(tmp_path, monkeypatch):
    monkeypatch.setattr(jl, "END", "2026-12-31")
    monkeypatch.setattr(jl, "WARMUP_END", "2000-01-01")
    conn = _lore_db(tmp_path / "l.db")
    base, _ = jl.load(conn)
    assert {r.horse_id: (r.pop, r.odds) for r in base}["h1"] == (1, 2.0)  # 包まなければ確定の値
    over, _ = jl.load(fw.OverrideConn(conn, {("R1", "h1"): (3, 8.0)}))
    got = {r.horse_id: (r.pop, r.odds) for r in over}
    assert got["h1"] == (3, 8.0) and got["h2"] == (2, 5.0)  # 置き換えた馬だけ変わる(jockey_lore の問い合わせの形に依存)


def test_verify_detects_changes(tmp_path):
    state = {"modules": {"scripts/a.py": "x", "scripts/c.py": "w"}, "fixed_files": {"config/model_v3.json": "m"}, "python": "3.12.1",
             "spec": fw.SPEC}
    reg = tmp_path / "reg.json"
    reg.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    disk = {"scripts/a.py": "x", "scripts/c.py": "w"}
    hf = disk.get
    loaded = {**state, "modules": {"scripts/a.py": "x"}}  # c.py は読み込んでいない
    assert fw.verify(reg, loaded, hf) == []
    assert fw.verify(reg, loaded, {**disk, "scripts/c.py": "v"}.get) == ["変わったモジュール: ['scripts/c.py']"]  # 未読み込みでも検出
    assert fw.verify(reg, loaded, {"scripts/a.py": "x"}.get) == ["変わったモジュール: ['scripts/c.py']"]  # ファイルが無い
    assert fw.verify(reg, {**loaded, "modules": {**loaded["modules"], "scripts/b.py": "z"}}, hf) == ["登録に無いモジュール: ['scripts/b.py']"]
    assert fw.verify(reg, {**loaded, "python": "3.13.0"}, hf) == ["python"]
    assert fw.verify(reg, {**loaded, "spec": {**fw.SPEC, "m": 0.02}}, hf) == ["spec"]
    assert fw.verify(tmp_path / "none.json", state, hf) == ["登録のファイルが無い"]


def test_register_refuses_on_or_after_start_and_twice(tmp_path):
    with pytest.raises(SystemExit):
        fw.register(tmp_path / "r.json", now=lambda: datetime(2026, 10, 31, 8, 0, tzinfo=JST))
    (tmp_path / "r.json").write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit):
        fw.register(tmp_path / "r.json", now=lambda: datetime(2026, 10, 26, tzinfo=JST))


def test_guards_refuse_before_end():
    with pytest.raises(SystemExit, match="途中で見ない"):
        fw._common_guards(today=date(2027, 3, 31))


def test_judge():
    ok = {"lo": 0.001, "point": 0.031}
    assert fw.judge(ok, 0.10) == "採用の基準を満たす"
    assert fw.judge({"lo": 0.001, "point": 0.029}, 0.10).startswith("採用の基準を満たさない")
    assert fw.judge({"lo": -0.01, "point": 0.05}, 0.10).startswith("採用の基準を満たさない")
    assert fw.judge(ok, 0.21).startswith("判定できない") and fw.judge(ok, None).startswith("判定できない")


def test_union_pairs_and_ped_coverage():
    a = SimpleNamespace(race_id="R1", keys=["h1", "h2"])
    b = SimpleNamespace(race_id="R2", keys=["h3"])
    c = SimpleNamespace(race_id="R3", keys=["h4"])
    rows_u = [SimpleNamespace(race_id="R1", keys=["h2", "h1"]), SimpleNamespace(race_id="R2", keys=["h9"])]
    got, n = fw.union_pairs([(a, None), (b, None), (c, None)], rows_u)
    assert set(got) == {"R1"} and n == {"paired": 1, "keys_mismatch": 1, "missing": 1}
    cov = fw.ped_coverage([(a, None), (b, None)], {"h1": ("s", "d"), "h3": ("s", None)})
    assert cov == {"horses": 3, "with_pedigree": 2, "share": 2 / 3}


def test_digest_block_requires_flag_and_ledger_row():
    ok = {"digest": {"mismatch_days": [], "changed_marks": []}}
    assert fw.digest_block(ok, False, "") == []
    bad = {"digest": {"mismatch_days": ["2026-11-01"], "changed_marks": ["2026-11-08"]}}
    with pytest.raises(SystemExit, match="不一致"):
        fw.digest_block(bad, False, fw.ACCEPT_MARK)
    with pytest.raises(SystemExit, match="受け入れの行"):
        fw.digest_block(bad, True, "別の行だけ")
    assert fw.digest_block(bad, True, f"| x | {fw.ACCEPT_MARK}: 2026-11-01 の理由 |") == ["2026-11-01", "2026-11-08"]


def test_run_refuses_without_accept_when_digest_mismatch(tmp_path, monkeypatch):
    monkeypatch.setattr(fw, "RESULT_PATH", tmp_path / "r.json")
    monkeypatch.setattr(fw, "STARTED_PATH", tmp_path / "s.json")
    monkeypatch.setattr(fw, "COUNTS_PATH", tmp_path / "c.json")
    (tmp_path / "c.json").write_text(json.dumps({"usable": 1, "exclude_share": 0.0, "db": {}, "digest": {"mismatch_days": ["2026-11-01"]}}),
                                     encoding="utf-8")
    import train_v3 as t3
    ledger = tmp_path / "ledger.md"
    ledger.write_text(fw.LEDGER_MARK, encoding="utf-8")
    monkeypatch.setattr(t3, "LEDGER", ledger)
    monkeypatch.setattr(fw, "_common_guards", lambda: None)
    with pytest.raises(SystemExit, match="不一致"):
        fw.run()
    assert not (tmp_path / "s.json").exists()  # 開始の印を書く前に止まる


def test_market_theta_small_and_fingerprint_once(tmp_path, monkeypatch):
    import numpy as np
    lq = np.log(np.array([0.5, 0.5]))
    assert "note" in fw.market_theta([(lq, lq, 0)] * 3, [(lq, lq, 0)] * 3, ["d1", "d2", "d3"])  # 折の数より少ない
    r = fw.market_theta([(lq, lq, 0)] * 6, [(lq, lq, 0)] * 6, ["d1", "d2", "d3", "d4", "d5", "d6"])
    assert r["races"] == 6 and abs(r["θ 勝ち(mix_v2 − mix_v3)"]["point"]) < 1e-9
    import train_v3 as t3
    monkeypatch.setattr(t3, "db_fingerprint", lambda: {"x": {"sha256": "a", "rows": 1}})
    monkeypatch.setattr(fw, "head", lambda: "h")
    p = tmp_path / "pre.json"
    assert fw.fingerprint(p)["db"] == {"x": {"sha256": "a", "rows": 1}}
    with pytest.raises(SystemExit, match="1 回だけ"):
        fw.fingerprint(p)


def test_spec_fixes_phase115_items():
    for k in ("power", "wording_not_adopted", "adoption_meaning", "ped_coverage", "digest_accept"):
        assert fw.SPEC[k]
    assert fw.SPEC["m"] == 0.03 and fw.SPEC["period"] == ["2026-10-31", "2027-03-31"] and fw.SPEC["exclude_cap"] == 0.20


def test_project_modules_inside_root():
    mods = fw.project_modules()
    assert all(ROOT in p.parents and ".venv" not in p.parts for p in mods)
    assert ROOT / "scripts" / "v3_forward.py" in mods
