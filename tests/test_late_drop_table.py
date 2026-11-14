"""phase242 の表の道具(late_drop_table.py、設計 reports/phase242_table_design.md v1.1)。
記録・DB・登録はすべて tmp に作る(本物の記録と結果は読まない)。"""
import json
import sqlite3
from datetime import datetime

import late_drop_table as t

DAY = "2026-11-21"
NOW = lambda: datetime(2026, 11, 21, 18, 0, tzinfo=t.JST)  # noqa: E731


def _db(path, races):
    """races: レース → {"pays": [(券種の名前, 組, 円)], "ents": [(馬番, 着順, 単勝)]}。"""
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE payouts (race_id TEXT, bet_type TEXT, combination TEXT, payout_yen INTEGER, popularity_rank INTEGER)")
    c.execute("CREATE TABLE entries (race_id TEXT, horse_number INTEGER, finish_position INTEGER, win_odds REAL)")
    for rid, r in races.items():
        c.executemany("INSERT INTO payouts VALUES (?, ?, ?, ?, NULL)", [(rid, *x) for x in r.get("pays", [])])
        c.executemany("INSERT INTO entries VALUES (?, ?, ?, ?)", [(rid, *x) for x in r.get("ents", [])])
    c.commit()
    c.close()


def _row(rid, chosen, mode="dry"):
    return {"kind": "decision", "race_id": rid, "mode": mode, "send": [],
            "chosen": [{"type": ty, "nums": list(nums), "amount": 100, "key": f"{DAY}|{rid}|{ty}|{'-'.join(f'{n:02d}' for n in nums)}"}
                       for ty, nums in chosen]}


def _setup(tmp_path, n, scratched=0, half_done=0, sha=None):
    """n レースに馬単 1 点(1 → 2、外れ。勝ちは 3 → 4)。初めの scratched レースは 2 番が取消、
    half_done レースは払戻の行だけで着順が無い(取り込みの途中)。登録は sha(既定は本物の道具の sha256)。"""
    races, rows = {}, []
    for i in range(n + half_done):
        rid = f"r{i:03d}"
        done = i < n
        ents = [(1, 5, 10.0), (2, None if i < scratched else 6, None if i < scratched else 20.0), (3, 1, 3.0), (4, 2, 4.0)]
        races[rid] = {"pays": [("馬単", "3-4", 1500)], "ents": ents if done else [(k, None, None) for k in (1, 2, 3, 4)]}
        rows.append(_row(rid, [("UMATAN", (1, 2))]))
    _db(tmp_path / "keiba.db", races)
    base = tmp_path / "late_drop"
    base.mkdir()
    (base / f"decisions_{DAY}.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    reg = tmp_path / "reg.json"
    reg.write_text(json.dumps({"modules": {t.REG_KEY: sha or t.file_sha(t.THIS)}}), encoding="utf-8")
    return dict(base=base, db=tmp_path / "keiba.db", logs=tmp_path / "logs", reg=reg, tool=t.THIS, now=NOW)


def test_gate_counts_after_refund(tmp_path):
    """門の数えに返還の点を入れるか、門を 20 より下げると、取消を含む 1 点を引いて 19 点の券種でも表ができて落ちる。"""
    kw = _setup(tmp_path, 20, scratched=1)
    r = t.report(**kw)
    assert r["ran"] is False and r["with_results"]["UMATAN"] == 19 and r["refund"]["UMATAN"] == 1
    assert not (kw["base"] / "table_runs.jsonl").exists() and not kw["logs"].exists()


def test_one_table_per_look_and_unfinished_race_not_counted(tmp_path):
    """1 回の記録を外すと 2 回目にも表ができ、着順の有無を見ないと取り込みの途中のレースが返還か結果つきに入って落ちる。"""
    kw = _setup(tmp_path, 20, half_done=1)
    r = t.report(**kw)
    assert r["ran"] is True and r["with_results"]["UMATAN"] == 20 and r["refund"]["UMATAN"] == 0
    tb = r["made"]["UMATAN"]["table"]["all"]
    assert (tb["n"], tb["refund"], tb["hits"], tb["pay"]) == (20, 0, 0, 0)
    assert (kw["logs"] / "table_UMATAN_20.json").exists()
    assert t.report(**kw)["ran"] is False
    runs = (kw["base"] / "table_runs.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(runs) == 1 and json.loads(runs[0])["tool_sha256"] == t.file_sha(t.THIS)


def test_combination_order_and_live_split(tmp_path):
    """馬単の組を並べ替える・馬連を並べ替えない・記録の 0 埋めの key で引く・本番と記録だけを混ぜる、のどれかで当たりの数がずれて落ちる。"""
    _db(tmp_path / "keiba.db", {
        "A": {"pays": [("馬単", "2-10", 1000), ("馬連", "2-10", 500)], "ents": [(2, 1, 3.0), (10, 2, 5.0), (5, 3, 8.0)]},
        "B": {"pays": [("馬単", "2-10", 3000)], "ents": [(2, 1, 3.0), (10, 2, 5.0)]}})
    rows = {"A": _row("A", [("UMATAN", (10, 2)), ("UMAREN", (10, 2))], mode="live"), "B": _row("B", [("UMATAN", (2, 10))])}
    pts = t.points(rows)
    kinds, finished, gone = t.race_state(["A", "B"], tmp_path / "keiba.db")
    ok, refund = t.usable(pts, kinds, finished, gone)
    pays = t.payouts(["A", "B"], tmp_path / "keiba.db")
    um = t.table([p for p in ok if p["type"] == "UMATAN"], [], pays)
    assert (um["all"]["n"], um["all"]["hits"], um["all"]["pay"]) == (2, 1, 3000)
    assert (um["live"]["n"], um["live"]["hits"]) == (1, 0) and (um["record_only"]["n"], um["record_only"]["hits"]) == (1, 1)
    ur = t.table([p for p in ok if p["type"] == "UMAREN"], [], pays)
    assert (ur["live"]["n"], ur["live"]["hits"], ur["live"]["pay"]) == (1, 1, 500) and ur["record_only"]["n"] == 0


def test_no_table_when_tool_differs_from_registration(tmp_path):
    """登録との照らしを外すと、道具が変わった後でも 1 回きりの表ができて落ちる。"""
    kw = _setup(tmp_path, 20, sha="0" * 64)
    r = t.report(**kw)
    assert r["ran"] is False and r["why"] == "道具の sha256 が登録と違う"
    assert not (kw["base"] / "table_runs.jsonl").exists() and not kw["logs"].exists()
