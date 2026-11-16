"""phase302 の札「番長」(設計 reports/phase302_bancho_tag_design.md 4 章の 5 本)。合成のデータだけ。"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import nar_bancho as nb
import site_nar_bancho as sb
from hist_recheck import TABLES

ROOT = Path(__file__).resolve().parents[1]


def _cond(place: str, tok: str, kind: str = "サラ系一般") -> str:
    return f"1回 {place} 1日目 {kind} {tok} 10頭 本賞金:50.0万円".replace("  ", " ")


C1, B3 = _cond("川崎", "C1"), _cond("川崎", "B3")


def _run(d: str, rid: str, cnd: str, fin, tc: str = "45", hid: str = "h1") -> nb.Run:
    return nb.Run(d, rid, hid, tc, nb.parse_rank(cnd)[1], 1400, fin is not None and fin <= 3, fin == 1, fin, "j1", "騎手", "馬", "牡5")


def _history(last_in: str = "2025-03-01") -> list[nb.Run]:
    """内 4 走(3 回 3 着内)+ 外 3 走 0 回。last_in の日の内の勝ちで 5 走 4 回になり、その日の後から番長。"""
    rs = [_run(f"2025-01-{i + 1:02d}", f"i{i}", C1, 1 if i < 3 else 9) for i in range(4)]
    rs += [_run(f"2025-02-{i + 1:02d}", f"o{i}", B3, 9) for i in range(3)]
    return rs + [_run(last_in, "w", C1, 1)]


def _race(day: str, cnd: str = C1, **horse) -> dict:
    h = {"horse_number": 1, "horse_id": "h1", "scratched": False, **horse}
    return {"race_id": "202645030101", "race_date": day, "race": {"track_code": "45", "conditions": cnd}, "horses": [h]}


def _state(runs: list[nb.Run]) -> dict:
    return {"horses": {"h1": nb.timeline(runs)[0]}}


def test_tag_uses_only_runs_before_race_day():
    """札がレースの当日や後の走を読むようになったら落ちる(当日の勝ちで番長になる馬に、当日は札を付けない)。"""
    st, cfg = _state(_history() + [_run("2025-04-01", "x", C1, 1)]), {"start": "2025-01-01"}
    assert sb.pick(_race("2025-03-01"), cfg, st) == {}
    assert sb.pick(_race("2025-03-02"), cfg, st) == {1: ["45", "C1", 5, 4, 3, 0]}  # 4/1 の走はまだ数えない


def test_same_reading_and_counting_as_study():
    """本番の組の文字の読み方か数え方を変えて、調べ(phase300)の定義とずれたら落ちる。"""
    sys.path.insert(0, str(ROOT / "reports" / "phase300_logs"))
    import bancho as rb
    tokens = json.loads((ROOT / "reports" / "phase300_logs" / "counts.json").read_text(encoding="utf-8"))["tokens"]
    for venue, rows in tokens.items():
        for kind_s, tok, kind, rank, _n in rows:
            c = nb.parse_rank(f"1回 {venue} 1日目 {kind_s} {tok} 10頭".replace("  ", " "))[1]
            assert (c.kind, c.rank or "") == (kind, rank), (venue, kind_s, tok)
    specs = [(f"2025-01-{i + 1:02d}", f"i{i}", "45", C1, f) for i, f in enumerate((1, 2, 3, 9, 9, 1))]
    specs += [("2025-02-01", "a", "45", _cond("川崎", "C2"), 9), ("2025-02-02", "b", "44", _cond("大井", "C1"), 9),
              ("2025-02-03", "c", "45", _cond("川崎", "3歳", "サラ系３歳"), 9), ("2025-02-04", "d", "45", _cond("川崎", "B2B3"), 2),
              ("2025-02-05", "e", "45", B3, 9)]
    mine = nb.listing({"h1": [_run(d, rid, cnd, fin, tc) for d, rid, tc, cnd, fin in specs]}, as_of="2025-03-01")
    study = rb.horse_pass([rb._run(d, rid, tc, cnd, fin) for d, rid, tc, cnd, fin in specs], {}, rb.MAIN, set(), {}, as_of="2025-03-01")
    key = lambda x: (x["tc"], x["rank"], x["in"], x["out"], x["out_parts"])  # noqa: E731
    assert [key(x) for x in mine] == [key(x) for x in study] and len(mine) == 1


def test_start_day_boundary():
    """start の比べ方(以上・未満)を変えて、前の日に札が出る・当日に出ないと落ちる。"""
    st, cfg = _state(_history("2025-02-10")), {"start": "2025-03-02"}
    assert sb.pick(_race("2025-03-01"), cfg, st) == {}
    assert set(sb.pick(_race("2025-03-02"), cfg, st)) == {1}


def test_no_state_or_unreadable_gives_no_tag(tmp_path):
    """「確認できない」の扱いが崩れて、state が無い・条件の欄を読めない・馬の id が無いときに例外や札が出たら落ちる。"""
    st, cfg = _state(_history("2025-02-10")), {"start": "2025-01-01"}
    broken = tmp_path / "state.json"
    broken.write_text("{", encoding="utf-8")
    assert sb.load_state(tmp_path / "none.json") is None and sb.load_state(broken) is None
    assert sb.pick(_race("2025-03-02"), cfg, {}) == {}
    assert sb.pick(_race("2025-03-02", cnd=""), cfg, st) == {}
    assert sb.pick(_race("2025-03-02", cnd=_cond("川崎", "B3C1")), cfg, st) == {}  # 混合のレースはマスにならない
    assert sb.pick(_race("2025-03-02", horse_id=None), cfg, st) == {}
    assert sb.pick(_race("2025-03-02", scratched=True), cfg, st) == {}


def test_forward_count_reads_results_only_from_start(tmp_path):
    """前向きの数えの窓の境目を変えて、start より前の番長・内の走や結果の行が集計に混ざったら落ちる。"""
    runs = _history("2026-11-10") + [_run("2026-11-16", "p", C1, 1), _run("2026-11-17", "q", C1, 2)]
    got = nb.counts({"h1": runs}, "2026-11-17")
    assert got["tagged_runs"] == 1 and got["max_date"] == "2026-11-17"  # 前の走は札を決めるためだけに読む
    db = tmp_path / "nar.db"
    c = sqlite3.connect(db)
    for t, cols in TABLES.items():
        c.execute(f"CREATE TABLE {t} ({cols})")
    for rid, d in (("202645111601", "2026-11-16"), ("202645111701", "2026-11-17")):
        c.execute("INSERT INTO races (race_id, date, track_code, surface) VALUES (?,?,?,?)", (rid, d, "45", "ダート"))
        c.execute("INSERT INTO entries (race_id, horse_id, horse_number, win_odds, finish_position) VALUES (?,?,?,?,?)", (rid, "h1", 1, 3.0, 1))
    c.commit()
    c.close()
    since = nb.load_since("2026-11-17", db)
    assert [r[0] for r in since.execute("SELECT race_id FROM entries")] == ["202645111701"]
