"""H115・H116(phase163 §3)の共通の部品: 対象レースの選び方、人気の版(確定 / T−10)、R、記録、守り、登録。

役割ごとの列の許可リスト(rules.ALLOWED)を通して読む。counts の経路は pre(発走前の値)と prev(前走)だけ、run の経路だけが run(着順・払戻)。
"""
from __future__ import annotations

import hashlib
import json
import platform
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from jvhist import rules as RU  # noqa: E402

JST = timezone(timedelta(hours=9))
BLOCK = ("2014-06-07", "2019-12-28")  # 過去ブロック(設計 D4。払戻率が今と同じ 2014-06-07 以降)
DEV = ("2021-01-01", "2024-12-31")
HIST_DB = ROOT / "keiba_jv_hist.db"
DEV_DB = ROOT / "keiba_jv_hist_dev.db"
JV_ODDS_DB = ROOT / "keiba_jv_odds.db"
LOG = ROOT / "reports" / "phase163_logs"
REG = LOG / "registration.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
LEDGER_REG_MARK = "phase163 過去ブロックの登録の行"
GRADED = {"A", "B", "C", "D", "F", "G", "H"}  # 重賞(G1〜G3・グレード無し重賞・J)。L・E(特別)・一般は残す
MIN_RUNNERS = 5
S1_ODDS = 1.5
T_MINUS_MIN, WINDOW_MIN = 10, 5  # H113 D2 と同じ
VERSIONS = ("final", "t10")
MODULES = ("scripts/jvhist/records.py", "scripts/jvhist/load.py", "scripts/jvhist/rules.py", "scripts/jvhist/retro_common.py",
           "scripts/jvhist/target_src.py", "scripts/h115_s1_floor.py", "scripts/h116_danger_retro.py", "scripts/h113_forward.py", "scripts/jvodds/db.py")
FIXED_FILES = ("uv.lock", "reports/phase163_past_block_design.md")
MIX_DBS = (("keiba_graded.db", ("horse_runs", "horse_runs_ext")), ("keiba_training_hist.db", None), ("keiba_extra.db", None))
JV_CACHE = Path(r"C:\ProgramData\JRA-VAN\Data Lab")


# ---- 小さな部品 ---------------------------------------------------------------------------
def sha(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


def sha_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def head() -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def dirty(paths) -> list[str]:
    out = subprocess.run(["git", "status", "--porcelain", "--", *paths], cwd=ROOT, capture_output=True, text=True).stdout
    return [ln[3:] for ln in out.splitlines() if ln.strip()]


def ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)


def ledger_has(mark: str) -> bool:
    return LEDGER.exists() and mark in LEDGER.read_text(encoding="utf-8")


def ranks_of(odds: dict[int, float]) -> dict[int, int]:
    """人気の順位(単勝の昇順、同じオッズは馬番の小さい方を上。phase116 と同じ)。"""
    return {n: i + 1 for i, (n, _) in enumerate(sorted(odds.items(), key=lambda kv: (kv[1], kv[0])))}


# ---- 対象レースと人気(counts の経路: pre・prev だけ) ------------------------------------------
def target_races(conn: sqlite3.Connection, period: tuple[str, str]) -> list[dict]:
    """平地の中央(区分 A・B でない)・重賞でない・期間内。発走前の列だけ。"""
    sql = ("SELECT race_id, date, post_time, n_runners, cond_code, grade, surface, distance, track_code, race_number FROM races "
           "WHERE date BETWEEN ? AND ? AND is_jump = 0 AND kind NOT IN ('A', 'B') ORDER BY date, race_id")
    out = []
    for rid, d, post, n, cond, grade, surf, dist, track, rn in RU.q(conn, sql, "pre", period):
        if (grade or " ").strip() in GRADED:
            continue
        out.append({"rid": rid, "date": d, "post": post, "n_runners": n, "cond": cond, "grade": (grade or "").strip(), "surface": surf,
                    "distance": dist, "track": track, "race_number": rn})
    return out


