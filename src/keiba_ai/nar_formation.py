"""地方の隊列予想(reports/phase85_nar_formation_design.md、表示だけ)。

中央の `pace.PaceState`(phase7、凍結)を読み込むだけで、地方の過去走で状態を作る。重みは中央の値のまま。
- 過去走: 地方(帯広を除く、2023-10 から)+ 中央(転入馬の中央の走、同じ horse_id)。位置は `pace.corner_positions`。
- 騎手は jockey_id(無ければ名前)、コースは (場, 距離)。状態の更新は、その日の予想を作った後(同日リーク防止)。
- 過去走が無い馬は位置の予想なし。地方モデル・予想の記録には入れない。
"""

from __future__ import annotations

import bisect
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from keiba_ai import pace

ROOT = Path(__file__).resolve().parents[2]
NAR_DB = ROOT / "keiba_nar.db"
JRA_DBS = (ROOT / "keiba_hist.db", ROOT / "keiba.db")
FROM = "2023-10-01"
BANEI = "65"


@dataclass(frozen=True)
class Run:
    date: str
    pos3: float | None
    pos4: float | None
    nar: bool


def _ro(p) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{Path(p).as_posix()}?mode=ro", uri=True)


def _has_pos(po) -> bool:
    return bool(po) and any(v.isdigit() for v in str(po).split("-"))


def course_race(race_id: str, track_code, distance_m) -> dict:
    """pace.course_key に渡す形(地方は surface を使わない)。"""
    return {"race_id": race_id, "track_code": str(track_code) if track_code is not None else None, "surface": None,
            "distance_m": distance_m}


def load_nar(conn: sqlite3.Connection, until: str | None = None) -> dict[str, list[tuple[dict, list[dict], list[tuple]]]]:
    """日付 -> [(race, entries, positions)]。until は含まない。"""
    return load_days(conn, FROM, until)


def load_days(conn: sqlite3.Connection, start: str, until: str | None = None, jra: bool = False) -> dict[str, list]:
    """load_nar の一般形。jra = True は中央の DB 用(phase87): 芝・ダートだけ、コースに芝ダを含める(中央の pace と同じ)、帯広の除外なし。"""
    sql = ("SELECT r.race_id, r.date, r.track_code, r.distance_m, e.horse_id, e.horse_number, e.jockey_id, e.jockey_name,"
           " e.finish_position, e.passing_order, e.win_odds, e.time, e.final_3f, r.surface FROM races r JOIN entries e USING(race_id)"
           " WHERE r.date >= ?" + (" AND r.surface IN ('芝', 'ダート')" if jra else " AND r.track_code != ?")
           + (" AND r.date < ?" if until else "") + " ORDER BY r.date, r.race_id")
    args = (start,) + (() if jra else (BANEI,)) + ((until,) if until else ())
    by_race: dict[str, tuple[str, dict, list[dict]]] = {}
    for rid, d, tc, dist, hid, num, jid, jname, fin, po, odds, t, f3, surf in conn.execute(sql, args):
        if rid not in by_race:
            race = course_race(rid, tc, dist)
            if jra:
                race["surface"] = surf
            by_race[rid] = (d, race, [])
        by_race[rid][2].append({"horse_id": hid, "horse_number": num, "jockey_name": jid or jname,
                                "finish_position": fin, "passing_order": po, "win_odds": odds, "time": t, "final_3f": f3})
    days: dict[str, list] = defaultdict(list)
    for d, race, ents in by_race.values():
        n = sum(1 for x in ents if _has_pos(x["passing_order"]))
        days[d].append((race, ents, [pace.corner_positions(x["passing_order"], n) for x in ents]))
    return dict(days)


def load_jra(horse_ids: set[str], jra_dbs=JRA_DBS) -> dict[str, list[Run]]:
    """転入馬の中央の走(同じ horse_id)。"""
    out: dict[str, list[Run]] = defaultdict(list)
    for db in jra_dbs:
        if not Path(db).exists():
            continue
        c = _ro(db)
        try:
            rows = c.execute("SELECT e.race_id, r.date, e.horse_id, e.passing_order FROM entries e JOIN races r USING(race_id)"
                             " WHERE e.passing_order IS NOT NULL AND e.passing_order != ''").fetchall()
        finally:
            c.close()
        n_of: dict[str, int] = defaultdict(int)
        for rid, _d, _h, po in rows:
            if _has_pos(po):
                n_of[rid] += 1
        for rid, d, hid, po in rows:
            if hid in horse_ids and _has_pos(po):
                p3, p4 = pace.corner_positions(po, n_of[rid])
                out[hid].append(Run(d, p3, p4, False))
    return out


