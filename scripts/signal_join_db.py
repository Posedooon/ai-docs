"""phase272 印の重なりの突き合わせで、結果の DB を読む所だけ(設計 reports/phase272_signal_join_design.md D1・7 章)。

- 中央 = keiba.db、地方 = keiba_nar.db(どちらも mode=ro)。中央の DB の一本化(2027-05)の後に変えるのはこのファイルだけ
  (そのときは「同値で移した」の台帳の行と、ユーザーの承認での登録の作り直し)。
- race_meta: レースの芝ダ・条件・レース名だけ(未勝利戦の判定 site_unwon.is_maiden の材料)。結果の値ではない。
- result_rows: 結果(entries)と払戻(単勝・複勝)の行の有無だけ。着順・オッズ・払戻の値は読まない(run の前の欠けの数え、設計 4 章 4)。
- results: 着順・単勝オッズ・単複の払戻。signal_join.run が開始のファイルを書いた後にだけ呼ぶ。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

DBS = {"jra": "keiba.db", "nar": "keiba_nar.db"}


def _ro(root: Path, market: str) -> sqlite3.Connection:
    p = Path(root) / DBS[market]
    if not p.is_file():
        raise SystemExit(f"{DBS[market]} が無い")
    return sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)


def _chunks(ids: list[str], n: int = 500):
    ids = sorted(set(ids))
    for i in range(0, len(ids), n):
        yield ids[i:i + n]


def race_meta(root: Path, market: str, rids: list[str]) -> dict[str, dict]:
    """race_id → {surface, conditions, race_name}(races に行が無いレースは入らない)。"""
    out: dict[str, dict] = {}
    conn = _ro(root, market)
    try:
        for ch in _chunks(rids):
            q = ",".join("?" * len(ch))
            for rid, s, c, n in conn.execute(f"SELECT race_id, surface, conditions, race_name FROM races WHERE race_id IN ({q})", ch):
                out[rid] = {"surface": s, "conditions": c, "race_name": n}
    finally:
        conn.close()
    return out


def result_rows(root: Path, market: str, rids: list[str]) -> dict[str, bool]:
    """race_id → 結果の行(entries)と単勝・複勝の払戻の行がどちらもあるか(行の有無だけ)。"""
    have_e, have_p = set(), set()
    conn = _ro(root, market)
    try:
        for ch in _chunks(rids):
            q = ",".join("?" * len(ch))
            have_e |= {r[0] for r in conn.execute(f"SELECT DISTINCT race_id FROM entries WHERE race_id IN ({q})", ch)}
            have_p |= {r[0] for r in conn.execute(f"SELECT DISTINCT race_id FROM payouts WHERE race_id IN ({q}) AND bet_type IN ('単勝','複勝')", ch)}
    finally:
        conn.close()
    return {rid: rid in have_e and rid in have_p for rid in set(rids)}


def results(root: Path, market: str, rids: list[str]) -> dict[str, dict]:
    """race_id → {"fin": {馬番: (着順, 単勝オッズ)}, "pay": {(券種, 馬番): 払戻}}(券種は 単勝・複勝)。値を読むのはここだけ。"""
    out: dict[str, dict] = {}
    conn = _ro(root, market)
    try:
        for ch in _chunks(rids):
            q = ",".join("?" * len(ch))
            for rid, n, f, o in conn.execute(f"SELECT race_id, horse_number, finish_position, win_odds FROM entries WHERE race_id IN ({q})", ch):
                if n is not None:
                    out.setdefault(rid, {"fin": {}, "pay": {}})["fin"][int(n)] = (f, o)
            for rid, bt, c, y in conn.execute(f"SELECT race_id, bet_type, combination, payout_yen FROM payouts WHERE race_id IN ({q}) "
                                              "AND bet_type IN ('単勝','複勝')", ch):
                if str(c).strip().isdigit():
                    pay = out.setdefault(rid, {"fin": {}, "pay": {}})["pay"]
                    pay[(bt, int(str(c).strip()))] = pay.get((bt, int(str(c).strip())), 0) + (y or 0)
    finally:
        conn.close()
    return out


def db_info(root: Path, market: str) -> dict:
    """出力に書く結果の DB の大きさと races の最大の日付。"""
    p = Path(root) / DBS[market]
    conn = _ro(root, market)
    try:
        mx = conn.execute("SELECT max(date) FROM races").fetchone()[0]
    finally:
        conn.close()
    return {"path": DBS[market], "bytes": p.stat().st_size, "max_date": mx}