def runners_pre(conn: sqlite3.Connection, rid: str) -> dict[int, dict]:
    """馬番 → {hid, odds(確定単勝), pop(確定人気)}。取消・除外は外す。発走前の列だけ。"""
    sql = "SELECT horse_number, horse_id, win_odds, win_pop, abnormal FROM runs WHERE race_id = ?"
    out = {}
    for n, hid, odds, pop, ab in RU.q(conn, sql, "pre", (rid,)):
        if n is None or ab in ("取消", "発走除外", "競走除外"):
            continue
        out[int(n)] = {"hid": hid, "odds": odds, "pop": pop}
    return out


def final_odds(runners: dict[int, dict]) -> dict[int, float]:
    return {n: float(x["odds"]) for n, x in runners.items() if x["odds"]}


def t10_time(date: str, post: str | None) -> str | None:
    if not post:
        return None
    t = datetime.fromisoformat(f"{date}T{post}:00+09:00") - timedelta(minutes=T_MINUS_MIN)
    return t.isoformat(timespec="seconds")


def t10_odds(jv_conn: sqlite3.Connection, rid: str, date: str, post: str | None) -> tuple[dict[int, float] | None, str | None]:
    """0B41 の as_of(発走予定 − 10 分、窓 5 分)。(単勝 {馬番: 倍率}, 発表時刻)。無ければ (None, 理由)。"""
    from jvodds.db import as_of
    t = t10_time(date, post)
    if t is None:
        return None, "no_post"
    r = as_of(jv_conn, rid, t)
    if r is None:
        return None, "no_t10"
    at, rows = r
    if datetime.fromisoformat(at) < datetime.fromisoformat(t) - timedelta(minutes=WINDOW_MIN):
        return None, "t10_outside_window"
    odds = {n: float(v["win"]) for n, v in rows.items() if v.get("win") and v.get("win_flag") in ("ok", "cap")}
    return (odds or None), (None if odds else "no_t10")


def collect(conn: sqlite3.Connection, period: tuple[str, str], version: str, jv_conn: sqlite3.Connection | None = None) -> tuple[list[dict], dict]:
    """レースごとの記録(発走前の値と R だけ)。reasons = 外した理由の件数。"""
    if version not in VERSIONS:
        raise ValueError(f"版が不明: {version}")
    if version == "t10" and jv_conn is None:
        raise ValueError("t10 版は keiba_jv_odds.db の接続が要る")
    idx = RU.Index.from_db(conn, (datetime.fromisoformat(period[1]) + timedelta(days=1)).date().isoformat())
    recs, reasons = [], {"no_runners": 0, "few_runners": 0, "no_odds": 0, "no_post": 0, "no_t10": 0, "t10_outside_window": 0}
    for r in target_races(conn, period):
        runners = runners_pre(conn, r["rid"])
        if not runners:
            reasons["no_runners"] += 1
            continue
        if version == "final":
            odds = final_odds(runners)
            why = None if odds else "no_odds"
        else:
            odds, why = t10_odds(jv_conn, r["rid"], r["date"], r["post"])
            if odds:
                odds = {n: v for n, v in odds.items() if n in runners}
        if why:
            reasons[why] += 1
            continue
        if len(odds) < MIN_RUNNERS:
            reasons["few_runners"] += 1
            continue
        ranks = ranks_of(odds)
        flags = {n: idx.r_flags(runners[n]["hid"], r["date"]) for n in odds}
        top = min(odds.items(), key=lambda kv: (kv[1], kv[0]))
        recs.append({"rid": r["rid"], "date": r["date"], "post": r["post"], "cond": r["cond"], "surface": r["surface"], "distance": r["distance"],
                     "n": len(odds), "version": version, "odds": {str(n): odds[n] for n in sorted(odds)},
                     "hid": {str(n): runners[n]["hid"] for n in sorted(odds)}, "ranks": {str(n): ranks[n] for n in sorted(odds)},
                     "R": {str(n): flags[n] for n in sorted(odds)}, "rsum": {str(n): RU.r_sum(flags[n]) for n in sorted(odds)},
                     "s1": bool(top[1] < S1_ODDS), "s1_num": top[0] if top[1] < S1_ODDS else None})
    return recs, reasons


