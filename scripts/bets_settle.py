"""自分の馬券の精算(phase126 段 2)。data/bets/bets.jsonl の各行を、keiba.db(中央)・keiba_nar.db(地方)の payouts と照合し、
data/bets/settled.json({id: settle の結果})に書く。読み取りだけ(DB は mode=ro)。払戻がまだ無いレースは未精算のまま。
phase149: 記録の時刻(サーバーが付けた ts)が、サーバーの手元の発走時刻(無ければ開催日)より後なら late_server=True を書く。
クライアントが送った日付は使わない(結果の分かったレースの偽の記録を回収率に入れない)。
phase154: 読みのボタンの答え合わせ(data/reads/reads.jsonl → data/reads/settled.json)も同じ回に行う。レースごとに発走前の最後の 1 行だけを使い、
発走の後の行(記録の時の late か、ここでサーバーの記録から後と分かった行)は件数だけ数える。読みで失敗しても馬券の精算は止めない。
使い方: uv run python scripts/bets_settle.py   (live_launcher が日中 1 時間ごとに動かす)
"""
from __future__ import annotations

import json
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path

from keiba_ai import results_rules, user_bets, user_formation, user_reads

ROOT = Path(__file__).resolve().parents[1]
BETS = ROOT / "data" / "bets" / "bets.jsonl"
DBS = {"jra": ROOT / "keiba.db", "nar": ROOT / "keiba_nar.db"}


def jra_post_times(day: str) -> dict[str, str]:
    sys.path.insert(0, str(ROOT / "scripts"))
    import jra_live
    return jra_live.post_times(day)


def race_day(kind: str, conn: sqlite3.Connection | None, rid: str) -> str | None:
    """開催日をサーバーの手元から。地方は race_id(年 + 場 + 月日 + R)から、中央は keiba.db の races から。"""
    if kind == "nar":
        d = f"{rid[:4]}-{rid[6:8]}-{rid[8:10]}"
    else:
        if conn is None:
            return None
        try:
            row = conn.execute("SELECT date FROM races WHERE race_id=?", (rid,)).fetchone()
        except sqlite3.OperationalError:
            return None
        d = row[0] if row and isinstance(row[0], str) else ""
    try:
        return date.fromisoformat(d).isoformat()
    except ValueError:
        return None


def server_post(kind: str, conn: sqlite3.Connection | None, rid: str, day: str | None, jra_lookup=jra_post_times) -> str | None:
    """発走時刻(ISO)。中央 = jra_live の記録、地方 = nar_predictions の最後の行。分からなければ None。"""
    try:
        if kind == "nar":
            if conn is None:
                return None
            row = conn.execute("SELECT post_time FROM nar_predictions WHERE race_id=? AND post_time IS NOT NULL "
                               "ORDER BY prediction_id DESC LIMIT 1", (rid,)).fetchone()
            return row[0] if row else None
        return jra_lookup(day).get(rid) if day else None
    except Exception:  # noqa: BLE001 - 分からないだけ(精算は止めない)
        return None


