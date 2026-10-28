"""phase131 中央の市場土台モデル D の開発の探索(Stage 1)。設計 reports/phase131_central_market_base_design.md §1〜§7・§11 v6・v6.1。
読み取りのみ・ネットワークなし。どの DB にも書かない(出力は reports/phase131_logs/ の JSON だけ)。

使い方:
  uv run python scripts/market_d_explore.py --counts    件数だけ(着順・払戻を読まない。何度でも)→ counts.json
  uv run python scripts/market_d_explore.py --dry-run   通しの点検(何度でも)→ dry_run.json。y(勝ち・2〜3 着)は乱数だけ:
        帰無 10 種(着順を T−10 の q から引く)+ 陽性の対照 1 回(G3 の fig_last に β を植えて引く)。合否は config の基準
  uv run python scripts/market_d_explore.py --run       本番 1 回だけ(本物の着順)→ explore.json・model_provisional.json
        守り: explore.json か run_started.json があれば止まる / scripts・src・config に未コミットの変更があれば止まる /
        counts.json と合格の dry_run.json の code・config・入力の指紋が今と同じ / 欠け ≤ 20% / post_times.json がコミット済み・
        未変更 / oos_ledger に config の sha256 の先頭 16 桁を書いた開始の行 / phase146 の candidates.json と S3(s3.json)の後。

- 期間(config): 慣らし 2020(履歴・GM の分母だけ)、学習 2021〜2022、valid_a 2023(群の選択・L2)、valid_b 2024(効果量 1 回、
  選択に使わない)。2025 以降(使い切り・取り置き 2026-01〜09)は読まない。読む日付の上限 2024-12-31。
- 入力: keiba_hist.db + keiba.db(scripts/db_window.load_window で 2020〜2024 だけ。払戻の表は写さない。--counts は着順の列も写さない)、
  keiba_jv_odds.db の odds_ts(jvodds.db.as_of = 区分 1 の中間だけ。jvlink.lock があれば開かない。読む間も 500 レースごとに確かめる)、
  発走予定は reports/phase146_logs/post_times.json だけ(page_cache は読まない。v6.1)。
- keiba.db は書き込みの無い時間(平日の夜 18〜翌 7 時。その夜と翌日に中央のレースが無い)だけ読む(v6.1)。
- dry-run の y は乱数だけ(対象のレースの本物の着順を y に使わない。RaceBase に着順を入れない)。特徴(前走までの成績・
  同じ日の前のレースの偏り)は本番と同じ経路で作る(通しの点検のため)。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sqlite3
import subprocess
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import db_window as dw  # noqa: E402
import horse_aptitude as ha  # noqa: E402
import track_bias_live as tbl  # noqa: E402
import train_nar as tn  # noqa: E402
from hist_recheck import TABLES  # noqa: E402
from jvodds import db as jdb  # noqa: E402
from keiba_ai import market_d as md  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402
from keiba_ai import nar_model as nm  # noqa: E402
from keiba_ai import storage  # noqa: E402
from keiba_ai.probabilities import compute_finish_probabilities, fit_place_lambdas  # noqa: E402

JST = md.JST
CONFIG = ROOT / "config" / "market_d_model.json"
LOGS = ROOT / "reports" / "phase131_logs"
COUNTS, DRY, OUT = LOGS / "counts.json", LOGS / "dry_run.json", LOGS / "explore.json"
STARTED, MODEL_OUT = LOGS / "run_started.json", LOGS / "model_provisional.json"
JV_DB = ROOT / "keiba_jv_odds.db"
JV_LOCK = ROOT / "data" / "raw" / "jravan" / "jvlink.lock"
MAIN_DB = ROOT / "keiba.db"
LEDGER = ROOT / "reports" / "oos_ledger.md"
P37_MARKET = ROOT / "reports" / "phase37_logs" / "dev.json"  # GB の exp3 の固定の物差し(phase39 と同じ)
THIS = Path(__file__).resolve()
JRA_TRACKS = {f"{i:02d}" for i in range(1, 11)}
NO_RESULT_ENTRIES = "race_id, horse_id, horse_number, win_odds"  # --counts で写す列(着順・タイム・通過・上がりを写さない)
EMPTY_PAYOUTS = "CREATE TABLE payouts (race_id TEXT, bet_type TEXT, combination TEXT, payout_yen INTEGER, popularity_rank INTEGER)"
CODE_FILES = (THIS, ROOT / "src" / "keiba_ai" / "market_d.py", ROOT / "src" / "keiba_ai" / "model_v2.py",
              ROOT / "src" / "keiba_ai" / "features.py", ROOT / "src" / "keiba_ai" / "pace.py",
              ROOT / "src" / "keiba_ai" / "probabilities.py", ROOT / "src" / "keiba_ai" / "storage.py",
              ROOT / "src" / "keiba_ai" / "nar_model.py", ROOT / "scripts" / "db_window.py", ROOT / "scripts" / "hist_recheck.py",
              ROOT / "scripts" / "jvodds" / "db.py", ROOT / "scripts" / "train_nar.py", ROOT / "scripts" / "horse_aptitude.py",
              ROOT / "scripts" / "undervalued_factors.py", ROOT / "scripts" / "track_bias_check.py",
              ROOT / "scripts" / "track_bias_live.py")
VERSIONS = ("main", "star", "final")  # 主 T−10 / 副 T*−10 / 副 確定オッズ(時点のずれの目安)


def log(msg: str) -> None:
    print(f"[{datetime.now(JST).strftime('%H:%M:%S')}] {msg}", flush=True)


# ---- 設定・守り ------------------------------------------------------------------------------
def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: Path) -> str | None:
    return sha256_bytes(p.read_bytes()) if p.exists() else None


def load_config(path: Path = CONFIG) -> tuple[dict, str]:
    raw = path.read_bytes()
    cfg = json.loads(raw.decode("utf-8"))
    if cfg["date_cap"] != md.DATE_CAP:
        raise SystemExit(f"config の date_cap {cfg['date_cap']} がコードの {md.DATE_CAP} と違う")
    for name, per in cfg["periods"].items():
        if not isinstance(per, list):
            continue  # not_read・source(説明の文)
        lo, hi = per
        md.check_date_cap(hi)
        if lo > hi:
            raise SystemExit(f"期間 {name} の始まりが終わりより後")
    if tuple(cfg["groups_order"]) != md.GROUPS:
        raise SystemExit("config の群の順序がコード(market_d.GROUPS)と違う")
    if tuple(cfg["market"]["knot_quantiles"]) != md.KNOT_Q:
        raise SystemExit("config の節の分位点がコードと違う")
    sel = cfg["selection"]
    if sel["n_boot"] != tn.N_BOOT or sel["seed"] != 0:
        raise SystemExit("選択の区間は train_nar.block_ci(10,000 回・seed 0)と同じにする")
    return cfg, sha256_bytes(raw)


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def git_state() -> tuple[str, bool]:
    return git("rev-parse", "HEAD"), bool(git("status", "--porcelain", "--", "scripts", "src", "config"))


def committed_clean(p: Path) -> bool:
    rel = p.relative_to(ROOT).as_posix()
    return p.exists() and git("ls-files", rel) != "" and not git("status", "--porcelain", "--", rel)


def code_sha256() -> str:
    h = hashlib.sha256()
    for p in CODE_FILES:
        h.update(p.relative_to(ROOT).as_posix().encode())
        h.update(p.read_bytes())
    return h.hexdigest()


def quiet_window(now: datetime, cfg: dict) -> tuple[bool, str]:
    """keiba.db を読んでよい時間か(v6.1: 平日の夜だけ。土日は中央の運用が書く)。夜は 18 時〜翌 7 時で、7 時より前は前の日の夜。"""
    q = cfg["main_db_quiet"]
    night_of = (now - timedelta(hours=q["night_end_hour"])).date() if now.hour < q["night_end_hour"] else now.date()
    if not (now.hour >= q["night_start_hour"] or now.hour < q["night_end_hour"]):
        return False, f"keiba.db は夜({q['night_start_hour']}〜翌 {q['night_end_hour']} 時)だけ読む"
    if night_of.weekday() >= 5:
        return False, "土日の夜は keiba.db を読まない(中央の運用が書く)"
    return True, night_of.isoformat()


def check_quiet_time(cfg: dict, now: datetime | None = None, main_db: Path = MAIN_DB) -> dict:
    now = now or datetime.now(JST)
    ok, why = quiet_window(now, cfg)
    if not ok:
        raise SystemExit(why)
    days = sorted({why, now.date().isoformat()})
    conn = sqlite3.connect(f"file:{main_db.as_posix()}?mode=ro", uri=True)
    try:
        n = conn.execute(f"SELECT count(*) FROM races WHERE date IN ({','.join('?' * len(days))})", days).fetchone()[0]
    finally:
        conn.close()
    if n:
        raise SystemExit(f"{days} に中央のレースがある(運用が keiba.db に書く日)。読まない")
    return {"checked_at": now.isoformat(timespec="seconds"), "night_of": why, "race_days_checked": days}


def write_json(p: Path, obj: dict) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=_json_default), encoding="utf-8")


def _json_default(o):
    if isinstance(o, (np.floating, np.integer)):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, (set, frozenset, tuple)):
        return list(o)
    return str(o)


def in_period(date: str, p) -> bool:
    return p[0] <= date <= p[1]


# ---- 入力の読み込み -------------------------------------------------------------------------
def open_window(cfg: dict, with_results: bool) -> tuple[sqlite3.Connection, dict]:
    """2020〜2024 の races・entries だけをメモリに写す(元の DB は読み取り専用)。払戻は写さない(空の表だけ作る)。"""
    lo, hi = cfg["periods"]["load"]
    md.check_date_cap(hi)
    tables = {"races": TABLES["races"], "entries": TABLES["entries"] if with_results else NO_RESULT_ENTRIES}
    conn = dw.load_window(lo, hi, tables=tables)
    conn.execute(EMPTY_PAYOUTS)  # horse_aptitude.load_races の形のため。中身は空
    info = dw.describe(conn, lo, hi, tables=tables)
    md.check_date_cap(info["max_date"])
    info["entries_columns"] = tables["entries"]
    info["payouts"] = "写していない(空の表)"
    return conn, info


def race_meta(conn: sqlite3.Connection) -> dict[str, dict]:
    out = {}
    for rid, d, tc, surf, dist, direc, cond, name in conn.execute(
            "SELECT race_id, date, track_code, surface, distance_m, direction, conditions, race_name FROM races"):
        if len(rid) == 12 and rid[4:6] in JRA_TRACKS and d:
            md.check_date_cap(d)
            out[rid] = {"date": d, "track": tc or rid[4:6], "surface": surf, "distance": dist, "direction": direc,
                        "conditions": cond, "race_name": name, "R": int(rid[10:12]),
                        "flat": surf in ("芝", "ダート") and not m2.is_jump_race(cond, surf)}
    return out


def load_post_table(cfg: dict, meta: dict) -> tuple[dict[str, str | None], dict]:
    """発走予定は post_times.json の races だけ(v6.1)。表に無い・post が null・時刻が 1 つに読めない・日付が違う → 欠け。"""
    p = ROOT / cfg["time_point"]["post_table"]
    raw = p.read_bytes()
    doc = json.loads(raw.decode("utf-8"))
    table = doc["races"]
    posts, c = {}, Counter()
    for rid, m in meta.items():
        e = table.get(rid)
        if not e:
            c["not_in_table"] += 1
            posts[rid] = None
        elif not e.get("post"):
            c["post_null"] += 1
            posts[rid] = None
        elif e.get("n") != 1:
            c["post_not_unique"] += 1
            posts[rid] = None
        elif e.get("date") != m["date"]:
            c["date_mismatch"] += 1
            posts[rid] = None
        else:
            c["ok"] += 1
            c["changed_word"] += bool(e.get("changed"))
            posts[rid] = md.post_iso(m["date"], e["post"])
    info = {"path": cfg["time_point"]["post_table"], "sha256": sha256_bytes(raw), "meta": doc.get("meta"),
            "committed_clean": committed_clean(p), "counts": dict(c), "table_races": len(table)}
    return posts, info


@dataclass
class RaceOdds:
    n_ann: int
    last_at: str | None
    t10: str | None
    main: md.Snapshot | None
    main_reason: str
    ts10: str | None
    star: md.Snapshot | None
    star_reason: str


def snap_line(s: md.Snapshot | None) -> str:
    if s is None:
        return "-"
    return s.at + "|" + ",".join(f"{n}:{o}:{f}" for n, (o, f) in sorted(s.rows.items())) + f"|{s.win_sold}"


def load_odds(meta: dict, posts: dict, cfg: dict, db_path: Path = JV_DB, lock: Path = JV_LOCK) -> tuple[dict[str, RaceOdds], dict]:
    """各レースの T−10(発走予定 − 10 分)と T*−10 の行(jvodds.db.as_of、区分 1 の中間だけ)。窓は片側(config)。"""
    tp = cfg["time_point"]
    mw, sw = tp["main"]["window_min"], tp["secondary_tstar"]["window_min"]
    m_minus, s_minus = tp["main"]["minus_min"], tp["secondary_tstar"]["minus_min"]
    s_plus, min_ann = tp["secondary_tstar"]["t_star_plus_min"], tp["secondary_tstar"]["min_announcements"]
    if lock.exists():
        raise SystemExit(f"JV-Link の lock がある({lock})。取得中なので keiba_jv_odds.db は開かない")
    out, lines, max_at = {}, [], None
    conn = jdb.connect_ro(db_path)
    try:
        for i, rid in enumerate(sorted(meta)):
            if i % 500 == 0 and lock.exists():
                raise SystemExit("読んでいる間に jvlink.lock が現れた。取得を落とさないため止める")
            n_ann, last_at = conn.execute("SELECT count(DISTINCT announced_at), max(announced_at) FROM odds_ts "
                                          "WHERE race_id=? AND data_kind='1'", (rid,)).fetchone()
            post = posts.get(rid)
            if post is None:
                t10, main, mreason = None, None, "no_post_time"
            else:
                t10 = md.shift(post, -m_minus)
                main, mreason = md.pick(md.to_snapshot(jdb.as_of(conn, rid, t10)), t10, mw)
            if last_at:
                ts10 = md.shift(md.t_star(last_at, s_plus), -s_minus)
                star, sreason = md.pick(md.to_snapshot(jdb.as_of(conn, rid, ts10)), ts10, sw)
                if star is not None and n_ann < min_ann:
                    star, sreason = None, "few_announcements"
            else:
                ts10, star, sreason = None, None, "no_odds"
            for at in (last_at, main.at if main else None, star.at if star else None):
                if at and (max_at is None or at > max_at):
                    max_at = at
            out[rid] = RaceOdds(n_ann or 0, last_at, t10, main, mreason, ts10, star, sreason)
            lines.append(f"{rid}|{n_ann}|{last_at}|{snap_line(main)}|{snap_line(star)}")
    finally:
        conn.close()
    md.check_date_cap(max_at)
    info = {"db": JV_DB.name, "db_bytes": db_path.stat().st_size if db_path.exists() else None, "races_queried": len(out),
            "races_with_intermediate": sum(1 for o in out.values() if o.n_ann > 0),
            "snapshot_rows": sum(len(o.main.rows) for o in out.values() if o.main) + sum(len(o.star.rows) for o in out.values() if o.star),
            "snapshots_sha256": md.sha256_lines(lines), "max_announced_at": max_at,
            "rule": "as_of(t) = 発表時刻 ≤ t の最新の区分 1。発表が t − 窓より古ければ欠け"}
    return out, info


def late_marks(meta: dict, posts: dict, odds: dict, cfg: dict) -> tuple[dict[str, bool], dict]:
    """v6.1 の遅れ: (最後の中間の発表 − 発走予定) > その月の中央値 + 3 分。月の中央値は窓の全レース(予定と中間がある物)。"""
    delays = {rid: (meta[rid]["date"][:7], md.minutes_between(posts[rid], o.last_at))
              for rid, o in odds.items() if posts.get(rid) and o.last_at}
    flags, med = md.late_flags(delays, cfg["time_point"]["late"]["margin_min"])
    by_year: dict[str, list[float]] = defaultdict(list)
    for rid, (_m, v) in delays.items():
        by_year[rid[:4]].append(v)
    info = {"races_with_delay": len(delays), "late": sum(flags.values()),
            "delay_min_by_year": {y: {"median": float(np.median(v)), "p90": float(np.quantile(v, 0.9)), "n": len(v)}
                                  for y, v in sorted(by_year.items())},
            "month_median_min": {m: round(v, 2) for m, v in sorted(med.items())}}
    return flags, info


# ---- 件数だけ(着順・払戻を読まない)--------------------------------------------------------------
def entries_numbers(conn: sqlite3.Connection) -> dict[str, dict[int, float | None]]:
    """race_id → {馬番: 確定の単勝オッズ(空 = 取消・除外)}。着順の列は読まない。"""
    out: dict[str, dict[int, float | None]] = defaultdict(dict)
    for rid, num, odds in conn.execute("SELECT race_id, horse_number, win_odds FROM entries"):
        if num:
            out[rid][int(num)] = odds
    return out


def version_status(snap: md.Snapshot | None, reason: str, nums_db: dict[int, float | None], min_runners: int) -> str:
    if snap is None:
        return reason
    alive = md.alive_odds(snap)
    if any(n not in nums_db for n in alive):
        return "entries_mismatch"
    if len(alive) < min_runners:
        return "few_alive"
    return "ok"


def run_counts() -> dict:
    cfg, cfg_sha = load_config()
    head, dirty = git_state()
    quiet = check_quiet_time(cfg)
    t0 = time.time()
    conn, win_info = open_window(cfg, with_results=False)
    meta = race_meta(conn)
    ents = entries_numbers(conn)
    conn.close()
    posts, post_info = load_post_table(cfg, meta)
    log(f"races {len(meta)}、発走予定 {post_info['counts']}")
    odds, odds_info = load_odds(meta, posts, cfg)
    late, late_info = late_marks(meta, posts, odds, cfg)
    min_r = cfg["population"]["min_runners"]
    days = sorted({m["date"] for m in meta.values()})
    W = defaultdict(list)
    for rid, o in odds.items():
        if o.main is not None and o.main.win_sold:
            W[meta[rid]["date"]].append(o.main.win_sold)
    periods = {k: cfg["periods"][k] for k in ("warmup", "train", "valid_a", "valid_b")}
    by_p = {}
    for pname, per in periods.items():
        c, star_c, flags, ages = Counter(), Counter(), Counter(), []
        late_scr_h = late_scr_r = alive_h = differ = ratio_ok = gb_cand = 0
        field = []
        for rid, m in meta.items():
            if not in_period(m["date"], per):
                continue
            c["races"] += 1
            if not m["flat"]:
                c["not_flat"] += 1
                continue
            c["flat"] += 1
            o = odds[rid]
            st = version_status(o.main, o.main_reason, ents.get(rid, {}), min_r)
            c[f"main_{st}"] += 1
            sst = version_status(o.star, o.star_reason, ents.get(rid, {}), min_r)
            star_c[sst] += 1
            if st != "ok":
                continue
            alive = md.alive_odds(o.main)
            alive_h += len(alive)
            field.append(len(alive))
            for k, v in md.flag_counts(o.main).items():
                flags[k] += v
            ages.append(md.minutes_between(o.main.at, o.t10))
            scr = [n for n in alive if ents[rid].get(n) is None]  # T−10 で生きていて確定のオッズが空 = その後の取消・除外
            late_scr_h += len(scr)
            late_scr_r += bool(scr)
            c["late_v61"] += bool(late.get(rid))
            if o.star is not None and o.star.at != o.main.at:
                differ += 1
            prev = [w for d in md.prev_days(days, m["date"], cfg["groups"]["GM"]["prev_days"]) for w in W[d]]
            ratio_ok += md.vote_ratio(o.main.win_sold, prev) is not None
        # GB の前のレースの候補(R−2 以前・予定 + 20 分 ≤ T−10。r は結果が要るので、ここでは時刻と R だけ)
        by_day = defaultdict(list)
        for rid, m in meta.items():
            if in_period(m["date"], per) and m["flat"] and posts.get(rid):
                by_day[(m["date"], m["track"], m["surface"])].append((m["R"], posts[rid], 0.0))
        for rid, m in meta.items():
            o = odds[rid]
            if in_period(m["date"], per) and m["flat"] and o.main is not None and o.t10:
                _b, n = md.b_day(by_day[(m["date"], m["track"], m["surface"])], m["R"], o.t10,
                                 cfg["groups"]["GB"]["k"], cfg["groups"]["GB"]["r_gap"], cfg["groups"]["GB"]["after_post_min"])
                gb_cand += n > 0
        ok = c["main_ok"]
        by_p[pname] = {
            **dict(c), "star": dict(star_c), "main_missing_share": round(1 - ok / c["flat"], 4) if c["flat"] else None,
            "alive_horses": alive_h, "field_size": {"min": min(field), "median": float(np.median(field)), "max": max(field)} if field else None,
            "t10_flags": dict(flags), "t10_age_min": {"median": float(np.median(ages)), "p90": float(np.quantile(ages, 0.9)),
                                                      "max": float(max(ages))} if ages else None,
            "late_scratch_after_t10": {"horses": late_scr_h, "races": late_scr_r},
            "star_row_differs_from_main": differ, "gm_vote_ratio_ok": ratio_ok, "gb_races_with_prior_candidates": gb_cand}
    judge = {p: (by_p[p]["main_missing_share"] is not None and by_p[p]["main_missing_share"] <= cfg["missing_max_share"])
             for p in ("train", "valid_a", "valid_b")}
    out = {"kind": "counts", "made_at": datetime.now(JST).isoformat(timespec="seconds"), "commit": head, "dirty": dirty,
           "code_sha256": code_sha256(), "config_sha256": cfg_sha, "quiet_check": quiet,
           "inputs": {"window": win_info, "post_table": post_info, "odds_ts": odds_info, "late_v61": late_info},
           "max_date_read": {"races": win_info["max_date"], "odds_announced": odds_info["max_announced_at"]},
           "by_period": by_p, "judgeable": judge, "missing_max_share": cfg["missing_max_share"],
           "limitation": cfg["time_point"]["limitation"], "seconds": round(time.time() - t0),
           "note": "件数だけ。着順・払戻の列は写していない(entries は race_id・horse_id・horse_number・win_odds だけ)"}
    write_json(COUNTS, out)
    return out


# ---- 特徴(walk-forward)と版 ------------------------------------------------------------------
@dataclass
class Horse:
    key: str
    num: int
    g3: np.ndarray
    g2: np.ndarray
    up: bool | None
    final_odds: float | None
    finish: int | None = None  # 本物の着順。--run だけで入れる(dry-run では入れない)
    has_result: bool = False


@dataclass
class RaceBase:
    race_id: str
    date: str
    track: str
    surface: str
    R: int
    distance: int | None
    direction: str | None
    conditions: str | None
    race_name: str | None
    horses: dict[int, Horse]
    b: dict[str, float | None] = field(default_factory=dict)
    b_n: dict[str, int] = field(default_factory=dict)
    log_ratio: dict[str, float | None] = field(default_factory=dict)


def races_by_date(conn: sqlite3.Connection) -> list[tuple[str, list[str]]]:
    """model_v2._races_by_date と同じ並び(日付 → race_id)。"""
    grouped: dict[str, list[str]] = defaultdict(list)
    for d, rid in conn.execute("SELECT date, race_id FROM races WHERE date IS NOT NULL ORDER BY date, race_id"):
        grouped[d].append(rid)
    return sorted(grouped.items())


def build_bases(conn: sqlite3.Connection, meta: dict, odds: dict, cfg: dict, store_finish: bool) -> tuple[list[RaceBase], dict]:
    """model_v2.build_dataset と同じ walk-forward(日付単位の更新、同じ日の結果は使わない)で、主・副の時点で生きている馬と
    確定の出走馬の和の馬について G3・G2 の列(features_for_race)と GC(前走の H103)を作る。
    G3・G2 の列は馬ごとの過去走だけで決まり、同じレースの他の馬の集合に依らない(テストで確かめる)。"""
    lo = cfg["periods"]["train"][0]
    min_r = cfg["population"]["min_runners"]
    hist = m2.HorseHistoryV2()
    last_run: dict[str, tuple] = {}  # horse_id → (着順, 上がりの順位)。phase144(graded_trends.prev_of): 着順のある直前の中央の走
    fn = list(m2.FEATURE_NAMES)
    i3 = [fn.index(f) for f in md.G3_FEATURES]
    i2 = [fn.index(f) for f in md.G2_FEATURES]
    bases, c = [], Counter()
    for d, rids in races_by_date(conn):
        loaded = []
        for rid in rids:
            race = storage.get_race(conn, rid) or {}
            ents = storage.get_entries_for_race(conn, rid)
            keys = [e.get("horse_id") or str(e.get("horse_number")) for e in ents]
            loaded.append((rid, race, ents, keys))
        if d >= lo:
            for rid, race, ents, keys in loaded:
                m, o = meta.get(rid), odds.get(rid)
                if m is None or not m["flat"] or o is None or (o.main is None and o.star is None):
                    continue
                by_num = {int(e["horse_number"]): (e, k) for e, k in zip(ents, keys) if e.get("horse_number")}
                cand = set()
                for snap in (o.main, o.star):
                    if snap is not None:
                        cand |= set(md.alive_odds(snap))
                cand |= {n for n, (e, _k) in by_num.items() if e.get("win_odds")}
                nums = sorted(n for n in cand if n in by_num)
                if len(nums) < min_r:
                    c["few_candidates"] += 1
                    continue
                c_ents = [by_num[n][0] for n in nums]
                c_keys = [by_num[n][1] for n in nums]
                if len(set(c_keys)) != len(c_keys):
                    c["duplicate_keys"] += 1
                    continue
                feats = hist.features_for_race(race, c_ents, c_keys)
                horses = {}
                for n, e, k, f in zip(nums, c_ents, c_keys, feats):
                    row = np.array([f[name] for name in fn], dtype=float)
                    hid = e.get("horse_id")
                    prev = last_run.get(hid) if hid else None
                    h = Horse(k, n, row[i3], row[i2], md.up_good(prev[0], prev[1]) if prev else None, e.get("win_odds"))
                    if store_finish:
                        h.finish, h.has_result = e.get("finish_position"), True
                    horses[n] = h
                bases.append(RaceBase(rid, d, m["track"], m["surface"], m["R"], m["distance"], m["direction"], m["conditions"],
                                      m["race_name"], horses))
                c["bases"] += 1
        hist.update_day([(race, ents, keys) for _rid, race, ents, keys in loaded])  # その日の全レースの後に更新(同日リーク防止)
        for _rid, _race, ents, _keys in loaded:  # 前走と上がりの順位もその日の後に(phase109.l3f_ranks)
            ranks = md.l3f_ranks([{"horse_id": e.get("horse_id"), "finish_position": e.get("finish_position"),
                                   "final_3f": e.get("final_3f")} for e in ents])
            for e in ents:
                hid = e.get("horse_id")
                if hid and e.get("finish_position"):
                    last_run[hid] = (e.get("finish_position"), ranks.get(hid))
    return bases, dict(c)


def gb_residuals(conn: sqlite3.Connection, meta: dict, hi: str) -> tuple[dict[str, float], dict]:
    """phase39 の運用の形: 1 レースの偏り r(3着内がちょうど 3 頭・直線でない・新馬と 5 頭未満を除く)と、前日までの普段の差
    (同じ場×芝ダ×距離、30 件未満は 0、2021-01-01 から)。exp3 は phase37 の固定の物差し(確定オッズ)。r − 普段の差 を返す。"""
    races = ha.load_races(conn, end=hi)
    ha.market(races, fixed=json.loads(P37_MARKET.read_text(encoding="utf-8"))["market"])
    meta3 = {rid: (m["direction"], m["conditions"], m["race_name"]) for rid, m in meta.items()}
    _pb, rows = tbl.baseline_until(races, meta3, "9999-12-31")
    resid = {x["race"].race_id: float(x["r"] - x["base"]) for x in rows}
    return resid, {"load_races": len(races), "races_with_r": len(resid), "hist_from": tbl.HIST_FROM,
                   "market_sha256": sha256_file(P37_MARKET)}


def attach_gb(bases: list[RaceBase], meta: dict, posts: dict, odds: dict, resid: dict, cfg: dict) -> dict:
    g = cfg["groups"]["GB"]
    by_day = defaultdict(list)
    for rid, m in meta.items():
        if rid in resid:
            by_day[(m["date"], m["track"], m["surface"])].append((m["R"], posts.get(rid), resid[rid]))
    c = Counter()
    for b in bases:
        o = odds[b.race_id]
        straight = tbl.is_straight(b.direction, b.track, b.surface, b.distance)
        for v, snap, cutoff in (("main", o.main, o.t10), ("star", o.star, o.ts10)):
            n_alive = len(md.alive_odds(snap)) if snap is not None else len(b.horses)
            why = tbl.eligible_target(b.race_name, b.conditions, n_alive, straight, b.surface)
            if why or cutoff is None:
                b.b[v], b.b_n[v] = None, 0
                c[f"{v}_not_target"] += 1
                continue
            b.b[v], b.b_n[v] = md.b_day(by_day[(b.date, b.track, b.surface)], b.R, cutoff, g["k"], g["r_gap"], g["after_post_min"])
            c[f"{v}_{'ok' if b.b[v] is not None else 'no_prior'}"] += 1
        b.b["final"], b.b_n["final"] = b.b.get("main"), b.b_n.get("main", 0)
    return dict(c)


def attach_gm(bases: list[RaceBase], meta: dict, odds: dict, cfg: dict) -> dict:
    """票数の比 = その時点の単勝の票数 ÷ 前の 4 開催日の全レース(同じ時点の行がある物)の票数の中央値。"""
    nprev = cfg["groups"]["GM"]["prev_days"]
    days = sorted({m["date"] for m in meta.values()})
    W = {"main": defaultdict(list), "star": defaultdict(list)}
    for rid, o in odds.items():
        for v, snap in (("main", o.main), ("star", o.star)):
            if snap is not None and snap.win_sold:
                W[v][meta[rid]["date"]].append(snap.win_sold)
    c = Counter()
    for b in bases:
        o = odds[b.race_id]
        prev = md.prev_days(days, b.date, nprev)
        for v, snap in (("main", o.main), ("star", o.star)):
            r = md.vote_ratio(snap.win_sold if snap else None, [w for d in prev for w in W[v][d]]) if snap is not None else None
            b.log_ratio[v] = math.log(r) if r else None
            c[f"{v}_{'ok' if r else 'missing'}"] += 1
        b.log_ratio["final"] = b.log_ratio.get("main")
    return dict(c)


def assemble(b: RaceBase, o: RaceOdds, version: str, min_runners: int) -> tuple[md.DRace | None, str]:
    """1 つの時点の版の行。主・副は、その時点の行で生きている馬(後で取消になった馬も入れたまま)。確定は確定のオッズのある馬。"""
    if version in ("main", "star"):
        snap, reason = (o.main, o.main_reason) if version == "main" else (o.star, o.star_reason)
        if snap is None:
            return None, reason
        odds = md.alive_odds(snap)
        if any(n not in b.horses for n in odds):
            return None, "entries_mismatch"
        at = snap.at
    else:
        odds = {n: float(h.final_odds) for n, h in b.horses.items() if h.final_odds and h.final_odds > 0}
        at = None
    nums = sorted(odds)
    if len(nums) < min_runners:
        return None, "few_alive"
    hs = [b.horses[n] for n in nums]
    dr = md.DRace(b.race_id, b.date, nums, [h.key for h in hs], md.market_q(odds, nums), int(b.surface == "ダート"),
                  np.vstack([h.g3 for h in hs]), np.vstack([h.g2 for h in hs]), b.b.get(version), b.log_ratio.get(version),
                  [h.up for h in hs], at, {"track": b.track, "surface": b.surface})
    return dr, "ok"


def real_y(b: RaceBase, dr: md.DRace) -> tuple[dict | None, str]:
    """本物の着順(--run だけ)。T−10 の後の取消・競走中止は着外(DNF)。1 着がちょうど 1 頭でなければ外す(build_dataset と同じ)。"""
    fin = {}
    for n, k in zip(dr.nums, dr.keys):
        h = b.horses[n]
        if not h.has_result:
            raise RuntimeError("着順を読んでいない行で本物の y を作ろうとした")
        fin[k] = int(h.finish) if h.finish else md.DNF
    if sum(1 for v in fin.values() if v == 1) != 1:
        return None, "winner_count"
    return fin, "ok"


def sim_y(dr: md.DRace, rng: np.random.Generator, extra_logit: np.ndarray | None = None) -> dict:
    """y は乱数だけ: logit = log q(+ 陽性の対照で植えた効果)から Plackett–Luce で全着順を引く。"""
    logit = np.log(dr.q) if extra_logit is None else np.log(dr.q) + extra_logit
    pos = md.simulate_order(logit, rng)
    return {k: int(p) for k, p in zip(dr.keys, pos)}


def load_all(cfg: dict, store_finish: bool) -> dict:
    """dry-run・run の入力。窓(着順の列あり・払戻なし)・発走予定の表・T−10 と T*−10 の行・特徴・版。"""
    t0 = time.time()
    conn, win_info = open_window(cfg, with_results=True)
    meta = race_meta(conn)
    posts, post_info = load_post_table(cfg, meta)
    odds, odds_info = load_odds(meta, posts, cfg)
    log(f"odds 読み込み {round(time.time() - t0)} 秒(jv_odds を閉じた)")
    late, late_info = late_marks(meta, posts, odds, cfg)
    resid, gb_info = gb_residuals(conn, meta, cfg["periods"]["load"][1])
    bases, build_info = build_bases(conn, meta, odds, cfg, store_finish)
    conn.close()
    log(f"特徴 {len(bases)} レース {round(time.time() - t0)} 秒")
    gb_info["attach"] = attach_gb(bases, meta, posts, odds, resid, cfg)
    gm_info = attach_gm(bases, meta, odds, cfg)
    min_r = cfg["population"]["min_runners"]
    samples, why = {v: [] for v in VERSIONS}, {v: Counter() for v in VERSIONS}
    for b in bases:
        for v in VERSIONS:
            if v == "final" and odds[b.race_id].main is None:
                continue  # 確定の版は主の行があるレースだけ(同じレースで並べる)
            dr, r = assemble(b, odds[b.race_id], v, min_r)
            why[v][r] += 1
            if dr is not None:
                dr.extra["late"] = bool(late.get(b.race_id))
                samples[v].append(dr)
    for v in VERSIONS:
        samples[v].sort(key=lambda d: (d.date, d.race_id))
    fp = {"window_race_id_sha256": win_info["race_id_sha256"], "post_table_sha256": post_info["sha256"],
          "snapshots_sha256": odds_info["snapshots_sha256"], "p37_market_sha256": sha256_file(P37_MARKET)}
    return {"bases": {b.race_id: b for b in bases}, "odds": odds, "samples": samples, "assemble": {v: dict(c) for v, c in why.items()},
            "inputs": {"window": win_info, "post_table": post_info, "odds_ts": odds_info, "late_v61": late_info,
                       "gb": gb_info, "gm": gm_info, "build": build_info},
            "fingerprint": fp, "max_date_read": {"races": win_info["max_date"], "odds_announced": odds_info["max_announced_at"]},
            "seconds_load": round(time.time() - t0)}


# ---- 当てはめ・評価(v4 と同じ形)-------------------------------------------------------------
class Prep:
    """設計行列の部品(市場の項と各群)をレースごとに 1 回だけ作る。"""

    def __init__(self, drs: list[md.DRace], knots: np.ndarray):
        self.drs = drs
        self.blocks = [md.blocks(d, knots) for d in drs]
        self.dates = [d.date for d in drs]

    def rows(self, ys: list[dict], groups: tuple[str, ...]) -> list[m2.RaceRow]:
        return [m2.RaceRow(race_id=d.race_id, date=d.date, keys=d.keys, X=np.hstack([b["M0"]] + [b[g] for g in groups]), finish=y,
                           horse_numbers=dict(zip(d.keys, d.nums)), win_odds={}, conditions=None, race_name=None,
                           no_history_share=0.0, a1_scores=[]) for d, b, y in zip(self.drs, self.blocks, ys)]


def fit_l2(train_rows, valid_rows, grid, stage) -> tuple[float, m2.ConditionalLogit, dict]:
    """nar_v4_explore.fit_l2 と同じ: L2 の候補ごとに学習で当てはめ、valid の勝ちの対数損失が最小の物。"""
    best, scores = None, {}
    names = [f"c{i}" for i in range(train_rows[0].X.shape[1])]
    for l2 in grid:
        m = m2.fit_conditional_logit(train_rows, l2, feature_names=names, stage_weights=stage)
        ll = float(tn.race_ll(tn.probs_of(m, valid_rows), valid_rows).mean())
        scores[str(l2)] = ll
        if best is None or ll < best[1]:
            best = (l2, ll, m)
    return best[0], best[2], scores


def fit_one(rows, l2, stage) -> m2.ConditionalLogit:
    return m2.fit_conditional_logit(rows, l2, feature_names=[f"c{i}" for i in range(rows[0].X.shape[1])], stage_weights=stage)


def ll_of(model, rows) -> np.ndarray:
    return tn.race_ll(tn.probs_of(model, rows), rows)


def diff_stats(ll_base: np.ndarray, ll_new: np.ndarray, dates: list[str]) -> dict:
    """nar_v4_explore.diff_stats と同じ: 正 = 新しい方が良い。開催日ブロックのブートストラップ 95%(train_nar.block_ci)。"""
    d = ll_base - ll_new
    lo, hi = tn.block_ci(d, dates)
    return {"mean": float(d.mean()), "ci95": [lo, hi], "se": (hi - lo) / (2 * 1.959963984540054), "n": int(len(d)),
            "days": len(set(dates))}


def split(drs: list[md.DRace], ys: list[dict], cfg: dict) -> dict[str, tuple[list, list]]:
    out = {}
    for p in ("train", "valid_a", "valid_b"):
        per = cfg["periods"][p]
        idx = [i for i, d in enumerate(drs) if in_period(d.date, per)]
        out[p] = ([drs[i] for i in idx], [ys[i] for i in idx])
    return out


def top3_keys(y: dict) -> list[str]:
    return [k for k, v in sorted(y.items(), key=lambda kv: kv[1]) if v < md.DNF][:3]


def binary_ll(p: np.ndarray, a: np.ndarray) -> float:
    p = np.clip(p, 1e-9, 1 - 1e-9)
    return float(-(a * np.log(p) + (1 - a) * np.log(1 - p)).mean())


def select(tr, va, cfg) -> dict:
    """M0 → 群を固定の順序で 1 つずつ足す前進選択(valid_a の改善の 95% 区間の下限 > 0 の群だけ残す。phase122 v4 の規則)。"""
    grid, stage = tuple(cfg["fit"]["l2_grid"]), tuple(cfg["fit"]["stage_weights"])
    (dtr, ytr), (dva, yva) = tr, va
    knots = md.knots_of([np.log(d.q) for d in dtr])
    ptr, pva = Prep(dtr, knots), Prep(dva, knots)
    l2_0, m0, sc0 = fit_l2(ptr.rows(ytr, ()), pva.rows(yva, ()), grid, stage)
    ll_a_cur = ll_of(m0, pva.rows(yva, ()))
    steps = [{"groups": [], "l2": l2_0, "l2_scores": sc0, "logloss_a": float(ll_a_cur.mean())}]
    chosen, cur, cur_l2 = (), m0, l2_0
    for g in md.GROUPS:
        trial = chosen + (g,)
        rva = pva.rows(yva, trial)
        l2, m, sc = fit_l2(ptr.rows(ytr, trial), rva, grid, stage)
        ll_a = ll_of(m, rva)
        st = diff_stats(ll_a_cur, ll_a, pva.dates)
        keep = st["ci95"][0] > cfg["selection"]["keep_if_ci95_lower_above"]
        steps.append({"groups": list(trial), "l2": l2, "l2_scores": sc, "logloss_a": float(ll_a.mean()), "diff_vs_current": st,
                      "kept": bool(keep), "width": md.GROUP_WIDTH[g]})
        if keep:
            chosen, cur, cur_l2, ll_a_cur = trial, m, l2, ll_a
    return {"knots": knots, "m0": m0, "l2_0": l2_0, "model": cur, "l2": cur_l2, "chosen": chosen, "steps": steps,
            "n_fits": len(steps) * len(grid)}


def effect_on(sel: dict, drs, ys) -> tuple[dict, np.ndarray, np.ndarray, Prep]:
    p = Prep(drs, sel["knots"])
    ll0, ll1 = ll_of(sel["m0"], p.rows(ys, ())), ll_of(sel["model"], p.rows(ys, sel["chosen"]))
    return diff_stats(ll0, ll1, p.dates), ll0, ll1, p


def power_block(effect: dict, cfg: dict) -> dict:
    n_b = effect["n"]
    per_month = n_b / 12.0
    se = effect["se"]
    out = {"races_per_month_valid_b": per_month, "by_months": {}, "races_needed": {}}
    for mo in cfg["power"]["forward_months"]:
        out["by_months"][str(mo)] = md.power_forward(effect["mean"], effect["ci95"], n_b, max(1, round(mo * per_month)))
    near = max(min(effect["ci95"]), 0.0) if effect["mean"] > 0 else 0.0
    for name, e in (("half", effect["mean"] / 2), ("ci_near_zero", near)):
        for pw in (0.5, 0.8):
            n = md.races_needed(se, n_b, e, pw)
            out["races_needed"][f"{name}_{int(pw * 100)}"] = {"effect": e, "races": n,
                                                              "months": (n / per_month) if (n and per_month) else None}
    out["m_reference"] = {"half_of_valid_b": effect["mean"] / 2, **cfg["power"]["m_reference"]}
    return out


def calib_win(probs: list[np.ndarray], ys: list[dict], drs) -> dict:
    act = np.concatenate([[1.0 if y[k] == 1 else 0.0 for k in d.keys] for d, y in zip(drs, ys)])
    return tn.calibration_groups(np.concatenate(probs), act)


def market_lambdas(drs, ys) -> tuple[float, float]:
    """3着内の版の Harville の λ は市場(その版の q)で当てはめる(v6。λ=1 は使わない)。"""
    return fit_place_lambdas([({k: float(x) for k, x in zip(d.keys, d.q)}, top3_keys(y)) for d, y in zip(drs, ys) if len(top3_keys(y)) == 3])


def harville_top3(win: np.ndarray, keys: list[str], lam: tuple[float, float]) -> np.ndarray:
    fp = compute_finish_probabilities({k: float(x) for k, x in zip(keys, win)}, lam[0], lam[1])
    return np.array([fp.top3[k] for k in keys])


def ma_expected(train, valid_b, fit_period) -> tuple[dict, dict]:
    """M-a(horse_aptitude.market と同じ手順: 1÷オッズの正規化 → Harville の λ → ロジスティックの校正 → 合計 3)を学習の期間で当て、
    valid_b の見込み。オッズは 1÷q(正規化で q に戻る)。"""
    recs = []
    for (drs, ys) in (train, valid_b):
        for d, y in zip(drs, ys):
            rs = [ha.Runner(k, n, (y[k] if y[k] < md.DNF else None), None, None, None, 1.0 / float(qq))
                  for k, n, qq in zip(d.keys, d.nums, d.q)]
            recs.append(ha.RaceRec(d.race_id, d.date, None, d.extra.get("surface"), None, None, rs))
    par = ha.market(recs, fit_period=tuple(fit_period))
    exp = {(r.race_id, x.horse_id): x.exp3 for r in recs for x in r.runners}
    return exp, par


def describe_b(sel: dict, tr, vb, cfg: dict) -> dict:
    """記述(判定に使わない): 勝率・3着内の校正、3着内の直接の版、D ÷ 市場 の比の上下 10% の 3着内の 実際 − 見込み(M-a)。"""
    (dtr, ytr), (dvb, yvb) = tr, vb
    p = Prep(dvb, sel["knots"])
    rows0, rows1 = p.rows(yvb, ()), p.rows(yvb, sel["chosen"])
    pw0, pw1 = tn.probs_of(sel["m0"], rows0), tn.probs_of(sel["model"], rows1)
    lam = market_lambdas(dtr, ytr)
    big = [i for i, d in enumerate(dvb) if d.n >= cfg["describe"]["top3_min_runners"]]
    a3 = np.concatenate([[1.0 if yvb[i][k] <= 3 else 0.0 for k in dvb[i].keys] for i in big])
    t0 = np.concatenate([harville_top3(pw0[i], dvb[i].keys, lam) for i in big])
    t1 = np.concatenate([harville_top3(pw1[i], dvb[i].keys, lam) for i in big])
    # 3着内を直接の目的にした版: 1 着は D の勝率、2・3 着は stage_weights (0,1,1) の場所のモデルのスコア(nar_model 方法3 の形)
    ptr = Prep(dtr, sel["knots"])
    place = fit_one(ptr.rows(ytr, sel["chosen"]), sel["l2"], tuple(cfg["top3_version"]["stage_weights"]))
    t2 = np.concatenate([nm.place_finish_probs(pw1[i], place.scores(rows1[i].X), 1.0, 1.0)[1] for i in big])
    out = {"lambda_market": {"lam2": lam[0], "lam3": lam[1]},
           "calibration_win": {"M0": calib_win(pw0, yvb, dvb), "D": calib_win(pw1, yvb, dvb)},
           "top3": {"races": len(big), "M0_harville": {"logloss": binary_ll(t0, a3), "calibration": tn.calibration_groups(t0, a3)},
                    "D_harville": {"logloss": binary_ll(t1, a3), "calibration": tn.calibration_groups(t1, a3)},
                    "D_direct_place_model": {"logloss": binary_ll(t2, a3), "calibration": tn.calibration_groups(t2, a3),
                                             "note": "1 着は D の勝率、2・3 着は (0,1,1) の場所のモデル(λ=1 = そのモデル自身の尤度の尺度)"}}}
    # D ÷ 市場 の比の上下 10%(帯 × 人気帯、監査 E2)
    exp, par = ma_expected(tr, vb, cfg["periods"]["train"])
    ratio, act, e3, band = [], [], [], []
    for d, y, pw in zip(dvb, yvb, pw1):
        rk = md.pop_ranks(d.q, d.nums)
        for j, k in enumerate(d.keys):
            ratio.append(float(pw[j] / d.q[j]))
            act.append(1.0 if y[k] <= 3 else 0.0)
            e3.append(exp[(d.race_id, k)])
            band.append(next(f"{lo}-{hi}" for lo, hi in md.POP_BANDS if lo <= rk[j] <= hi))
    ratio, act, e3 = np.array(ratio), np.array(act), np.array(e3)
    hi_cut, lo_cut = np.quantile(ratio, 1 - cfg["describe"]["ratio_tail"]), np.quantile(ratio, cfg["describe"]["ratio_tail"])
    tails = {}
    for name, mask in (("top", ratio >= hi_cut), ("bottom", ratio <= lo_cut)):
        rows = {"n": int(mask.sum()), "actual_top3": float(act[mask].mean()), "expected_top3_ma": float(e3[mask].mean()),
                "diff_pt": float((act[mask] - e3[mask]).mean() * 100), "by_pop_band": {}}
        for bnd in sorted(set(band)):
            mm = mask & (np.array(band) == bnd)
            if mm.sum():
                rows["by_pop_band"][bnd] = {"n": int(mm.sum()), "diff_pt": float((act[mm] - e3[mm]).mean() * 100)}
        tails[name] = rows
    out["ratio_tails"] = {"cut": {"top": float(hi_cut), "bottom": float(lo_cut)}, "ma_params": par, **tails}
    return out


def refit_version(sel: dict, tr, vb, cfg: dict) -> dict:
    """副の版: 群は主の選択のまま(選び直さない)、同じ L2 で学習に当てはめ直し(節はその版の学習の log q)、valid_b で D。"""
    stage = tuple(cfg["fit"]["stage_weights"])
    (dtr, ytr), (dvb, yvb) = tr, vb
    if not dtr or not dvb:
        return {"races_train": len(dtr), "races_b": len(dvb)}
    knots = md.knots_of([np.log(d.q) for d in dtr])
    ptr, pvb = Prep(dtr, knots), Prep(dvb, knots)
    m0 = fit_one(ptr.rows(ytr, ()), sel["l2_0"], stage)
    m1 = fit_one(ptr.rows(ytr, sel["chosen"]), sel["l2"], stage) if sel["chosen"] else m0
    ll0, ll1 = ll_of(m0, pvb.rows(yvb, ())), ll_of(m1, pvb.rows(yvb, sel["chosen"]))
    return {"races_train": len(dtr), "effect_b": diff_stats(ll0, ll1, pvb.dates), "logloss_b": {"M0": float(ll0.mean()), "D": float(ll1.mean())},
            "knots": knots.tolist(), "_ll": (ll0, ll1, [d.race_id for d in dvb])}


def explore_once(samples: dict, ys: dict, cfg: dict, full: bool, null_diag: bool = False) -> tuple[dict, dict]:
    """主の前進選択と valid_b の効果量。full のとき副の版・記述・暫定のモデル(学習 + 検証で当てはめ直し)も。"""
    t0 = time.time()
    sp = split(samples["main"], ys["main"], cfg)
    sel = select(sp["train"], sp["valid_a"], cfg)
    eff, ll_b0, ll_b1, pvb = effect_on(sel, *sp["valid_b"])
    names = md.column_names(sel["chosen"])
    out = {"rows": {p: len(sp[p][0]) for p in sp}, "days": {p: len({d.date for d in sp[p][0]}) for p in sp},
           "knots": sel["knots"].tolist(), "steps": sel["steps"], "chosen": list(sel["chosen"]), "l2": sel["l2"], "l2_m0": sel["l2_0"],
           "n_fits": sel["n_fits"], "effect_b": eff, "logloss_b": {"M0": float(ll_b0.mean()), "D": float(ll_b1.mean())},
           "power": power_block(eff, cfg),
           "coef": {"names": names, "D": sel["model"].coef, "M0": sel["m0"].coef}}
    models = {"sel": sel}
    stage = tuple(cfg["fit"]["stage_weights"])
    if null_diag:  # 帰無の点検だけ: 群を全部入れた版(最小の L2)の valid_b の D(漏れがあれば正に大きく出る)
        ptr = Prep(sp["train"][0], sel["knots"])
        mall = fit_one(ptr.rows(sp["train"][1], md.GROUPS), min(cfg["fit"]["l2_grid"]), stage)
        lla = ll_of(mall, pvb.rows(sp["valid_b"][1], md.GROUPS))
        out["null_all_groups_b"] = diff_stats(ll_b0, lla, pvb.dates)
    if full:
        n_fits = sel["n_fits"]
        out["describe_b"] = describe_b(sel, sp["train"], sp["valid_b"], cfg)
        n_fits += 1
        sec = {}
        # (i) 遅れの感度(v6.1): 遅れの印のレースを学習・valid_b の両方から除いた版
        keep = lambda pair: ([d for d in pair[0] if not d.extra.get("late")], [y for d, y in zip(*pair) if not d.extra.get("late")])  # noqa: E731
        r = refit_version(sel, keep(sp["train"]), keep(sp["valid_b"]), cfg)
        r.pop("_ll", None)
        sec["exclude_late_v61"] = r
        n_fits += 2
        # (ii) T*−10(同じ群・同じ L2 で当てはめ直し)と、主と同じレースでの比較
        if samples.get("star"):
            spx = split(samples["star"], ys["star"], cfg)
            r = refit_version(sel, spx["train"], spx["valid_b"], cfg)
            ll0s, ll1s, rids = r.pop("_ll", (None, None, []))
            main_b = {d.race_id: (i, d.at) for i, d in enumerate(sp["valid_b"][0])}
            star_at = {d.race_id: d.at for d in spx["valid_b"][0]}
            common = [(main_b[rid][0], j) for j, rid in enumerate(rids) if rid in main_b]
            if common:
                im, js = [c[0] for c in common], [c[1] for c in common]
                dates = [sp["valid_b"][0][i].date for i in im]
                differ = [k for k, (i, j) in enumerate(common) if main_b[rids[j]][1] != star_at[rids[j]]]
                r["common_races_b"] = {"n": len(common), "main": diff_stats(ll_b0[im], ll_b1[im], dates),
                                       "star": diff_stats(ll0s[js], ll1s[js], dates), "row_differs": len(differ)}
                if len(differ) >= 2:
                    dd = [dates[k] for k in differ]
                    r["common_races_b"]["subset_row_differs"] = {
                        "main": diff_stats(ll_b0[[im[k] for k in differ]], ll_b1[[im[k] for k in differ]], dd),
                        "star": diff_stats(ll0s[[js[k] for k in differ]], ll1s[[js[k] for k in differ]], dd)}
            sec["t_star_minus_10"] = r
            n_fits += 2
        # (iii) 確定オッズを土台にした版(時点のずれの大きさの目安。主の行があるレースだけ)
        if samples.get("final"):
            spf = split(samples["final"], ys["final"], cfg)
            r = refit_version(sel, spf["train"], spf["valid_b"], cfg)
            r.pop("_ll", None)
            sec["final_odds"] = r
            n_fits += 2
        out["secondary"] = sec
        # 暫定のモデル(学習 + valid_a + valid_b で当てはめ直し。L2 は valid_a で選んだ値、節は学習の値。v4 と同じ)
        alld = sp["train"][0] + sp["valid_a"][0] + sp["valid_b"][0]
        ally = sp["train"][1] + sp["valid_a"][1] + sp["valid_b"][1]
        pall = Prep(alld, sel["knots"])
        final0 = fit_one(pall.rows(ally, ()), sel["l2_0"], stage)
        final1 = fit_one(pall.rows(ally, sel["chosen"]), sel["l2"], stage) if sel["chosen"] else final0
        models.update({"final_m0": final0, "final_d": final1, "lambda_market": out["describe_b"]["lambda_market"]})
        n_fits += 2
        out["n_fits_total"] = n_fits
    out["seconds"] = round(time.time() - t0)
    return out, models


# ---- dry-run ----------------------------------------------------------------------------------
def summarize_null(res: dict, cfg: dict) -> dict:
    e = res["effect_b"]
    k = cfg["dry_run"]["criteria"]["null_effect_b_within_se"]
    return {"chosen": res["chosen"], "kept_any": bool(res["chosen"]),
            "steps": [{"groups": s["groups"], "l2": s["l2"], "diff_a": {kk: s["diff_vs_current"][kk] for kk in ("mean", "ci95")}, "kept": s["kept"]}
                      for s in res["steps"][1:]],
            "effect_b": {kk: e[kk] for kk in ("mean", "ci95", "se", "n", "days")},
            "effect_b_within": bool(abs(e["mean"]) <= k * e["se"] + 1e-15),
            "null_all_groups_b": {kk: res["null_all_groups_b"][kk] for kk in ("mean", "ci95", "se")} if res.get("null_all_groups_b") else None,
            "seconds": res["seconds"]}


def planted_logit(drs: list[md.DRace], train_period, feature: str, beta: float) -> tuple[list[np.ndarray], dict]:
    """陽性の対照: β × (fig_last を学習の期間の全馬の平均・標準偏差で標準化した値)。fit_conditional_logit の標準化と同じ尺度。"""
    j = md.G3_FEATURES.index(feature)
    vals = np.concatenate([d.g3[:, j] for d in drs if in_period(d.date, train_period)])
    mu, sd = float(vals.mean()), float(vals.std())
    return [beta * (d.g3[:, j] - mu) / sd for d in drs], {"mean": mu, "std": sd, "n_train_horses": int(vals.size)}


def dry_core(samples: dict, cfg: dict) -> dict:
    """dry-run の本体(y は sim_y の乱数だけ。real_y は呼ばない)。帰無の種ごとの前進選択・valid_b の D と、陽性の対照。"""
    dc = cfg["dry_run"]
    runs, first = {}, None
    for i, seed in enumerate(dc["seeds_null"]):
        rng = np.random.default_rng(seed)
        vers = tuple(v for v in VERSIONS if samples.get(v)) if i == 0 else ("main",)
        ys = {v: [sim_y(d, rng) for d in samples[v]] for v in vers}
        res, _models = explore_once(samples, ys, cfg, full=(i == 0), null_diag=True)
        runs[f"null_{seed}"] = summarize_null(res, cfg)
        if i == 0:
            first = res
        log(f"帰無 seed {seed}: 選ばれた群 {res['chosen']} valid_b の D {res['effect_b']['mean']:+.5f} ({res['seconds']} 秒)")
    pc = dc["positive_control"]
    extra, zinfo = planted_logit(samples["main"], cfg["periods"]["train"], pc["feature"], pc["beta"])
    rng = np.random.default_rng(dc["seed_positive"])
    ys = {"main": [sim_y(d, rng, x) for d, x in zip(samples["main"], extra)]}
    res_p, models_p = explore_once({"main": samples["main"]}, ys, cfg, full=False)
    names = res_p["coef"]["names"]
    coef = float(models_p["sel"]["model"].coef[names.index(pc["feature"])]) if pc["feature"] in names else None
    log(f"陽性の対照: 選ばれた群 {res_p['chosen']} {pc['feature']} の係数 {coef} (植えた β {pc['beta']})")
    crit = dc["criteria"]
    nulls = list(runs.values())
    share = sum(r["kept_any"] for r in nulls) / len(nulls)
    within = all(r["effect_b_within"] for r in nulls)
    pos_sel = pc["group"] in res_p["chosen"]
    pos_coef = coef is not None and abs(coef - pc["beta"]) <= crit["positive_coef_within"] * pc["beta"]
    verdict = {"null_selected_share": share, "null_selected_share_ok": share <= crit["null_selected_share_max"],
               "null_effect_b_within_all": within, "positive_selected": pos_sel, "positive_coef": coef,
               "positive_coef_ok": bool(pos_coef), "criteria": crit}
    verdict["pass"] = bool(verdict["null_selected_share_ok"] and within and pos_sel and pos_coef)
    positive = {"group": pc["group"], "feature": pc["feature"], "beta": pc["beta"], "z": zinfo, "seed": dc["seed_positive"],
                "chosen": res_p["chosen"], "coef": coef, "steps": summarize_null(res_p, cfg)["steps"],
                "effect_b": {k: res_p["effect_b"][k] for k in ("mean", "ci95", "se", "n")}}
    small = None
    if dc.get("positive_control_small"):  # 判定に使わない: 小さい効果(D の想定の大きさに近い)で選択の規則が選べるかの目安
        bs = dc["positive_control_small"]["beta"]
        extra_s, _z = planted_logit(samples["main"], cfg["periods"]["train"], pc["feature"], bs)
        rng = np.random.default_rng(dc["seed_positive"])
        ys = {"main": [sim_y(d, rng, x) for d, x in zip(samples["main"], extra_s)]}
        res_s, models_s = explore_once({"main": samples["main"]}, ys, cfg, full=False)
        nm_s = res_s["coef"]["names"]
        small = {"beta": bs, "gating": False, "seed": dc["seed_positive"], "chosen": res_s["chosen"],
                 "coef": float(models_s["sel"]["model"].coef[nm_s.index(pc["feature"])]) if pc["feature"] in nm_s else None,
                 "steps": summarize_null(res_s, cfg)["steps"], "effect_b": {k: res_s["effect_b"][k] for k in ("mean", "ci95", "se", "n")}}
        log(f"小さい陽性(判定に使わない β {bs}): 選ばれた群 {res_s['chosen']}")
    return {"runs": runs, "pipeline_check_seed0": first, "positive_control": positive, "positive_control_small": small,
            "verdict": verdict}


def run_dry() -> tuple[dict, int]:
    cfg, cfg_sha = load_config()
    head, dirty = git_state()
    quiet = check_quiet_time(cfg)
    t0 = time.time()
    tn.check_central_freeze()
    previous = []
    if DRY.exists():  # 前の dry-run の合否も残す(やり直しの記録。dry-run は何度でもよい)
        old = json.loads(DRY.read_text(encoding="utf-8"))
        previous = old.get("previous_attempts", []) + [{
            "made_at": old.get("made_at"), "code_sha256": old.get("code_sha256"), "config_sha256": old.get("config_sha256"),
            "verdict": {k: v for k, v in (old.get("verdict") or {}).items() if k != "criteria"},
            "positive_control": {k: (old.get("positive_control") or {}).get(k) for k in ("beta", "seed", "chosen", "coef", "steps")}}]
    data = load_all(cfg, store_finish=False)  # 着順は RaceBase に入れない(y は乱数だけ)
    core = dry_core(data["samples"], cfg)
    out = {"kind": "dry_run", "made_at": datetime.now(JST).isoformat(timespec="seconds"), "commit": head, "dirty": dirty,
           "code_sha256": code_sha256(), "config_sha256": cfg_sha, "quiet_check": quiet, "previous_attempts": previous,
           "inputs": data["inputs"], "fingerprint": data["fingerprint"], "max_date_read": data["max_date_read"],
           "assemble": data["assemble"], "samples": {v: len(s) for v, s in data["samples"].items()},
           "y": "乱数だけ(対象のレースの本物の着順は y に使っていない。RaceBase に着順を入れていない)",
           "simulation": cfg["dry_run"]["simulation"], **core, "limitation": cfg["time_point"]["limitation"],
           "seconds": round(time.time() - t0)}
    tn.check_central_freeze()
    write_json(DRY, out)
    return out, (0 if core["verdict"]["pass"] else 3)


# ---- 本番(1 回だけ)------------------------------------------------------------------------------
def guard_run(cfg: dict, cfg_sha: str) -> dict:
    """--run の前の守り(入力を読む前に分かる物)。"""
    for p in (OUT, STARTED):
        if p.exists():
            raise SystemExit(f"{p.name} が既にある(--run は 1 回だけ)。やり直すなら台帳に行を足して別の版で")
    head, dirty = git_state()
    if dirty:
        raise SystemExit("scripts・src・config に未コミットの変更がある")
    if not committed_clean(CONFIG) or not committed_clean(THIS) or not committed_clean(ROOT / "src" / "keiba_ai" / "market_d.py"):
        raise SystemExit("config・market_d.py・このスクリプトがコミットされていないか変更がある")
    post = ROOT / cfg["time_point"]["post_table"]
    if not committed_clean(post):
        raise SystemExit(f"{cfg['time_point']['post_table']} がコミットされていないか変更がある")
    for rel in cfg["run_after_files"]:
        if not (ROOT / rel).exists():
            raise SystemExit(f"{rel} が無い(phase146 の candidates.json の固定と S3 の後に --run。設計 §11 v6)")
    if cfg_sha[:16] not in LEDGER.read_text(encoding="utf-8"):
        raise SystemExit(f"oos_ledger に phase131 の開始の行(config の sha256 の先頭 {cfg_sha[:16]})が無い")
    code = code_sha256()
    for p, need_pass in ((COUNTS, False), (DRY, True)):
        if not p.exists():
            raise SystemExit(f"{p.name} が無い(先に --counts と --dry-run)")
        rec = json.loads(p.read_text(encoding="utf-8"))
        if rec.get("code_sha256") != code or rec.get("config_sha256") != cfg_sha:
            raise SystemExit(f"{p.name} の時点とコード・config が違う(作り直す)")
        if need_pass and not rec.get("verdict", {}).get("pass"):
            raise SystemExit("dry_run.json の合否が通っていない")
    counts = json.loads(COUNTS.read_text(encoding="utf-8"))
    if not all(counts["judgeable"].values()):
        raise SystemExit(f"欠けの割合が上限 {cfg['missing_max_share']} を越える期間がある: {counts['judgeable']}(判定しない)")
    return {"head": head, "code_sha256": code}


def run_explore() -> dict:
    cfg, cfg_sha = load_config()
    g = guard_run(cfg, cfg_sha)
    quiet = check_quiet_time(cfg)
    t0 = time.time()
    tn.check_central_freeze()
    data = load_all(cfg, store_finish=True)
    dry = json.loads(DRY.read_text(encoding="utf-8"))
    if dry["fingerprint"] != data["fingerprint"]:
        raise SystemExit(f"入力の指紋が dry-run の時点と違う: {dry['fingerprint']} / {data['fingerprint']}(作り直す)")
    write_json(STARTED, {"at": datetime.now(JST).isoformat(timespec="seconds"), **g, "config_sha256": cfg_sha,
                         "fingerprint": data["fingerprint"]})
    samples, ys, dropped = {}, {}, {}
    for v in VERSIONS:
        keep, yy, c = [], [], Counter()
        for d in data["samples"][v]:
            y, why = real_y(data["bases"][d.race_id], d)
            c[why] += 1
            if y is not None:
                keep.append(d)
                yy.append(y)
        samples[v], ys[v], dropped[v] = keep, yy, dict(c)
    res, models = explore_once(samples, ys, cfg, full=True)
    n_late_scr = sum(1 for d in samples["main"] for n in d.nums if not data["bases"][d.race_id].horses[n].final_odds)
    out = {"kind": "run", "made_at": datetime.now(JST).isoformat(timespec="seconds"), "commit": g["head"],
           "code_sha256": g["code_sha256"], "config_sha256": cfg_sha, "quiet_check": quiet,
           "inputs": data["inputs"], "fingerprint": data["fingerprint"], "max_date_read": data["max_date_read"],
           "assemble": data["assemble"], "y_rows": dropped, "late_scratch_horses_in_main": n_late_scr,
           **res, "limitation": cfg["time_point"]["limitation"], "seconds": round(time.time() - t0),
           "note": "開発の探索(Stage 1、汚染あり: 群の順序の出どころ M003・phase109 が 2021〜2024)。採用の判定は Forward だけ。"
                   "valid_b(2024)の効果量はインサンプル側に振れうる(§4)。探索の結論は検出力と優先度だけ"}
    write_json(OUT, out)
    sel = models["sel"]
    write_json(MODEL_OUT, {"status": "provisional(phase131、登録の前。Forward の固定のモデルは登録で決める)",
                           "knots": sel["knots"].tolist(), "groups": list(sel["chosen"]), "column_names": md.column_names(sel["chosen"]),
                           "l2": sel["l2"], "model": models["final_d"].__dict__, "m0": {"l2": sel["l2_0"], "model": models["final_m0"].__dict__},
                           "lambda_market": models["lambda_market"], "fit_period": [cfg["periods"]["train"][0], cfg["periods"]["valid_b"][1]],
                           "explore_commit": g["head"], "config_sha256": cfg_sha, "made_at": out["made_at"]})
    tn.check_central_freeze()
    return out


def main(argv: list[str]) -> int:
    try:
        sys.stdout.reconfigure(errors="replace")
    except AttributeError:
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--counts", action="store_true")
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--run", action="store_true")
    a = ap.parse_args(argv)
    if a.counts:
        out = run_counts()
        print(json.dumps({"by_period": {p: {k: v for k, v in x.items() if k in ("races", "flat", "main_ok", "main_missing_share", "late_v61")}
                                        for p, x in out["by_period"].items()}, "judgeable": out["judgeable"], "seconds": out["seconds"]},
                         ensure_ascii=False, default=_json_default))
        return 0
    if a.dry_run:
        out, rc = run_dry()
        print(json.dumps({"verdict": out["verdict"], "samples": out["samples"], "seconds": out["seconds"]}, ensure_ascii=False, default=_json_default))
        return rc
    out = run_explore()
    print(json.dumps({"chosen": out["chosen"], "effect_b": out["effect_b"], "seconds": out["seconds"]}, ensure_ascii=False, default=_json_default))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