def dumps_records(recs: list[dict]) -> bytes:
    return "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in recs).encode("utf-8")


def by_year(recs: list[dict], key) -> dict:
    out: dict = {}
    for r in recs:
        y = out.setdefault(r["date"][:4], {})
        for k, v in key(r).items():
            y[k] = y.get(k, 0) + v
    return out


# ---- run の経路(着順・払戻) ----------------------------------------------------------------
def finish_map(conn: sqlite3.Connection, rid: str) -> dict[str, int | None]:
    """horse_id → 確定着順(走っていない・中止は None)。run だけが呼ぶ。"""
    sql = "SELECT horse_id, finish, abnormal FROM runs WHERE race_id = ?"
    return {hid: (fin if fin and ab in (None, "降着", "再騎乗") else None) for hid, fin, ab in RU.q(conn, sql, "run", (rid,))}


def payouts_of(conn: sqlite3.Connection, rid: str, which: str = "複勝") -> tuple[dict[str, int], bool]:
    """(組 → 円, 払戻の行があるか)。run だけが呼ぶ。"""
    rows = RU.q(conn, "SELECT combination, payout_yen FROM payouts WHERE race_id = ? AND bet_type = ?", "run", (rid, which))
    head_ = RU.q(conn, "SELECT race_id FROM payout_heads WHERE race_id = ?", "run", (rid,))
    return {c: int(y or 0) for c, y in rows}, bool(head_)


def payout_rows(conn: sqlite3.Connection, recs: list[dict], marks_key: str, which: str = "複勝", unit: int = 100) -> tuple[list, dict]:
    """(開催日, 人気, 投じた円, 払戻の円)。走らなかった馬(着順なし)は返還 = 買わなかった扱い。払戻の行が無いレースは除外して数える。"""
    rows, st = [], {"bets": 0, "refunded": 0, "no_result": 0, "no_payout_row": 0}
    for r in recs:
        marks = r.get(marks_key) or []
        if not marks:
            continue
        pay, has = payouts_of(conn, r["rid"], which)
        fin = finish_map(conn, r["rid"])
        if not has:
            st["no_payout_row"] += len(marks)
            continue
        for n in marks:
            hid = r["hid"][str(n)]
            if hid not in fin or fin[hid] is None:
                st["refunded"] += 1
                continue
            st["bets"] += 1
            rows.append((r["date"], r["ranks"][str(n)], float(unit), float(pay.get(str(n), 0)) * unit / 100.0))
    return rows, st


