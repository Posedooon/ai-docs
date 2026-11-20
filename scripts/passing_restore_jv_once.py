"""通過順位が一部の馬にしか入っていない中央のレースを、1 回だけ戻す(reports/phase318_passing_restore_jv_design.md)。

- 書く値は、page_cache の結果ページの表「コーナー通過順位」から作った値(phase60 と同じ作り方)。keiba_jv.db(JRA-VAN)の値と
  全頭で同じことを門にする。netkeiba は呼ばない。
- 既定は読むだけ。--apply のときだけ keiba.db の entries.passing_order を書く。
- 書く前に、レースごとに「着順のある馬 = JV の馬」「表から作った値 = JV の値(全頭)」「今ある値がそれと違う馬は、--replace(置き換える)か
  --keep(今のまま残す)で名指しした馬だけ」を数え直す。1 つでも外れたら 1 行も書かない。
- 画面に出すのは件数と馬番だけ(通過順位の値は出さない)。値は logs/passing_refill/ と logs/passing_fill.jsonl に残る。
    uv run python scripts/passing_restore_jv_once.py RACE_ID ... [--replace RACE_ID:馬番 ...] [--keep RACE_ID:馬番 ...] [--apply]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import passing_fill as pf  # noqa: E402
from keiba_ai import cli  # noqa: E402
from keiba_ai.jra_odds import JRA_TRACK_CODES  # noqa: E402

LOCK = ROOT / "logs" / "weekend_batch.lock"  # 夜の一括と同じ鍵(phase60 中M4: 単独で書くときも鍵を持つ)
OUT = ROOT / "logs" / "passing_refill"
JV_DB = ROOT / "keiba_jv.db"
RESULT = "restored_jv"  # filled とは別の名前。passing_fill.to_verify(照合待ち)に入らない


class Stop(Exception):
    """書く前の確かめに外れた。1 行も書かずに終わる。"""


def _flags(old: str, new: str) -> dict:
    """値を出さずに、最初の値(逃げの判定に使う)が替わるかだけを言う。"""
    a, b = old.split("-")[0], new.split("-")[0]
    return {"first_changes": a != b, "lead_flips": (a == "1") != (b == "1")}


def plan_race(conn, jv, rid: str, replace: set[int], keep: set[int] = frozenset()) -> dict:
    """1 レースの書き込みの計画。確かめに外れたら Stop。"""
    race = conn.execute("select date from races where race_id=?", (rid,)).fetchone()
    if race is None:
        raise Stop(f"{rid}: races に行が無い")
    if rid[4:6] not in JRA_TRACK_CODES or race[0] < pf.FILL_FROM or pf.is_straight(conn, rid):
        raise Stop(f"{rid}: 対象外(中央・{pf.FILL_FROM} 以降・直線でない、のどれかに外れる)")
    cur = dict(conn.execute("select horse_number, passing_order from entries where race_id=? and finish_position is not null "
                            "and horse_number is not null", (rid,)))
    if not cur:
        raise Stop(f"{rid}: 着順のある馬がいない")
    gate = dict(jv.execute("select horse_number, passing_order from entries where race_id=? and finish_position is not null", (rid,)))
    if set(gate) != set(cur):
        raise Stop(f"{rid}: 着順のある馬が JV と合わない(keiba {len(cur)} 頭・JV {len(gate)} 頭)")
    page = conn.execute("select content from page_cache where cache_key=?", (cli.NETKEIBA_RESULT_URL.format(race_id=rid),)).fetchone()
    if page is None or not page[0]:
        raise Stop(f"{rid}: 結果ページが page_cache に無い")
    table, why = pf.derive(page[0], sorted(cur))
    if table is None:
        raise Stop(f"{rid}: 表から作れない({why})")
    off = sorted(n for n in cur if table[n] != gate[n])
    if off:
        raise Stop(f"{rid}: 表から作った値と JV が食い違う(馬番 {off})")
    differ = {n: _flags(v, table[n]) for n, v in cur.items() if v is not None and v != table[n]}
    if replace & keep or set(differ) != replace | keep:
        raise Stop(f"{rid}: 今の値が表・JV と違う馬 {differ} と、名指しの馬(置き換え {sorted(replace)}・残す {sorted(keep)})が合わない")
    return {"race_id": rid, "finishers": len(cur), "had": sum(v is not None for v in cur.values()),
            "after": {n: cur[n] if n in keep else table[n] for n in cur},
            "fill": {n: table[n] for n in sorted(cur) if cur[n] is None},
            "replace": {n: [cur[n], table[n]] for n in sorted(replace)}, "keep": sorted(keep), "differ": differ}


def values_sha(plans: list[dict]) -> str:
    """書く値のハッシュ(読むだけの実行と --apply で同じになることを見る)。"""
    rows = sorted(f"{p['race_id']},{n},{v}" for p in plans for n, v in {**p["fill"], **{k: x[1] for k, x in p["replace"].items()}}.items())
    return hashlib.sha256("\n".join(rows).encode()).hexdigest()


def summary(plans: list[dict]) -> dict:
    return {"races": len(plans), "finishers": sum(p["finishers"] for p in plans), "fill": sum(len(p["fill"]) for p in plans),
            "replace": sum(len(p["replace"]) for p in plans), "keep": sum(len(p["keep"]) for p in plans), "values_sha": values_sha(plans),
            "by_race": {p["race_id"]: {"finishers": p["finishers"], "had": p["had"], "fill": len(p["fill"]), "replace": sorted(p["replace"]),
                                       "keep": p["keep"], "differ": p["differ"]} for p in plans}}


def snapshot(conn, rid: str) -> dict:
    cols = [d[0] for d in conn.execute("select * from entries limit 0").description]
    ents = conn.execute("select * from entries where race_id=? order by horse_number", (rid,)).fetchall()
    return {"entries": [dict(zip(cols, e)) for e in ents]}


def write(conn, plans: list[dict]) -> None:
    """1 回のトランザクションで書く。更新の行数か読み直しが合わなければ rollback して Stop。"""
    try:
        for p in plans:
            rid = p["race_id"]
            for n, v in p["fill"].items():
                k = conn.execute("update entries set passing_order=? where race_id=? and horse_number=? and passing_order is null "
                                 "and finish_position is not null", (v, rid, n)).rowcount
                if k != 1:
                    raise Stop(f"{rid}: 空の行の更新が {k} 行(馬番 {n})")
            for n, (old, new) in p["replace"].items():
                k = conn.execute("update entries set passing_order=? where race_id=? and horse_number=? and passing_order=? "
                                 "and finish_position is not null", (new, rid, n, old)).rowcount
                if k != 1:
                    raise Stop(f"{rid}: 置き換えの更新が {k} 行(馬番 {n})")
            now = dict(conn.execute("select horse_number, passing_order from entries where race_id=? and finish_position is not null "
                                    "and horse_number is not null", (rid,)))
            if now != p["after"]:
                raise Stop(f"{rid}: 書いた後の値が計画と合わない")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def run(conn, jv, rids: list[str], replace: dict[str, set[int]], apply: bool, *, keep: dict[str, set[int]] | None = None,
        lock: Path = LOCK, out: Path = OUT, journal: Path = pf.JOURNAL, jv_info: dict | None = None) -> dict:
    """読むだけなら計画の件数を返す。apply なら鍵を取ってから計画を作り直して書く。"""
    keep = keep or {}
    stray = sorted((set(replace) | set(keep)) - set(rids))
    if stray or len(set(rids)) != len(rids):
        raise Stop(f"引数が合わない(名指しのレースが対象に無い {stray}、か race_id の重なり)")

    def plan(r: str) -> dict:
        return plan_race(conn, jv, r, replace.get(r, set()), keep.get(r, set()))

    if not apply:  # 読むだけ: 外れたレースを全部並べる(書くときは 1 つでも外れたら全部止める)
        plans, stops = [], []
        for r in rids:
            try:
                plans.append(plan(r))
            except Stop as exc:
                stops.append(str(exc))
        return {"apply": False, "stops": stops, **summary(plans)}
    try:
        lock.open("x").close()
    except FileExistsError:
        raise Stop(f"別の一括処理が実行中({lock.name})。書かない") from None
    try:
        plans = [plan(r) for r in rids]  # 鍵を取ってから数え直す
        out.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        (out / f"{stamp}_before.json").write_text(json.dumps({r: snapshot(conn, r) for r in rids}, ensure_ascii=False, default=str),
                                                  encoding="utf-8")
        write(conn, plans)
        res = {"apply": True, **summary(plans), "jv": jv_info}
        (out / f"{stamp}_result.json").write_text(json.dumps(
            {**res, "replaced_values": {p["race_id"]: {str(n): x for n, x in p["replace"].items()} for p in plans if p["replace"]}},
            ensure_ascii=False, indent=1), encoding="utf-8")
        for p in plans:
            pf.write_journal({"race_id": p["race_id"], "result": RESULT, "source": "表 Corner_Num から作った値",
                              "gate": "keiba_jv.db の値と全頭一致", "values": {str(n): v for n, v in p["fill"].items()},
                              "replaced": {str(n): x for n, x in p["replace"].items()}, "kept": p["keep"]}, journal)
        return {**res, "files": f"logs/passing_refill/{stamp}_*.json"}  # 画面には値を出さない
    finally:
        lock.unlink(missing_ok=True)


def _named(items: list[str]) -> dict[str, set[int]]:
    out: dict[str, set[int]] = {}
    for x in items:
        rid, _, num = x.partition(":")
        out.setdefault(rid, set()).add(int(num))
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="通過順位を表から作った値で 1 回だけ戻す(JRA-VAN の値と全頭一致が門。phase318)")
    ap.add_argument("race_ids", nargs="+")
    ap.add_argument("--replace", action="append", default=[], metavar="RACE_ID:馬番", help="今の値が違う馬を、表・JV の値に置き換える")
    ap.add_argument("--keep", action="append", default=[], metavar="RACE_ID:馬番", help="今の値が違う馬を、今のまま残す")
    ap.add_argument("--apply", action="store_true", help="書く(既定は読むだけ)")
    a = ap.parse_args(argv)
    st = JV_DB.stat()
    jv_info = {"size": st.st_size, "mtime": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")}
    jv = sqlite3.connect(f"file:{JV_DB.as_posix()}?mode=ro", uri=True, timeout=5)
    conn = (sqlite3.connect(ROOT / "keiba.db", timeout=30) if a.apply
            else sqlite3.connect(f"file:{(ROOT / 'keiba.db').as_posix()}?mode=ro", uri=True, timeout=5))
    try:
        res = run(conn, jv, a.race_ids, _named(a.replace), a.apply, keep=_named(a.keep), jv_info=jv_info)
    except Stop as exc:
        print(f"止めた(1 行も書いていない): {exc}")
        return 1
    finally:
        conn.close()
        jv.close()
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
