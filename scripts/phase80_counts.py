"""phase80 の件数の確認(reports/phase80_counts_deff_design.md 1〜3 章)。読み取りのみ・ネットワークなし。

- 結果の列(着順・払戻・的中)は読まない。人気・馬体重・馬場・父・騎手・枠・距離だけ。
- 使い方:
    python scripts/phase80_counts.py --retro   買い・見送りの判断の件数(1.2)→ reports/phase80_logs/retro_counts.json
    python scripts/phase80_counts.py --lore    経験則 9・12・13(中央)と 11・14(地方)の件数(2・3 章)→ lore_counts.json
"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

OUT_DIR = ROOT / "reports" / "phase80_logs"
DEV = ("2021-01-01", "2024-12-31")
HEAVY = ("重", "不良")
LIGHT_KG = 480
SIRES = ("パイロ", "コパノリッキー")
NORI = "横山典"
NAKAYAMA = "06"  # 競馬場は track_code で判定する(DB の track_name は空。2026-10-22 の 1 回目の件数で気づいた)
NAR_TRACKS_11 = ("35", "36")  # 盛岡・水沢(conditions の「N回 盛岡 N日目」と対応を確かめた)
NAR_OI = "44"  # 大井
YAMAMOTO = "山本聡哉"  # 前方一致だと別の騎手(山本聡紀)も入るので完全一致
TATSUSHIRO = "達城龍次"
JST = timezone(timedelta(hours=9))


def _ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)


def git_head() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except Exception:  # noqa: BLE001
        return None


def is_flat(surface: str | None, conditions: str | None) -> bool:
    return surface in ("芝", "ダート") and "障害" not in (conditions or "")


def pop_band(pop) -> str:
    if not pop:
        return "不明"
    return "1〜3" if pop <= 3 else ("4〜5" if pop <= 5 else "6以下")


class Tally:
    """騎乗数・レース数・開催日数・馬の数を年ごとに数える。"""

    def __init__(self):
        self.rides = Counter()
        self.races: dict[str, set] = defaultdict(set)
        self.days: dict[str, set] = defaultdict(set)
        self.horses: dict[str, set] = defaultdict(set)

    def add(self, year: str, race_id: str, date: str, horse_id: str | None) -> None:
        self.rides[year] += 1
        self.races[year].add(race_id)
        self.days[year].add(date)
        if horse_id:
            self.horses[year].add(horse_id)

    def out(self) -> dict:
        ys = sorted(self.rides)
        allh = set().union(*self.horses.values()) if self.horses else set()
        return {"by_year": {y: {"rides": self.rides[y], "races": len(self.races[y]), "days": len(self.days[y]),
                                "horses": len(self.horses[y])} for y in ys},
                "total": {"rides": sum(self.rides.values()), "races": sum(len(v) for v in self.races.values()),
                          "days": sum(len(v) for v in self.days.values()), "horses": len(allh)}}


# ---- 2 章: 中央 ---------------------------------------------------------------------------------
def jra_rows(conn: sqlite3.Connection):
    """(race_id, date, track_code, surface, conditions, track_condition, horse_id, post_position, jockey_name, body_weight, popularity)。"""
    return conn.execute("SELECT r.race_id, r.date, r.track_code, r.surface, r.conditions, r.track_condition, e.horse_id, "
                        "e.post_position, e.jockey_name, e.body_weight, e.popularity FROM races r JOIN entries e USING(race_id)")


def lore_jra(rows, sires: dict[str, str]) -> dict:
    t9, t9s, t12, t12g, t13, t13w = Tally(), Tally(), Tally(), Tally(), Tally(), Tally()
    c9 = Counter()
    c12 = Counter()
    c13 = Counter()
    for rid, date, track, surface, cond, tc, hid, post, jname, bw, pop in rows:
        if not is_flat(surface, cond):
            continue
        y = date[:4]
        if tc in HEAVY:
            if bw is None:
                c9["heavy_no_weight"] += 1
            elif bw <= LIGHT_KG:
                t9.add(y, rid, date, hid)
                c9[f"heavy_light_{surface}"] += 1
        if (tc in HEAVY or tc == "稍重") and bw is not None and bw <= LIGHT_KG:
            t9s.add(y, rid, date, hid)
        s = sires.get(hid) if hid else None
        if s is None:
            c12["no_sire"] += 1
        elif s in SIRES:
            if tc in HEAVY:
                t12.add(y, rid, date, hid)
                c12[f"heavy_{s}_{surface}"] += 1
            elif tc == "良":
                t12g.add(y, rid, date, hid)
                c12[f"good_{s}"] += 1
        if (jname or "").startswith(NORI) and track == NAKAYAMA and post:
            if post <= 2:
                t13.add(y, rid, date, hid)
                c13[f"枠1〜2_人気{pop_band(pop)}"] += 1
            if post <= 3:
                t13w.add(y, rid, date, hid)
    return {"9_heavy_light": {**t9.out(), "detail": dict(c9)}, "9_ref_with_yayaomo": t9s.out(),
            "12_heavy_sires": {**t12.out(), "detail": dict(c12)}, "12_ref_good_same_sires": t12g.out(),
            "13_nori_inner_nakayama": {**t13.out(), "detail": dict(c13)}, "13_ref_waku1to3": t13w.out()}


# ---- 3 章: 地方 ---------------------------------------------------------------------------------
def nar_jockey_names(conn: sqlite3.Connection, prefixes: tuple[str, ...]) -> dict[str, list[str]]:
    names = [r[0] for r in conn.execute("SELECT DISTINCT jockey_name FROM entries WHERE jockey_name IS NOT NULL")]
    return {p: sorted(n for n in names if n.startswith(p)) for p in prefixes}


def lore_nar(rows, yama: set[str], tatsu: set[str]) -> dict:
    t11, base11, t14, t14b = Tally(), Tally(), Tally(), Tally()
    for rid, date, track, dist, jname, hid, pop in rows:
        y = date[:4]
        if track in NAR_TRACKS_11 and pop and pop <= 3:
            base11.add(y, rid, date, hid)
            if jname in yama:
                t11.add(y, rid, date, hid)
        if track == NAR_OI and jname in tatsu and dist:
            if dist >= 1800:
                t14.add(y, rid, date, hid)
            if dist >= 2000:
                t14b.add(y, rid, date, hid)
    return {"11_yamamoto_morioka_mizusawa_pop1to3": t11.out(), "11_ref_all_pop1to3_same_tracks": base11.out(),
            "14_tatsushiro_oi_1800plus": t14.out(), "14_ref_2000plus": t14b.out()}


def run_lore() -> dict:
    import db_window as dw
    conn = dw.load_window(*DEV)
    ex = _ro(ROOT / "keiba_extra.db")
    sires = {h: s for h, s in ex.execute("SELECT horse_id, sire_name FROM pedigree WHERE sire_name IS NOT NULL")}
    ex.close()
    jra = lore_jra(jra_rows(conn), sires)
    tc = dict(Counter(r[0] for r in conn.execute("SELECT track_condition FROM races")))
    conn.close()
    nc = _ro(ROOT / "keiba_nar.db")
    jn = nar_jockey_names(nc, ("山本聡", "達城"))
    rows = nc.execute("SELECT r.race_id, r.date, r.track_code, r.distance_m, e.jockey_name, e.horse_id, e.popularity "
                      "FROM races r JOIN entries e USING(race_id)").fetchall()
    span = nc.execute("SELECT min(date), max(date) FROM races").fetchone()
    nc.close()
    nar = lore_nar(rows, {YAMAMOTO} & set(jn["山本聡"]), {TATSUSHIRO} & set(jn["達城"]))
    out = {"commit": git_head(), "at": datetime.now(JST).isoformat(timespec="seconds"), "jra_period": DEV,
           "jra_track_condition_races": tc, "jra": jra, "nar_span": span, "nar_jockey_names": jn, "nar": nar,
           "note": "着順・払戻は読んでいない。人気は確定の人気"}
    _write("lore_counts.json", out)
    return out


# ---- 1 章: 遡及評価の件数 --------------------------------------------------------------------------
def bets_n(plan_json: str | None) -> int:
    try:
        return len(json.loads(plan_json)["bets"]) if plan_json else 0
    except (ValueError, KeyError, TypeError):
        return 0


def retro_jra(conn: sqlite3.Connection) -> dict:
    import build_site as bs
    from keiba_ai.tracking import select_predictions
    kind = "a1:general"
    bat = {r["race_id"]: r for r in select_predictions(conn, kind, None, "batch")}
    pre = {r["race_id"]: r for r in select_predictions(conn, kind, None, "pre_race")}
    auto = {r["race_id"]: r for r in select_predictions(conn, kind, None, "auto")}
    out = {}
    for name, sel in (("batch(主)", lambda rid: bat.get(rid)),
                      ("shown(副)", lambda rid: bs.pick_shown(pre.get(rid), auto.get(rid), bat.get(rid))[0])):
        c, days = Counter(), defaultdict(Counter)
        for rid in sorted(set(bat) | set(pre) | set(auto)):
            p = sel(rid)
            if p is None:
                c["no_prediction"] += 1
                continue
            v = p["verdict"] or "不明"
            has = bets_n(p["plan_json"]) > 0
            c[f"{v}・買い目{'あり' if has else 'なし'}"] += 1
            days[p["race_date"]][v] += 1
        out[name] = {"by_verdict": dict(c), "by_date": {d: dict(v) for d, v in sorted(days.items())}}
    return out


def retro_nar(today: str) -> dict:
    import site_nar
    rows, conn = site_nar._load(ROOT / "keiba_nar.db")
    c, days = Counter(), defaultdict(Counter)
    for r in rows:
        if r["race_date"] >= today:
            continue  # 今日以降は数えない
        if r["status"] not in ("ok", "ok_stale"):
            c[f"status_{r['status']}"] += 1
            continue
        jd = site_nar.judgement(r)
        if jd is None:
            c["post_hoc_or_none"] += 1
            continue
        v = jd["verdict"]
        c[f"{v}・買い目{'あり' if jd.get('bets') else 'なし'}"] += 1
        days[r["race_date"]][v] += 1
    if conn is not None:
        conn.close()
    return {"by_verdict": dict(c), "by_date": {d: dict(v) for d, v in sorted(days.items())}}


def run_retro() -> dict:
    today = datetime.now(JST).date().isoformat()
    conn = _ro(ROOT / "keiba.db")
    jra = retro_jra(conn)
    conn.close()
    out = {"commit": git_head(), "at": datetime.now(JST).isoformat(timespec="seconds"), "jra_a1": jra, "nar": retro_nar(today),
           "note": "判定と買い目の有無だけ。着順・払戻・的中は読んでいない"}
    _write("retro_counts.json", out)
    return out


def _write(name: str, obj: dict) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


def main(argv: list[str]) -> int:
    if "--retro" in argv:
        res = run_retro()
    elif "--lore" in argv:
        res = run_lore()
    else:
        print(__doc__)
        return 0
    print(json.dumps(res, ensure_ascii=False)[:3000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