class Engine:
    """地方の日ごとの状態。使い方: 日付の順に expect(その日の予想)→ update_day(その日の結果で更新)。"""

    def __init__(self, days: dict[str, list], jra_runs: dict[str, list[Run]] | None = None) -> None:
        self.days = days
        self.state = pace.PaceState()
        runs: dict[str, list[Run]] = defaultdict(list)
        for d, races in days.items():
            for _race, ents, pos in races:
                for x, (p3, p4) in zip(ents, pos):
                    if x["horse_id"] and (p3 is not None or p4 is not None):
                        runs[x["horse_id"]].append(Run(d, p3, p4, True))
        for hid, rs in (jra_runs or {}).items():
            runs[hid].extend(rs)
        self.runs = {h: sorted(rs, key=lambda r: r.date) for h, rs in runs.items()}
        self.dates = {h: [r.date for r in rs] for h, rs in self.runs.items()}

    def history(self, horse_id, date: str, use_jra: bool | str = "fallback") -> list[Run]:
        """use_jra: True = 中央の走も混ぜる / False = 地方だけ / "fallback" = 地方の走が無いときだけ中央の走(phase85 6章で採用)。"""
        rs = self.runs.get(horse_id)
        if not rs:
            return []
        prior = rs[:bisect.bisect_left(self.dates[horse_id], date)]
        if use_jra is True:
            return prior
        nar = [r for r in prior if r.nar]
        return nar if (nar or use_jra is False) else prior

    def expect(self, race: dict, entries: list[dict], date: str, use_jra: bool | str = "fallback") -> pace.RaceExpectation:
        return self.state.expectations(race, entries, [self.history(x.get("horse_id"), date, use_jra) for x in entries])

    def update_day(self, date: str) -> None:
        for race, ents, pos in self.days.get(date, []):
            self.state.update(race, ents, pos, None, None)


def ranks(values: list[float], numbers: list[int], keep: list[bool]) -> dict[int, int]:
    """予想の位置の小さい順に 1 から(同値は馬番の順)。keep が False の馬は除く。"""
    idx = sorted((i for i in range(len(values)) if keep[i]), key=lambda i: (values[i], numbers[i]))
    return {int(numbers[i]): k + 1 for k, i in enumerate(idx)}


def predict_targets(targets: list[dict], conn: sqlite3.Connection, jra_dbs=JRA_DBS) -> dict[str, dict]:
    """サイトを作るときの予想。targets = [{race_id, date, track_code, distance_m, horses: [{horse_number, horse_id, jockey_id, jockey}]}]。
    返り値 race_id -> {"rank3": {馬番: 順位}, "rank4": {...}}(過去走のある馬だけ。1 = 先頭)。"""
    if not targets:
        return {}
    days = load_nar(conn)
    ids = {x["horse_id"] for races in days.values() for _r, ents, _p in races for x in ents if x["horse_id"]}
    ids |= {h.get("horse_id") for t in targets for h in t["horses"] if h.get("horse_id")}
    eng = Engine(days, load_jra(ids, jra_dbs))
    by_date: dict[str, list[dict]] = defaultdict(list)
    for t in targets:
        by_date[t["date"]].append(t)
    out: dict[str, dict] = {}
    for d in sorted(set(days) | set(by_date)):
        for t in by_date.get(d, []):
            hs = [h for h in t["horses"] if h.get("horse_number")]
            if len(hs) < 2:
                continue
            ents = [{"horse_id": h.get("horse_id"), "horse_number": int(h["horse_number"]),
                     "jockey_name": h.get("jockey_id") or h.get("jockey")} for h in hs]
            exp = eng.expect(course_race(t["race_id"], t.get("track_code"), t.get("distance_m")), ents, d)
            nums = [x["horse_number"] for x in ents]
            out[t["race_id"]] = {"rank3": ranks(exp.adj_pos3, nums, exp.has_history),
                                 "rank4": ranks(exp.exp_pos4, nums, exp.has_history),
                                 # 逃げ候補 = 予想の位置が pace.FRONT_THRESHOLD 以下(phase88 と同じ定義、表示だけ)
                                 "n_front": sum(1 for a, h in zip(exp.adj_pos3, exp.has_history) if h and a <= pace.FRONT_THRESHOLD)}
        eng.update_day(d)
    return out
