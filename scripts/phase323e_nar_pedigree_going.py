"""phase323e 地方の血統 × 馬場(父ごとの道悪の差。中央に出たことのある馬の中で)。設計 reports/phase323e_nar_pedigree_going_design.md。

測るだけ。予想・画面・札・記録は変えない。phase323・phase306 の関数は import して呼ぶだけ(スクリプトは変えない)。外部アクセスなし。
地方は 2023-10-01〜2026-06-30 だけ(load_window_nar。2026-07〜09 の取り置きと 10 月からの前向きの記録は読まない)。

- 父は keiba_extra.db の pedigree(keiba.db・keiba_hist.db = 中央に出た馬だけを取った物)。馬の番号は JV と同じ。
- 場の 2 群: 遅くなる群 = 船橋・川崎・笠松・園田(phase306 の SLOW_WHEN_WET)、速くなる群 = 残りの 10 場。帯広・芝は外す。
- 主の道悪 = 重・不良、比べる側 = 良(稍重は参考)。馬の中の差は、その群の中の馬の主な場の走だけで作り、場ごとに中心化する。
- 帰無 = 父の名札を「主な場 × 生まれ年」の中で付け替える。向きの一致 = 速くなる群で、中央の表(config/wet_dirt_sire.json)の値と
  地方の父の d の相関(中央の表に入った馬は外す)。

  uv run python scripts/phase323e_nar_pedigree_going.py --counts   件数と門 2 つ(作り物の結果だけ。本物の 3着内は作らない。1 回だけ)
  uv run python scripts/phase323e_nar_pedigree_going.py --run      表と読み(1 回だけ。門が通り、台帳 6 章の開始の行が要る)
  --off-hours を付けると土日・夜でも動かす(ユーザーの指示のときだけ)。keiba_nar.db の書き込みが無い時間に動かす(journal が delete)。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unicodedata
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase306_nar_going as p306  # noqa: E402  (呼ぶだけ)
import phase323_pedigree_going as g323  # noqa: E402  (呼ぶだけ)
from db_window_nar import NAR_DB, NAR_LIMIT, WindowError, load_window_nar  # noqa: E402
from hist_recheck import TABLES as _TABLES  # noqa: E402

COPY_TABLES = {k: _TABLES[k] for k in ("races", "entries")}  # 払戻は写さない(読む時間を短く)

THIS = Path(__file__).resolve()
OUT_DIR = ROOT / "reports" / "phase323e_logs"
COUNTS_JSON, RUN_JSON = OUT_DIR / "counts.json", OUT_DIR / "run.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
LEDGER_CH6 = "## 6. 表示が登録"
LEDGER_MARK = "phase323e run の開始の行"
EXTRA_DB = ROOT / "keiba_extra.db"
JV_DBS = (ROOT / "keiba_jv_old.db", ROOT / "keiba_jv.db")
CENTRAL_TABLE = ROOT / "config" / "wet_dirt_sire.json"
DEPS = ("scripts/phase323e_nar_pedigree_going.py", "scripts/phase323_pedigree_going.py", "scripts/phase306_nar_going.py",
        "scripts/db_window_nar.py", "scripts/db_window.py", "scripts/hist_recheck.py", "config/wet_dirt_sire.json")

# ---- 窓と数(設計 1〜4 章。run の前に固定) ----------------------------------------------------------------
WINDOW = ("2023-10-01", "2026-06-30")
CENTRAL_WINDOW = ("2012-01-01", "2024-03-29")      # 中央の表(phase323 の部 A)の窓
TRACKS = dict(p306.TRACKS)                         # 帯広(65)は入っていない
SLOW = tuple(p306.SLOW_WHEN_WET)
CELLS = ("速くなる群", "遅くなる群")
GOING4 = ("良", "稍重", "重", "不良")
WET_MAIN, GOOD = ("重", "不良"), ("良",)          # 主の道悪(10/09 ユーザーの固定。稍重は入れない)
MIN_RUNNERS = 5
MIN_TABLE, MIN_CARRY = 30, 15
N_PERM, N_PERM_SIM = 2000, 200
GATE_WORLDS, PLANT_WORLDS = 200, 40
GATE_MAX = {"速くなる群": 10, "遅くなる群": 10, "carry": 20}   # 差なしの 200 世界で越えてよい本数(名目の 2 倍。1 本ごと、世界の種ごと)
PLANT_HIT = 20                                  # 40 世界中この本数以上で「見つかる」
KAPPA, DAY_SIGMA, BAND_SIGMA = 0.2, 0.5, 0.3
PLANTS_PT, CARRY_K = (1.0, 2.0, 3.0), (1.0, 0.5)
READ_TAU_PT = 2.0
NAR_BANDS = ((1200, "〜1200"), (1500, "1201〜1500"), (1800, "1501〜1800"), (99999, "1801〜"))
JRA_AFF = ("JRA", "中央", "美浦", "栗東")       # 交流戦に出た中央所属の走は馬の中の差に入れない
IDLE_MIN = 15                                   # keiba_nar.db の最後の書き込みからこの分数が経つまで読まない
SEED = 3235


def log(msg: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


# ---- 区分(テスト 1) -----------------------------------------------------------------------------------
def going4(cond) -> str | None:
    return g323.going4(cond)


def group_of(track: str | None, surface: str | None) -> str | None:
    """場と芝ダ → 群。帯広・芝・14 場の外は None。"""
    t = str(track or "")
    if t not in TRACKS or surface != "ダート":
        return None
    return "遅くなる群" if t in SLOW else "速くなる群"


def arm(g4: np.ndarray, side: str = "重不良") -> tuple[np.ndarray, np.ndarray]:
    """(道悪の側, 良の側)。主は 重・不良、参考は 稍重。"""
    wet = np.isin(g4, WET_MAIN if side == "重不良" else ("稍重",))
    return wet, np.isin(g4, GOOD)


def dist_band(d) -> str:
    if d is None:
        return "?"
    return next(name for hi, name in NAR_BANDS if int(d) <= hi)


def is_jra(aff) -> bool:
    a = str(aff or "")
    return any(k in a for k in JRA_AFF)


def norm_name(s) -> str:
    return unicodedata.normalize("NFKC", str(s or "")).strip()


def birth_of(hid: str, jv_birth: dict) -> str:
    b = jv_birth.get(hid)
    if b:
        return str(b)[:4]
    h = str(hid)
    return h[:4] if h[:4].isdigit() and 1990 <= int(h[:4]) <= 2025 else "?"


# ---- 馬の主な場(テスト 2) ------------------------------------------------------------------------------
def main_venue_mask(hid: np.ndarray, track: np.ndarray) -> tuple[np.ndarray, dict]:
    """馬ごとに走の一番多い場(同数なら場の番号の小さい方)を決め、その場の走だけを True にする。"""
    pairs = np.char.add(np.char.add(hid.astype(str), "|"), track.astype(str))
    up, cnt = np.unique(pairs, return_counts=True)
    best: dict = {}
    for key, c in zip(up, cnt):
        h, t = key.rsplit("|", 1)
        if h not in best or c > best[h][1] or (c == best[h][1] and t < best[h][0]):
            best[h] = (t, int(c))
    main = {h: t for h, (t, _c) in best.items()}
    return np.array([main.get(h) == t for h, t in zip(hid, track)]), main


def cell(cols: dict, grp: str, side: str = "重不良", horses: set | None = None) -> dict | None:
    """1 つの群の馬ごとの d_h(主な場の走だけ、場ごとに中心化)と層(主な場 × 生まれ年 × 主な距離帯)。vals は (走, 量)。"""
    m = (cols["grp"] == grp) & (cols["sire"] != "") & ~cols["jra"]
    if horses is not None:
        m &= ~np.isin(cols["hid"], list(horses))
    wet, good = arm(cols["g4"], side)
    m &= wet | good
    idx = np.flatnonzero(m)
    if not len(idx):
        return None
    keep, main = main_venue_mask(cols["hid"][idx], cols["track"][idx])
    idx = idx[keep]
    hc = g323.horse_cells(cols["hid"][idx], cols["sire"][idx], wet[idx], good[idx], cols["vals"][idx], cols["band"][idx])
    if not len(hc["hid"]):
        return None
    venue = np.array([main[h] for h in hc["hid"]])
    d = hc["d"].copy()
    for v in np.unique(venue):
        s = venue == v
        for k in range(d.shape[1]):
            d[s, k] = g323.center(d[s, k], hc["w"][s])
    up, pi = np.unique(hc["par"], return_inverse=True)
    birth = np.array([birth_of(h, cols["birth"]) for h in hc["hid"]])
    key = np.char.add(np.char.add(np.char.add(np.char.add(venue, "|"), birth), "|"), hc["band"].astype(str))
    strata = np.unique(key, return_inverse=True)[1]
    return {**hc, "d": d, "venue": venue, "up": up, "pi": pi, "strata": strata, "birth_unknown": int((birth == "?").sum())}


# ---- 散らばりと向きの一致(テスト 3・4) --------------------------------------------------------------------
def spread_test(c: dict, k: int, n_perm: int, rng, strata: bool = True) -> dict:
    n_par = len(c["up"])
    sel = np.bincount(c["pi"], minlength=n_par) >= MIN_TABLE
    if sel.sum() < 3:
        return {"over": None, "parents": int(sel.sum()), "reason": f"{MIN_TABLE} 頭以上の父が 3 頭未満で数えられない"}
    t = g323.stat_of(c["pi"], c["d"][:, k], c["w"], n_par, sel)
    null = g323.null_stats(c["pi"], c["d"][:, k], c["w"], n_par, sel, n_perm, rng, c["strata"] if strata else None)
    q = float(np.nanpercentile(null, 97.5))
    return {"tau2": t, "tau_pt": g323.tau_pt(t), "null975": q, "over": bool(t > q), "parents": int(sel.sum()),
            "p": float((1 + np.sum(null >= t)) / (1 + len(null)))}


def carry_stat(pi: np.ndarray, d: np.ndarray, w: np.ndarray, n_par: int, central: np.ndarray, sel: np.ndarray) -> float:
    """父ごとの地方の d と中央の値の、馬の数で重みをつけた相関。"""
    dp, _vp, m = g323.parent_sums(pi, d, w, n_par)
    x, y, ww = central[sel], dp[sel], m[sel]
    ok = np.isfinite(x) & np.isfinite(y)
    x, y, ww = x[ok], y[ok], ww[ok]
    if len(x) < 5:
        return float("nan")
    mx, my = np.average(x, weights=ww), np.average(y, weights=ww)
    cov = np.average((x - mx) * (y - my), weights=ww)
    return float(cov / np.sqrt(np.average((x - mx) ** 2, weights=ww) * np.average((y - my) ** 2, weights=ww)))


def central_values(up: np.ndarray, sire_name: dict, table: dict) -> np.ndarray:
    """地方の父(netkeiba の番号)→ 中央の表の値(pt)。名前で結ぶ。無ければ nan。"""
    by_name = {norm_name(v["name"]): float(v["pt"]) for v in (table.get("values") or {}).values()}
    return np.array([by_name.get(norm_name(sire_name.get(s)), np.nan) for s in up])


def carry_test(c: dict, k: int, central: np.ndarray, n_perm: int, rng) -> dict:
    n_par = len(c["up"])
    sel = (np.bincount(c["pi"], minlength=n_par) >= MIN_CARRY) & np.isfinite(central)
    if sel.sum() < 5:
        return {"over": None, "parents": int(sel.sum()), "reason": f"両方にいて {MIN_CARRY} 頭以上の父が 5 頭未満で数えられない"}
    t = carry_stat(c["pi"], c["d"][:, k], c["w"], n_par, central, sel)
    null = np.array([carry_stat(g323.permute_labels(c["pi"], rng, c["strata"]), c["d"][:, k], c["w"], n_par, central, sel)
                     for _ in range(n_perm)])
    q = float(np.nanpercentile(null, 95))
    return {"r": t, "null95": q, "over": bool(np.isfinite(t) and t > q), "parents": int(sel.sum()),
            "p": float((1 + np.sum(null >= t)) / (1 + np.sum(np.isfinite(null))))}


# ---- 守り(テスト 5) ------------------------------------------------------------------------------------
def ledger_guard(text: str) -> None:
    at6 = text.find(LEDGER_CH6)
    n_all, n6 = text.count(LEDGER_MARK), (text[at6:].count(LEDGER_MARK) if at6 >= 0 else 0)
    if not (n_all == 1 and n6 == 1):
        raise SystemExit(f"台帳 6 章に「{LEDGER_MARK}」がちょうど 1 つでない(6 章 {n6}・全体 {n_all})")


def window_guard(end: str, max_date: str | None) -> None:
    if end > NAR_LIMIT or (max_date and max_date > NAR_LIMIT):
        raise WindowError(f"地方は {NAR_LIMIT} より後を読まない(end {end}・写しの最後 {max_date})")


def nar_idle_guard(db: Path = NAR_DB, now: float | None = None) -> dict:
    """keiba_nar.db を書いている最中(journal のファイルがある)か、最後の書き込みから IDLE_MIN 分たっていなければ止める。"""
    jr = Path(str(db) + "-journal")
    age = ((now or time.time()) - Path(db).stat().st_mtime) / 60
    if jr.exists() or age < IDLE_MIN:
        raise SystemExit(f"keiba_nar.db の書き込みから {age:.0f} 分(journal {'あり' if jr.exists() else 'なし'})。{IDLE_MIN} 分たってから")
    return {"nar_db_idle_min": round(age, 1)}


def snapshot(db: Path) -> tuple[Path, dict]:
    """keiba_nar.db のファイルを丸ごと一時の場所へ写す(SQLite のロックを取らないので取得の書き込みを止めない)。
    写す前に静けさを確かめ、写す間に書き込みがあった(更新の時刻が変わった・journal が出た)ら写しを捨てて止める。"""
    idle = nar_idle_guard(db)
    st0 = db.stat().st_mtime_ns
    tmp = Path(tempfile.mkdtemp(prefix="p323e_"))
    dst = tmp / "nar.db"
    t0 = time.time()
    shutil.copyfile(db, dst)
    sec = round(time.time() - t0, 1)
    if db.stat().st_mtime_ns != st0 or Path(str(db) + "-journal").exists():
        shutil.rmtree(tmp, ignore_errors=True)
        raise SystemExit("写している間に keiba_nar.db が書かれた。静かな時にやり直す")
    return dst, {**idle, "snapshot_sec": sec}


def once_guard(path: Path) -> None:
    if Path(path).exists():
        raise SystemExit(f"{Path(path).name} がある。この段は 1 回だけ")


def git_clean() -> None:
    rel = THIS.relative_to(ROOT).as_posix()
    tracked = subprocess.run(["git", "ls-files", "--error-unmatch", "--", rel], cwd=ROOT, capture_output=True, text=True).returncode == 0
    dirty = subprocess.run(["git", "status", "--porcelain", "--", *DEPS, "src"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    if not tracked or dirty:
        raise SystemExit(f"道具か使うコードにコミットしていない変更がある:\n{dirty or rel + ' が git に無い'}")


def sha_file(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def write_json(path: Path, obj) -> str:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tmp = Path(path).with_suffix(".json.tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    tmp.replace(path)
    return sha_file(path)


# ---- 読み込み ----------------------------------------------------------------------------------------------
def ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)


def load_pedigree() -> tuple[dict, dict]:
    """(馬 → 父の番号, 父の番号 → 名前)。"""
    conn = ro(EXTRA_DB)
    try:
        sire, name = {}, {}
        for h, sid, sn in conn.execute("SELECT horse_id, sire_id, sire_name FROM pedigree WHERE status = 'ok'"):
            if h and sid:
                sire[str(h)] = str(sid)
                name.setdefault(str(sid), str(sn or ""))
        return sire, name
    finally:
        conn.close()


def load_jv_birth() -> dict:
    conn = ro(JV_DBS[1])
    try:
        return {str(h): str(b) for h, b in conn.execute("SELECT horse_id, birth_date FROM horses_jv") if h and b}
    finally:
        conn.close()


def central_contributors() -> set:
    """中央の表に入った馬 = 中央のダートで、良と重・不良の両方を 2012-01-01〜2024-03-29 に走った馬(JV の DB で数える)。"""
    seen: dict = {}
    for path in JV_DBS:
        conn = ro(path)
        try:
            for h, cond in conn.execute(
                    "SELECT e.horse_id, r.track_condition FROM entries e JOIN races r ON r.race_id = e.race_id "
                    "WHERE r.date BETWEEN ? AND ? AND r.surface = 'ダート' AND e.finish_position > 0", CENTRAL_WINDOW):
                g = going4(cond)
                if h and g in ("良", "重", "不良"):
                    seen.setdefault(str(h), set()).add("良" if g == "良" else "重不良")
        finally:
            conn.close()
    return {h for h, s in seen.items() if len(s) == 2}


def load_runs(nar_db: Path = NAR_DB, with_outcome: bool = False) -> dict:
    """地方の窓の走の列。with_outcome=False(counts)では 3着内を作らない(着順は出走の有無だけに使う)。"""
    window_guard(WINDOW[1], None)
    snap, copy_info = snapshot(Path(nar_db))                      # ファイルごと写して写しを読む(取得の書き込みを止めない)
    t0 = time.time()
    try:
        conn = load_window_nar(*WINDOW, tables=COPY_TABLES, nar_db=snap)
    finally:
        shutil.rmtree(snap.parent, ignore_errors=True)
    copy_info["window_copy_sec"] = round(time.time() - t0, 1)
    try:
        max_date = conn.execute("SELECT max(date) FROM races").fetchone()[0]
        window_guard(WINDOW[1], max_date)
        races = {rid: (d, str(t or ""), s, going4(c), dist) for rid, d, t, s, c, dist in
                 conn.execute("SELECT race_id, date, track_code, surface, track_condition, distance_m FROM races")}
        ent = conn.execute("SELECT race_id, horse_id, finish_position, win_odds, affiliation FROM entries "
                           "WHERE finish_position IS NOT NULL AND finish_position > 0 ORDER BY race_id, horse_number").fetchall()
    finally:
        conn.close()
    by: dict = {}
    for rid, hid, fp, odds, aff in ent:
        by.setdefault(rid, []).append((str(hid or ""), int(fp), odds, is_jra(aff)))
    rids = [r for r, rows in by.items() if r in races and group_of(races[r][1], races[r][2]) and races[r][3] in GOING4
            and len(rows) >= MIN_RUNNERS and all(x[2] is not None and float(x[2]) > 0 for x in rows)]
    R, N = len(rids), max(len(by[r]) for r in rids)
    q, mask = np.zeros((R, N)), np.zeros((R, N), dtype=bool)
    fin = np.zeros((R, N), dtype=int)
    for i, r in enumerate(rids):
        o = np.array([float(x[2]) for x in by[r]])
        q[i, :len(o)] = (1.0 / o) / (1.0 / o).sum()
        mask[i, :len(o)] = True
        fin[i, :len(o)] = [x[1] for x in by[r]]
    e_sim = p306.harville_top23(q, mask, 1.0, 1.0)[1]            # 作り物の結果の見込み(λ は 1。本物の結果を使わない)
    ri, si = np.nonzero(mask)
    hid = np.array([by[rids[i]][j][0] for i, j in zip(ri, si)])
    jra = np.array([by[rids[i]][j][3] for i, j in zip(ri, si)])
    track = np.array([races[rids[i]][1] for i in ri])
    out = {"rid": np.array(rids)[ri], "race": ri, "hid": hid, "track": track, "jra": jra,
           "grp": np.array([group_of(races[rids[i]][1], races[rids[i]][2]) for i in ri]),
           "date": np.array([races[rids[i]][0] for i in ri]), "g4": np.array([races[rids[i]][3] for i in ri]),
           "band": np.array([dist_band(races[rids[i]][4]) for i in ri]),
           "e_sim": e_sim[ri, si], "info": {"races": R, "runs": int(len(ri)), "max_date": max_date,
                                            "races_dropped": int(len(by) - R), "jra_runs": int(jra.sum())},
           "copy": copy_info}
    if with_outcome:
        act2, act3 = (fin >= 1) & (fin <= 2) & mask, (fin >= 1) & (fin <= 3) & mask
        cal = p306.fit_calibration(q, mask, act2, act3)
        e_mkt = p306.top3_logistic(*p306.harville_top23(q, mask, cal["lam2"], cal["lam3"]), mask, cal["a"], cal["b"])
        y = act3[ri, si].astype(float)
        out.update(y=y, e_mkt=e_mkt[ri, si], market=cal)
    return out


def attach(runs: dict, sire: dict, birth: dict) -> dict:
    runs["sire"] = np.array([sire.get(h, "") for h in runs["hid"]])
    runs["birth"] = birth
    return runs


def race_mean(race: np.ndarray, y: np.ndarray) -> np.ndarray:
    return g323.race_mean(race, y)


# ---- 作り物の世界(門) ------------------------------------------------------------------------------------
def logit(p):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p))


def world_p(runs: dict, kind: str, rng, ctx: dict, plant: float = 0.0, carry_k: float = 0.0) -> np.ndarray:
    """作り物の 3着内の確率。kind: none・kappa・day・band・plant・carry。父の差は plant・carry だけ。"""
    e, wet = runs["e_sim"], np.isin(runs["g4"], WET_MAIN)
    if kind == "band":  # 父に連動しうる距離帯 × 道悪(場ごとに向きが違う)
        zb = {(t, b): rng.normal(0, 1) for t in TRACKS for _hi, b in NAR_BANDS}
        s = np.array([zb.get((t, b), 0.0) for t, b in zip(runs["track"], runs["band"])])
        return 1 / (1 + np.exp(-(logit(e) + wet * BAND_SIGMA * s)))
    if kind == "kappa":
        sv = {t: rng.choice((-1.0, 1.0)) for t in TRACKS}
        s = np.array([sv[t] for t in runs["track"]])
        return 1 / (1 + np.exp(-(logit(e) + wet * KAPPA * s * ctx["strength_z"])))
    if kind == "day":
        th = rng.normal(0, 1, len(ctx["uh"]))[ctx["hinv"]]
        zd = rng.normal(0, 1, len(ctx["ud"]))[ctx["dinv"]]
        return 1 / (1 + np.exp(-(logit(e) + wet * DAY_SIGMA * zd * th)))
    if kind == "plant":
        delta = rng.normal(0.0, plant / 100.0, len(ctx["us"]))[ctx["sinv"]]
        return np.clip(e + np.where(wet & (runs["sire"] != ""), delta, 0.0), 0.001, 0.999)
    if kind == "carry":
        delta = carry_k * ctx["central_by_run"] / 100.0
        return np.clip(e + np.where(wet & (runs["grp"] == "速くなる群"), delta, 0.0), 0.001, 0.999)
    return e


def sim_context(runs: dict, sire_name: dict, table: dict) -> dict:
    uh, hinv = np.unique(runs["hid"], return_inverse=True)
    z = np.bincount(hinv, weights=logit(runs["e_sim"])) / np.bincount(hinv)
    strength = (z - z.mean()) / z.std()
    keys = np.char.add(np.char.add(runs["track"], "|"), runs["date"])
    ud, dinv = np.unique(keys, return_inverse=True)
    us, sinv = np.unique(runs["sire"], return_inverse=True)
    cv = central_values(us, sire_name, table)
    cby = np.nan_to_num(cv)[sinv] * (runs["sire"] != "")
    return {"uh": uh, "hinv": hinv, "strength_z": strength[hinv], "ud": ud, "dinv": dinv, "us": us, "sinv": sinv,
            "central_by_run": cby}


def one_world(runs: dict, p: np.ndarray, rng, contributors: set, sire_name: dict, table: dict) -> dict:
    ys = (rng.random(len(p)) < p).astype(float)
    runs = {**runs, "vals": (ys - race_mean(runs["race"], ys))[:, None]}
    out = {}
    for g in CELLS:
        c = cell(runs, g)
        out[g] = spread_test(c, 0, N_PERM_SIM, rng)["over"] if c is not None else None
    c = cell(runs, "速くなる群", horses=contributors)
    out["carry"] = carry_test(c, 0, central_values(c["up"], sire_name, table), N_PERM_SIM, rng)["over"] if c is not None else None
    return out


def gates(runs: dict, contributors: set, sire_name: dict, table: dict, rng) -> dict:
    ctx = sim_context(runs, sire_name, table)
    res: dict = {}
    for kind in ("none", "kappa", "day", "band"):
        hits = {k: 0 for k in (*CELLS, "carry")}
        t0 = time.time()
        for i in range(GATE_WORLDS):
            o = one_world(runs, world_p(runs, kind, rng, ctx), rng, contributors, sire_name, table)
            for k, v in o.items():
                hits[k] += int(bool(v))
            if i == 4:
                log(f"門 1 {kind}: 5 世界 {time.time() - t0:.0f} 秒")
        res[kind] = hits
        log(f"門 1 {kind}: {hits}({GATE_WORLDS} 世界中)")
    passed = gate1_passed(res)
    plants: dict = {}
    for tp in PLANTS_PT:
        hits = {g: 0 for g in CELLS}
        for _ in range(PLANT_WORLDS):
            o = one_world(runs, world_p(runs, "plant", rng, ctx, plant=tp), rng, contributors, sire_name, table)
            for g in CELLS:
                hits[g] += int(bool(o[g]))
        plants[f"{tp:g}pt"] = hits
    carry: dict = {}
    for kk in CARRY_K:
        carry[f"x{kk:g}"] = sum(int(bool(one_world(runs, world_p(runs, "carry", rng, ctx, carry_k=kk), rng, contributors, sire_name,
                                                   table)["carry"])) for _ in range(PLANT_WORLDS))
    tau50 = {g: next((float(k[:-2]) for k, v in plants.items() if v[g] >= PLANT_HIT), None) for g in CELLS}
    readable = {g: bool(tau50[g] is not None and tau50[g] <= READ_TAU_PT) for g in CELLS}
    return {"gate1": res, "gate1_max": GATE_MAX, "gate1_passed": passed, "plants": plants, "plant_hit": PLANT_HIT,
            "tau_50pct_pt": tau50, "readable": readable, "carry_power": carry, "carry_main": bool(carry["x1"] >= PLANT_HIT)}


def gate1_passed(res: dict) -> bool:
    """差なしの世界のどの種でも、1 本ごとに GATE_MAX 本以下なら通る(1 本でも越えたら run は回さない)。"""
    return all(hits[k] <= GATE_MAX[k] for hits in res.values() for k in GATE_MAX)


# ---- 段 ---------------------------------------------------------------------------------------------------
def counts_table(runs: dict, contributors: set) -> dict:
    out: dict = {"runs": runs["info"], "sire_known_runs": {}}
    for t in TRACKS:
        m = runs["track"] == t
        if m.any():
            out["sire_known_runs"][TRACKS[t]] = round(float((runs["sire"][m] != "").mean()), 3)
    tmp = {**runs, "vals": np.zeros((len(runs["hid"]), 1))}
    for g in CELLS:
        for side in ("重不良", "稍重"):
            c = cell(tmp, g, side)
            if c is None:
                out[f"{g}・{side}"] = {"horses": 0}
                continue
            mcount = np.bincount(c["pi"], minlength=len(c["up"]))
            half = g323.halves(c["hid"], c["pi"])
            m0, m1 = (np.bincount(c["pi"][half == h], minlength=len(c["up"])) for h in (0, 1))
            out[f"{g}・{side}"] = {"horses": int(len(c["hid"])), "parents": int(len(c["up"])),
                                    "parents_table": int((mcount >= MIN_TABLE).sum()),
                                    "parents_half": int(((m0 >= g323.MIN_HALF) & (m1 >= g323.MIN_HALF)).sum()),
                                    "strata": int(c["strata"].max() + 1), "birth_unknown": c["birth_unknown"],
                                    "runs_wet": int(c["nw"].sum()), "runs_good": int(c["ng"].sum())}
    c = cell(tmp, "速くなる群", horses=contributors)
    out["contributors"] = len(contributors)
    out["carry_horses"] = int(len(c["hid"])) if c is not None else 0
    return out


def guards(off_hours: bool) -> dict:
    import phase286_going as g286

    git_clean()
    if g323.g294.JV_LOCK.exists():
        raise SystemExit(f"JV-Link の lock がある({g323.g294.JV_LOCK.name})。取得中なので JV の DB を開かない")
    return g286.resource_guard(off_hours)                         # 地方の DB の静けさは写しの直前に(load_runs)


def run_counts(off_hours: bool) -> None:
    once_guard(COUNTS_JSON)
    res = guards(off_hours)
    t0 = time.time()
    sire, sire_name = load_pedigree()
    birth, contributors = load_jv_birth(), central_contributors()
    table = json.loads(CENTRAL_TABLE.read_text(encoding="utf-8"))
    runs = attach(load_runs(with_outcome=False), sire, birth)
    log(f"読み込み {time.time() - t0:.0f} 秒: {runs['info']}")
    cnt = counts_table(runs, contributors)
    log(json.dumps(cnt, ensure_ascii=False))
    rng = np.random.default_rng(SEED)
    gt = gates(runs, contributors, sire_name, table, rng)
    obj = {"made_at": datetime.now().isoformat(timespec="seconds"), "window": WINDOW, "guard": res, "copy": runs["copy"],
           "counts": cnt, "gates": gt,
           "deps_sha256": {d: sha_file(ROOT / d) for d in DEPS}, "seconds": round(time.time() - t0)}
    log(f"counts.json sha256 {write_json(COUNTS_JSON, obj)}")


def sire_table(c: dict, k: int, sire_name: dict) -> list:
    n_par = len(c["up"])
    dp, vp, m = g323.parent_sums(c["pi"], c["d"][:, k], c["w"], n_par)
    rows = [{"sire": str(c["up"][j]), "name": sire_name.get(str(c["up"][j]), ""), "horses_both": int(m[j]),
             "d_pt": round(float(dp[j]) * 100, 2),
             "ci95_pt": [round(float(dp[j] - 1.96 * np.sqrt(vp[j])) * 100, 2), round(float(dp[j] + 1.96 * np.sqrt(vp[j])) * 100, 2)]}
            for j in range(n_par) if m[j] >= MIN_TABLE and np.isfinite(vp[j])]
    return sorted(rows, key=lambda r: -r["d_pt"])


def run_main(off_hours: bool) -> None:
    once_guard(RUN_JSON)
    counts = json.loads(COUNTS_JSON.read_text(encoding="utf-8"))
    if not counts["gates"]["gate1_passed"]:
        raise SystemExit("門 1 を通っていない。run は回さない")
    ledger_guard(LEDGER.read_text(encoding="utf-8"))
    res = guards(off_hours)
    t0 = time.time()
    sire, sire_name = load_pedigree()
    birth, contributors = load_jv_birth(), central_contributors()
    table = json.loads(CENTRAL_TABLE.read_text(encoding="utf-8"))
    runs = attach(load_runs(with_outcome=True), sire, birth)
    if runs["info"] != counts["counts"]["runs"]:
        raise SystemExit(f"走の数が counts と違う: {runs['info']} / {counts['counts']['runs']}")
    raw = runs["y"] - race_mean(runs["race"], runs["y"])
    runs["vals"] = np.column_stack([raw, runs["y"] - runs["e_mkt"]])
    rng = np.random.default_rng(SEED + 1)
    out: dict = {}
    for g in CELLS:
        for side in ("重不良", "稍重"):
            c = cell(runs, g, side)
            if c is None:
                continue
            main = side == "重不良"
            r = {"raw": spread_test(c, 0, N_PERM, rng), "raw_all_null": spread_test(c, 0, N_PERM, rng, strata=False),
                 "mkt": spread_test(c, 1, N_PERM, rng),
                 "replication": g323.replication(c["hid"], c["pi"], c["d"][:, 0], c["w"], len(c["up"]), rng)}
            if main and r["raw"]["over"]:
                r["table"] = sire_table(c, 0, sire_name)
            out[f"{g}・{side}"] = r
            log(f"{g}・{side}: {json.dumps({k: v for k, v in r.items() if k != 'table'}, ensure_ascii=False)}")
    c = cell(runs, "速くなる群", horses=contributors)
    cv = central_values(c["up"], sire_name, table)
    out["carry_fast"] = {**carry_test(c, 0, cv, N_PERM, rng), "main": counts["gates"]["carry_main"]}  # 見つける力が足りなければ参考
    c2 = cell(runs, "遅くなる群", horses=contributors)
    out["carry_slow_ref"] = carry_test(c2, 0, central_values(c2["up"], sire_name, table), N_PERM, rng) if c2 is not None else None
    log(f"向きの一致: {out['carry_fast']}")
    obj = {"made_at": datetime.now().isoformat(timespec="seconds"), "window": WINDOW, "guard": res, "copy": runs["copy"],
           "market": runs["market"],
           "cells": out, "counts_sha256": sha_file(COUNTS_JSON), "deps_sha256": {d: sha_file(ROOT / d) for d in DEPS},
           "seconds": round(time.time() - t0)}
    log(f"run.json sha256 {write_json(RUN_JSON, obj)}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--counts", action="store_true")
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--off-hours", action="store_true")
    a = ap.parse_args()
    if a.counts == a.run:
        raise SystemExit("--counts か --run のどちらか 1 つ")
    (run_counts if a.counts else run_main)(a.off_hours)


if __name__ == "__main__":
    main()