def late_by_server(rec: dict, day: str | None, post: str | None) -> bool | None:
    """記録の時刻が発走の後か。発走時刻が読めなければ開催日で比べる(開催日の翌日以降の記録は後)。どちらも無ければ None。"""
    try:
        ts = datetime.strptime(rec["ts"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=user_bets.JST)
    except (KeyError, TypeError, ValueError):
        return None
    if isinstance(post, str):
        try:
            pt = datetime.fromisoformat(post)
            return ts >= (pt if pt.tzinfo else pt.replace(tzinfo=user_bets.JST))
        except ValueError:
            pass
    if day:
        return ts.date() > date.fromisoformat(day)
    return None


def payouts_of(conn: sqlite3.Connection, rid: str) -> list[tuple[str, str, int]]:
    try:
        return [(bt, comb, yen) for bt, comb, yen in
                conn.execute("SELECT bet_type, combination, payout_yen FROM payouts WHERE race_id=?", (rid,))]
    except sqlite3.OperationalError:
        return []


def scratched_of(conn: sqlite3.Connection, rid: str) -> set[int]:
    """取消・除外の馬番(着順なし・単勝オッズなし。中央・地方とも weekend_batch.scratched_numbers と同じ基準)。"""
    try:
        return {n for (n,) in conn.execute("SELECT horse_number FROM entries WHERE race_id=? AND finish_position IS NULL "
                                           "AND win_odds IS NULL AND horse_number IS NOT NULL", (rid,))}
    except sqlite3.OperationalError:
        return set()


def race_rows(conn: sqlite3.Connection, rid: str) -> list | None:
    """読みの答え合わせに使う 1 レースの結果(results_rules.is_confirmed の前・表が無ければ None)。"""
    try:
        if not results_rules.is_confirmed(conn, rid):
            return None
        return conn.execute("SELECT horse_number, finish_position, win_odds, passing_order FROM entries WHERE race_id=?", (rid,)).fetchall()
    except sqlite3.OperationalError:
        return None


def run_reads(reads_path: Path, conns: dict, out: Path, jra_lookup=jra_post_times) -> dict:
    """読みの答え合わせ(phase154 4 章)。記録が無ければ何も書かない。"""
    recs = user_reads.load(reads_path)
    if not recs:
        return {"reads": 0}
    times: dict[tuple[str, str], tuple[str | None, str | None]] = {}
    last: dict[tuple[str, str], tuple[dict, str | None]] = {}
    late: dict[str, int] = {}
    for r in recs:
        key = (r.get("kind", "jra"), r["rid"])
        if key not in times:
            c = conns.get(key[0])
            day = race_day(key[0], c, key[1])
            times[key] = (day, server_post(key[0], c, key[1], day, jra_lookup))
        day, post = times[key]
        if r.get("late") or late_by_server(r, day, post) is True:
            late[key[0]] = late.get(key[0], 0) + 1
            continue
        last[key] = (r, day)  # ファイルの順 = 記録の順なので、発走前の最後の 1 行が残る
    races = {}
    for (kind, rid), (r, day) in last.items():
        if user_reads.is_empty(r):
            continue  # 読みの取り消し
        c = conns.get(kind)
        rows = race_rows(c, rid) if c is not None else None
        res = user_reads.judge(r, user_reads.race_facts(rows) if rows else None)
        races[rid] = {"id": r["id"], "kind": kind, "date": day or r.get("date") or "", "ts": r.get("ts"), **res}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"updated": datetime.now(user_bets.JST).isoformat(timespec="seconds"), "races": races, "late": late},
                              ensure_ascii=False, indent=0), encoding="utf-8")
    return {"reads": len(recs), "races": len(races), "settled": sum(1 for v in races.values() if v["settled"]), "late": sum(late.values())}


def run(bets_path: Path = BETS, dbs: dict[str, Path] | None = None, out: Path | None = None, jra_lookup=jra_post_times,
        reads_path: Path | None = None) -> dict:
    """reads_path を渡さなければ bets_path の隣(…/reads/reads.jsonl。本物は data/reads。テストの一時の置き場所が本物を読まないため)。"""
    dbs = dbs or DBS
    out = out or bets_path.parent / "settled.json"
    reads_path = reads_path or bets_path.parent.parent / "reads" / "reads.jsonl"
    recs = user_bets.load(bets_path)
    conns: dict[str, sqlite3.Connection | None] = {}
    for kind, p in dbs.items():
        conns[kind] = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=30) if p.exists() else None
    cache: dict[tuple[str, str], tuple[list, set, str | None, str | None]] = {}
    result: dict[str, dict] = {}
    for r in recs:
        day = post = None
        try:
            key = (r.get("kind", "jra"), r["rid"])
            if key not in cache:
                c = conns.get(key[0])
                day = race_day(key[0], c, key[1])
                cache[key] = ((payouts_of(c, key[1]), scratched_of(c, key[1])) if c is not None else ([], set())) + (
                    day, server_post(key[0], c, key[1], day, jra_lookup))
            pays, scr, day, post = cache[key]
            res = user_formation.settle(r, pays, scr)  # フォーメーションだけ別に数える(phase261)。ほかの方式は user_bets.settle のまま
        except user_bets.BetError as exc:
            res = {"settled": False, "error": str(exc), "cost": r.get("total_yen", 0), "hit": 0, "payout_yen": 0, "profit": None, "hits": []}
        except Exception as exc:  # noqa: BLE001 - 1 件の壊れた記録で精算の全体を止めない(phase149)
            res = {"settled": False, "error": f"{type(exc).__name__}", "cost": 0, "hit": 0, "payout_yen": 0, "profit": None, "hits": []}
        res["late_server"] = late_by_server(r, day, post)
        if r.get("id"):
            result[r["id"]] = res
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=0), encoding="utf-8")
    n_done = sum(1 for v in result.values() if v.get("settled"))
    try:
        reads = run_reads(reads_path, conns, reads_path.parent / "settled.json", jra_lookup)
    except Exception as exc:  # noqa: BLE001 - 読みの答え合わせで失敗しても馬券の精算は残す
        reads = {"error": type(exc).__name__}
    return {"bets": len(recs), "settled": n_done, "out": str(out), "reads": reads}


def main() -> int:
    print(json.dumps(run(), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
