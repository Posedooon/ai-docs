"""phase160 中央の「固い」: 初出走馬の多い未勝利戦の、既走の上位人気の複勝(H113)の前向きの記録(reports/phase160_fresh_maiden_forward_design.md)。読み取りのみ・ネットワークなし。

使い方:
  python scripts/h113_forward.py dev-counts   開発の期間(2021〜2024、確定人気の代わり)の件数だけ。閾値と要る頭数を決める材料(着順・払戻は読まない)
  python scripts/h113_forward.py dev-t10-counts   同じ期間を Forward と同じ式(0B41 の T−10、phase146 の予定の発走の表)で数える。件数だけ
  python scripts/h113_forward.py dry-counts --from D --to D   登録の前の試し(0B41 の T−10 で印を作る。件数だけ。ファイルは書かない)
  python scripts/h113_forward.py register     登録(1 回)。翌日から。ANCHOR の記録の sha と読み込んだモジュールの sha256 を固定
  python scripts/h113_forward.py verify       固定の対象が今と同じか
  python scripts/h113_forward.py counts       終わった月の発走前の記録を月ごとのファイルに固める(1 回ずつ)+ 件数だけ
  python scripts/h113_forward.py rebase       共有のコードが変わったとき: ANCHOR と最後の月を今のコードで作り直し、完全に一致すれば新しい固定で続ける
  python scripts/h113_forward.py look         確認(1 回)。終わりの日の後、かつ台帳に開始の行があるとき

- 対象: 中央の平地の未勝利戦(新馬を除く)。発走前 = 0B41 の中間オッズの as_of(予定の発走 − 10 分、窓 5 分。phase146 と同じ式)。
  予定の発走は keiba.db の page_cache の結果ページの「HH:MM発走」だけから読む(phase146 post-times と同じ)。
- 初出走 = keiba_hist.db・keiba.db・keiba_nar.db のどれにも、その日より前の出走(着順か確定単勝のある行)が無い馬。
- 印 = 初出走馬の頭数の割合(生きている馬のうち)が share_min(1/4)以上のレースの、T−10 の単勝の人気 1〜3 の既走馬。対照 = 割合が 1/4 未満の未勝利戦の同じ馬。
- 主 = 印の複勝(100 円ずつ、T−10 の後の取消は返還)の回収率と、印 − 対照の差。開催日のブロックのブートストラップ。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import sqlite3
import subprocess
import sys
from datetime import date as _date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from jvodds import db as jdb  # noqa: E402

JST = timezone(timedelta(hours=9))
LOG = ROOT / "reports" / "phase160_logs"
REG_PATH = ROOT / "reports" / "h113_registration.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
LEDGER_MARK = "phase160 H113 look の開始の行"
MAIN_DB, HIST_DB, NAR_DB, T3_DB = ROOT / "keiba.db", ROOT / "keiba_hist.db", ROOT / "keiba_nar.db", ROOT / "keiba_odds.db"
ANCHOR = ("2026-10-03", "2026-10-26")  # 登録の前の試し(rebase の照合。件数だけ。0B41 段 1 の最後の日まで)
FIXED_FILES = ("uv.lock",)
JRA_TRACKS = {f"{i:02d}" for i in range(1, 11)}
POST_RE = re.compile(r"(\d{1,2}):(\d{2})発走")
ALIVE_FLAGS = ("ok", "cap")
INGEST_LAG_DAYS = 3
DEV = ("2021-01-01", "2024-12-31")
JV_LOCK = ROOT / "data" / "raw" / "jravan" / "jvlink.lock"  # scripts/jvodds/fetch.py の LOCK と同じ
JV_TASKS = ("keiba_jv_odds_weekly", "keiba_jv_odds_backfill")  # 0B41 を書く Windows のタスク(動いていれば開かない)
SPEC = {"share_min": 0.25, "share_strict": 1 / 3, "top_k": 3, "min_alive": 8, "window_minutes": 5, "t_minus": 10,
        "n_target": 250, "max_months": 18, "n_boot": 10_000, "seed": 0, "unit_yen": 100,
        "max_missing_share": 0.05,  # 月の未勝利戦のうち予定の発走・T−10 が欠けた割合がこれを超えたら固めない(reviewer 4)
        "max_no_payout_share": 0.01,  # look で、走ったのに複勝の払戻の行が無い印の割合がこれを超えたら止める(reviewer 3)
        "main": "印(初出走馬の頭数の割合 ≥ 1/4 の未勝利戦の既走の T−10 人気 1〜3)の複勝の回収率の点と、印 − 対照(割合 < 1/4)の差。開催日のブロックのブートストラップ 95%",
        "keep_rule": "残すのは、印の回収率の点 ≥ 1.00 かつ 差の 95% 区間の下限 > 0 の両方のときだけ。届かなければ「今回のデータからは差を確認できない」",
        "secondary": "割合 ≥ 1/3 の版、人気 1・2・3 ごと、単勝、T3(JRA 公式の T−10)で人気を作り直したときの印の一致(件数)。票の割合は記録だけ。副から新しい仮説は立てない"}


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


def add_months(d: _date, months: int) -> _date:
    y, m = d.year, d.month + months
    y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
    last = (_date(y + (m // 12), m % 12 + 1, 1) - timedelta(days=1)).day
    return _date(y, m, min(d.day, last))


def month_periods(start: str, end: str) -> list[tuple[str, tuple[str, str]]]:
    out, d = [], _date.fromisoformat(start)
    while d.isoformat() <= end:
        first = d.replace(day=1)
        last = min(add_months(first, 1) - timedelta(days=1), _date.fromisoformat(end))
        out.append((first.strftime("%Y-%m"), (max(d, first).isoformat(), last.isoformat())))
        d = add_months(first, 1)
    return out


def ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)


def check_jv_free() -> None:
    """0B41 の取得(週次・一括)が動いていれば keiba_jv_odds.db を開かない(mode=ro でも取得が locked で落ちた記録がある。reviewer 1)。"""
    if JV_LOCK.exists():
        raise SystemExit(f"JV-Link の lock がある({JV_LOCK})。取得中なので keiba_jv_odds.db は開かない")
    if sys.platform == "win32":
        for t in JV_TASKS:
            r = subprocess.run(["schtasks", "/Query", "/TN", t, "/FO", "CSV", "/NH"], capture_output=True, text=True)
            if r.returncode == 0 and "Running" in r.stdout:
                raise SystemExit(f"Windows のタスク {t} が動いている。終わってから")


def is_maiden(conditions: str | None, race_name: str | None, surface: str | None) -> bool:
    c, n = conditions or "", race_name or ""
    return surface in ("芝", "ダート") and "未勝利" in c and "新馬" not in c and "新馬" not in n


def parse_post(content: str | None) -> tuple[str | None, int]:
    """結果ページから「HH:MM発走」だけを読む。(最初の時刻, 異なる時刻の数)。phase146 と同じ。"""
    if not content:
        return None, 0
    vals = ["%02d:%s" % (int(h), m) for h, m in POST_RE.findall(content)]
    return (vals[0], len(set(vals))) if vals else (None, 0)


def alive_odds(horses: dict) -> dict[int, float]:
    return {int(n): float(h["win"]) for n, h in horses.items() if h.get("win_flag") in ALIVE_FLAGS and h.get("win") is not None and h["win"] > 0}


def ranks_of(odds: dict[int, float]) -> dict[int, int]:
    """T−10 の単勝の人気(1 始まり)。同じオッズは馬番の小さい方が上。"""
    return {n: i + 1 for i, n in enumerate(sorted(odds, key=lambda n: (odds[n], n)))}


def group_of(share: float, share_min: float = SPEC["share_min"]) -> str:
    return "high" if share >= share_min else "low"


def marks_of(odds: dict[int, float], first: set[int], top_k: int = SPEC["top_k"]) -> list[int]:
    """既走の上位人気(人気 1〜top_k のうち初出走でない馬)。"""
    rk = ranks_of(odds)
    return sorted(n for n, k in rk.items() if k <= top_k and n not in first)


# ---- 発走前の記録(結果を読まない) ----------------------------------------------------------
def maiden_races(conn: sqlite3.Connection, lo: str, hi: str) -> dict[str, dict]:
    out = {}
    for rid, d, surf, name, cond in conn.execute("SELECT race_id, date, surface, race_name, conditions FROM races WHERE date BETWEEN ? AND ?", (lo, hi)):
        if len(rid) == 12 and rid[4:6] in JRA_TRACKS and is_maiden(cond, name, surf):
            out[rid] = {"rid": rid, "date": d, "runners": {}}
    for rid in out:
        for hid, num in conn.execute("SELECT horse_id, horse_number FROM entries WHERE race_id=?", (rid,)):
            if num:
                out[rid]["runners"][int(num)] = hid
    return out


def post_times(conn: sqlite3.Connection, rids: list[str]) -> dict[str, tuple[str | None, int]]:
    out = {}
    for rid in rids:
        row = conn.execute("SELECT content FROM page_cache WHERE cache_key LIKE ? LIMIT 1", (f"%race/result.html%race_id={rid}%",)).fetchone()
        out[rid] = parse_post(row[0]) if row else (None, 0)
    return out


def prior_start_set(horse_ids: set[str], before: str, dbs=(HIST_DB, MAIN_DB, NAR_DB)) -> dict[str, str]:
    """馬 → その日より前の最後の出走日(着順か確定単勝のある行だけ。特徴として読む)。無い馬は入らない。"""
    out: dict[str, str] = {}
    ids = sorted(h for h in horse_ids if h)
    for db in dbs:
        if not db.exists():
            continue
        conn = ro(db)
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            q = (f"SELECT e.horse_id, max(r.date) FROM entries e JOIN races r ON r.race_id=e.race_id WHERE e.horse_id IN ({','.join('?' * len(chunk))}) "
                 "AND r.date < ? AND (e.finish_position IS NOT NULL OR e.win_odds IS NOT NULL) GROUP BY e.horse_id")
            for hid, d in conn.execute(q, (*chunk, before)):
                if d and (hid not in out or d > out[hid]):
                    out[hid] = d
        conn.close()
    return out


def t3_odds(rid: str) -> dict[int, float] | None:
    """副: T3(JRA 公式の T−10)の単勝。無ければ None。"""
    if not T3_DB.exists():
        return None
    conn = ro(T3_DB)
    row = conn.execute("SELECT odds_as_of FROM odds_capture_runs WHERE race_id=? AND target_label='T-10' AND odds_as_of IS NOT NULL", (rid,)).fetchone()
    if not row:
        conn.close()
        return None
    out = {int(n): float(o) for n, o in conn.execute("SELECT horse_number, odds_low FROM odds_capture_quotes WHERE race_id=? AND target_label='T-10' "
                                                      "AND bet_type='win' AND odds_low IS NOT NULL AND is_scratched_display=0", (rid,))}
    conn.close()
    return out or None


def maiden_races_dev(lo: str, hi: str) -> dict[str, dict]:
    """開発の期間(keiba_hist + keiba.db)の未勝利戦と出走表の horse_id(着順・オッズの列は写さない)。"""
    from db_window import load_window  # noqa: E402
    conn = load_window(lo, hi, tables={"races": "race_id, date, surface, race_name, conditions", "entries": "race_id, horse_id, horse_number"})
    out = maiden_races(conn, lo, hi)
    conn.close()
    return out


def collect(period: tuple[str, str], with_t3: bool = True, dev_posts: dict | None = None) -> tuple[list[dict], dict]:
    """期間の未勝利戦の発走前の記録(着順・払戻は読まない)。理由ごとの除外の数も返す。
    dev_posts = 開発の期間の予定の発走の表(phase146 post_times.json の races)。与えたときは keiba_hist も読む。"""
    lo, hi = period
    if dev_posts is not None:
        races = maiden_races_dev(lo, hi)
        posts = {rid: ((dev_posts.get(rid) or {}).get("post"), (dev_posts.get(rid) or {}).get("n", 0)) for rid in races}
    else:
        main = ro(MAIN_DB)
        races = maiden_races(main, lo, hi)
        posts = post_times(main, sorted(races))
        main.close()
    recs, reasons = [], {"no_post": 0, "post_ambiguous": 0, "no_t10": 0, "few_alive": 0, "no_hid": 0}
    check_jv_free()
    jv = jdb.connect_ro()
    by_day: dict[str, list[dict]] = {}
    for rid in sorted(races):
        by_day.setdefault(races[rid]["date"], []).append(races[rid])
    for day in sorted(by_day):
        rs = by_day[day]
        prior = prior_start_set({h for r in rs for h in r["runners"].values()}, day)
        for r in rs:
            post, n_post = posts[r["rid"]]
            if post is None:
                reasons["no_post"] += 1
                continue
            if n_post != 1:
                reasons["post_ambiguous"] += 1
                continue
            t = datetime.fromisoformat(f"{day}T{post}:00").replace(tzinfo=JST) - timedelta(minutes=SPEC["t_minus"])
            snap = jdb.as_of(jv, r["rid"], t.isoformat(timespec="seconds"))
            if snap is None or datetime.fromisoformat(snap[0]) < t - timedelta(minutes=SPEC["window_minutes"]):
                reasons["no_t10"] += 1
                continue
            odds = alive_odds(snap[1])
            if len(odds) < SPEC["min_alive"]:
                reasons["few_alive"] += 1
                continue
            if any(not r["runners"].get(n) for n in odds):
                reasons["no_hid"] += 1  # 生きている馬に出走表の horse_id が無い → 初出走の判定ができないので除外(reviewer 2)
                continue
            first = {n for n in odds if r["runners"][n] not in prior}
            share = len(first) / len(odds)
            inv = {n: 1.0 / o for n, o in odds.items()}
            mass = sum(inv[n] for n in first) / sum(inv.values())  # 初出走馬の T−10 の票の割合(記述・副)
            rk = ranks_of(odds)
            rec = {"rid": r["rid"], "date": day, "post": post, "t10_at": snap[0], "n_alive": len(odds), "n_first": len(first),
                   "share": round(share, 4), "first_mass": round(mass, 4), "group": group_of(share), "strict": share >= SPEC["share_strict"],
                   "odds": {str(n): odds[n] for n in sorted(odds)}, "first": sorted(first), "ranks": {str(n): rk[n] for n in sorted(rk)},
                   "marks": marks_of(odds, first)}
            if with_t3:
                t3 = t3_odds(r["rid"])
                rec["t3_marks"] = marks_of(t3, first) if t3 else None
            recs.append(rec)
    jv.close()
    return recs, reasons


def dev_t10_counts(period: tuple[str, str] = DEV) -> dict:
    """開発の期間を Forward と同じ式(0B41 の T−10)で数える。件数だけ(着順・払戻は読まない)。閾値と要る頭数の材料。"""
    table = json.loads((ROOT / "reports" / "phase146_logs" / "post_times.json").read_text(encoding="utf-8"))["races"]
    recs, reasons = collect(period, with_t3=False, dev_posts=table)
    share_bins = {"ge_1_2": 0.5, "ge_1_3": 1 / 3, "ge_1_4": 0.25, "ge_1_5": 0.2}
    mass_bins = {"mass_ge_0.30": 0.30, "mass_ge_0.20": 0.20, "mass_ge_0.15": 0.15, "mass_ge_0.10": 0.10}
    out: dict = {"period": list(period), "reasons": reasons, "by_year": {}, "months_ge_1_4": {}}
    for r in recs:
        y = out["by_year"].setdefault(r["date"][:4], {"races": 0, "marks_all": 0, **{f"{k}_races": 0 for k in list(share_bins) + list(mass_bins)},
                                                       **{f"{k}_marks": 0 for k in list(share_bins) + list(mass_bins)}})
        y["races"] += 1
        y["marks_all"] += len(r["marks"])
        for k, v in share_bins.items():
            if r["share"] >= v:
                y[f"{k}_races"] += 1
                y[f"{k}_marks"] += len(r["marks"])
        for k, v in mass_bins.items():
            if r["first_mass"] >= v:
                y[f"{k}_races"] += 1
                y[f"{k}_marks"] += len(r["marks"])
        if r["share"] >= 0.25:
            m = out["months_ge_1_4"].setdefault(r["date"][:7], {"races": 0, "marks": 0, "days": set()})
            m["races"] += 1
            m["marks"] += len(r["marks"])
            m["days"].add(r["date"])
    for m in out["months_ge_1_4"].values():
        m["days"] = len(m["days"])
    out["note"] = "件数だけ(T−10 の人気で印。着順・払戻は読まない。オッズの値は出していない)"
    return out


def missing_share(recs: list[dict], reasons: dict) -> float:
    """未勝利戦のうち、予定の発走か T−10 が欠けた割合(few_alive・no_hid は欠けではない)。"""
    total = len(recs) + sum(reasons.values())
    return (reasons["no_post"] + reasons["post_ambiguous"] + reasons["no_t10"]) / total if total else 0.0


def tally(recs: list[dict], reasons: dict) -> dict:
    g = {"high": [r for r in recs if r["group"] == "high"], "low": [r for r in recs if r["group"] == "low"]}
    return {"races": len(recs), "missing_share": round(missing_share(recs, reasons), 4),
            "high_races": len(g["high"]), "low_races": len(g["low"]), "strict_races": sum(r["strict"] for r in recs),
            "high_marks": sum(len(r["marks"]) for r in g["high"]), "low_marks": sum(len(r["marks"]) for r in g["low"]),
            "strict_marks": sum(len(r["marks"]) for r in recs if r["strict"]), "t3_available": sum(1 for r in recs if r.get("t3_marks")),
            "reasons": reasons}


def dumps_records(recs: list[dict]) -> bytes:
    return ("".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in recs)).encode("utf-8")


def jv_coverage(period: tuple[str, str]) -> dict:
    """0B41 の週次が期間の中央のレースを取り終えているか(fetch_log の ok と races の数。値は読まない)。"""
    main = ro(MAIN_DB)
    rids = [r for (r,) in main.execute("SELECT race_id FROM races WHERE date BETWEEN ? AND ?", period) if len(r) == 12 and r[4:6] in JRA_TRACKS]
    main.close()
    check_jv_free()
    jv = jdb.connect_ro()
    ok = {r for (r,) in jv.execute("SELECT DISTINCT race_id FROM fetch_log WHERE ok=1")}
    jv.close()
    missing = [r for r in rids if r not in ok]
    return {"races": len(rids), "fetched": len(rids) - len(missing), "missing": len(missing)}


# ---- 開発の期間の件数(確定人気の代わり。着順・払戻は読まない) ----------------------------------
def dev_counts(period: tuple[str, str] = DEV) -> dict:
    from db_window import load_window  # noqa: E402  (scripts/)
    conn = load_window("2020-01-01", period[1], tables={"races": "race_id, date, surface, race_name, conditions",
                                                         "entries": "race_id, horse_id, horse_number, finish_position, win_odds, popularity"})
    dates = {rid: d for rid, d in conn.execute("SELECT race_id, date FROM races")}
    hist: dict[str, list[str]] = {}
    for rid, hid, fin, odds in conn.execute("SELECT race_id, horse_id, finish_position, win_odds FROM entries"):
        if hid and (fin is not None or odds is not None):
            hist.setdefault(hid, []).append(dates[rid])
    bins = {"ge_1_2": 0.5, "ge_1_3": 1 / 3, "ge_1_4": 0.25}
    out: dict = {"period": list(period), "by_year": {}, "months_ge_1_3": {}}
    for rid, d, surf, name, cond in conn.execute("SELECT race_id, date, surface, race_name, conditions FROM races WHERE date BETWEEN ? AND ?", period):
        if not (len(rid) == 12 and rid[4:6] in JRA_TRACKS and is_maiden(cond, name, surf)):
            continue
        runners = [(hid, pop) for hid, pop in conn.execute("SELECT horse_id, popularity FROM entries WHERE race_id=? AND popularity IS NOT NULL", (rid,))]
        if len(runners) < SPEC["min_alive"]:
            continue
        first = {hid for hid, _p in runners if not any(x < d for x in hist.get(hid, []))}
        share = len(first) / len(runners)
        marks = sum(1 for hid, pop in runners if pop <= SPEC["top_k"] and hid not in first)
        y = out["by_year"].setdefault(d[:4], {"maiden_races": 0, "runners": 0, "first": 0, "low_races": 0, "low_marks": 0,
                                               **{f"{k}_races": 0 for k in bins}, **{f"{k}_marks": 0 for k in bins}})
        y["maiden_races"] += 1
        y["runners"] += len(runners)
        y["first"] += len(first)
        for k, v in bins.items():
            if share >= v:
                y[f"{k}_races"] += 1
                y[f"{k}_marks"] += marks
        if share < SPEC["share_min"]:
            y["low_races"] += 1
            y["low_marks"] += marks
        else:
            m = out["months_ge_1_3"].setdefault(d[:7], {"races": 0, "marks": 0})
            m["races"] += 1
            m["marks"] += marks
    conn.close()
    out["note"] = "件数だけ(確定人気で代用。着順・払戻・オッズの値は出していない)。初出走 = 2020-01-05 以降の中央の出走が無い馬(地方の歴は 2023-10 より前は照合できない)"
    return out


# ---- 固定・登録・counts ----------------------------------------------------------------------
def pins() -> dict[str, str]:
    out = {}
    for mod in list(sys.modules.values()):
        f = getattr(mod, "__file__", None)
        if not f:
            continue
        try:
            rel = Path(f).resolve().relative_to(ROOT).as_posix()
        except ValueError:
            continue
        if rel.endswith(".py") and rel.startswith(("src/keiba_ai/", "scripts/")):
            out[rel] = sha(ROOT / rel)
    return dict(sorted(out.items()))


def _rebases() -> list[Path]:
    return sorted(REG_PATH.parent.glob("h113_rebase_*.json"), key=lambda p: int(p.stem.rsplit("_", 1)[1]))


def current_pins() -> dict:
    reg = json.loads(REG_PATH.read_text(encoding="utf-8"))
    rb = _rebases()
    cur = json.loads(rb[-1].read_text(encoding="utf-8")) if rb else reg
    return {"modules": cur["modules"], "fixed_files": cur["fixed_files"], "python": cur["python"]}


def verify() -> list[str]:
    p = current_pins()
    bad = [m for m, h in p["modules"].items() if sha(ROOT / m) != h] + [f for f, h in p["fixed_files"].items() if sha(ROOT / f) != h]
    if platform.python_version() != p["python"]:
        bad.append(f"python {platform.python_version()} != {p['python']}")
    return bad


def _record(period) -> tuple[list[dict], dict, str]:
    recs, reasons = collect(period)
    return recs, reasons, sha_bytes(dumps_records(recs))


def register(now=lambda: datetime.now(JST)) -> dict:
    if REG_PATH.exists():
        raise SystemExit(f"{REG_PATH.name} があるので止める(登録は 1 回)")
    recs, reasons, anchor_sha = _record(ANCHOR)
    mods = pins()
    d = dirty(list(mods) + list(FIXED_FILES))
    if d:
        raise SystemExit(f"未コミットの変更がある: {d}")
    start = now().date() + timedelta(days=1)
    reg = {"note": "phase160 H113 の前向きの記録の登録。この後に変えない(変えるなら設計の変更としてユーザーの承認と台帳の行)",
           "registered_at": now().isoformat(timespec="seconds"), "head": head(), "python": platform.python_version(),
           "modules": mods, "fixed_files": {f: sha(ROOT / f) for f in FIXED_FILES},
           "anchor": {"period": list(ANCHOR), "sha": anchor_sha, **tally(recs, reasons)},
           "spec": {**SPEC, "start": start.isoformat(), "max_end": (add_months(start, SPEC["max_months"]) - timedelta(days=1)).isoformat()}}
    REG_PATH.write_text(json.dumps(reg, ensure_ascii=False, indent=1), encoding="utf-8")
    return reg


def _load() -> dict:
    if not REG_PATH.exists():
        raise SystemExit("登録が無い(register を先に)")
    bad = verify()
    if bad:
        raise SystemExit(f"固定の対象が変わっている(止める。rebase で続けられるか確かめる): {bad}")
    return json.loads(REG_PATH.read_text(encoding="utf-8"))


def _manifest() -> dict:
    p = LOG / "records_manifest.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"months": {}, "end": None}


def _save_manifest(man: dict) -> None:
    LOG.mkdir(parents=True, exist_ok=True)
    (LOG / "records_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")


def _read_month(m: str, man: dict) -> list[dict]:
    b = (LOG / f"records_{m}.jsonl").read_bytes()
    if sha_bytes(b) != man["months"][m]["sha"]:
        raise SystemExit(f"records_{m}.jsonl の sha が manifest と違う(止める)")
    return [json.loads(x) for x in b.decode("utf-8").splitlines() if x.strip()]


def run_counts(dry: tuple[str, str] | None = None, now=lambda: datetime.now(JST)) -> dict:
    today = now().date()
    if dry:
        if dry[1] >= today.isoformat():
            raise SystemExit("試しは昨日までの日だけ")
        if REG_PATH.exists() and dry[1] >= json.loads(REG_PATH.read_text(encoding="utf-8"))["spec"]["start"]:
            raise SystemExit("試しの期間が登録の期間に重なる")
        recs, reasons, s = _record(dry)
        return {"period": list(dry), "dry": True, "records_sha": s, **tally(recs, reasons), "jv": jv_coverage(dry), "note": "件数だけ(登録の前の試し)"}
    reg = _load()
    man = _manifest()
    for m in man["months"]:
        _read_month(m, man)
    main = ro(MAIN_DB)
    ingested = main.execute("SELECT max(date) FROM races").fetchone()[0] or ""
    main.close()
    cum = sum(v["high_marks"] for v in man["months"].values())
    made, waiting = [], {}
    for m, (lo, hi) in month_periods(reg["spec"]["start"], reg["spec"]["max_end"]):
        if man.get("end"):
            break
        if m in man["months"]:
            continue
        if (LOG / f"records_{m}.jsonl").exists():
            raise SystemExit(f"records_{m}.jsonl が manifest に無い(止める。手で確かめる)")
        if _date.fromisoformat(hi) + timedelta(days=INGEST_LAG_DAYS) > today or ingested < hi:
            break
        cov = jv_coverage((lo, hi))
        if cov["missing"]:
            waiting[m] = {"jv": cov}  # 0B41 の週次が追いついていない月は固めない(次の counts で)
            break
        recs, reasons, s = _record((lo, hi))
        if missing_share(recs, reasons) > SPEC["max_missing_share"]:
            waiting[m] = {"jv": cov, "missing_share": round(missing_share(recs, reasons), 4), "reasons": reasons,
                          "note": "予定の発走か T−10 の欠けが多いので固めない。結果ページの取り込みを確かめてから(残るなら設計の変更として相談)"}
            break
        LOG.mkdir(parents=True, exist_ok=True)
        (LOG / f"records_{m}.jsonl").write_bytes(dumps_records(recs))
        man["months"][m] = {"period": [lo, hi], "sha": s, "made_at": now().isoformat(timespec="seconds"), "head": head(), "jv": cov, **tally(recs, reasons)}
        cum += man["months"][m]["high_marks"]
        if cum >= SPEC["n_target"] or hi == reg["spec"]["max_end"]:
            man["end"] = hi
        _save_manifest(man)
        made.append(m)
    out = {"made_at": now().isoformat(timespec="seconds"), "recorded_now": made, "waiting_for_jv": waiting, "high_marks_total": cum,
           "n_target": SPEC["n_target"], "end": man.get("end"),
           "months": {m: {k: v[k] for k in ("sha", "races", "high_races", "low_races", "high_marks", "low_marks", "reasons")} for m, v in man["months"].items()},
           "note": "件数だけ。着順・払戻の値は出していない"}
    LOG.mkdir(parents=True, exist_ok=True)
    (LOG / f"counts_{now():%Y%m%d}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def rebase(now=lambda: datetime.now(JST)) -> dict:
    reg = json.loads(REG_PATH.read_text(encoding="utf-8"))
    bad = verify()
    if not bad:
        raise SystemExit("食い違いが無い")
    if dirty([m for m in bad if not m.startswith("python ")]):
        raise SystemExit("未コミットの変更がある")
    man = _manifest()
    checks = {"anchor": (tuple(reg["anchor"]["period"]), reg["anchor"]["sha"])}
    if man["months"]:
        last = sorted(man["months"])[-1]
        checks[last] = (tuple(man["months"][last]["period"]), man["months"][last]["sha"])
    got = {k: _record(period)[2] for k, (period, _s) in checks.items()}
    mismatch = [k for k, (_p, s) in checks.items() if got[k] != s]
    if mismatch:
        raise SystemExit(f"作り直した記録が一致しない: {mismatch}(止まったまま。設計の変更として扱う)")
    n = len(_rebases()) + 1
    out = {"rebased_at": now().isoformat(timespec="seconds"), "head": head(), "python": platform.python_version(), "reason": bad,
           "checked": {k: s for k, (_p, s) in checks.items()}, "modules": pins(), "fixed_files": {f: sha(ROOT / f) for f in FIXED_FILES}}
    (REG_PATH.parent / f"h113_rebase_{n}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


# ---- look(1 回。ここで初めて払戻を読む) ------------------------------------------------------
def payout_rows(recs: list[dict], which: str = "複勝", marks_key: str = "marks") -> tuple[list[tuple[str, int, float, float]], dict]:
    """(開催日, 人気, 投じた円, 払戻の円)。T−10 の後の取消(着順も確定単勝も無い)は返還 = 買わなかった扱い。"""
    main = ro(MAIN_DB)
    rows, status = [], {"bets": 0, "refunded": 0, "no_result": 0, "no_payout_row": 0}
    for r in recs:
        pay = {str(c): (y or 0) for c, y in main.execute("SELECT combination, payout_yen FROM payouts WHERE race_id=? AND bet_type=?", (r["rid"], which))}
        ran = {int(n) for n, fin, odds in main.execute("SELECT horse_number, finish_position, win_odds FROM entries WHERE race_id=?", (r["rid"],))
               if n and (fin is not None or odds is not None)}
        if not ran:
            status["no_result"] += len(r.get(marks_key) or [])
            continue
        if not pay:
            status["no_payout_row"] += len(r.get(marks_key) or [])  # 走ったのに払戻の行が無い → 0 円に数えず除外(reviewer 3)
            continue
        for n in r.get(marks_key) or []:
            if n not in ran:
                status["refunded"] += 1
                continue
            status["bets"] += 1
            rows.append((r["date"], r["ranks"][str(n)], float(SPEC["unit_yen"]), float(pay.get(str(n), 0)) * SPEC["unit_yen"] / 100.0))
    main.close()
    return rows, status


def _day_sums(rows, days) -> tuple[np.ndarray, np.ndarray]:
    ix = {d: i for i, d in enumerate(days)}
    S, P = np.zeros(len(days)), np.zeros(len(days))
    for d, _k, s, p in rows:
        S[ix[d]] += s
        P[ix[d]] += p
    return S, P


def roi_stats(mark, ctrl, n_boot: int, seed: int) -> dict:
    """印・対照の回収率と差・比。同じ開催日の抽出を両方に当てるブロックのブートストラップ。"""
    rng = np.random.default_rng(seed)
    days = sorted({d for d, *_ in mark} | {d for d, *_ in ctrl})
    if not mark or not days:
        return {"n_mark": len(mark), "n_ctrl": len(ctrl)}
    Sm, Pm = _day_sums(mark, days)
    Sc, Pc = _day_sums(ctrl, days)
    cnt = rng.multinomial(len(days), np.full(len(days), 1.0 / len(days)), size=n_boot).astype(float)
    with np.errstate(divide="ignore", invalid="ignore"):
        rm, rc = (cnt @ Pm) / (cnt @ Sm), (cnt @ Pc) / (cnt @ Sc)
    q = lambda x: [round(float(v), 4) for v in np.quantile(x[np.isfinite(x)], [0.025, 0.05, 0.5, 0.95, 0.975])] if np.isfinite(x).any() else None  # noqa: E731
    roi_m = float(Pm.sum() / Sm.sum())
    roi_c = float(Pc.sum() / Sc.sum()) if Sc.sum() > 0 else None
    out = {"n_mark": len(mark), "n_ctrl": len(ctrl), "days": len(days), "roi_mark": round(roi_m, 4), "roi_mark_q": q(rm),
           "roi_ctrl": round(roi_c, 4) if roi_c is not None else None, "roi_ctrl_q": q(rc) if roi_c is not None else None}
    if roi_c is not None:
        out["diff"] = round(roi_m - roi_c, 4)
        out["diff_q"] = q(rm - rc)
        out["ratio"] = round(roi_m / roi_c, 4) if roi_c > 0 else None
        out["ratio_q"] = q(rm / rc)
        lower = out["diff_q"][0] if out["diff_q"] else None
        out["keep"] = bool(roi_m >= 1.0 and lower is not None and lower > 0)
    return out


def run_look(now=lambda: datetime.now(JST)) -> dict:
    _load()
    man = _manifest()
    if not man.get("end") or now().date().isoformat() <= man["end"]:
        raise SystemExit(f"終わりの日の後だけ見る(終わり: {man.get('end')})")
    if LEDGER_MARK not in LEDGER.read_text(encoding="utf-8"):
        raise SystemExit(f"台帳に「{LEDGER_MARK}」が無い")
    outp = LOG / "look.json"
    if outp.exists():
        raise SystemExit(f"{outp.name} があるので止める(1 回)")
    recs = [r for m in sorted(man["months"]) for r in _read_month(m, man)]
    high = [r for r in recs if r["group"] == "high"]
    low = [r for r in recs if r["group"] == "low"]
    strict = [r for r in recs if r["strict"]]
    nb, sd = SPEC["n_boot"], SPEC["seed"]
    m_rows, m_status = payout_rows(high)
    c_rows, c_status = payout_rows(low)
    for name, st in (("印", m_status), ("対照", c_status)):
        n = st["bets"] + st["no_payout_row"] + st["no_result"]
        if n and (st["no_payout_row"] + st["no_result"]) / n > SPEC["max_no_payout_share"]:
            raise SystemExit(f"{name}: 走ったのに複勝の払戻の行が無い(か結果が無い)頭が {st} で上限 {SPEC['max_no_payout_share']} を超える。取り込みを確かめてから(look は書いていない)")
    out = {"made_at": now().isoformat(timespec="seconds"), "head": head(), "end": man["end"], "races": len(recs), "high_races": len(high), "low_races": len(low),
           "status": {"mark": m_status, "ctrl": c_status},
           "main": roi_stats(m_rows, c_rows, nb, sd), "keep_rule": SPEC["keep_rule"],
           "secondary": {"strict_1_2": roi_stats(payout_rows(strict)[0], c_rows, nb, sd + 1),
                         "by_rank": {str(k): roi_stats([x for x in m_rows if x[1] == k], [x for x in c_rows if x[1] == k], nb, sd + 2 + k) for k in (1, 2, 3)},
                         "win": roi_stats(payout_rows(high, "単勝")[0], payout_rows(low, "単勝")[0], nb, sd + 9),
                         "t3": {"races_with_t3": sum(1 for r in high if r.get("t3_marks")),
                                "same_marks": sum(1 for r in high if r.get("t3_marks") and r["t3_marks"] == r["marks"])}}}
    out["reading"] = ("残す" if out["main"].get("keep") else "今回のデータからは差を確認できない")
    LOG.mkdir(parents=True, exist_ok=True)
    outp.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=("dev-counts", "dev-t10-counts", "register", "verify", "counts", "dry-counts", "rebase", "look"))
    ap.add_argument("--from", dest="frm")
    ap.add_argument("--to")
    a = ap.parse_args(argv)
    if a.mode == "dev-counts":
        out = dev_counts()
        LOG.mkdir(parents=True, exist_ok=True)
        (LOG / "dev_counts.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    elif a.mode == "dev-t10-counts":
        out = dev_t10_counts()
        LOG.mkdir(parents=True, exist_ok=True)
        (LOG / "dev_t10_counts.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    elif a.mode == "register":
        out = register()
    elif a.mode == "verify":
        out = {"bad": verify()}
    elif a.mode == "counts":
        out = run_counts()
    elif a.mode == "dry-counts":
        if not (a.frm and a.to):
            raise SystemExit("dry-counts は --from と --to が要る")
        out = run_counts(dry=(a.frm, a.to))
    elif a.mode == "rebase":
        out = rebase()
    else:
        out = run_look()
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