# ---- 混入の列挙と登録(設計 D2 (a)・§5-4) -------------------------------------------------------
def mix_list(block: tuple[str, str] = BLOCK, dbs=MIX_DBS) -> dict:
    """手元の DB にあるブロックの期間の中央の race_id を列挙する(race_id の一覧だけ。結果の列は読まない)。"""
    y0, y1 = block[0][:4], block[1][:4]
    found: dict[str, set[str]] = {}
    for name, tables in dbs:
        p = ROOT / name
        if not p.exists():
            found[name] = set()
            continue
        c = ro(p)
        ts = tables or [t for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        ids: set[str] = set()
        for t in ts:
            cols = [r[1] for r in c.execute(f"PRAGMA table_info({t})")]
            if "race_id" not in cols:
                continue
            date_col = "date" if "date" in cols else ("race_date" if "race_date" in cols else None)
            if date_col:
                rows = c.execute(f"SELECT DISTINCT race_id FROM {t} WHERE {date_col} BETWEEN ? AND ?", block).fetchall()
            else:
                rows = c.execute(f"SELECT DISTINCT race_id FROM {t} WHERE substr(race_id, 1, 4) BETWEEN ? AND ?", (y0, y1)).fetchall()
            ids |= {str(r[0]) for r in rows if r[0] and len(str(r[0])) == 12 and str(r[0])[4:6] <= "10"}
        c.close()
        found[name] = ids
    allids = sorted(set().union(*found.values())) if found else []
    return {"block": list(block), "by_db": {k: len(v) for k, v in found.items()}, "race_ids": allids, "n": len(allids),
            "sha": sha_bytes("\n".join(allids).encode())}


def jv_cache_listing(block: tuple[str, str] = BLOCK) -> dict:
    """JV-Link の保存先に、ブロックの期間の RACE のファイルが無いことを確かめる(一覧だけ)。"""
    if not JV_CACHE.exists():
        return {"path": str(JV_CACHE), "exists": False, "files_in_block_years": []}
    years = {str(y) for y in range(int(block[0][:4]), int(block[1][:4]) + 1)}
    hits = sorted(p.name for p in JV_CACHE.rglob("*") if p.is_file() and p.name.upper().startswith("RA") and any(y in p.name for y in years))
    return {"path": str(JV_CACHE), "exists": True, "files_in_block_years": hits[:50], "n": len(hits)}


def pins() -> dict[str, str | None]:
    return {m: sha(ROOT / m) for m in MODULES}


def verify_pins(reg: dict) -> list[str]:
    bad = [m for m, h in reg["modules"].items() if sha(ROOT / m) != h] + [f for f, h in reg["fixed_files"].items() if sha(ROOT / f) != h]
    if platform.python_version() != reg["python"]:
        bad.append(f"python {platform.python_version()} != {reg['python']}")
    return bad


def register(version: str, spec: dict, now=lambda: datetime.now(JST)) -> dict:
    """登録(1 回)。取得の前に行う: HEAD・定義と R の実装の sha・混入の一覧の sha・版。ユーザーの承認「登録する」の後だけ呼ぶ。"""
    if REG.exists():
        raise SystemExit(f"{REG.name} があるので止める(登録は 1 回)")
    if version not in VERSIONS:
        raise SystemExit(f"版が不明: {version}")
    if HIST_DB.exists():
        raise SystemExit(f"{HIST_DB.name} が既にある(登録の前にブロックの期間の物は取らない)")
    d = dirty(list(MODULES) + list(FIXED_FILES))
    if d:
        raise SystemExit(f"未コミットの変更がある: {d}")
    from jvhist import target_src as TS
    free = TS.snapshot_free()
    if free:
        raise SystemExit("写しの置き場が空でない: " + "、".join(free))
    mix = mix_list()
    reg = {"note": "phase163 過去ブロック(中央 2014-06-07〜2019-12-28)の H115・H116 の登録。この後に変えない",
           "registered_at": now().isoformat(timespec="seconds"), "head": head(), "python": platform.python_version(),
           "block": list(BLOCK), "version": version, "modules": pins(), "fixed_files": {f: sha(ROOT / f) for f in FIXED_FILES},
           "mix": {k: v for k, v in mix.items() if k != "race_ids"}, "jv_cache": jv_cache_listing(), "spec": spec}
    LOG.mkdir(parents=True, exist_ok=True)
    (LOG / "mix_race_ids.txt").write_text("\n".join(mix["race_ids"]) + ("\n" if mix["race_ids"] else ""), encoding="utf-8")
    REG.write_text(json.dumps(reg, ensure_ascii=False, indent=1), encoding="utf-8")
    # 設計 §8 D13: 登録の直後に 2012〜2019 の SR/SU/SH を開かずに写し、sha256 とサイズだけを登録に書く。main はこの写しからだけ
    reg["target_snapshot"] = TS.snapshot()
    REG.write_text(json.dumps(reg, ensure_ascii=False, indent=1), encoding="utf-8")
    return reg


def load_registration() -> dict:
    if not REG.exists():
        raise SystemExit(f"{REG.name} が無い(登録の前)")
    return json.loads(REG.read_text(encoding="utf-8"))
